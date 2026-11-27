"""Seller-scoped product catalogue and stock changes."""
import csv
import io
import re
from uuid import uuid4

from django import forms
from django.contrib import messages
from django.core.exceptions import BadRequest, ValidationError
from django.core.files.storage import default_storage
from django.db import IntegrityError, transaction
from django.db.models import Count, F, Q, Sum
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST

from .models import CartItem, Plan, Product, ProductVariant, SellerProfile
from .staff_auth import audit, seller_required, staff_account
from .values import CURRENCIES, currency_amount, integer


PLACEHOLDER = "images/product-placeholder.svg"
SKU_PATTERN = re.compile(r"[A-Z0-9][A-Z0-9_-]{2,39}")


def save_image(upload, directory):
    if not upload or upload.size > 5 * 1024 * 1024:
        raise ValueError("Choose a JPEG, PNG or WebP image up to 5 MB.")
    try:
        checked = forms.ImageField().clean(upload)
        extension = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp"}[checked.image.format]
    except (ValidationError, KeyError):
        raise ValueError("Choose a valid JPEG, PNG or WebP image.") from None
    upload.seek(0)
    name = default_storage.save(f"{directory}/{uuid4().hex}.{extension}", upload)
    return default_storage.url(name)


def stock_values(user):
    return (ProductVariant.objects.filter(seller=user, is_active=True).exclude(product__status="archived")
            .values(currency_code=F("product__currency_code"))
            .annotate(value=Sum(F("price_paise") * F("inventory"))).order_by("currency_code"))


def refresh_stock(product):
    """Called inside a transaction holding the product row lock."""
    rows = list(product.variants.filter(is_active=True).order_by("pk").values("sku", "inventory", "price_paise"))
    product.inventory = sum(row["inventory"] for row in rows)
    if rows:
        available = [row["price_paise"] for row in rows if row["inventory"]]
        product.price_paise = min(available or [row["price_paise"] for row in rows])
        product.sku = rows[0]["sku"]
    product.updated_at = timezone.now()
    product.save(update_fields=["inventory", "price_paise", "sku", "updated_at"])


def product_data(data):
    name, category, description = (data.get(k, "").strip() for k in ("name", "category", "description"))
    price = currency_amount(data.get("price"))
    stock = integer(data.get("inventory") or "0", maximum=1000000)
    threshold = integer(data.get("low_stock_at") or "5", maximum=1000000)
    currency = data.get("currency_code", "INR").upper()
    if (not name or len(name) > 120 or not category or len(category) > 60 or not description or len(description) > 2000 or
            price is None or stock is None or threshold is None or currency not in CURRENCIES):
        raise ValueError("Check the product name, category, description, price, currency and stock quantities.")
    return {"name": name, "category": category, "description": description, "price_paise": price,
            "inventory": stock, "low_stock_at": threshold, "currency_code": currency}


def variant_data(data, product, existing_sku=""):
    lines = [line.strip() for line in data.get("variants", "").splitlines() if line.strip()]
    if len(lines) > 20:
        raise ValueError("A product can have up to 20 options.")
    variants = []
    for line in lines:
        parts = [part.strip() for part in line.split("|")]
        if len(parts) != 4:
            raise ValueError("Enter each option as label | SKU | price | stock.")
        label, sku, price, stock = parts
        variants.append({"label": label, "sku": sku.upper(), "price_paise": currency_amount(price),
                         "inventory": integer(stock, maximum=1000000)})
    if not variants:
        variants.append({"label": "Standard", "sku": (data.get("sku", "").strip() or existing_sku or f"VN-{uuid4().hex[:10]}").upper(),
                         "price_paise": product["price_paise"], "inventory": product["inventory"]})
    for variant in variants:
        if (not variant["label"] or len(variant["label"]) > 60 or not SKU_PATTERN.fullmatch(variant["sku"])
                or variant["price_paise"] is None or variant["inventory"] is None):
            raise ValueError("Check each option's label, SKU, price and inventory. SKUs need 3–40 letters, digits, underscores or hyphens.")
    if len({v["sku"] for v in variants}) != len(variants):
        raise ValueError("Each option needs its own SKU.")
    return variants


def save_variants(product, variants):
    skus = {v["sku"] for v in variants}
    if ProductVariant.objects.filter(seller_id=product.seller_id, sku__in=skus).exclude(product=product).exists():
        raise ValueError("Another product in your shop already uses one of these SKUs.")
    removed = product.variants.exclude(sku__in=skus)
    CartItem.objects.filter(variant__in=removed).delete()
    removed.update(is_active=False, inventory=0)
    for v in variants:
        product.variants.update_or_create(sku=v["sku"], defaults={**v, "seller_id": product.seller_id, "is_active": True})
    refresh_stock(product)


def seller_plan(user):
    return Plan.objects.filter(sellers__user=user, is_active=True).first()


def ensure_capacity(plan, used):
    if not plan:
        raise ValueError("An active seller plan is required.")
    if plan.product_limit < 100000 and used >= plan.product_limit:
        raise ValueError("Your plan's product limit has been reached.")


@seller_required
def seller_products(request):
    user = staff_account(request)
    query = request.GET.get("q", "").strip()
    products = Product.objects.filter(seller=user).annotate(variant_count=Count("variants", filter=Q(variants__is_active=True)))
    active = Product.objects.filter(seller=user).exclude(status="archived")
    if query:
        products = products.filter(Q(name__icontains=query) | Q(category__icontains=query) |
                                   Q(status__icontains=query) | Q(sku__icontains=query))
    products = list(products.order_by("-created_at", "-pk"))
    return render(request, "seller_products.html", {"products": products, "query": query,
        "categories": sorted({p.category for p in products}), "plan": seller_plan(user),
        "active_count": active.count(), "low_stock_count": active.filter(inventory__lte=F("low_stock_at")).count(),
        "stock_value_by_currency": stock_values(user)})


def product_editor(request, product_id=None):
    user = staff_account(request)
    catalog = Product.objects.filter(seller=user)
    product = get_object_or_404(catalog, pk=product_id) if product_id else None
    if request.method == "POST":
        try:
            with transaction.atomic():
                # Serialize plan usage by this seller, then inventory changes by product.
                get_object_or_404(SellerProfile.objects.select_for_update(), user=user)
                if product is None:
                    ensure_capacity(seller_plan(user), catalog.exclude(status="archived").count())
                else:
                    product = get_object_or_404(catalog.select_for_update(), pk=product_id)
                fields = product_data(request.POST)
                variants = variant_data(request.POST, fields, product.sku if product else "")
                existing = ProductVariant.objects.filter(seller=user, sku__in=[v["sku"] for v in variants])
                if existing.exclude(product=product).exists():
                    raise ValueError("Another product in your shop already uses one of these SKUs.")
                if product is None or request.FILES.get("image"):
                    fields["image_path"] = save_image(request.FILES.get("image"), "products")
                if product is None:
                    product = catalog.create(seller=user, **fields)
                else:
                    for key, value in fields.items():
                        setattr(product, key, value)
                    product.save()
                save_variants(product, variants)
                audit(request, "product.updated" if product_id else "product.created", "product", product.pk, product.name)
        except (ValueError, IntegrityError) as exc:
            messages.error(request, str(exc) if isinstance(exc, ValueError) else "This SKU is already used in your shop.")
        else:
            messages.success(request, "Product details saved." if product_id else "Product saved as a draft.")
            return redirect("seller_products")
    if product_id:
        product = catalog.get(pk=product_id)
        variants = product.variants.filter(is_active=True).order_by("pk")
        lines = [f"{v.label} | {v.sku} | {v.price_paise / 100:.2f} | {v.inventory}" for v in variants]
        return render(request, "edit_product.html", {"product": product, "currencies": CURRENCIES,
            "existing_variants": variants, "variant_text": request.POST.get("variants", "\n".join(lines))})
    return render(request, "new_product.html", {"currencies": CURRENCIES, "plan": seller_plan(user),
        "used_count": catalog.exclude(status="archived").count(),
        "categories": catalog.values_list("category", flat=True).distinct().order_by("category")})


@seller_required
@require_http_methods(["GET", "POST"])
def new_product(request):
    return product_editor(request)


@seller_required
@require_http_methods(["GET", "POST"])
def edit_product(request, product_id):
    return product_editor(request, product_id)


@seller_required
@require_POST
@transaction.atomic
def update_product_status(request, product_id):
    user = staff_account(request)
    get_object_or_404(SellerProfile.objects.select_for_update(), user=user)
    product = get_object_or_404(Product.objects.select_for_update(), seller=user, pk=product_id)
    status = request.POST.get("status")
    if status not in {"draft", "published", "archived"}:
        raise BadRequest
    if status == "published" or (status == "draft" and product.status == "archived"):
        plan = seller_plan(user)
        try:
            if product.status == "archived":
                ensure_capacity(plan, Product.objects.filter(seller=user).exclude(status="archived").count())
            if not plan:
                raise ValueError("An active seller plan is required.")
            if status == "published" and not product.inventory:
                raise ValueError("Add stock before publishing this product.")
            if status == "published" and (not product.image_path or product.image_path == PLACEHOLDER):
                messages.error(request, "Add a product photograph before publishing.")
                return redirect("edit_product", product_id=product.pk)
        except ValueError as exc:
            messages.error(request, str(exc))
            return redirect("seller_products")
    product.status, product.updated_at = status, timezone.now()
    product.save(update_fields=["status", "updated_at"])
    audit(request, f"product.{status}", "product", product.pk, product.name)
    messages.success(request, f"Product is now {status}.")
    return redirect("seller_products")


@seller_required
@require_POST
@transaction.atomic
def update_stock(request, product_id):
    product = get_object_or_404(Product.objects.select_for_update(), seller=staff_account(request), pk=product_id)
    inventory = integer(request.POST.get("inventory"), maximum=1000000)
    variants = product.variants.filter(is_active=True)
    if inventory is None:
        messages.error(request, "Stock must be between 0 and 1,000,000 units.")
    elif variants.count() != 1:
        messages.error(request, "Edit product options to change each SKU's stock.")
        return redirect("edit_product", product_id=product.pk)
    else:
        variants.update(inventory=inventory)
        refresh_stock(product)
        audit(request, "product.stock_updated", "product", product.pk, inventory)
        messages.success(request, "Inventory updated.")
    return redirect("seller_products")


@seller_required
@require_http_methods(["GET", "POST"])
def import_products(request):
    user = staff_account(request)
    if request.method == "GET":
        return render(request, "product_import.html", {"plan": seller_plan(user)})
    upload = request.FILES.get("csv_file")
    if not upload or upload.size > 1024 * 1024 or not upload.name.lower().endswith(".csv"):
        messages.error(request, "Choose a UTF-8 CSV file up to 1 MB.")
        return redirect("import_products")
    created = skipped = 0
    try:
        reader = csv.DictReader(io.StringIO(upload.read().decode("utf-8-sig")), strict=True)
        required = {"name", "category", "description", "price", "currency_code", "inventory"}
        columns = [s.strip().lower() for s in (reader.fieldnames or [])]
        if not required.issubset(columns) or len(set(columns)) != len(columns):
            raise ValueError("Use the column headers from the CSV template.")
        reader.fieldnames = columns
        with transaction.atomic():
            get_object_or_404(SellerProfile.objects.select_for_update(), user=user)
            plan = seller_plan(user)
            used = Product.objects.filter(seller=user).exclude(status="archived").count()
            ensure_capacity(plan, used)
            for index, row in enumerate(reader):
                if index >= 500 or (plan.product_limit < 100000 and used + created >= plan.product_limit):
                    skipped += 1
                    continue
                row = {key: (value or "").strip() for key, value in row.items() if key}
                try:
                    fields = product_data(row)
                    variants = variant_data({"sku": row.get("sku", "")}, fields)
                    with transaction.atomic():
                        product = Product.objects.create(seller=user, **fields)
                        save_variants(product, variants)
                except (ValueError, IntegrityError):
                    skipped += 1
                else:
                    created += 1
            audit(request, "product.imported", "seller", user.pk, f"{created} draft products")
    except (ValueError, csv.Error) as exc:
        messages.error(request, "Save the CSV as UTF-8." if isinstance(exc, UnicodeDecodeError) else str(exc))
        return redirect("import_products")
    messages.add_message(request, messages.SUCCESS if created else messages.ERROR,
                         f"Imported {created} draft products. Skipped {skipped} rows.")
    return redirect("seller_products")


@seller_required
def product_import_template(request):
    return HttpResponse("name,category,description,price,currency_code,inventory,sku,low_stock_at\n"
                        "Sample listing,Home & Living,Describe materials and dimensions,499.00,INR,10,HOME-001,3\n",
                        content_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": 'attachment; filename="veyrnook-products-template.csv"'})
