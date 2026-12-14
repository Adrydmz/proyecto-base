from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404, redirect
from django.contrib import messages
from django.views.generic import DetailView, ListView, View
from django.db.models import Count, Q
from django.db.models.functions import TruncMonth
from django.views.generic import TemplateView

from organizaciones.models import Membresia
from .mixins import OrganizacionRequeridaMixin
from .models import ObjetoEncontrado, Reclamo
from .services import aprobar_reclamo, crear_reclamo, registrar_entrega


class ListaObjetosOrganizacionView(OrganizacionRequeridaMixin, ListView):
    template_name = "objetos/lista.html"
    context_object_name = "objetos"
    paginate_by = 12

    def get_queryset(self):
        qs = (
            ObjetoEncontrado.objects.filter(organizacion=self.organizacion)
            .select_related("organizacion", "registrado_por")
            .prefetch_related("etiquetas")
        )
        for obj in qs:
            obj.sync_vencimiento_donacion(
                usuario=(
                    self.request.user if self.request.user.is_authenticated else None
                )
            )
        return qs


class DetalleObjetoOrganizacionView(OrganizacionRequeridaMixin, DetailView):
    template_name = "objetos/detalle.html"
    context_object_name = "objeto"
    slug_url_kwarg = "uuid"
    slug_field = "uuid"

    def get_queryset(self):
        return (
            ObjetoEncontrado.objects.filter(organizacion=self.organizacion)
            .select_related("organizacion", "registrado_por")
            .prefetch_related(
                "preguntas", "historial__cambiado_por", "reclamos__solicitante"
            )
        )

    def get_object(self, queryset=None):
        objeto = super().get_object(queryset)
        objeto.sync_vencimiento_donacion(
            usuario=self.request.user if self.request.user.is_authenticated else None
        )
        return objeto


class CrearReclamoView(LoginRequiredMixin, OrganizacionRequeridaMixin, View):
    def post(self, request, slug, uuid):
        objeto = get_object_or_404(
            ObjetoEncontrado,
            organizacion=self.organizacion,
            uuid=uuid,
        )
        respuestas = request.POST.get("respuestas_dadas", "")
        identificacion = request.FILES.get("identificacion")
        try:
            crear_reclamo(
                objeto=objeto,
                solicitante=request.user,
                respuestas_dadas=respuestas,
                identificacion=identificacion,
            )
            messages.success(request, "Tu reclamo fue registrado correctamente.")
        except ValidationError as exc:
            messages.error(request, "; ".join(exc.messages))
        return redirect(
            "objetos:detalle", slug=self.organizacion.slug, uuid=objeto.uuid
        )


class AprobarReclamoView(OrganizacionRequeridaMixin, View):
    roles_permitidos = (Membresia.Rol.PERSONAL, Membresia.Rol.ENCARGADO)

    def post(self, request, slug, uuid, reclamo_uuid):
        objeto = get_object_or_404(
            ObjetoEncontrado,
            organizacion=self.organizacion,
            uuid=uuid,
        )
        reclamo = get_object_or_404(Reclamo, objeto=objeto, uuid=reclamo_uuid)
        comentario = request.POST.get("comentario", "Reclamo aprobado.")
        try:
            aprobar_reclamo(
                reclamo=reclamo, revisor=request.user, comentario=comentario
            )
            messages.success(request, "Reclamo aprobado.")
        except ValidationError as exc:
            messages.error(request, "; ".join(exc.messages))
        return redirect(
            "objetos:detalle", slug=self.organizacion.slug, uuid=objeto.uuid
        )


class RegistrarEntregaView(OrganizacionRequeridaMixin, View):
    roles_permitidos = (Membresia.Rol.PERSONAL, Membresia.Rol.ENCARGADO)

    def post(self, request, slug, uuid, reclamo_uuid):
        objeto = get_object_or_404(
            ObjetoEncontrado,
            organizacion=self.organizacion,
            uuid=uuid,
        )
        reclamo = get_object_or_404(Reclamo, objeto=objeto, uuid=reclamo_uuid)
        con_envio = request.POST.get("con_envio") == "on"
        direccion = request.POST.get("direccion_envio", "")
        envio_pagado = request.POST.get("envio_pagado") == "on"
        try:
            registrar_entrega(
                reclamo=reclamo,
                entregado_por=request.user,
                con_envio=con_envio,
                direccion_envio=direccion,
                envio_pagado=envio_pagado,
            )
            messages.success(request, "Entrega registrada.")
        except ValidationError as exc:
            messages.error(request, "; ".join(exc.messages))
        return redirect(
            "objetos:detalle", slug=self.organizacion.slug, uuid=objeto.uuid
        )


class PanelOrganizacionView(OrganizacionRequeridaMixin, TemplateView):
    template_name = "objetos/panel.html"
    roles_permitidos = (Membresia.Rol.PERSONAL, Membresia.Rol.ENCARGADO)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        base_qs = ObjetoEncontrado.objects.filter(organizacion=self.organizacion)

        resumen_general = base_qs.aggregate(
            total_recibidos=Count("id"),
            total_entregados=Count(
                "id", filter=Q(estado=ObjetoEncontrado.Estado.ENTREGADO)
            ),
            total_donacion=Count(
                "id", filter=Q(estado=ObjetoEncontrado.Estado.DONACION)
            ),
            total_sin_reclamar=Count(
                "id",
                filter=Q(
                    estado__in=[
                        ObjetoEncontrado.Estado.RECIBIDO,
                        ObjetoEncontrado.Estado.EN_REVISION,
                    ]
                ),
            ),
        )

        por_categoria = (
            base_qs.values("categoria")
            .annotate(
                total=Count("id"),
                entregados=Count(
                    "id", filter=Q(estado=ObjetoEncontrado.Estado.ENTREGADO)
                ),
                sin_reclamar=Count(
                    "id",
                    filter=Q(
                        estado__in=[
                            ObjetoEncontrado.Estado.RECIBIDO,
                            ObjetoEncontrado.Estado.EN_REVISION,
                        ]
                    ),
                ),
            )
            .order_by("categoria")
        )

        por_mes = (
            base_qs.annotate(periodo=TruncMonth("fecha_hallazgo"))
            .values("periodo")
            .annotate(
                total=Count("id"),
                entregados=Count(
                    "id", filter=Q(estado=ObjetoEncontrado.Estado.ENTREGADO)
                ),
                donacion=Count("id", filter=Q(estado=ObjetoEncontrado.Estado.DONACION)),
            )
            .order_by("-periodo")
        )

        context["resumen_general"] = resumen_general
        context["por_categoria"] = por_categoria
        context["por_mes"] = por_mes
        return context
