from django.urls import path

from .views import (
    AceptarInvitacionView,
    CrearOrganizacionView,
    InvitarMiembroView,
    ListaOrganizacionesView,
)

app_name = "organizaciones"

urlpatterns = [
    path("", ListaOrganizacionesView.as_view(), name="lista"),
    path("nueva/", CrearOrganizacionView.as_view(), name="crear"),
    path(
        "invitaciones/<uuid:token>/aceptar/",
        AceptarInvitacionView.as_view(),
        name="aceptar_invitacion",
    ),
]
