import json
import stripe
from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.postgres.lookups import Unaccent
from django.core.exceptions import ValidationError
from django.db.models import Count, F, Q
from django.db.models.functions import TruncMonth
from django.http import HttpResponse, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_exempt
from django.views.generic import (
    CreateView,
    DeleteView,
    DetailView,
    ListView,
    TemplateView,
    UpdateView,
    View,
)

from organizaciones.models import Membresia
from .cache_utils import obtener_resumen_organizacion
from .forms import ObjetoEncontradoForm
from .mixins import OrganizacionRequeridaMixin
from .models import (
    EtiquetaObjeto,
    ObjetoEncontrado,
    Reclamo,
    SolicitudEnvioPago,
)
from .pagos import (
    construir_y_validar_evento_webhook,
    crear_sesion_checkout_envio,
    procesar_evento_stripe,
)
from .services import (
    aprobar_reclamo,
    calcular_tarifa_envio,
    crear_reclamo,
    registrar_entrega,
)
from .forms import COLOR_HEX_MAP, COLOR_NOMBRE_MAP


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

        q = self.request.GET.get("q", "").strip()
        categoria = self.request.GET.get("categoria", "").strip()
        estado = self.request.GET.get("estado", "").strip()
        etiqueta = self.request.GET.get("etiqueta", "").strip()

        if q:
            qs = qs.annotate(
                titulo_sin_acento=Unaccent(F("titulo")),
                descripcion_sin_acento=Unaccent(F("descripcion")),
                color_sin_acento=Unaccent(F("color")),
                lugar_sin_acento=Unaccent(F("lugar_hallazgo")),
            ).filter(
                Q(titulo__icontains=q)
                | Q(titulo_sin_acento__icontains=q)
                | Q(descripcion__icontains=q)
                | Q(descripcion_sin_acento__icontains=q)
                | Q(color__icontains=q)
                | Q(color_sin_acento__icontains=q)
                | Q(lugar_hallazgo__icontains=q)
                | Q(lugar_sin_acento__icontains=q)
            )

        if categoria:
            qs = qs.filter(categoria=categoria)
        if estado:
            qs = qs.filter(estado=estado)
        if etiqueta:
            qs = qs.filter(etiquetas__id=etiqueta)

        return qs.distinct()

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        params = self.request.GET.copy()
        params.pop("page", None)
        context["querystring_filtros"] = params.urlencode()
        context["categorias"] = ObjetoEncontrado.Categoria.choices
        context["estados"] = ObjetoEncontrado.Estado.choices
        context["etiquetas"] = (
            EtiquetaObjeto.objects.filter(objetos__organizacion=self.organizacion)
            .distinct()
            .order_by("nombre")
        )
        context["color_hex_map"] = COLOR_HEX_MAP
        context["color_nombre_map"] = COLOR_NOMBRE_MAP
        context["filtros_actuales"] = {
            "q": self.request.GET.get("q", ""),
            "categoria": self.request.GET.get("categoria", ""),
            "estado": self.request.GET.get("estado", ""),
            "etiqueta": self.request.GET.get("etiqueta", ""),
        }
        return context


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


@method_decorator(csrf_exempt, name="dispatch")
class WebhookStripeView(View):
    def post(self, request):
        sig_header = request.META.get("HTTP_STRIPE_SIGNATURE", "")
        try:
            evento = construir_y_validar_evento_webhook(request.body, sig_header)
        except (ValueError, stripe.error.SignatureVerificationError):
            return HttpResponseBadRequest("Firma o payload de webhook inválido.")

        if isinstance(evento, str):
            evento = json.loads(evento)

        procesar_evento_stripe(evento)
        return HttpResponse(status=200)


class PanelOrganizacionView(OrganizacionRequeridaMixin, TemplateView):
    template_name = "objetos/panel.html"
    roles_permitidos = (Membresia.Rol.PERSONAL, Membresia.Rol.ENCARGADO)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        resumen = obtener_resumen_organizacion(self.organizacion.id)
        context["resumen_general"] = resumen["resumen_general"]
        context["por_categoria"] = resumen["por_categoria"]
        context["por_mes"] = resumen["por_mes"]
        return context


class CrearObjetoOrganizacionView(OrganizacionRequeridaMixin, CreateView):
    model = ObjetoEncontrado
    form_class = ObjetoEncontradoForm
    template_name = "objetos/crear.html"
    roles_permitidos = (Membresia.Rol.PERSONAL, Membresia.Rol.ENCARGADO)

    def form_valid(self, form):
        objeto = form.save(commit=False)
        objeto.organizacion = self.organizacion
        objeto.registrado_por = self.request.user
        objeto.save()
        form.save_m2m()
        messages.success(self.request, "Objeto registrado correctamente.")
        return redirect(
            "objetos:detalle",
            slug=self.organizacion.slug,
            uuid=objeto.uuid,
        )


class PagarEnvioView(LoginRequiredMixin, OrganizacionRequeridaMixin, View):
    def post(self, request, slug, uuid, reclamo_uuid):
        objeto = get_object_or_404(
            ObjetoEncontrado, organizacion=self.organizacion, uuid=uuid
        )
        reclamo = get_object_or_404(Reclamo, objeto=objeto, uuid=reclamo_uuid)
        direccion = request.POST.get("direccion_envio", "").strip()
        success_url = request.build_absolute_uri(
            reverse(
                "objetos:detalle",
                kwargs={"slug": self.organizacion.slug, "uuid": objeto.uuid},
            )
        )
        cancel_url = success_url
        try:
            sesion = crear_sesion_checkout_envio(
                reclamo=reclamo,
                direccion_envio=direccion,
                success_url=success_url,
                cancel_url=cancel_url,
            )
            url_checkout = (
                sesion.get("url")
                if isinstance(sesion, dict)
                else getattr(sesion, "url", None)
            )
            if url_checkout:
                return redirect(url_checkout)
            messages.info(request, "Sesión de pago creada en Stripe.")
        except Exception as exc:
            messages.error(request, str(exc))
        return redirect(
            "objetos:detalle", slug=self.organizacion.slug, uuid=objeto.uuid
        )


class SimularPagoEnvioView(LoginRequiredMixin, OrganizacionRequeridaMixin, View):
    def post(self, request, slug, uuid, reclamo_uuid):
        objeto = get_object_or_404(
            ObjetoEncontrado, organizacion=self.organizacion, uuid=uuid
        )
        reclamo = get_object_or_404(Reclamo, objeto=objeto, uuid=reclamo_uuid)
        direccion = request.POST.get("direccion_envio", "").strip()
        if not direccion:
            messages.error(
                request, "Ingresa una dirección de envío para simular el pago."
            )
            return redirect(
                "objetos:detalle", slug=self.organizacion.slug, uuid=objeto.uuid
            )

        monto = calcular_tarifa_envio(objeto)
        solicitud, _ = SolicitudEnvioPago.objects.update_or_create(
            reclamo=reclamo,
            defaults={
                "direccion_envio": direccion,
                "monto_mxn": monto,
                "estado": SolicitudEnvioPago.EstadoPago.PAGADO,
                "pagado_en": timezone.now(),
            },
        )
        messages.success(
            request,
            f"Pago simulado aprobado (${solicitud.monto_mxn} MXN). Ya puedes registrar la entrega con envío pagado.",
        )
        return redirect(
            "objetos:detalle", slug=self.organizacion.slug, uuid=objeto.uuid
        )


class EditarObjetoOrganizacionView(OrganizacionRequeridaMixin, UpdateView):
    model = ObjetoEncontrado
    form_class = ObjetoEncontradoForm
    template_name = "objetos/editar.html"
    roles_permitidos = (Membresia.Rol.PERSONAL, Membresia.Rol.ENCARGADO)
    slug_url_kwarg = "uuid"
    slug_field = "uuid"

    def get_queryset(self):
        return ObjetoEncontrado.objects.filter(organizacion=self.organizacion)

    def form_valid(self, form):
        objeto = form.save()
        messages.success(self.request, "Objeto actualizado correctamente.")
        return redirect(
            "objetos:detalle",
            slug=self.organizacion.slug,
            uuid=objeto.uuid,
        )


class EliminarObjetoOrganizacionView(OrganizacionRequeridaMixin, DeleteView):
    model = ObjetoEncontrado
    template_name = "objetos/eliminar.html"
    context_object_name = "objeto"
    roles_permitidos = (Membresia.Rol.PERSONAL, Membresia.Rol.ENCARGADO)
    slug_url_kwarg = "uuid"
    slug_field = "uuid"

    def get_queryset(self):
        return ObjetoEncontrado.objects.filter(organizacion=self.organizacion)

    def get_success_url(self):
        messages.success(self.request, "Objeto eliminado correctamente.")
        return reverse("objetos:lista", kwargs={"slug": self.organizacion.slug})
