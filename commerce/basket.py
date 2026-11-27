"""Session-owned shopping bags, variant selection and seller-specific quotes."""
import hashlib
import json
import secrets

from django.contrib import messages
from django.core import signing
from django.db import transaction
from django.db.models import F, Q, Sum
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from .models import CartItem, Coupon, Product, ProductVariant, SellerProfile, User
from .values import integer


QUOTE_SALT = "veyrnook.checkout.v1"


def _key(request):
    if not request.session.get("cart_key"):
        request.session["cart_key"] = secrets.token_urlsafe(24)
    return request.session["cart_key"]


def cart_count(request):
    if not request.session.get("cart_key"):
        return 0
    return CartItem.objects.filter(cart_key=request.session["cart_key"]).aggregate(count=Sum("quantity"))["count"] or 0


def _lock_stock(product_ids):
    """Use the same seller → product → option lock order for overlapping multi-shop bags."""
    product_ids = set(product_ids)
    seller_ids = set(Product.objects.filter(pk__in=product_ids).values_list("seller_id", flat=True))
    for queryset in (User.objects.filter(pk__in=seller_ids), SellerProfile.objects.filter(pk__in=seller_ids),
                     Product.objects.filter(pk__in=product_ids), ProductVariant.objects.filter(product_id__in=product_ids)):
        list(queryset.select_for_update(no_key=True).order_by("pk").values_list("pk", flat=True))


def _option(product_id, variant_id, *, locked=False):
    if locked:
        _lock_stock([product_id])
    options = ProductVariant.objects.select_related("product__seller__profile").filter(
        product_id=product_id, is_active=True, seller_id=F("product__seller_id"), product__status="published",
        product__seller__status="active", product__seller__role="seller", product__seller__profile__isnull=False,
    )
    if variant_id:
        return get_object_or_404(options, pk=integer(variant_id, minimum=1))
    return options.filter(inventory__gt=0).order_by("price_paise", "pk").first()


def _cart_response(request, ok, message):
    if "application/json" in request.headers.get("Accept", ""):
        return JsonResponse({"ok": ok, "message": message, "cart_count": cart_count(request)}, status=200 if ok else 409)
    (messages.success if ok else messages.error)(request, message)
    return redirect("cart")


@require_POST
def add_to_cart(request, product_id):
    with transaction.atomic():
        variant = _option(product_id, request.POST.get("variant_id"), locked=True)
        if not variant or variant.inventory < 1:
            return _cart_response(request, False, "That option is currently sold out.")
        item, created = CartItem.objects.get_or_create(cart_key=_key(request), product_id=product_id, variant=variant)
        if not created:
            if item.quantity >= min(variant.inventory, 50):
                return _cart_response(request, False, "This option has reached its available quantity or the 50-item limit.")
            CartItem.objects.filter(pk=item.pk).update(quantity=F("quantity") + 1)
    return _cart_response(request, True, "Added to your cart.")


def _cart_item(request, product_id):
    items = CartItem.objects.filter(cart_key=_key(request), product_id=product_id)
    variant_id = request.POST.get("variant_id")
    if variant_id:
        items = items.filter(variant_id=integer(variant_id, minimum=1))
    item = items.select_related("variant").select_for_update(of=("self",)).order_by("pk").first()
    if item is None:
        raise Http404
    return item


@require_POST
def update_cart(request, product_id):
    quantity = integer(request.POST.get("quantity"), maximum=50)
    if quantity is None:
        messages.error(request, "Choose a quantity between 0 and 50.")
        return redirect("cart")
    with transaction.atomic():
        item = _cart_item(request, product_id)
        if quantity == 0:
            item.delete()
        elif quantity > item.variant.inventory or not item.variant.is_active:
            messages.error(request, "That quantity is no longer available.")
        else:
            item.quantity = quantity
            item.save(update_fields=["quantity"])
    return redirect("cart")


@require_POST
def remove_from_cart(request, product_id):
    with transaction.atomic():
        _cart_item(request, product_id).delete()
    return redirect("cart")


def _line(variant, quantity, cart_item_id=None):
    product = variant.product
    profile = product.seller.profile
    return {
        "cart_item_id": cart_item_id, "product_id": product.pk, "name": product.name,
        "seller_id": product.seller_id, "business_name": profile.business_name, "currency_code": product.currency_code,
        "image_path": product.image_path, "quantity": quantity, "variant_id": variant.pk, "sku": variant.sku,
        "variant_label": variant.label, "price_paise": variant.price_paise, "inventory": variant.inventory,
        "upi_id": profile.upi_id, "upi_qr_path": profile.upi_qr_path, "serviceable_pincodes": profile.serviceable_pincodes,
        "available": (product.status == "published" and product.seller.status == "active" and product.seller.role == "seller"
                      and variant.is_active and variant.seller_id == product.seller_id and variant.inventory >= quantity),
    }


def cart_lines(request, *, locked=False):
    rows = CartItem.objects.filter(cart_key=_key(request), variant__product__seller__profile__isnull=False)
    if locked:
        selected = list(rows.values_list("pk", "product_id"))
        _lock_stock(product_id for _, product_id in selected)
        rows = rows.filter(pk__in=[pk for pk, _ in selected]).select_for_update(of=("self",))
    rows = rows.select_related("variant__product__seller__profile")
    return [_line(row.variant, row.quantity, row.pk) for row in rows.order_by("product_id", "variant_id")]


def buy_line(product_id, variant_id, *, locked=False):
    option = _option(product_id, variant_id, locked=locked)
    return [_line(option, 1)] if option else []


def groups_for(lines):
    groups = {}
    for line in lines:
        key = (line["seller_id"], line["currency_code"])
        if key not in groups:
            groups[key] = {field: line[field] for field in (
                "seller_id", "currency_code", "business_name", "upi_id", "upi_qr_path", "serviceable_pincodes",
            )}
            groups[key].update(subtotal=0, discount=0, lines=[])
        group = groups[key]
        group["subtotal"] += line["quantity"] * line["price_paise"]
        group["lines"].append(line)
    for group in groups.values():
        group["shipping"] = (0 if group["subtotal"] >= 100000 else (4900 if group["currency_code"] == "INR" else 499))
        group["total"] = group["subtotal"] + group["shipping"]
        group["upi_ready"] = bool(group["currency_code"] == "INR" and group["upi_id"] and group["upi_qr_path"])
    return groups


def valid_coupons(groups, *, locked=False):
    now = timezone.now()
    coupons = Coupon.objects.filter(
        seller_id__in={seller_id for seller_id, _ in groups}, is_active=True, starts_at__lte=now, ends_at__gte=now,
    ).filter(Q(max_uses=0) | Q(used_count__lt=F("max_uses"))).order_by("pk")
    return coupons.select_for_update() if locked else coupons


def apply_coupon(coupon, groups):
    if not coupon:
        return False
    group = groups.get((coupon.seller_id, coupon.currency_code))
    if not group or group["subtotal"] < coupon.minimum_paise:
        return False
    subtotal = group["subtotal"]
    reduction = subtotal * coupon.discount_value // 100 if coupon.discount_type == "percent" else coupon.discount_value
    group["discount"] = min(subtotal, reduction)
    group["total"] = subtotal + group["shipping"] - group["discount"]
    group["coupon_id"] = coupon.pk
    return True


@require_POST
def apply_cart_coupon(request):
    code = request.POST.get("code", "").strip().upper()
    if not code or request.POST.get("action") == "remove":
        request.session.pop("coupon_id", None)
        messages.success(request, "Coupon removed.")
    else:
        groups = groups_for(cart_lines(request))
        for coupon in valid_coupons(groups).filter(code__iexact=code):
            if apply_coupon(coupon, groups):
                request.session["coupon_id"] = coupon.pk
                messages.success(request, "Coupon applied to the eligible shop.")
                break
        else:
            messages.error(request, "That coupon is unavailable for these shops, currencies or subtotals.")
    return redirect("cart")


def quote_fingerprint(groups):
    """Compare the prices, chosen options, quantities, discounts and shipping the buyer saw."""
    quote = []
    for key, group in sorted(groups.items()):
        lines = sorted((line["product_id"], line["variant_id"], line["quantity"], line["price_paise"]) for line in group["lines"])
        quote.append([key, lines, group["shipping"], group["discount"], group.get("coupon_id")])
    return hashlib.sha256(json.dumps(quote, separators=(",", ":")).encode()).hexdigest()


def _render_bag(request, lines, instant):
    groups = groups_for(lines)
    coupon = None
    if not instant and request.session.get("coupon_id"):
        coupon = valid_coupons(groups).filter(pk=request.session["coupon_id"]).first()
        if not apply_coupon(coupon, groups):
            coupon = None
            request.session.pop("coupon_id", None)
            messages.error(request, "Your saved coupon is no longer available for these items.")
    totals = {}
    for group in groups.values():
        sums = totals.setdefault(group["currency_code"], dict.fromkeys(("subtotal", "discount", "shipping", "total"), 0))
        for field in sums:
            sums[field] += group[field]
    token = signing.dumps({
        "cart": _key(request), "buyer": request.session.get("buyer_id"), "quote": quote_fingerprint(groups),
        "instant": [lines[0]["product_id"], lines[0]["variant_id"]] if instant else None,
        "orders": {f"{sid}_{cc}": "VN-" + secrets.token_hex(10).upper() for sid, cc in groups},
    }, salt=QUOTE_SALT, compress=True)
    return render(request, "cart.html", {
        "items": lines, "seller_groups": list(groups.values()), "checkout_count": sum(line["quantity"] for line in lines),
        "upi_available": bool(groups) and all(group["upi_ready"] for group in groups.values()), "currency_totals": totals,
        "instant_buy": instant, "applied_coupon": coupon, "checkout_token": token,
        "checkout_available": bool(lines) and all(line["available"] for line in lines),
    })


@require_GET
def cart(request):
    return _render_bag(request, cart_lines(request), False)


@require_GET
def buy_now(request, product_id):
    lines = buy_line(product_id, request.GET.get("variant"))
    if not lines or not lines[0]["available"]:
        messages.error(request, "That product option is currently unavailable.")
        return redirect("product_detail", product_id=product_id)
    return _render_bag(request, lines, True)
