"""Django URL, asset, and request helpers for the marketplace's Jinja templates."""
from datetime import date

from django.conf import settings
from django.contrib.messages import get_messages
from django.templatetags.static import static
from django.urls import reverse
from django.utils import timezone
from jinja2 import Environment

from commerce.models import BuyerAccount, SellerProfile
from commerce.staff_auth import staff_account
from commerce.values import CURRENCIES, money, order_status_label


def route(name, **values):
    path_keys = {"product_id", "shop_id", "order_id", "order_number", "account_id", "plan_id",
                 "expense_id", "coupon_id", "return_id"}
    path_values = {key: value for key, value in values.items() if key in path_keys}
    query = {key: value for key, value in values.items() if key not in path_keys and value is not None}
    return reverse(name, kwargs=path_values, query=query)


def asset(filename):
    path = str(filename or "")
    if path.startswith(settings.MEDIA_URL):
        return path
    if not path or (path.startswith("uploads/products/") and not
                    any((root / path).is_file() for root in (settings.BASE_DIR / "static", settings.STATIC_ROOT))):
        path = "images/product-placeholder.svg"
    return static(path)


def environment(**options):
    env = Environment(**options)
    env.globals.update(route=route, asset=asset, money=money, order_status_label=order_status_label,
                       currencies=CURRENCIES)
    return env


def store_context(request):
    from commerce.basket import cart_count
    user = staff_account(request)
    buyer_id = request.session.get("buyer_id")
    buyer = BuyerAccount.objects.filter(pk=buyer_id).first() if buyer_id else None
    profile = SellerProfile.objects.filter(user=user).first() if user and user.role == "seller" else None
    return {
        "current_user": user, "current_buyer": buyer, "cart_count": cart_count(request),
        "seller_business": profile.business_name if profile else "", "year": timezone.now().year,
        "today_iso": date.today().isoformat(), "messages": get_messages(request),
        "endpoint": request.resolver_match.url_name if request.resolver_match else "",
    }
