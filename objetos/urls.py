from django.urls import path

from .views import (
    AprobarReclamoView,
    CrearReclamoView,
    DetalleObjetoOrganizacionView,
    ListaObjetosOrganizacionView,
    RegistrarEntregaView,
)

app_name = "objetos"

urlpatterns = [
    path("", ListaObjetosOrganizacionView.as_view(), name="lista"),
    path("<uuid:uuid>/", DetalleObjetoOrganizacionView.as_view(), name="detalle"),
    path("<uuid:uuid>/reclamar/", CrearReclamoView.as_view(), name="reclamar"),
    path(
        "<uuid:uuid>/reclamos/<uuid:reclamo_uuid>/aprobar/",
        AprobarReclamoView.as_view(),
        name="aprobar_reclamo",
    ),
    path(
        "<uuid:uuid>/reclamos/<uuid:reclamo_uuid>/entregar/",
        RegistrarEntregaView.as_view(),
        name="registrar_entrega",
    ),
]
