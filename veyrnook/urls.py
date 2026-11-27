from django.conf import settings
from django.urls import include, path, re_path
from django.views.static import serve

from veyrnook import errors

urlpatterns = [
    path("", include("commerce.shop_urls")),
    path("", include("commerce.operations_urls")),
]
if not settings.PRODUCTION:
    urlpatterns += [
        re_path(r"^media/(?P<path>.*)$", serve, {"document_root": settings.MEDIA_ROOT}),
    ]
urlpatterns += [
    re_path(r"^(?!static/|media/).*$", errors.missing),
]
handler400 = "veyrnook.errors.bad_request"
handler403 = "veyrnook.errors.forbidden"
handler404 = "veyrnook.errors.missing"
handler500 = "veyrnook.errors.server_error"
