from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.db import connection
from django.http import JsonResponse
from django.urls import include, path, re_path
from django.views.static import serve

from apps.core.views import landing_view
from apps.shops.views import qr_entry_view


def healthcheck_view(request):
    with connection.cursor() as cur:
        cur.execute("SELECT 1")
    return JsonResponse({"status": "ok", "db": connection.vendor})


urlpatterns = [
    path("admin/", admin.site.urls),
    path("health/", healthcheck_view, name="healthcheck"),
    path("", landing_view, name="landing"),
    path("accounts/", include("apps.core.urls")),
    path("q/<str:public_token>/", qr_entry_view, name="qr_entry"),
    path("shops/", include("apps.shops.urls")),
    path("documents/", include("apps.documents.urls")),
    path("api/pricing/", include("apps.pricing.urls")),
    path("payments/", include("apps.payments.urls")),
    path("api/agent/", include("apps.printing.agent_urls")),
    path("dashboard/", include("apps.orders.dashboard_urls")),
    path("", include("apps.orders.urls")),
]

if settings.DEBUG:
    # Public non-sensitive media ONLY (shop logos & QR posters). Private documents are NEVER served here.
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
elif getattr(settings, "IS_VERCEL", False):
    urlpatterns += [
        re_path(r"^media/(?P<path>.*)$", serve, {"document_root": settings.MEDIA_ROOT}),
    ]
