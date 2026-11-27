"""Public catalog, shopper accounts and private after-sale services."""
from datetime import timedelta
from functools import wraps
from urllib.parse import urlencode, urlsplit

from django.contrib import messages
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import Avg, Case, Count, Exists, F, IntegerField, OuterRef, Q, Subquery, Value, When
from django.db.models.functions import Coalesce
from django.http import Http404
from django.middleware.csrf import rotate_token
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from .models import (
    BuyerAccount, Order, OrderEvent, Product, ProductReview, ProductVariant,
    ReturnRequest, SellerProfile, Wishlist,
)
from .staff_auth import sign_in, start_session
from .values import CURRENCIES, currency_amount, integer, valid_email, valid_password, valid_phone
from .basket import cart_count


def _listings():
    options = ProductVariant.objects.filter(
        product_id=OuterRef("pk"), is_active=True, inventory__gt=0,
    ).order_by("price_paise", "pk")
    return Product.objects.filter(
        status="published", seller__role="seller", seller__status="active", seller__profile__isnull=False,
    ).annotate(
        business_name=F("seller__profile__business_name"),
        storefront_id=F("seller_id"),
        default_variant_id=Subquery(options.values("pk")[:1]),
        display_price=Coalesce(Subquery(options.values("price_paise")[:1]), F("price_paise")),
        average_rating=Avg("reviews__rating"), review_count=Count("reviews"),
    ).order_by("-created_at", "-pk")


def _available(request):
    saved = Wishlist.objects.filter(buyer_id=request.session.get("buyer_id"), product_id=OuterRef("pk"))
    return _listings().filter(inventory__gt=0, default_variant_id__isnull=False).annotate(is_saved=Exists(saved))


def _buyer(request):
    buyer_id = request.session.get("buyer_id")
    return BuyerAccount.objects.filter(pk=buyer_id).first() if buyer_id else None


def _buyer_login_redirect(target):
    return redirect(reverse("buyer_login") + "?" + urlencode({"next": target}))


def _buyer_required(view):
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        buyer = _buyer(request)
        if buyer is None:
            return _buyer_login_redirect(reverse("buyer_profile"))
        return view(request, buyer, *args, **kwargs)
    return wrapped


@require_GET
def home(request):
    catalog = _available(request)
    category = request.GET.get("category", "All")[:100] or "All"
    sort = request.GET.get("sort", "newest")
    filtered = catalog if category == "All" else catalog.filter(category__iexact=category)
    ordering = {"newest": (), "price_low": ("display_price",), "price_high": ("-display_price",),
                "rating": (F("average_rating").desc(nulls_last=True), "-review_count")}
    if sort not in ordering:
        sort = "newest"
    products = list(filtered.order_by(*ordering[sort], "-created_at", "-pk")[:8])
    categories = list(Product.objects.filter(pk__in=catalog.values("pk")).values("category")
                      .annotate(count=Count("pk")).order_by("category"))
    return render(request, "home.html", {
        "products": products, "active_category": category, "sort": sort, "categories": categories, "featured_product": products[0] if products else None,
        "catalog_count": sum(row["count"] for row in categories),
        "shop_count": catalog.order_by().values("seller_id").distinct().count(),
    })


@require_GET
def contact(request):
    return render(request, "contact.html")


@require_GET
def marketplace(request):
    query = request.GET.get("q", "").strip()[:200]
    category = request.GET.get("category", "All")[:100] or "All"
    currency = request.GET.get("currency", "").upper()
    sort = request.GET.get("sort", "relevance" if query else "newest")
    catalog = _available(request)
    products = catalog
    if category != "All":
        products = products.filter(category__iexact=category)
    if query:
        products = products.filter(Q(name__icontains=query) | Q(category__icontains=query) |
                                   Q(description__icontains=query) | Q(business_name__icontains=query))
    if currency in CURRENCIES:
        products = products.filter(currency_code=currency)
    else:
        currency = ""
    for field, operator in (("min_price", "gte"), ("max_price", "lte")):
        amount = currency_amount(request.GET.get(field, ""), allow_zero=True)
        if amount is not None:
            products = products.filter(**{f"display_price__{operator}": amount})
    ordering = {"newest": (), "price_low": ("display_price",), "price_high": ("-display_price",),
                "rating": (F("average_rating").desc(nulls_last=True), "-review_count"), "relevance": ()}
    if sort not in ordering:
        sort = "newest"
    if sort == "relevance" and query:
        products = products.annotate(rank=Case(
            When(name__iexact=query, then=Value(0)), When(name__icontains=query, then=Value(1)),
            When(business_name__icontains=query, then=Value(2)), When(category__icontains=query, then=Value(3)),
            default=Value(4), output_field=IntegerField(),
        ))
        ordering["relevance"] = ("rank",)
    products = products.order_by(*ordering[sort], "-created_at", "-pk")
    categories = list(catalog.order_by("category").values_list("category", flat=True).distinct())
    page = Paginator(products, 24).get_page(request.GET.get("page"))

    def page_link(number):
        filters = request.GET.copy()
        filters["page"] = number
        return reverse("marketplace", query=filters) + "#browse"

    return render(request, "marketplace.html", {
        "products": page.object_list, "result_count": page.paginator.count, "page": page,
        "previous_url": page_link(page.previous_page_number()) if page.has_previous() else "",
        "next_url": page_link(page.next_page_number()) if page.has_next() else "",
        "categories": ["All", *categories], "active_category": category, "query": query,
        "currency": currency, "sort": sort, "min_price": request.GET.get("min_price", ""),
        "max_price": request.GET.get("max_price", ""),
    })


@require_GET
def seller_storefront(request, shop_id):
    shop = get_object_or_404(SellerProfile, user_id=shop_id, user__role="seller", user__status="active")
    return render(request, "storefront.html", {"shop": shop, "products": list(_available(request).filter(seller_id=shop_id))})


@require_GET
def product_detail(request, product_id):
    product = get_object_or_404(_listings().annotate(
        upi_id=F("seller__profile__upi_id"), upi_qr_path=F("seller__profile__upi_qr_path"),
    ), pk=product_id)
    variants = list(product.variants.filter(is_active=True).annotate(
        sold_out=Case(When(inventory=0, then=Value(1)), default=Value(0)),
    ).order_by("sold_out", "price_paise", "pk"))
    if variants:
        product.price_paise = variants[0].price_paise
        product.inventory = sum(option.inventory for option in variants)
    buyer_id = request.session.get("buyer_id")
    purchased = []
    if buyer_id:
        reviewed_orders = ProductReview.objects.filter(buyer_id=buyer_id, product_id=product_id).values("order_id")
        purchased = Order.objects.filter(
            buyer_id=buyer_id, status="delivered", items__product_id=product_id,
        ).exclude(pk__in=reviewed_orders).distinct().order_by("-created_at")
    return render(request, "product.html", {
        "product": product, "variants": variants,
        "related": _available(request).filter(category=product.category).exclude(pk=product_id)[:3],
        "reviews": product.reviews.order_by("-created_at", "-pk")[:20],
        "rating": {"average_rating": product.average_rating, "review_count": product.review_count},
        "wishlisted": bool(buyer_id and Wishlist.objects.filter(buyer_id=buyer_id, product_id=product_id).exists()),
        "eligible_orders": purchased,
    })


@require_POST
def toggle_wishlist(request, product_id):
    buyer = _buyer(request)
    target = request.POST.get("next") or request.GET.get("next") or request.META.get("HTTP_REFERER", "")
    if not target or not url_has_allowed_host_and_scheme(target, {request.get_host()}, require_https=request.is_secure()):
        target = reverse("product_detail", args=[product_id])
    else:
        parsed = urlsplit(target)
        target = parsed.path + ("?" + parsed.query if parsed.query else "")
    product = get_object_or_404(_listings(), pk=product_id)
    if buyer is None:
        request.session["pending_wishlist"] = {"product_id": product.pk, "next": target}
        return _buyer_login_redirect(target)
    with transaction.atomic():
        BuyerAccount.objects.select_for_update(no_key=True).get(pk=buyer.pk)
        entry, created = Wishlist.objects.get_or_create(buyer=buyer, product=product)
        if not created:
            entry.delete()
    messages.success(request, "Saved to your wishlist." if created else "Removed from your saved products.")
    return redirect(target)


@require_POST
@_buyer_required
def submit_review(request, buyer, product_id):
    rating = integer(request.POST.get("rating"), minimum=1)
    order_id = integer(request.POST.get("order_id"), minimum=1)
    review_text = request.POST.get("review_text", "").strip()
    eligible = Order.objects.filter(pk=order_id, buyer=buyer, status="delivered", items__product_id=product_id).exists()
    created = False
    if eligible and rating in range(1, 6) and len(review_text) <= 1200:
        _, created = ProductReview.objects.get_or_create(
            product_id=product_id, buyer=buyer, order_id=order_id,
            defaults={"rating": rating, "review_text": review_text},
        )
    if created:
        messages.success(request, "Your verified-purchase review is now visible.")
    else:
        messages.error(request, "Choose a valid rating for a delivered purchase. Each order can be reviewed once.")
    return redirect(reverse("product_detail", args=[product_id]) + "#reviews")


def _after_authentication(request, buyer, pending):
    target = request.GET.get("next", "")
    if pending and pending["next"] == target and _listings().filter(pk=pending["product_id"]).exists():
        Wishlist.objects.get_or_create(buyer=buyer, product_id=pending["product_id"])
        messages.success(request, "Saved to your wishlist.")
    if target.startswith("/") and url_has_allowed_host_and_scheme(target, {request.get_host()}, request.is_secure()):
        return redirect(target)
    return redirect("buyer_profile")


@require_http_methods(["GET", "POST"])
def buyer_register(request):
    if _buyer(request):
        return redirect("buyer_profile")
    if request.method == "POST":
        name = request.POST.get("name", "").strip()
        phone = request.POST.get("phone", "").strip()
        email = request.POST.get("email", "").strip().lower()
        password = request.POST.get("password", "")
        if not 1 <= len(name) <= 100 or not valid_email(email) or not valid_phone(phone):
            messages.error(request, "Enter your name, a valid email address and a phone number.")
        elif not valid_password(password):
            messages.error(request, "Use at least 12 characters, including letters and numbers.")
        elif password != request.POST.get("password_confirmation", ""):
            messages.error(request, "The passwords do not match.")
        else:
            buyer = BuyerAccount(name=name, email=email, phone=phone)
            buyer.set_password(password)
            try:
                with transaction.atomic():
                    buyer.save(force_insert=True)
            except IntegrityError:
                messages.error(request, "A shopper account already uses that email.")
            else:
                pending = request.session.get("pending_wishlist")
                start_session(request, buyer, "buyer")
                messages.success(request, "Your shopper account is ready.")
                return _after_authentication(request, buyer, pending)
    return render(request, "buyer_register.html")


@require_http_methods(["GET", "POST"])
def buyer_login(request):
    if _buyer(request):
        return redirect("buyer_profile")
    if request.method == "POST":
        pending = request.session.get("pending_wishlist")
        account, error, status = sign_in(request, BuyerAccount, "buyer")
        if account:
            return _after_authentication(request, account, pending)
        messages.error(request, error)
        return render(request, "buyer_login.html", status=status)
    return render(request, "buyer_login.html")


@require_POST
def buyer_logout(request):
    key = request.session.get("cart_key")
    request.session.flush()
    if key:
        request.session["cart_key"] = key
    rotate_token(request)
    return redirect("home")


def _customer_orders():
    return Order.objects.annotate(
        business_name=F("seller__profile__business_name"), return_window_days=F("seller__profile__return_window_days"),
        return_status=F("return_request__status"), return_message=F("return_request__seller_message"),
        refund_reference=F("return_request__refund_reference"),
    )


@require_GET
@_buyer_required
def buyer_profile(request, buyer):
    orders = list(_customer_orders().filter(buyer=buyer).prefetch_related("items").order_by("-created_at", "-pk"))
    saved = Wishlist.objects.filter(buyer=buyer, product_id=OuterRef("pk"))
    wishlist = _listings().annotate(saved_at=Subquery(saved.values("created_at")[:1])).filter(
        saved_at__isnull=False).order_by("-saved_at")
    return render(request, "buyer_profile.html", {
        "orders": orders, "buyer": buyer, "wishlist": wishlist, "order_items": {o.pk: list(o.items.all()) for o in orders},
    })


@require_POST
@_buyer_required
def buyer_change_password(request, buyer):
    current = request.POST.get("current_password", "")
    new_password = request.POST.get("new_password", "")
    if len(current) > 1024 or not buyer.check_password(current):
        messages.error(request, "Current password is incorrect.")
    elif not valid_password(new_password) or new_password != request.POST.get("password_confirmation", ""):
        messages.error(request, "New passwords must match and include at least 12 characters with letters and numbers.")
    else:
        buyer.set_password(new_password)
        buyer.save(update_fields=["password_hash"])
        start_session(request, buyer, "buyer")
        messages.success(request, "Your password has been changed.")
    return redirect("buyer_profile")


@require_http_methods(["GET", "POST"])
def track_order(request, order_number):
    email = request.POST.get("email", "").strip().lower()
    order = None
    if request.method == "POST" and valid_email(email):
        order = _customer_orders().filter(order_number=order_number, customer_email__iexact=email).first()
    elif request.method == "GET" and request.session.get("buyer_id"):
        order = _customer_orders().filter(order_number=order_number, buyer_id=request.session["buyer_id"]).first()
    return render(request, "track_order.html", {
        "order_number": order_number, "order": order, "attempted": request.method == "POST",
        "verified_email": order.customer_email if order else "",
        "items": order.items.order_by("pk") if order else [],
        "events": order.events.order_by("created_at", "pk") if order else [],
        "return_request": getattr(order, "return_request", None),
    })


def _submit_return(request, orders):
    with transaction.atomic():
        order = orders.select_related("seller__profile").select_for_update(of=("self",)).first()
        if not order:
            return None, "We could not verify this order."
        days = order.seller.profile.return_window_days
        delivered = order.events.filter(event_type="delivered").order_by("-created_at").first()
        if order.status != "delivered" or not days or not delivered:
            return order, "This order is not currently eligible for a return."
        if timezone.now() > delivered.created_at + timedelta(days=days):
            return order, "The seller’s return window for this order has ended."
        reason = request.POST.get("reason", "").strip()
        details = request.POST.get("details", "").strip()
        if reason not in {"damaged", "wrong_item", "not_as_described", "size_fit", "other"} or len(details) > 800:
            return order, "Choose a return reason and keep details within 800 characters."
        _, created = ReturnRequest.objects.get_or_create(
            order=order, defaults={"buyer_id": order.buyer_id, "reason": reason, "details": details},
        )
        if not created:
            return order, "A return request has already been submitted for this order."
        OrderEvent.objects.create(order=order, event_type="return_requested", message="Buyer requested a return for seller review.")
        return order, ""


@require_POST
def request_guest_return(request, order_number):
    email = request.POST.get("email", "").strip().lower()
    orders = Order.objects.filter(order_number=order_number, customer_email__iexact=email) if valid_email(email) else Order.objects.none()
    order, error = _submit_return(request, orders)
    if error:
        messages.error(request, error)
        return redirect("track_order", order_number=order_number)
    return render(request, "return_submitted.html", {"order": order})


@require_POST
@_buyer_required
def request_return(request, buyer, order_id):
    order, error = _submit_return(request, Order.objects.filter(pk=order_id, buyer=buyer))
    if not order:
        raise Http404
    if error:
        messages.error(request, error)
    else:
        messages.success(request, "Return request sent to the seller for review.")
    return redirect("buyer_profile")
