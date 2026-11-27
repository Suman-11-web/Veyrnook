from django.conf import settings
from django.conf.urls.static import static
from django.urls import include, path, re_path

from veyrnook import errors

urlpatterns = [
    path("", include("commerce.shop_urls")),
    path("", include("commerce.operations_urls")),
] + static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT) + [
    re_path(r"^(?!static/|media/).*$", errors.missing),
]
handler400 = "veyrnook.errors.bad_request"
handler403 = "veyrnook.errors.forbidden"
handler404 = "veyrnook.errors.missing"
handler500 = "veyrnook.errors.server_error"
