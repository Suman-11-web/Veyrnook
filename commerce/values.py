"""Values shared by the merchant and shopper workspaces."""
import re
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.core.validators import validate_email


CURRENCIES = {
    "INR": ("₹", "Indian Rupee"), "USD": ("$", "US Dollar"), "EUR": ("€", "Euro"),
    "GBP": ("£", "British Pound"), "CAD": ("C$", "Canadian Dollar"),
    "AUD": ("A$", "Australian Dollar"), "AED": ("د.إ", "UAE Dirham"),
    "SGD": ("S$", "Singapore Dollar"),
}


def currency_amount(value, allow_zero=False):
    try:
        amount = Decimal(str(value)).quantize(Decimal("0.01"))
        if not amount.is_finite() or amount < 0 or (amount == 0 and not allow_zero) or amount > 999999999:
            return None
        return int(amount * 100)
    except (InvalidOperation, TypeError, ValueError):
        return None


def money(paise, currency_code="INR"):
    value = Decimal(paise or 0) / 100
    number = f"{abs(value):,.2f}"
    if number.endswith(".00"):
        number = number[:-3]
    return f"{'-' if value < 0 else ''}{CURRENCIES.get(currency_code, CURRENCIES['INR'])[0]}{number}"


def valid_email(email):
    if not email or len(email) > 254:
        return False
    try:
        validate_email(email)
        return True
    except ValidationError:
        return False


def valid_password(password):
    return 12 <= len(password) <= 1024 and any(c.isalpha() for c in password) and any(c.isdigit() for c in password)


def valid_reference(value):
    return bool(re.fullmatch(r"[A-Za-z0-9/-]{8,32}", value))


def valid_phone(value):
    return bool(re.fullmatch(r"[+0-9() .-]{5,32}", value))


def integer(value, minimum=0, maximum=2147483647):
    try:
        number = int(value)
        if minimum <= number <= maximum:
            return number
    except (ValueError, TypeError):
        pass
    return None


def order_status_label(status):
    return {"processing": "Accepted", "shipped": "Shipping"}.get(status, status.title())
