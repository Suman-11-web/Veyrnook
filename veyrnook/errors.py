from django.http import HttpResponseServerError
from django.shortcuts import render


def bad_request(request, exception=None):
    return render(request, "error.html", {"code": 400, "message": "Check the details and try again."}, status=400)


def forbidden(request, exception=None):
    return render(request, "error.html", {"code": 403, "message": "This account cannot access that page."}, status=403)


def csrf_failure(request, reason=""):
    return render(request, "error.html", {"code": 403, "message": "Your form expired. Reload the page and try again."}, status=403)


def missing(request, exception=None):
    requested_path = (request.path or "")[:140]
    categories = []
    try:
        from commerce.models import Product
        categories = list(
            Product.objects.filter(
                status="published",
                inventory__gt=0,
                seller__role="seller",
                seller__status="active",
                seller__profile__isnull=False,
            )
            .order_by("category")
            .values_list("category", flat=True)
            .distinct()[:6]
        )
    except Exception:
        categories = []
    return render(
        request,
        "404.html",
        {"code": 404, "requested_path": requested_path, "categories": categories},
        status=404,
    )


def server_error(request):
    # The error page must also work when the database or session is unavailable.
    return HttpResponseServerError("Veyrnook is temporarily unavailable. Please try again shortly.")
