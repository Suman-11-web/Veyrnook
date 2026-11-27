from django.contrib.auth.hashers import check_password, make_password
from django.db import models
from django.db.models import Q
from django.db.models.functions import Lower
from django.utils import timezone


class LoginAccount(models.Model):
    name = models.CharField(max_length=100)
    email = models.EmailField()
    password_hash = models.TextField()
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        abstract = True

    def check_password(self, raw):
        def upgrade(password):
            self.set_password(password)
            self.save(update_fields=["password_hash"])

        return check_password(raw, self.password_hash, setter=upgrade)

    def set_password(self, raw):
        self.password_hash = make_password(raw)

    def __str__(self):
        return self.name


class User(LoginAccount):
    role = models.CharField(max_length=12, default="seller")
    status = models.CharField(max_length=12, default="pending")
    last_login = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "users"
        constraints = [
            models.UniqueConstraint(Lower("email"), name="staff_email_ci"),
            models.CheckConstraint(condition=Q(role__in=["owner", "seller"]), name="staff_role_valid"),
            models.CheckConstraint(condition=Q(status__in=["pending", "active", "rejected", "suspended"]), name="staff_status_valid"),
        ]


class BuyerAccount(LoginAccount):
    phone = models.CharField(max_length=32, blank=True)

    class Meta:
        db_table = "buyer_accounts"
        constraints = [models.UniqueConstraint(Lower("email"), name="buyer_email_ci")]


class Plan(models.Model):
    name = models.CharField(max_length=60)
    description = models.TextField(blank=True)
    price_paise = models.PositiveBigIntegerField(default=0)
    billing_interval = models.CharField(max_length=8, default="monthly")
    product_limit = models.PositiveIntegerField(default=25)
    tier_label = models.CharField(max_length=80, blank=True)
    features = models.TextField(blank=True)
    is_featured = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "plans"
        constraints = [
            models.UniqueConstraint(Lower("name"), name="plan_name_ci"),
            models.CheckConstraint(condition=Q(billing_interval__in=["monthly", "yearly"]), name="plan_interval_valid"),
            models.CheckConstraint(condition=Q(product_limit__gt=0), name="plan_limit_positive"),
        ]

    def __str__(self):
        return self.name


class SellerProfile(models.Model):
    user = models.OneToOneField(User, primary_key=True, related_name="profile", on_delete=models.CASCADE)
    business_name = models.CharField(max_length=120)
    registration_number = models.CharField(max_length=80, blank=True)
    description = models.TextField(blank=True)
    upi_id = models.CharField(max_length=120, blank=True)
    upi_qr_path = models.TextField(blank=True)
    requested_plan = models.ForeignKey(Plan, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    plan = models.ForeignKey(Plan, null=True, blank=True, on_delete=models.SET_NULL, related_name="sellers")
    payment_plan = models.ForeignKey(Plan, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    payment_reference = models.CharField(max_length=120, blank=True)
    payment_status = models.CharField(max_length=16, default="not_required")
    payment_verified_at = models.DateTimeField(null=True, blank=True)
    approved_at = models.DateTimeField(null=True, blank=True)
    serviceable_pincodes = models.TextField(blank=True)
    return_window_days = models.PositiveSmallIntegerField(default=7)

    class Meta:
        db_table = "seller_profiles"

    def __str__(self):
        return self.business_name


class Product(models.Model):
    seller = models.ForeignKey(User, on_delete=models.PROTECT, related_name="products")
    name = models.CharField(max_length=120)
    category = models.CharField(max_length=60)
    description = models.TextField()
    price_paise = models.PositiveBigIntegerField()
    currency_code = models.CharField(max_length=3, default="INR")
    inventory = models.PositiveIntegerField(default=0)
    low_stock_at = models.PositiveIntegerField(default=5)
    sku = models.CharField(max_length=80, blank=True)
    image_path = models.TextField(default="images/product-placeholder.svg")
    status = models.CharField(max_length=12, default="draft")
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "products"
        indexes = [
            models.Index(fields=["status", "category"], name="products_marketplace_idx"),
            models.Index(fields=["seller", "status"], name="products_seller_idx"),
        ]
        constraints = [
            models.CheckConstraint(condition=Q(price_paise__gt=0), name="product_price_positive"),
            models.CheckConstraint(condition=Q(status__in=["draft", "published", "archived"]), name="product_status_valid"),
        ]

    def __str__(self):
        return self.name


class ProductVariant(models.Model):
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="variants")
    seller = models.ForeignKey(User, on_delete=models.CASCADE, related_name="variants")
    label = models.CharField(max_length=60, default="Standard")
    sku = models.CharField(max_length=80)
    price_paise = models.PositiveBigIntegerField()
    inventory = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "product_variants"
        indexes = [models.Index(fields=["product", "is_active"], name="variants_product_idx")]
        constraints = [
            models.UniqueConstraint(fields=["seller", "sku"], name="variant_seller_sku"),
            models.CheckConstraint(condition=Q(price_paise__gt=0), name="variant_price_positive"),
        ]


class CartItem(models.Model):
    cart_key = models.CharField(max_length=100, db_index=True)
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="cart_items")
    variant = models.ForeignKey(ProductVariant, on_delete=models.CASCADE, related_name="cart_items")
    quantity = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "cart_items"
        constraints = [
            models.UniqueConstraint(fields=["cart_key", "product", "variant"], name="cart_product_variant"),
            models.CheckConstraint(condition=Q(quantity__gt=0), name="cart_quantity_positive"),
        ]


class Coupon(models.Model):
    seller = models.ForeignKey(User, on_delete=models.CASCADE, related_name="coupons")
    code = models.CharField(max_length=40)
    discount_type = models.CharField(max_length=8)
    discount_value = models.PositiveBigIntegerField()
    currency_code = models.CharField(max_length=3, default="INR")
    minimum_paise = models.PositiveBigIntegerField(default=0)
    max_uses = models.PositiveIntegerField(default=0)
    used_count = models.PositiveIntegerField(default=0)
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "coupons"
        constraints = [
            models.UniqueConstraint(fields=["seller", "code"], name="coupon_seller_code"),
            models.CheckConstraint(condition=Q(discount_type__in=["percent", "fixed"]), name="coupon_type_valid"),
            models.CheckConstraint(condition=Q(discount_value__gt=0), name="coupon_value_positive"),
        ]


class Order(models.Model):
    order_number = models.CharField(max_length=64, unique=True)
    seller = models.ForeignKey(User, on_delete=models.PROTECT, related_name="orders")
    buyer = models.ForeignKey(BuyerAccount, on_delete=models.SET_NULL, null=True, blank=True, related_name="orders")
    customer_name = models.CharField(max_length=120)
    customer_email = models.EmailField()
    customer_phone = models.CharField(max_length=32, blank=True)
    customer_message = models.TextField(blank=True)
    delivery_pincode = models.CharField(max_length=12, blank=True)
    carrier_name = models.CharField(max_length=80, blank=True)
    tracking_number = models.CharField(max_length=120, blank=True)
    tracking_url = models.URLField(max_length=500, blank=True)
    discount_paise = models.PositiveBigIntegerField(default=0)
    coupon = models.ForeignKey(Coupon, on_delete=models.SET_NULL, null=True, blank=True, related_name="orders")
    currency_code = models.CharField(max_length=3, default="INR")
    shipping_address = models.TextField()
    status = models.CharField(max_length=16, default="pending")
    payment_method = models.CharField(max_length=16, default="cod")
    payment_status = models.CharField(max_length=12, default="due")
    payment_reference = models.CharField(max_length=120, blank=True)
    subtotal_paise = models.PositiveBigIntegerField()
    shipping_paise = models.PositiveBigIntegerField()
    total_paise = models.PositiveBigIntegerField()
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "orders"
        indexes = [models.Index(fields=["seller", "created_at"], name="orders_seller_date_idx")]
        constraints = [
            models.CheckConstraint(condition=Q(status__in=["pending", "processing", "shipped", "delivered", "cancelled"]), name="order_status_valid"),
            models.CheckConstraint(condition=Q(payment_status__in=["due", "paid"]), name="order_payment_status_valid"),
        ]

    def __str__(self):
        return self.order_number


class OrderItem(models.Model):
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="items")
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="order_items")
    variant = models.ForeignKey(ProductVariant, on_delete=models.SET_NULL, null=True, blank=True, related_name="order_items")
    product_name = models.CharField(max_length=120)
    unit_price_paise = models.PositiveBigIntegerField()
    quantity = models.PositiveIntegerField()
    variant_label = models.CharField(max_length=60, default="Standard")
    sku = models.CharField(max_length=80, blank=True)

    class Meta:
        db_table = "order_items"
        constraints = [models.CheckConstraint(condition=Q(quantity__gt=0), name="order_item_quantity_positive")]


class ProductReview(models.Model):
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="reviews")
    buyer = models.ForeignKey(BuyerAccount, on_delete=models.CASCADE, related_name="reviews")
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="reviews")
    rating = models.PositiveSmallIntegerField()
    review_text = models.TextField(blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "product_reviews"
        indexes = [models.Index(fields=["product", "created_at"], name="reviews_product_date_idx")]
        constraints = [
            models.UniqueConstraint(fields=["product", "buyer", "order"], name="review_product_buyer_order"),
            models.CheckConstraint(condition=Q(rating__range=(1, 5)), name="review_rating_valid"),
        ]


class Wishlist(models.Model):
    buyer = models.ForeignKey(BuyerAccount, on_delete=models.CASCADE, related_name="wishlist")
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="wishlist")
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "wishlists"
        constraints = [models.UniqueConstraint(fields=["buyer", "product"], name="wishlist_buyer_product")]


class OrderEvent(models.Model):
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="events")
    event_type = models.CharField(max_length=48)
    message = models.TextField(blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "order_events"
        indexes = [models.Index(fields=["order", "created_at"], name="events_order_date_idx")]


class ReturnRequest(models.Model):
    order = models.OneToOneField(Order, on_delete=models.CASCADE, related_name="return_request")
    buyer = models.ForeignKey(BuyerAccount, on_delete=models.SET_NULL, null=True, blank=True, related_name="returns")
    reason = models.CharField(max_length=40)
    details = models.TextField(blank=True)
    status = models.CharField(max_length=12, default="requested")
    seller_message = models.TextField(blank=True)
    refund_reference = models.CharField(max_length=120, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "return_requests"
        constraints = [models.CheckConstraint(condition=Q(status__in=["requested", "approved", "rejected", "received", "refunded"]), name="return_status_valid")]


class Expense(models.Model):
    seller = models.ForeignKey(User, on_delete=models.CASCADE, related_name="expenses")
    title = models.CharField(max_length=120)
    category = models.CharField(max_length=60)
    amount_paise = models.PositiveBigIntegerField()
    currency_code = models.CharField(max_length=3, default="INR")
    expense_date = models.DateField(default=timezone.localdate)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "expenses"
        indexes = [models.Index(fields=["seller", "expense_date"], name="expenses_seller_date_idx")]
        constraints = [models.CheckConstraint(condition=Q(amount_paise__gt=0), name="expense_amount_positive")]


class LoginAttempt(models.Model):
    attempt_key = models.CharField(max_length=320, primary_key=True)
    failures = models.PositiveIntegerField(default=0)
    locked_until = models.BigIntegerField(default=0)

    class Meta:
        db_table = "login_attempts"


class AuditEvent(models.Model):
    actor_user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="audit_events")
    action = models.CharField(max_length=80)
    entity_type = models.CharField(max_length=60)
    entity_id = models.BigIntegerField(null=True, blank=True)
    details = models.TextField(blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "audit_events"
