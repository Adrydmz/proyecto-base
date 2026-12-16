from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path

from organizaciones.views import InvitarMiembroView
from objetos.views import WebhookStripeView

urlpatterns = [
    path(settings.ADMIN_URL, admin.site.urls),
    path("webhooks/stripe/", WebhookStripeView.as_view(), name="webhook_stripe"),
    path("cuentas/", include("allauth.urls")),
    path("organizaciones/", include("organizaciones.urls")),
    path("", include("paginas.urls")),
    path("o/<slug:slug>/objetos/", include("objetos.urls")),
    path(
        "o/<slug:slug>/invitar/", InvitarMiembroView.as_view(), name="invitar_miembro"
    ),
] + static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

if "debug_toolbar" in settings.INSTALLED_APPS:
    from debug_toolbar.toolbar import debug_toolbar_urls

    urlpatterns += debug_toolbar_urls()
