"""Regression coverage for merchant ownership, plan verification and reversible stock."""
import io
import tempfile
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from PIL import Image

from .models import Coupon, Expense, Order, OrderItem, Plan, Product, ProductVariant, ReturnRequest, SellerProfile, User


class MerchantWorkflows(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.plan, _ = Plan.objects.get_or_create(name="Merchant test plan", defaults={"product_limit": 10})
        cls.owner = User.objects.create(name="Platform", email="platform@example.org", role="owner", status="active")
        cls.seller = User.objects.create(name="Maker", email="maker@example.org", status="active")
        SellerProfile.objects.create(user=cls.seller, business_name="Maker's Studio", plan=cls.plan)
        cls.other = User.objects.create(name="Another shop", email="othershop@example.org", status="active")
        SellerProfile.objects.create(user=cls.other, business_name="Other shop", plan=cls.plan)
        cls.product = Product.objects.create(seller=cls.seller, name="Desk tray", category="Office", description="Birch tray",
                                             price_paise=15000, inventory=3, sku="TRAY-A", status="published")
        cls.variant = ProductVariant.objects.create(product=cls.product, seller=cls.seller, sku="TRAY-A", inventory=3,
                                                   price_paise=15000)
        cls.order = Order.objects.create(seller=cls.seller, order_number="VN-TEST-123", customer_name="Buyer",
                                         customer_email="buyer@example.org", shipping_address="Test address",
                                         subtotal_paise=30000, total_paise=30000, shipping_paise=0)
        OrderItem.objects.create(order=cls.order, product=cls.product, variant=cls.variant, product_name="Desk tray",
                                 quantity=2, unit_price_paise=15000)
        cls.return_item = ReturnRequest.objects.create(order=cls.order, reason="damaged")

    def session_as(self, user):
        session = self.client.session
        session["user_id"] = user.pk
        session.save()

    def test_workspace_pages_and_access_boundaries(self):
        self.assertRedirects(self.client.get(reverse("seller_dashboard")), "/login?next=%2Fseller%2Fdashboard",
                             fetch_redirect_response=False)
        self.session_as(self.seller)
        for name in ["seller_dashboard", "seller_products", "seller_orders", "seller_returns", "new_product",
                     "import_products", "seller_payment_settings", "seller_delivery_settings", "seller_coupons",
                     "reports", "expenses", "customers", "assistant_page", "export_sales_csv"]:
            with self.subTest(name=name):
                self.assertEqual(self.client.get(reverse(name)).status_code, 200)
        for name, key, pk in [("shipping_label", "order_id", self.order.pk), ("edit_product", "product_id", self.product.pk)]:
            self.assertEqual(self.client.get(reverse(name, kwargs={key: pk})).status_code, 200)
        self.assertEqual(self.client.get(reverse("owner_dashboard")).status_code, 403)
        self.session_as(self.other)
        self.assertEqual(self.client.post(reverse("update_stock", args=[self.product.pk]), {"inventory": 999}).status_code, 404)
        self.assertEqual(self.client.get(reverse("shipping_label", args=[self.order.pk])).status_code, 404)
        self.session_as(self.owner)
        for name in ["owner_sellers", "owner_dashboard", "owner_plans"]:
            self.assertEqual(self.client.get(reverse(name)).status_code, 200)

    def test_cancel_and_reopen_restore_exactly_once(self):
        self.session_as(self.seller)
        url = reverse("update_order", args=[self.order.pk])
        def update(status):
            self.assertEqual(self.client.post(url, {"status": status, "payment_status": "due"}).status_code, 302)
            self.variant.refresh_from_db()
            self.product.refresh_from_db()
            self.order.refresh_from_db()
        update("cancelled")
        update("cancelled")
        self.assertEqual((self.product.inventory, self.variant.inventory), (5, 5))
        update("accepted")
        self.assertEqual((self.product.inventory, self.variant.inventory), (3, 3))
        update("cancelled")
        self.product.variants.update(inventory=1)
        update("accepted")
        self.assertEqual(self.order.status, "cancelled")
        self.assertEqual(self.variant.inventory, 1)

    def test_paid_plan_requires_owner_verification(self):
        plan = Plan.objects.create(name="Reviewed plan", price_paise=50000)
        reg = {"name": "Applicant", "business_name": "New shop", "email": "new@example.org",
               "password": "TestPassword12345", "password_confirmation": "TestPassword12345",
               "requested_plan_id": plan.pk, "payment_reference": "UPI20261015"}
        self.assertEqual(self.client.post(reverse("register"), reg).status_code, 200)
        applicant = User.objects.get(email=reg["email"])
        self.assertEqual(applicant.profile.payment_status, "submitted")
        self.session_as(self.owner)
        review = reverse("review_seller", args=[applicant.pk])
        self.client.post(review, {"action": "approve", "plan_id": plan.pk})
        applicant.refresh_from_db()
        self.assertEqual(applicant.status, "pending")
        self.client.post(reverse("review_seller_payment", args=[applicant.pk]), {"action": "verify"})
        self.client.post(review, {"action": "approve", "plan_id": plan.pk})
        applicant.refresh_from_db()
        self.assertEqual(applicant.status, "active")
        self.assertEqual(applicant.profile.plan_id, plan.pk)
        self.client.post(reverse("review_seller", args=[applicant.pk]), {"action": "suspend"})
        self.session_as(applicant)
        self.assertEqual(self.client.get(reverse("seller_orders")).status_code, 302)

    def test_catalog_upload_csv_and_limits(self):
        self.session_as(self.seller)
        image_data = io.BytesIO()
        Image.new("RGB", (4, 4), "red").save(image_data, format="JPEG")
        data = {"name": "Lamp", "description": "Reading lamp", "category": "Light", "price": "10",
                "inventory": 3, "variants": "Small | LAMP-S | 10 | 0\nLarge | LAMP-L | 20 | 3",
                "image": SimpleUploadedFile("lamp.jpg", image_data.getvalue(), content_type="image/jpeg")}
        with tempfile.TemporaryDirectory() as directory, override_settings(MEDIA_ROOT=directory):
            self.assertEqual(self.client.post(reverse("new_product"), data).status_code, 302)
        lamp = Product.objects.get(name="Lamp")
        self.assertEqual((lamp.status, lamp.inventory, lamp.price_paise), ("draft", 3, 2000))
        self.client.post(reverse("update_product_status", args=[lamp.pk]), {"status": "published"})
        lamp.refresh_from_db()
        self.assertEqual(lamp.status, "published")
        self.plan.product_limit = 3
        self.plan.save()
        csv_bytes = (b"name,category,description,price,inventory,currency_code,sku\n"
                     b"Box,Home,Storage,5.00,2,USD,BOX1\nBad,Home,Extra,5.00,2,USD,BOX2\n")
        self.client.post(reverse("import_products"), {"csv_file": SimpleUploadedFile("catalog.csv", csv_bytes)})
        imported = Product.objects.get(name="Box")
        self.assertFalse(Product.objects.filter(name="Bad").exists())
        self.client.post(reverse("update_product_status", args=[imported.pk]), {"status": "published"})
        imported.refresh_from_db()
        self.assertEqual(imported.status, "draft")

    def test_returns_expenses_coupons_and_insights(self):
        self.session_as(self.seller)
        self.client.post(reverse("expenses"), {"title": "Packing", "category": "Supplies", "amount": "4.70",
                                               "currency_code": "USD"})
        self.assertEqual(Expense.objects.get(seller=self.seller).amount_paise, 470)
        response = self.client.post(reverse("assistant_reply"), {"message": "monthly sales"}, content_type="application/json")
        self.assertIn("USD", response.json()["answer"])
        self.client.post(reverse("seller_coupons"), {"code": "OFF10", "discount_type": "percent", "discount_value": "10",
                         "starts_on": "2026-01-01", "ends_on": "2027-01-01"})
        self.assertEqual(Coupon.objects.get(seller=self.seller).discount_value, 10)
        url = reverse("update_return", args=[self.return_item.pk])
        for status in ("approved", "received", "refunded"):
            self.client.post(url, {"status": status})
        self.return_item.refresh_from_db()
        self.assertEqual(self.return_item.status, "received")
        self.client.post(url, {"status": "refunded", "refund_reference": "BANK-1234"})
        self.return_item.refresh_from_db()
        self.assertEqual(self.return_item.status, "refunded")

    def test_create_owner_command_and_login(self):
        self.owner.delete()
        with patch("commerce.management.commands.create_owner.getpass", return_value="OwnerPassword123456"):
            call_command("create_owner", name="New owner", email="newowner@example.org", stdout=io.StringIO())
        self.assertRedirects(self.client.post(reverse("login"), {"email": "newowner@example.org",
                             "password": "OwnerPassword123456"}), reverse("owner_dashboard"), fetch_redirect_response=False)

    def test_imported_credentials_lockouts_and_csrf(self):
        import hashlib
        import time
        from django.test import Client
        from .management.commands.import_legacy import django_password
        from .models import LoginAttempt

        raw = "ImportedMerchant42"
        salt = "legacy-salt"
        digest = hashlib.pbkdf2_hmac("sha256", raw.encode(), salt.encode(), 1000).hex()
        encoded = django_password(f"pbkdf2:sha256:1000${salt}${digest}")
        self.seller.password_hash = encoded
        self.seller.save(update_fields=["password_hash"])
        key = hashlib.sha256(f"127.0.0.1|{self.seller.email}".encode()).hexdigest()
        lock = LoginAttempt.objects.create(attempt_key=key, failures=5, locked_until=int(time.time()) + 30)
        post = {"email": self.seller.email, "password": raw}
        self.assertEqual(self.client.post(reverse("login"), post).status_code, 429)
        lock.delete()
        self.assertRedirects(self.client.post(reverse("login"), post), reverse("seller_dashboard"), fetch_redirect_response=False)
        self.seller.refresh_from_db()
        self.assertNotEqual(self.seller.password_hash, encoded)
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.cookies = self.client.cookies.copy()
        response = csrf_client.post(reverse("update_stock", args=[self.product.pk]), {"inventory": 42})
        self.assertEqual(response.status_code, 403)
        self.product.refresh_from_db()
        self.assertEqual(self.product.inventory, 3)

    def test_seller_cannot_control_another_shops_money_or_returns(self):
        from django.utils import timezone
        self.session_as(self.other)
        expense = Expense.objects.create(seller=self.seller, title="Box", category="Packaging", amount_paise=100)
        coupon = Coupon.objects.create(seller=self.seller, code="SHOP-ONLY", starts_at=timezone.now(),
                                       ends_at=timezone.now(), discount_type="fixed", discount_value=100)
        for name, pk, data in [
                ("delete_expense", expense.pk, {}), ("toggle_coupon", coupon.pk, {}),
                ("update_return", self.return_item.pk, {"status": "approved"}),
                ("update_order", self.order.pk, {"status": "cancelled", "payment_status": "due"})]:
            with self.subTest(name=name):
                self.assertEqual(self.client.post(reverse(name, args=[pk]), data).status_code, 404)
        self.assertNotContains(self.client.get(reverse("export_sales_csv")), self.order.order_number)
        self.assertEqual(self.client.post(reverse("review_seller", args=[self.seller.pk]), {"action": "suspend"}).status_code, 403)
        self.assertEqual(self.client.post(reverse("owner_plans"), {"name": "Own plan"}).status_code, 403)
        self.assertTrue(Expense.objects.filter(pk=expense.pk).exists())
