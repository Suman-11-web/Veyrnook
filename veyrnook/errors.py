from django.http import HttpResponseServerError
from django.shortcuts import render


def bad_request(request, exception=None):
    return render(request, "error.html", {"code": 400, "message": "Check the details and try again."}, status=400)


def forbidden(request, exception=None):
    return render(request, "error.html", {"code": 403, "message": "This account cannot access that page."}, status=403)


def csrf_failure(request, reason=""):
    return render(request, "error.html", {"code": 403, "message": "Your form expired. Reload the page and try again."}, status=403)


def missing(request, exception=None):
    return render(request, "error.html", {"code": 404, "message": "We couldn’t find that page."}, status=404)


def server_error(request):
    # The error page must also work when the database or session is unavailable.
    return HttpResponseServerError("Veyrnook is temporarily unavailable. Please try again shortly.")
