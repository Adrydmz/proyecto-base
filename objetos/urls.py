from django.urls import path

from .views import (
    AdjuntoReclamoView,
    AprobarReclamoView,
    ComprobantePagoView,
    CrearObjetoOrganizacionView,
    CrearReclamoView,
    DetalleObjetoOrganizacionView,
    EditarObjetoOrganizacionView,
    EliminarObjetoOrganizacionView,
    FotoObjetoView,
    ListaObjetosOrganizacionView,
    PagarEnvioView,
    PanelOrganizacionView,
    RegistrarEntregaView,
)

app_name = "objetos"

urlpatterns = [
    path("", ListaObjetosOrganizacionView.as_view(), name="lista"),
    path("nuevo/", CrearObjetoOrganizacionView.as_view(), name="crear"),
    path("panel/", PanelOrganizacionView.as_view(), name="panel"),
    path("<uuid:uuid>/", DetalleObjetoOrganizacionView.as_view(), name="detalle"),
    path("<uuid:uuid>/foto/<str:tamano>/", FotoObjetoView.as_view(), name="foto"),
    path("<uuid:uuid>/editar/", EditarObjetoOrganizacionView.as_view(), name="editar"),
    path(
        "<uuid:uuid>/eliminar/",
        EliminarObjetoOrganizacionView.as_view(),
        name="eliminar",
    ),
    path("<uuid:uuid>/reclamos/<uuid:reclamo_uuid>/adjuntos/<str:tipo>/", AdjuntoReclamoView.as_view(), name="adjunto_reclamo"),
    path("<uuid:uuid>/reclamos/<uuid:reclamo_uuid>/comprobante/", ComprobantePagoView.as_view(), name="comprobante"),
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
        PagarEnvioView.as_view(),
        name="simular_pago_envio",
    ),
    path(
        "<uuid:uuid>/reclamos/<uuid:reclamo_uuid>/entregar/",
        RegistrarEntregaView.as_view(),
        name="registrar_entrega",
    ),
]
