"""Turn a signed checkout quote into one order per seller and currency."""
import re

from django.contrib import messages
from django.core import signing
from django.db import IntegrityError, transaction
from django.db.models import F
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from .basket import QUOTE_SALT, apply_coupon, buy_line, cart_lines, groups_for, quote_fingerprint, valid_coupons
from .inventory import refresh_stock
from .models import BuyerAccount, CartItem, Coupon, Order, OrderEvent, OrderItem, Product, ProductVariant
from .values import valid_email, valid_phone, valid_reference


class CheckoutError(ValueError):
    """The bag or delivery information needs another look before placing the order."""


def _customer(request):
    buyer_id = request.session.get("buyer_id")
    buyer = BuyerAccount.objects.filter(pk=buyer_id).first() if buyer_id else None
    name = buyer.name if buyer else request.POST.get("customer_name", "").strip()
    email = buyer.email if buyer else request.POST.get("customer_email", "").strip().lower()
    phone = buyer.phone if buyer else request.POST.get("customer_phone", "").strip()
    pincode = request.POST.get("delivery_pincode", "").strip()
    address = request.POST.get("shipping_address", "").strip()
    if (not 1 <= len(name) <= 120 or not valid_email(email) or (phone and not valid_phone(phone))
            or not re.fullmatch(r"[1-9][0-9]{5}", pincode) or not 8 <= len(address) <= 500):
        raise CheckoutError("Enter valid contact details, a complete delivery address and a six-digit Indian PIN code.")
    method = request.POST.get("payment_method", "cod")
    if method not in {"cod", "upi"}:
        raise CheckoutError("Choose cash on delivery or UPI.")
    return dict(customer_name=name, customer_email=email, customer_phone=phone, shipping_address=address,
                delivery_pincode=pincode, buyer=buyer, payment_method=method)


def _payment_and_delivery(request, group, customer):
    allowed = {pin.strip() for pin in group["serviceable_pincodes"].split(",") if pin.strip()}
    if allowed and customer["delivery_pincode"] not in allowed:
        raise CheckoutError(f"{group['business_name']} does not deliver to this PIN code.")
    if customer["payment_method"] == "cod":
        return ""
    if not group["upi_ready"]:
        raise CheckoutError("UPI requires an INR order and an active payment QR for each shop.")
    key = f"{group['seller_id']}_{group['currency_code']}"
    if request.POST.get(f"upi_snapshot_{key}") != f"{group['upi_id']}|{group['upi_qr_path']}":
        raise CheckoutError("The seller’s payment details changed. Review the current QR before placing your order.")
    reference = request.POST.get(f"upi_reference_{key}", "").strip().replace(" ", "")
    if not valid_reference(reference):
        raise CheckoutError(f"Enter the 8–32 character UPI payment reference for {group['business_name']}.")
    return reference


def _reserve_group(number, group, customer, reference):
    order = Order.objects.create(
        order_number=number, seller_id=group["seller_id"], currency_code=group["currency_code"],
        subtotal_paise=group["subtotal"], shipping_paise=group["shipping"], discount_paise=group["discount"],
        total_paise=group["total"], coupon_id=group.get("coupon_id"), payment_reference=reference, **customer,
    )
    inserts = []
    for line in group["lines"]:
        quantity = line["quantity"]
        changed = ProductVariant.objects.filter(pk=line["variant_id"], product_id=line["product_id"], is_active=True,
                                                 inventory__gte=quantity).update(inventory=F("inventory") - quantity)
        if not changed:
            raise CheckoutError("Stock changed during checkout. Review the quantities in your bag.")
        inserts.append(OrderItem(order=order, product_id=line["product_id"], product_name=line["name"],
                                 unit_price_paise=line["price_paise"], quantity=quantity,
                                 variant_id=line["variant_id"], variant_label=line["variant_label"], sku=line["sku"]))
    OrderItem.objects.bulk_create(inserts)
    product_ids = {line["product_id"] for line in group["lines"]}
    for product in Product.objects.filter(pk__in=product_ids):
        refresh_stock(product)
    OrderEvent.objects.create(order=order, event_type="pending", message="Order placed")


def _commit(request, quote, numbers):
    with transaction.atomic():
        instant = quote["instant"]
        lines = buy_line(*instant, locked=True) if instant else cart_lines(request, locked=True)
        # A parallel submit may have completed while we waited for the stock locks.
        if Order.objects.filter(order_number__in=numbers).count() == len(numbers):
            return
        if not lines or any(not line["available"] for line in lines):
            raise CheckoutError("An option sold out or changed availability. Review your bag before trying again.")
        groups = groups_for(lines)
        coupon = None
        if not instant and request.session.get("coupon_id"):
            coupon = valid_coupons(groups, locked=True).filter(pk=request.session["coupon_id"]).first()
            if not apply_coupon(coupon, groups):
                raise CheckoutError("Your coupon is no longer available. Review the new order total.")
        if quote_fingerprint(groups) != quote["quote"]:
            raise CheckoutError("Your bag or its price changed. Review the updated order total before placing your order.")
        customer = _customer(request)
        for (sid, code), group in groups.items():
            reference = _payment_and_delivery(request, group, customer)
            _reserve_group(quote["orders"][f"{sid}_{code}"], group, customer, reference)
        if coupon:
            Coupon.objects.filter(pk=coupon.pk).update(used_count=F("used_count") + 1)
        if not instant:
            CartItem.objects.filter(cart_key=quote["cart"], pk__in=[line["cart_item_id"] for line in lines]).delete()


@require_POST
def checkout(request):
    try:
        quote = signing.loads(request.POST.get("checkout_token", ""), salt=QUOTE_SALT, max_age=3600)
        if (quote["cart"] != request.session.get("cart_key") or quote["buyer"] != request.session.get("buyer_id")
                or not quote["orders"]):
            raise signing.BadSignature
    except signing.BadSignature:
        messages.error(request, "Your checkout quote expired. Review your bag and submit the new total.")
        return redirect("cart")
    numbers = list(quote["orders"].values())
    try:
        if Order.objects.filter(order_number__in=numbers).count() != len(numbers):
            _commit(request, quote, numbers)
    except (CheckoutError, Http404) as exc:
        messages.error(request, str(exc) if isinstance(exc, CheckoutError) else "This product option is no longer available.")
        if quote["instant"]:
            product_id, variant_id = quote["instant"]
            return redirect(reverse("buy_now", args=[product_id], query={"variant": variant_id}))
        return redirect("cart")
    except IntegrityError:
        if Order.objects.filter(order_number__in=numbers).count() != len(numbers):
            raise
    if not quote["instant"]:
        request.session.pop("coupon_id", None)
    request.session["receipt_orders"] = numbers
    return redirect("checkout_success")


@never_cache
@require_GET
def checkout_success(request):
    numbers = request.session.get("receipt_orders", [])
    orders = list(Order.objects.filter(order_number__in=numbers).annotate(
        business_name=F("seller__profile__business_name"), total=F("total_paise"),
    ).order_by("pk"))
    if not orders:
        return redirect("cart")
    return render(request, "checkout_success.html", {
        "orders": orders, "customer": orders[0].customer_name, "customer_email": orders[0].customer_email,
        "payment_method": orders[0].payment_method,
    })
