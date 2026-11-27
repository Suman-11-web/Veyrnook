from django.urls import path

from . import basket, checkout, shop

urlpatterns = [
    path("", shop.home, name="home"),
    path("contact", shop.contact, name="contact"),
    path("marketplace", shop.marketplace, name="marketplace"),
    path("shop/<int:shop_id>", shop.seller_storefront, name="seller_storefront"),
    path("product/<int:product_id>", shop.product_detail, name="product_detail"),
    path("wishlist/<int:product_id>/toggle", shop.toggle_wishlist, name="toggle_wishlist"),
    path("product/<int:product_id>/review", shop.submit_review, name="submit_review"),
    path("cart", basket.cart, name="cart"),
    path("cart/add/<int:product_id>", basket.add_to_cart, name="add_to_cart"),
    path("cart/update/<int:product_id>", basket.update_cart, name="update_cart"),
    path("cart/remove/<int:product_id>", basket.remove_from_cart, name="remove_from_cart"),
    path("cart/coupon", basket.apply_cart_coupon, name="apply_cart_coupon"),
    path("buy/<int:product_id>", basket.buy_now, name="buy_now"),
    path("checkout", checkout.checkout, name="checkout"),
    path("checkout/complete", checkout.checkout_success, name="checkout_success"),
    path("track/<str:order_number>", shop.track_order, name="track_order"),
    path("track/<str:order_number>/return", shop.request_guest_return, name="request_guest_return"),
    path("orders/<int:order_id>/return", shop.request_return, name="request_return"),
    path("buyer/register", shop.buyer_register, name="buyer_register"),
    path("buyer/login", shop.buyer_login, name="buyer_login"),
    path("buyer/logout", shop.buyer_logout, name="buyer_logout"),
    path("profile", shop.buyer_profile, name="buyer_profile"),
    path("profile/password", shop.buyer_change_password, name="buyer_change_password"),
]
