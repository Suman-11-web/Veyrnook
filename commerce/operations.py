"""Merchant accounts, seller services and the platform owner's workspace."""
import os
import re

from django.contrib import messages
from django.core.exceptions import BadRequest, PermissionDenied
from django.db import IntegrityError, transaction
from django.db.models import Count, F, Q, Sum
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from .inventory import save_image
from .models import AuditEvent, Order, Plan, SellerProfile, User
from .qr import qr_svg, upi_uri
from .staff_auth import audit, owner_required, seller_required, sign_in, staff_account
from .values import currency_amount, integer, valid_email, valid_password, valid_reference

PLATFORM_UPI_ID = os.getenv("PLATFORM_UPI_ID", "8151846367@ybl").strip() or "8151846367@ybl"
PLATFORM_UPI_NAME = os.getenv("PLATFORM_UPI_NAME", "Veyrnook").strip() or "Veyrnook"


@require_http_methods(["GET", "POST"])
def login(request):
    if staff_account(request):
        return redirect("dashboard")
    status = 200
    if request.method == "POST":
        user, error, status = sign_in(request, User, "user")
        if user:
            User.objects.filter(pk=user.pk).update(last_login=timezone.now())
            if user.status == "pending":
                return redirect("seller_application")
            target = request.GET.get("next", "")
            if target.startswith("/") and url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
                return redirect(target)
            return redirect("owner_dashboard" if user.role == "owner" else "seller_dashboard")
        messages.error(request, error)
    return render(request, "login.html", status=status)


@require_POST
def logout(request):
    request.session.flush()
    return redirect("home")


def dashboard(request):
    account = staff_account(request)
    if account is None:
        return redirect("login")
    if account.role == "owner":
        return redirect("owner_dashboard")
    return redirect("seller_dashboard" if account.status == "active" else "seller_application")


@require_http_methods(["GET", "POST"])
def register(request):
    if staff_account(request):
        return redirect("dashboard")
    plans = Plan.objects.filter(is_active=True).order_by("-is_featured", "price_paise")
    data = request.POST
    selected_id = integer(data.get("requested_plan_id"), 1)
    if request.method == "POST":
        name = data.get("name", "").strip()
        business = data.get("business_name", "").strip()
        email = data.get("email", "").strip().lower()
        password = data.get("password", "")
        plan = plans.filter(pk=selected_id).first()
        reference = data.get("payment_reference", "").replace(" ", "").strip()
        if not name or len(name) > 100 or not business or len(business) > 120 or not valid_email(email):
            messages.error(request, "Enter your name, business name and a valid email.")
        elif not valid_password(password):
            messages.error(request, "Use at least 12 characters, including a letter and a number.")
        elif password != data.get("password_confirmation"):
            messages.error(request, "The passwords do not match.")
        elif plan is None:
            messages.error(request, "Choose an available seller plan.")
        elif plan.price_paise and not valid_reference(reference):
            messages.error(request, "Enter the 8–32 character UPI reference for your selected plan.")
        else:
            paid = plan.price_paise > 0
            try:
                with transaction.atomic():
                    user = User(name=name, email=email, role="seller", status="pending")
                    user.set_password(password)
                    user.save()
                    SellerProfile.objects.create(
                        user=user, business_name=business, registration_number=data.get("registration_number", "").strip()[:80],
                        requested_plan=plan, payment_plan=plan if paid else None,
                        payment_reference=reference if paid else "", payment_status="submitted" if paid else "not_required",
                    )
            except IntegrityError:
                messages.error(request, "An account already uses that email.")
            else:
                return render(request, "registration_submitted.html", {
                    "business_name": business, "requested_plan": plan.name, "payment_required": paid,
                })
    plan_list = list(plans)
    if not selected_id or not any(p.pk == selected_id for p in plan_list):
        selected_id = plan_list[0].pk if plan_list else None
    selected_plan = next((p for p in plan_list if p.pk == selected_id), None)
    plan_upi_uris = {
        p.pk: upi_uri(PLATFORM_UPI_ID, PLATFORM_UPI_NAME, p.price_paise, f"Veyrnook {p.name} plan")
        for p in plan_list if p.price_paise > 0
    }
    return render(request, "register.html", {
        "plans": plan_list, "selected_plan_id": selected_id, "selected_plan": selected_plan,
        "platform_upi_id": PLATFORM_UPI_ID, "plan_upi_uris": plan_upi_uris,
    })


@require_GET
def plan_qr(request, plan_id):
    plan = get_object_or_404(Plan, pk=plan_id, is_active=True, price_paise__gt=0)
    uri = upi_uri(PLATFORM_UPI_ID, PLATFORM_UPI_NAME, plan.price_paise, f"Veyrnook {plan.name} plan")
    return HttpResponse(qr_svg(uri), content_type="image/svg+xml; charset=utf-8",
                        headers={"Cache-Control": "no-store"})


@require_http_methods(["GET", "POST"])
def seller_application(request):
    user = staff_account(request)
    if user is None or user.role != "seller":
        return redirect("login")
    if request.method == "POST":
        with transaction.atomic():
            user = get_object_or_404(User.objects.select_for_update(), pk=user.pk)
            profile = get_object_or_404(SellerProfile.objects.select_for_update(), user=user)
            if user.status != "pending":
                raise PermissionDenied
            reference = request.POST.get("payment_reference", "").strip().replace(" ", "")
            if not profile.requested_plan or not profile.requested_plan.price_paise:
                messages.error(request, "Your selected plan does not require a payment reference.")
            elif not valid_reference(reference):
                messages.error(request, "Enter a valid UPI transaction reference.")
            else:
                profile.payment_plan_id = profile.requested_plan_id
                profile.payment_status = "submitted"
                profile.payment_reference = reference
                profile.payment_verified_at = None
                profile.save(update_fields=["payment_plan", "payment_status", "payment_reference", "payment_verified_at"])
                audit(request, "plan_payment.resubmitted", "seller", user.pk)
                messages.success(request, "Reference submitted for owner review.")
        return redirect("seller_application")
    profile = get_object_or_404(SellerProfile.objects.annotate(
        requested_plan_name=F("requested_plan__name"), requested_plan_price=F("requested_plan__price_paise"),
        requested_plan_interval=F("requested_plan__billing_interval"),
    ), user=user)
    return render(request, "seller_application.html", {"profile": profile, "status": user.status})


@seller_required
@require_http_methods(["GET", "POST"])
def seller_payment_settings(request):
    profile = get_object_or_404(SellerProfile, user=staff_account(request))
    if request.method == "POST":
        upi = request.POST.get("upi_id", "").strip()
        qr = profile.upi_qr_path
        upload = request.FILES.get("upi_qr")
        try:
            if request.POST.get("clear_payment") == "1":
                upi, qr = "", ""
            else:
                if upi and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{1,99}@[A-Za-z0-9][A-Za-z0-9.-]{1,39}", upi):
                    raise ValueError("Enter a valid UPI ID, such as yourname@bankname.")
                if bool(upi) != bool(qr or upload):
                    raise ValueError("Add both a UPI ID and a QR image, or clear payment details.")
                if upload:
                    qr = save_image(upload, "seller-payment-qr")
        except ValueError as exc:
            messages.error(request, str(exc))
        else:
            with transaction.atomic():
                profile.upi_id, profile.upi_qr_path = upi, qr
                profile.save(update_fields=["upi_id", "upi_qr_path"])
                audit(request, "seller.payment_settings_updated", "seller", profile.pk, "enabled" if upi else "disabled")
            messages.success(request, "Buyer payment settings saved.")
            return redirect("seller_payment_settings")
    return render(request, "seller_payment_settings.html", {"profile": profile})


@seller_required
@require_http_methods(["GET", "POST"])
def seller_delivery_settings(request):
    profile = get_object_or_404(SellerProfile, user=staff_account(request))
    if request.method == "POST":
        pins = sorted(set(filter(None, re.split(r"[,\s]+", request.POST.get("serviceable_pincodes", "")))))
        days = integer(request.POST.get("return_window_days") or "7", 0, 30)
        if len(pins) > 500 or any(not re.fullmatch(r"[1-9][0-9]{5}", pin) for pin in pins) or days is None:
            messages.error(request, "Enter up to 500 six-digit Indian PIN codes and a return window of 0–30 days.")
        else:
            profile.serviceable_pincodes, profile.return_window_days = ",".join(pins), days
            profile.save(update_fields=["serviceable_pincodes", "return_window_days"])
            messages.success(request, "Delivery coverage and return window saved.")
            return redirect("seller_delivery_settings")
    return render(request, "seller_delivery_settings.html", {"profile": profile})


def seller_records(profiles):
    """Build the application rows consumed by the owner's two review screens."""
    profiles = profiles.select_related("user", "requested_plan", "plan")
    for profile in profiles:
        user = profile.user
        yield {
            "id": user.pk, "name": user.name, "email": user.email, "created_at": user.created_at,
            "status": user.status, "business_name": profile.business_name, "registration_number": profile.registration_number,
            "requested_plan_id": profile.requested_plan_id, "payment_plan_id": profile.payment_plan_id,
            "requested_plan": profile.requested_plan.name if profile.requested_plan_id else "",
            "requested_plan_price": profile.requested_plan.price_paise if profile.requested_plan_id else None,
            "requested_plan_interval": profile.requested_plan.billing_interval if profile.requested_plan_id else "monthly",
            "plan_name": profile.plan.name if profile.plan_id else "", "approved_at": profile.approved_at,
            "payment_reference": profile.payment_reference, "payment_status": profile.payment_status,
            "payment_verified_at": profile.payment_verified_at,
        }


@owner_required
def owner_dashboard(request):
    stats = User.objects.filter(role="seller").aggregate(**{
        key: Count("pk", filter=Q(status=key)) for key in ["pending", "active", "suspended"]
    })
    orders = Order.objects.exclude(status="cancelled")
    applications = SellerProfile.objects.filter(user__role="seller", user__status="pending").order_by("user__created_at")[:8]
    return render(request, "owner_dashboard.html", {
        "stats": stats, "commerce": {"order_count": orders.count()},
        "commerce_values": orders.values("currency_code").annotate(volume=Sum("total_paise")).order_by("currency_code"),
        "applications": list(seller_records(applications)), "active_plans": Plan.objects.filter(is_active=True).order_by("price_paise"),
        "events": AuditEvent.objects.annotate(actor_name=F("actor_user__name")).order_by("-created_at", "-pk")[:8],
    })


@owner_required
def owner_sellers(request):
    status = request.GET.get("status", "all")
    query = request.GET.get("q", "").strip()
    sellers = SellerProfile.objects.filter(user__role="seller")
    if status in {"pending", "active", "rejected", "suspended"}:
        sellers = sellers.filter(user__status=status)
    else:
        status = "all"
    if query:
        match = (Q(user__email__icontains=query) | Q(user__name__icontains=query) |
                 Q(business_name__icontains=query) | Q(registration_number__icontains=query))
        id_query = query.lstrip("#")
        if id_query.isdigit():
            match |= Q(user_id=int(id_query))
        sellers = sellers.filter(match)
    sellers = list(seller_records(sellers.order_by("-user__created_at")))
    sellers.sort(key=lambda s: {"pending": 0, "active": 1}.get(s["status"], 2))
    plans = Plan.objects.filter(is_active=True).order_by("price_paise", "name")
    return render(request, "owner_sellers.html", {"sellers": sellers, "plans": plans, "active_plans": plans,
                                                   "active_status": status, "query": query})


@owner_required
@require_POST
@transaction.atomic
def review_seller_payment(request, account_id):
    action = request.POST.get("action")
    if action not in {"verify", "reject"}:
        raise BadRequest
    user = get_object_or_404(User.objects.select_for_update(), pk=account_id, role="seller")
    profile = get_object_or_404(SellerProfile.objects.select_for_update(), user=user)
    if (user.status != "pending" or not profile.requested_plan_id or profile.requested_plan.price_paise <= 0
            or profile.payment_status != "submitted" or profile.payment_plan_id != profile.requested_plan_id
            or not valid_reference(profile.payment_reference)):
        messages.error(request, "There is no submitted reference for this pending paid plan.")
    else:
        verified = action == "verify"
        profile.payment_status = "verified" if verified else "rejected"
        profile.payment_verified_at = timezone.now() if verified else None
        profile.save(update_fields=["payment_status", "payment_verified_at"])
        audit(request, "plan_payment." + profile.payment_status, "seller", user.pk, f"plan={profile.requested_plan_id}")
        messages.success(request, "Seller payment reference " + profile.payment_status + ".")
    return redirect("owner_sellers")


@owner_required
@require_POST
@transaction.atomic
def review_seller(request, account_id):
    user = get_object_or_404(User.objects.select_for_update(), pk=account_id, role="seller")
    profile = get_object_or_404(SellerProfile.objects.select_for_update(), user=user)
    action = request.POST.get("action")
    if action == "approve":
        plan = Plan.objects.filter(pk=integer(request.POST.get("plan_id"), 1), is_active=True).first()
        if plan is None:
            messages.error(request, "Select an active plan before approving this seller.")
            return redirect("owner_sellers")
        if plan.price_paise and (plan.pk != profile.payment_plan_id or plan.pk != profile.requested_plan_id
                                or profile.payment_status != "verified"):
            messages.error(request, "Verify the submitted UPI reference for this paid plan before approving it.")
            return redirect("owner_sellers")
        profile.plan, profile.approved_at = plan, timezone.now()
        profile.save(update_fields=["plan", "approved_at"])
        user.status = "active"
        audit(request, "seller.approved", "seller", user.pk, f"plan={plan.pk}")
    else:
        transitions = {"reject": ("pending", "rejected"), "suspend": ("active", "suspended"),
                       "reactivate": ("suspended", "active")}
        if action not in transitions:
            raise BadRequest
        previous, new = transitions[action]
        if previous != user.status:
            messages.error(request, "This account status changed. Review the current status before continuing.")
            return redirect("owner_sellers")
        if action == "reactivate" and (not profile.plan_id or not profile.plan.is_active):
            messages.error(request, "Assign an active plan before reactivating this seller.")
            return redirect("owner_sellers")
        user.status = new
        audit(request, "seller." + new, "seller", user.pk)
    user.save(update_fields=["status"])
    messages.success(request, f"Seller account is now {user.status}.")
    return redirect("owner_sellers")


def save_plan(request, plan=None):
    data = request.POST
    name, label, description = (data.get(k, "").strip() for k in ["name", "tier_label", "description"])
    features = [s.strip() for s in data.get("features", "").splitlines() if s.strip()]
    interval = data.get("billing_interval", "monthly")
    price = currency_amount(data.get("price") or "0", allow_zero=True)
    limit = integer(data.get("product_limit"), 1, 100000)
    if (not name or len(name) > 60 or len(label) > 80 or not description or len(description) > 500 or
            len(features) > 8 or any(len(s) > 140 for s in features) or interval not in {"monthly", "yearly"}
            or price is None or limit is None):
        messages.error(request, "Check the plan name, description, benefits, price, cycle and product limit.")
        return redirect("owner_plans")
    try:
        with transaction.atomic():
            created = plan is None
            plan = Plan() if created else plan
            plan.name, plan.tier_label, plan.description = name, label, description
            plan.price_paise, plan.billing_interval, plan.product_limit = price, interval, limit
            plan.features, plan.is_featured = "\n".join(features), data.get("is_featured") == "1"
            if Plan.objects.exclude(pk=plan.pk).filter(name__iexact=name).exists():
                raise ValueError("A plan with that name already exists.")
            if plan.is_featured:
                Plan.objects.exclude(pk=plan.pk).update(is_featured=False)
            plan.save()
            audit(request, "plan.created" if created else "plan.updated", "plan", plan.pk, name)
    except (IntegrityError, ValueError):
        messages.error(request, "A plan with that name already exists.")
    else:
        messages.success(request, "Seller plan saved.")
    return redirect("owner_plans")


@owner_required
@require_http_methods(["GET", "POST"])
def owner_plans(request):
    if request.method == "POST":
        return save_plan(request)
    plans = list(Plan.objects.order_by("-is_featured", "price_paise", "created_at"))
    counts = dict(SellerProfile.objects.filter(user__role="seller", user__status="active")
                  .values_list("plan_id").annotate(total=Count("pk")))
    for plan in plans:
        plan.seller_count = counts.get(plan.pk, 0)
    return render(request, "owner_plans.html", {"plans": plans})


@owner_required
@require_POST
def update_plan(request, plan_id):
    return save_plan(request, get_object_or_404(Plan, pk=plan_id))


@owner_required
@require_POST
@transaction.atomic
def toggle_plan(request, plan_id):
    plan = get_object_or_404(Plan.objects.select_for_update(), pk=plan_id)
    plan.is_active = not plan.is_active
    plan.save(update_fields=["is_active"])
    audit(request, "plan.activated" if plan.is_active else "plan.deactivated", "plan", plan.pk, plan.name)
    messages.success(request, "Plan availability updated.")
    return redirect("owner_plans")
