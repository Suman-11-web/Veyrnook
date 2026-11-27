import hashlib
import time
from functools import wraps
from urllib.parse import urlencode

from django.contrib.auth.hashers import make_password
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.middleware.csrf import rotate_token
from django.shortcuts import redirect
from django.urls import reverse

from .models import AuditEvent, LoginAttempt, User
from .values import valid_email


def staff_account(request):
    """Resolve once per request so suspended accounts lose access immediately."""
    if not hasattr(request, "_commerce_staff"):
        pk = request.session.get("user_id")
        account = User.objects.filter(pk=pk, status__in=("active", "pending")).first() if pk else None
        if account and request.session.get("staff_role", account.role) != account.role:
            account = None
        if pk and account is None:
            request.session.pop("user_id", None)
        request._commerce_staff = account
    return request._commerce_staff


def workspace_required(role):
    def decorator(view):
        @wraps(view)
        def wrapped(request, *args, **kwargs):
            account = staff_account(request)
            if account is None:
                return redirect(reverse("login") + "?" + urlencode({"next": request.path}))
            if account.role != role:
                raise PermissionDenied
            if account.status != "active":
                if role == "seller":
                    return redirect("seller_application")
                raise PermissionDenied
            if request.method not in {"GET", "HEAD", "OPTIONS"}:
                # Serialize owner decisions. Merchant writes use the same seller-first
                # locking order as checkout so stock updates can safely overlap.
                with transaction.atomic():
                    account = User.objects.select_for_update().get(pk=account.pk)
                    if account.status != "active" or account.role != role:
                        raise PermissionDenied
                    request._commerce_staff = account
                    return view(request, *args, **kwargs)
            return view(request, *args, **kwargs)
        return wrapped
    return decorator


seller_required = workspace_required("seller")
owner_required = workspace_required("owner")


def sign_in(request, model, scope):
    """Throttle per IP, email and account type. Preserve the shopper's active bag."""
    email = request.POST.get("email", "").strip().lower()
    password = request.POST.get("password", "")
    # Match imported Flask attempt keys, including unexpired lockouts.
    identity = f"{request.META.get('REMOTE_ADDR') or 'unknown'}|{email}"
    if scope == "buyer":
        identity = "buyer|" + identity
    key = hashlib.sha256(identity.encode()).hexdigest()
    now = int(time.time())
    with transaction.atomic():
        attempt, _ = LoginAttempt.objects.select_for_update().get_or_create(
            attempt_key=key, defaults={"failures": 0, "locked_until": 0}
        )
        if attempt.locked_until > now:
            return None, "Sign-in is temporarily locked. Try again in 15 minutes.", 429
        account = model.objects.filter(email__iexact=email).first() if valid_email(email) else None
        if account is None:
            make_password(password[:1024])
        if account is None or len(password) > 1024 or not account.check_password(password):
            attempt.failures = 1 if attempt.locked_until else attempt.failures + 1
            attempt.locked_until = now + 900 if attempt.failures >= 5 else 0
            attempt.save(update_fields=["failures", "locked_until"])
            return None, "Email or password is incorrect.", 401
        if scope != "buyer" and account.status in {"suspended", "rejected"}:
            return None, "This account cannot currently sign in. Contact the platform owner.", 403
        attempt.delete()
    start_session(request, account, scope)
    return account, "", 200


def start_session(request, account, scope):
    key = "buyer_id" if scope == "buyer" else "user_id"
    # Only anonymous shopping state crosses the authentication boundary.
    bag = {k: request.session[k] for k in ("cart_key", "coupon_id") if k in request.session}
    request.session.flush()
    request.session.update(bag)
    request.session.set_expiry(8 * 60 * 60)
    request.session[key] = account.pk
    if scope != "buyer":
        request.session["staff_role"] = account.role
    request._commerce_staff = account if scope != "buyer" else None
    rotate_token(request)


def audit(request, action, entity_type, entity_id, details=""):
    AuditEvent.objects.create(actor_user=staff_account(request), action=action, entity_type=entity_type,
                              entity_id=entity_id, details=str(details)[:500])
