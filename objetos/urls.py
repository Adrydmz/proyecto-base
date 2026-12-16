from django.urls import path

from .views import (
    AprobarReclamoView,
    CrearObjetoOrganizacionView,
    CrearReclamoView,
    DetalleObjetoOrganizacionView,
    EditarObjetoOrganizacionView,
    EliminarObjetoOrganizacionView,
    ListaObjetosOrganizacionView,
    PagarEnvioView,
    PanelOrganizacionView,
    RegistrarEntregaView,
    SimularPagoEnvioView,
)

app_name = "objetos"

urlpatterns = [
    path("", ListaObjetosOrganizacionView.as_view(), name="lista"),
    path("nuevo/", CrearObjetoOrganizacionView.as_view(), name="crear"),
    path("panel/", PanelOrganizacionView.as_view(), name="panel"),
    path("<uuid:uuid>/", DetalleObjetoOrganizacionView.as_view(), name="detalle"),
    path("<uuid:uuid>/editar/", EditarObjetoOrganizacionView.as_view(), name="editar"),
    path(
        "<uuid:uuid>/eliminar/",
        EliminarObjetoOrganizacionView.as_view(),
        name="eliminar",
    ),
    path("<uuid:uuid>/reclamar/", CrearReclamoView.as_view(), name="reclamar"),
    path(
        "<uuid:uuid>/reclamos/<uuid:reclamo_uuid>/aprobar/",
        AprobarReclamoView.as_view(),
        name="aprobar_reclamo",
    ),
    path(
        "<uuid:uuid>/reclamos/<uuid:reclamo_uuid>/pagar-envio/",
        PagarEnvioView.as_view(),
        name="pagar_envio",
    ),
    path(
        "<uuid:uuid>/reclamos/<uuid:reclamo_uuid>/simular-pago/",
        SimularPagoEnvioView.as_view(),
        name="simular_pago_envio",
    ),
    path(
        "<uuid:uuid>/reclamos/<uuid:reclamo_uuid>/entregar/",
        RegistrarEntregaView.as_view(),
        name="registrar_entrega",
    ),
]
