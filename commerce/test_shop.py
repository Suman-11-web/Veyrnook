"""Checkout regression coverage shared by SQLite and PostgreSQL."""
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from html import unescape
from threading import Barrier

from django.db import connections
from django.test import Client, TestCase, TransactionTestCase, skipUnlessDBFeature
from django.urls import reverse
from django.utils import timezone

from .models import (
    BuyerAccount, CartItem, Coupon, Order, OrderEvent, Product, ProductReview, ProductVariant,
    ReturnRequest, SellerProfile, User, Wishlist,
)


class ShopFlowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.seller = User.objects.create(name="Test studio", email="studio@example.test", role="seller", status="active")
        cls.shop = SellerProfile.objects.create(user=cls.seller, business_name="Test studio", upi_id="studio@upi",
                                               upi_qr_path="images/qr.jpeg", serviceable_pincodes="560001,560002")
        cls.product = Product.objects.create(seller=cls.seller, name="Stoneware cup", category="Tableware",
                                            inventory=3, price_paise=16000, status="published")
        cls.option = ProductVariant.objects.create(product=cls.product, seller=cls.seller, sku="CUP", inventory=3,
                                                   price_paise=16000)
        cls.other_seller = User.objects.create(name="Weavers", email="weavers@example.test", role="seller", status="active")
        SellerProfile.objects.create(user=cls.other_seller, business_name="Weavers")
        cls.other_product = Product.objects.create(seller=cls.other_seller, name="Linen mat", category="Linen",
                                                 inventory=2, currency_code="GBP", price_paise=2400, status="published")
        cls.other_option = ProductVariant.objects.create(product=cls.other_product, seller=cls.other_seller,
                                                         sku="MAT", inventory=2, price_paise=2400)
        cls.coupon = Coupon.objects.create(seller=cls.seller, code="CLAY10", discount_type="percent",
                                           discount_value=10, starts_at=timezone.now() - timedelta(days=1),
                                           ends_at=timezone.now() + timedelta(days=1), max_uses=1)
        cls.buyer = BuyerAccount(name="Mira", phone="1234567890", email="buyer@example.test")
        cls.buyer.set_password("longsecret12345")
        cls.buyer.save()

    def add(self, product, variant):
        response = self.client.post(reverse("add_to_cart", args=[product.pk]), {"variant_id": variant.pk},
                                    HTTP_ACCEPT="application/json")
        self.assertTrue(response.json()["ok"])

    def quote(self, url=None):
        response = self.client.get(url or reverse("cart"))
        self.assertEqual(response.status_code, 200)
        match = re.search(r'name="checkout_token"\s+value="([^"]+)"', response.content.decode())
        self.assertIsNotNone(match, "The checkout form must submit its signed quote")
        return match.group(1)

    def submit(self, token, **changes):
        data = dict(checkout_token=token, customer_name="Mira", customer_email="guest@example.test",
                    delivery_pincode="560001", shipping_address="24 Market Road", payment_method="cod")
        return self.client.post(reverse("checkout"), {**data, **changes})

    def test_split_currencies_coupon_receipt_and_repeat_submission(self):
        self.add(self.product, self.option)
        self.add(self.other_product, self.other_option)
        self.client.post(reverse("apply_cart_coupon"), {"code": "clay10"})
        token = self.quote()
        self.assertRedirects(self.submit(token), reverse("checkout_success"))
        self.assertRedirects(self.submit(token), reverse("checkout_success"))
        self.assertEqual(Order.objects.count(), 2)
        local_order = Order.objects.get(seller=self.seller)
        self.assertEqual((local_order.subtotal_paise, local_order.discount_paise, local_order.shipping_paise,
                          local_order.total_paise), (16000, 1600, 4900, 19300))
        overseas = Order.objects.get(seller=self.other_seller)
        self.assertEqual((overseas.total_paise, overseas.currency_code), (2899, "GBP"))
        self.assertEqual(local_order.items.get().sku, "CUP")
        self.assertEqual(local_order.events.get().event_type, "pending")
        self.option.refresh_from_db()
        self.product.refresh_from_db()
        self.coupon.refresh_from_db()
        self.assertEqual((self.product.inventory, self.option.inventory, self.coupon.used_count), (2, 2, 1))
        self.assertFalse(CartItem.objects.exists())
        self.assertRedirects(Client().get(reverse("checkout_success")), reverse("cart"))

    def test_buy_now_retries_and_leaves_bag_intact(self):
        self.add(self.other_product, self.other_option)
        token = self.quote(reverse("buy_now", args=[self.product.pk], query={"variant": self.option.pk}))
        self.assertRedirects(self.submit(token), reverse("checkout_success"))
        self.assertRedirects(self.submit(token), reverse("checkout_success"))
        self.assertEqual(Order.objects.count(), 1)
        self.assertEqual(CartItem.objects.get().product_id, self.other_product.pk)

    def test_stale_price_stock_and_unserviceable_address_are_atomic(self):
        self.add(self.product, self.option)
        self.add(self.other_product, self.other_option)
        token = self.quote()
        self.submit(token, delivery_pincode="110001")
        self.assertFalse(Order.objects.exists())
        ProductVariant.objects.filter(pk=self.other_option.pk).update(price_paise=3500)
        self.submit(token)
        self.assertFalse(Order.objects.exists())
        token = self.quote()
        ProductVariant.objects.filter(pk=self.other_option.pk).update(inventory=0)
        self.submit(token)
        self.assertFalse(Order.objects.exists())
        self.option.refresh_from_db()
        self.assertEqual(self.option.inventory, 3)
        self.assertEqual(CartItem.objects.count(), 2)

    def test_upi_rechecks_payment_details_and_requires_reference(self):
        self.add(self.product, self.option)
        token = self.quote()
        key = f"{self.seller.pk}_INR"
        self.submit(token, payment_method="upi")
        self.assertFalse(Order.objects.exists())
        payment = {f"upi_snapshot_{key}": "studio@upi|images/qr.jpeg", f"upi_reference_{key}": "123456789012"}
        self.assertRedirects(self.submit(token, payment_method="upi", **payment), reverse("checkout_success"))
        order = Order.objects.get()
        self.assertEqual((order.payment_reference, order.payment_status), ("123456789012", "due"))

    def test_buyer_wishlist_order_privacy_verified_reviews_and_returns(self):
        detail = reverse("product_detail", args=[self.product.pk])
        self.add(self.product, self.option)
        response = self.client.post(reverse("buyer_login", query={"next": detail}),
                                    {"email": self.buyer.email, "password": "longsecret12345"})
        self.assertRedirects(response, detail)
        self.client.post(reverse("toggle_wishlist", args=[self.product.pk]))
        self.assertTrue(Wishlist.objects.filter(buyer=self.buyer, product=self.product).exists())
        self.assertRedirects(self.submit(self.quote()), reverse("checkout_success"))
        order = Order.objects.get()
        self.assertEqual((order.buyer_id, order.customer_email), (self.buyer.pk, self.buyer.email))
        track = reverse("track_order", args=[order.order_number])
        self.assertContains(self.client.get(track), self.product.name)
        visitor = Client()
        self.assertNotContains(visitor.get(track), self.product.name)
        self.assertNotContains(visitor.post(track, {"email": "another@example.test"}), self.product.name)
        self.assertContains(visitor.post(track, {"email": self.buyer.email}), self.product.name)
        review = reverse("submit_review", args=[self.product.pk])
        feedback = {"order_id": order.pk, "rating": 5, "review_text": "Lovely finish."}
        self.client.post(review, feedback)
        self.assertFalse(ProductReview.objects.exists())
        order.status = "delivered"
        order.save(update_fields=["status"])
        OrderEvent.objects.create(order=order, event_type="delivered")
        self.client.post(review, feedback)
        self.client.post(review, feedback)
        self.assertEqual(ProductReview.objects.count(), 1)
        self.assertContains(self.client.get(detail), "Lovely finish.")
        return_url = reverse("request_guest_return", args=[order.order_number])
        visitor.post(return_url, {"email": "another@example.test", "reason": "damaged"})
        self.assertFalse(ReturnRequest.objects.exists())
        visitor.post(return_url, {"email": self.buyer.email, "reason": "damaged"})
        self.client.post(reverse("request_return", args=[order.pk]), {"reason": "other"})
        self.assertEqual(ReturnRequest.objects.count(), 1)
        self.assertContains(self.client.get(reverse("buyer_profile")), self.product.name)

    def test_guest_wishlist_intent_survives_sign_in_and_returns_to_selected_collection(self):
        landing = reverse("home", query={"category": self.product.category})
        route = reverse("toggle_wishlist", args=[self.product.pk])
        sign_in = self.client.post(route, {"next": landing})
        self.assertEqual(sign_in.url, reverse("buyer_login", query={"next": landing}))
        signed_in = self.client.post(sign_in.url, {"email": self.buyer.email, "password": "longsecret12345"})
        self.assertRedirects(signed_in, landing)
        self.assertTrue(Wishlist.objects.filter(product=self.product, buyer=self.buyer).exists())
        self.assertEqual(self.client.session["buyer_id"], self.buyer.pk)
        self.assertRedirects(self.client.post(route, {"next": landing}), landing)
        self.assertFalse(Wishlist.objects.filter(product=self.product, buyer=self.buyer).exists())

    def test_catalog_hides_suspended_shops_and_observes_filters(self):
        self.assertContains(self.client.get(reverse("marketplace", query={"q": "stone", "currency": "INR"})), self.product.name)
        self.assertNotContains(self.client.get(reverse("marketplace", query={"category": "Linen"})), self.product.name)
        User.objects.filter(pk=self.other_seller.pk).update(status="suspended")
        self.assertNotContains(self.client.get(reverse("marketplace")), self.other_product.name)
        self.assertEqual(self.client.get(reverse("product_detail", args=[self.other_product.pk])).status_code, 404)

    def test_pagination_preserves_search_and_sort_and_reports_full_count(self):
        for index in range(25):
            product = Product.objects.create(seller=self.seller, name=f"Desk object {index:02d}", category="Desk",
                                             price_paise=100 + index, inventory=1, status="published")
            ProductVariant.objects.create(seller=self.seller, product=product, price_paise=product.price_paise,
                                          sku=f"DESK-{index}", inventory=1)
        url = reverse("marketplace", query={"q": "desk", "sort": "price_low"})
        first = self.client.get(url)
        self.assertContains(first, "25 objects")
        self.assertContains(first, "Page 1 of 2")
        self.assertContains(first, "Desk object 00")
        self.assertNotContains(first, "Desk object 24")
        next_url = re.search(r'href="([^"]+)" rel="next"', first.content.decode()).group(1)
        second = self.client.get(unescape(next_url))
        self.assertContains(second, "Page 2 of 2")
        self.assertContains(second, "Desk object 24")
        self.assertNotContains(second, "Desk object 00")

    def test_cart_ownership_and_csrf(self):
        self.add(self.product, self.option)
        action = reverse("remove_from_cart", args=[self.product.pk])
        self.assertEqual(Client().post(action, {"variant_id": self.option.pk}).status_code, 404)
        self.assertEqual(Client(enforce_csrf_checks=True).post(action, {"variant_id": self.option.pk}).status_code, 403)
        self.assertEqual(CartItem.objects.count(), 1)

    def test_custom_404_page_renders_with_navigation_and_categories(self):
        with self.settings(DEBUG=False):
            response = self.client.get("/does-not-exist-anywhere")
        self.assertEqual(response.status_code, 404)
        self.assertContains(response, "Error 404", status_code=404)
        self.assertContains(response, "/does-not-exist-anywhere", status_code=404)
        self.assertContains(response, "Tableware", status_code=404)


class ConcurrentCheckoutTests(TransactionTestCase):
    @skipUnlessDBFeature("has_select_for_update")
    def test_two_buyers_cannot_both_purchase_the_last_unit(self):
        seller = User.objects.create(name="Studio", email="studio@example.test", role="seller", status="active")
        SellerProfile.objects.create(user=seller, business_name="Studio")
        product = Product.objects.create(seller=seller, name="Cup", category="Tableware", inventory=1,
                                         price_paise=10000, status="published")
        option = ProductVariant.objects.create(product=product, seller=seller, sku="CUP", inventory=1, price_paise=10000)
        barrier = Barrier(2, timeout=10)

        def buy(email):
            client = Client()
            try:
                page = client.get(reverse("buy_now", args=[product.pk], query={"variant": option.pk}))
                token = re.search(r'name="checkout_token"\s+value="([^"]+)"', page.content.decode()).group(1)
                barrier.wait()
                result = client.post(reverse("checkout"), {
                    "checkout_token": token, "customer_name": "Shopper", "customer_email": email,
                    "shipping_address": "24 Market Road", "delivery_pincode": "560001", "payment_method": "cod",
                })
                return result.url
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            redirects = list(pool.map(buy, ("one@example.test", "two@example.test")))
        self.assertEqual(redirects.count(reverse("checkout_success")), 1)
        option.refresh_from_db()
        self.assertEqual(option.inventory, 0)
        self.assertEqual(Order.objects.count(), 1)
