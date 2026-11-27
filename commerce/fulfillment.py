"""Order fulfillment, manual payment confirmation, promotions and returns."""
from datetime import date, datetime, time, timezone as dt_timezone

from django.contrib import messages
from django.core.exceptions import BadRequest, ValidationError
from django.core.validators import URLValidator
from django.db import IntegrityError, transaction
from django.db.models import Case, F, IntegerField, Value, When
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST

from .inventory import SKU_PATTERN, refresh_stock
from .models import Coupon, Order, OrderEvent, Product, ProductVariant, ReturnRequest
from .staff_auth import audit, seller_required, staff_account
from .values import CURRENCIES, currency_amount, integer, order_status_label


TRANSITIONS = {
    "pending": {"pending", "processing", "cancelled"}, "processing": {"processing", "shipped", "cancelled"},
    "shipped": {"shipped", "delivered"}, "delivered": {"delivered"}, "cancelled": {"cancelled", "processing"},
}
STATUS_ALIAS = {"accepted": "processing", "shipping": "shipped"}
RETURN_TRANSITIONS = {"requested": {"approved", "rejected"}, "approved": {"received", "rejected"}, "received": {"refunded"}}
BUYER_UPDATES = {
    "payment_not_received": "The seller is waiting to verify your transfer. Contact the shop with your payment reference.",
    "delivery_issue": "Your delivery is delayed. The seller is checking with the courier.",
    "address_issue": "The delivery partner needs more address details. Please contact the shop.",
    "stock_issue": "An item is temporarily unavailable. The seller will contact you about your order.",
}


@seller_required
def seller_orders(request):
    status = request.GET.get("status", "all")
    status = STATUS_ALIAS.get(status, status)
    orders = Order.objects.filter(seller=staff_account(request)).order_by("-created_at", "-pk")
    if status in TRANSITIONS:
        orders = orders.filter(status=status)
    else:
        status = "all"
    return render(request, "orders.html", {"orders": orders, "active_status": {
        "processing": "accepted", "shipped": "shipping"}.get(status, status)})


@seller_required
def shipping_label(request, order_id):
    order = get_object_or_404(Order.objects.annotate(business_name=F("seller__profile__business_name")),
                              seller=staff_account(request), pk=order_id)
    return render(request, "shipping_label.html", {"order": order, "items": order.items.order_by("pk")})


def change_reservation(order, reopen):
    # Lock products in a deterministic order across seller edits, checkout and reopens.
    items = list(order.items.order_by("product_id", "variant_id", "pk"))
    products = {p.pk: p for p in Product.objects.select_for_update().filter(
        pk__in={i.product_id for i in items}, seller_id=order.seller_id).order_by("pk")}
    changed = set()
    for item in items:
        product = products.get(item.product_id)
        if product is None:
            raise ValueError("An item in this order is unavailable.")
        delta = -item.quantity if reopen else item.quantity
        if item.variant_id:
            variants = ProductVariant.objects.filter(pk=item.variant_id, product=product, seller_id=order.seller_id)
            if reopen:
                variants = variants.filter(is_active=True, inventory__gte=item.quantity)
            if not variants.update(inventory=F("inventory") + delta):
                raise ValueError("There is not enough available stock to reopen this order.")
            changed.add(product.pk)
        else:
            # Supports historical order items recorded before options were introduced.
            if reopen and product.inventory < item.quantity:
                raise ValueError("There is not enough available stock to reopen this order.")
            product.inventory += delta
            product.updated_at = timezone.now()
            product.save(update_fields=["inventory", "updated_at"])
    for pk in changed:
        refresh_stock(products[pk])


def update_fulfillment(request, order):
    data = request.POST
    status = STATUS_ALIAS.get(data.get("status"), data.get("status"))
    payment = data.get("payment_status")
    carrier, tracking, url = (data.get(k, "").strip() for k in ("carrier_name", "tracking_number", "tracking_url"))
    if (status not in TRANSITIONS or payment not in {"paid", "due"} or len(carrier) > 80 or len(tracking) > 120
            or len(url) > 500 or bool(tracking) != bool(carrier) or (url and not tracking)):
        raise BadRequest
    if url:
        try:
            URLValidator(schemes=["https"])(url)
        except ValidationError:
            raise ValueError("Enter a valid HTTPS tracking URL.") from None
    if status not in TRANSITIONS[order.status]:
        raise ValueError("Follow the fulfillment sequence for this order.")
    if payment == "paid":
        if status == "cancelled":
            raise ValueError("A cancelled order cannot be marked paid.")
        if order.payment_method == "cod" and status != "delivered":
            raise ValueError("Confirm cash payment after delivery.")
        if order.payment_method == "upi" and not order.payment_reference:
            raise ValueError("This order has no UPI reference to verify.")
    elif order.payment_status == "paid":
        raise ValueError("A confirmed payment cannot be changed back to due.")
    note = data.get("customer_message", "").strip() or BUYER_UPDATES.get(data.get("message_reason"), "")
    if len(note) > 500:
        raise ValueError("Keep the buyer update within 500 characters.")
    events = []
    if status != order.status:
        if "cancelled" in {order.status, status}:
            change_reservation(order, reopen=order.status == "cancelled")
        events.append((status, note or f"Order marked {order_status_label(status).lower()}."))
    elif note and note != order.customer_message:
        events.append(("message", note))
    if tracking and (carrier, tracking, url) != (order.carrier_name, order.tracking_number, order.tracking_url):
        order.carrier_name, order.tracking_number, order.tracking_url = carrier, tracking, url
        events.append(("tracking", "The seller updated the courier tracking details."))
    if payment != order.payment_status:
        events.append(("payment", "Payment confirmed by the seller."))
    order.status, order.payment_status = status, payment
    order.customer_message = note or order.customer_message
    order.save(update_fields=["status", "payment_status", "customer_message", "carrier_name", "tracking_number", "tracking_url"])
    OrderEvent.objects.bulk_create([OrderEvent(order=order, event_type=kind, message=message) for kind, message in events])
    audit(request, "order.updated", "order", order.pk, f"{status}/{payment}")


@seller_required
@require_POST
def update_order(request, order_id):
    try:
        with transaction.atomic():
            order = get_object_or_404(Order.objects.select_for_update(), pk=order_id, seller=staff_account(request))
            update_fulfillment(request, order)
    except ValueError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, "Order updated.")
    return redirect("seller_orders")


@seller_required
def seller_returns(request):
    rows = ReturnRequest.objects.filter(order__seller=staff_account(request)).annotate(
        **{key: F("order__" + key) for key in ["order_number", "customer_name", "customer_email", "customer_phone",
                                               "currency_code", "total_paise"]},
        priority=Case(When(status="requested", then=Value(0)), When(status="approved", then=Value(1)),
                      When(status="received", then=Value(2)), default=Value(3), output_field=IntegerField())
    ).order_by("priority", "-created_at")
    return render(request, "seller_returns.html", {"returns": rows})


@seller_required
@require_POST
@transaction.atomic
def update_return(request, return_id):
    item = get_object_or_404(ReturnRequest.objects.select_for_update(), pk=return_id, order__seller=staff_account(request))
    status = request.POST.get("status", "")
    message = request.POST.get("seller_message", "").strip()
    reference = request.POST.get("refund_reference", "").strip()
    if status not in RETURN_TRANSITIONS.get(item.status, set()) or len(message) > 500 or len(reference) > 120:
        messages.error(request, "Check the return review sequence and message length.")
    elif status == "refunded" and not reference:
        messages.error(request, "Enter the completed manual refund's reference.")
    else:
        item.status, item.seller_message, item.updated_at = status, message, timezone.now()
        if status == "refunded":
            item.refund_reference = reference
        item.save(update_fields=["status", "seller_message", "updated_at", "refund_reference"])
        OrderEvent.objects.create(order_id=item.order_id, event_type="return_" + status,
                                  message=message or f"Your return request is now {status}.")
        audit(request, "return.updated", "return", item.pk, status)
        messages.success(request, "Return request updated.")
    return redirect("seller_returns")


@seller_required
@require_http_methods(["GET", "POST"])
def seller_coupons(request):
    user = staff_account(request)
    if request.method == "POST":
        data = request.POST
        code = data.get("code", "").strip().upper()
        kind, currency = data.get("discount_type"), data.get("currency_code", "INR").upper()
        value = integer(data.get("discount_value"), 1, 90) if kind == "percent" else currency_amount(data.get("discount_value"))
        minimum = currency_amount(data.get("minimum") or "0", True)
        limit = integer(data.get("max_uses") or "0")
        try:
            starts = datetime.combine(date.fromisoformat(data.get("starts_on", "")), time.min, dt_timezone.utc)
            ends = datetime.combine(date.fromisoformat(data.get("ends_on", "")), time.max, dt_timezone.utc)
            if (not SKU_PATTERN.fullmatch(code) or kind not in {"percent", "fixed"} or value is None or minimum is None
                    or limit is None or ends < starts or currency not in CURRENCIES):
                raise ValueError
            with transaction.atomic():
                Coupon.objects.create(seller=user, code=code, discount_type=kind, discount_value=value,
                    currency_code=currency, minimum_paise=minimum, max_uses=limit, starts_at=starts, ends_at=ends)
        except (ValueError, OverflowError):
            messages.error(request, "Check the coupon code, discount, currency, order minimum, usage limit and dates.")
        except IntegrityError:
            messages.error(request, "You already have a coupon with that code.")
        else:
            messages.success(request, "Coupon created.")
            return redirect("seller_coupons")
    return render(request, "seller_coupons.html", {"coupons": user.coupons.order_by("-created_at"), "currencies": CURRENCIES})


@seller_required
@require_POST
@transaction.atomic
def toggle_coupon(request, coupon_id):
    coupon = get_object_or_404(Coupon.objects.select_for_update(), pk=coupon_id, seller=staff_account(request))
    coupon.is_active = not coupon.is_active
    coupon.save(update_fields=["is_active"])
    messages.success(request, "Coupon availability updated.")
    return redirect("seller_coupons")
