from django.urls import path

from .views import (
    AceptarInvitacionView,
    AprobarOrganizacionView,
    AsignarSuscripcionView,
    CatalogosView,
    CambiarRolMiembroView,
    CrearOrganizacionView,
    EditarOrganizacionView,
    GestionarMiembrosView,
    IconoOrganizacionView,
    InvitarMiembroView,
    ListaOrganizacionesView,
    PagarPlanView,
    ResolverMembresiaView,
    SolicitarSuscripcionView,
    EliminarOrganizacionView,
)

app_name = "organizaciones"

urlpatterns = [
    path("", ListaOrganizacionesView.as_view(), name="lista"),
    path("objetos/", CatalogosView.as_view(), name="catalogos"),
    path("<slug:slug>/plan/pagar/", PagarPlanView.as_view(), name="pagar_plan"),
    path("<slug:slug>/solicitudes/<int:solicitud_id>/resolver/", ResolverMembresiaView.as_view(), name="resolver_membresia"),
    path("<slug:slug>/miembros/<int:membresia_id>/rol/", CambiarRolMiembroView.as_view(), name="cambiar_rol"),
    path("nueva/", CrearOrganizacionView.as_view(), name="crear"),
    path("<slug:slug>/aprobar/", AprobarOrganizacionView.as_view(), name="aprobar"),
    path("<slug:slug>/icono/", IconoOrganizacionView.as_view(), name="icono"),
    path("<slug:slug>/editar/", EditarOrganizacionView.as_view(), name="editar"),
    path("<slug:slug>/miembros/", GestionarMiembrosView.as_view(), name="miembros"),
    path("<slug:slug>/invitar/", InvitarMiembroView.as_view(), name="invitar"),
    path(
        "<slug:slug>/suscripcion/solicitar/",
        SolicitarSuscripcionView.as_view(),
        name="solicitar_suscripcion",
    ),
    path(
        "<slug:slug>/suscripciones/<int:membresia_id>/asignar/",
        AsignarSuscripcionView.as_view(),
        name="asignar_suscripcion",
    ),
    path(
        "invitaciones/<uuid:token>/aceptar/",
        AceptarInvitacionView.as_view(),
        name="aceptar_invitacion",
    ),
    path("<slug:slug>/eliminar/", EliminarOrganizacionView.as_view(), name="eliminar"),
]
