from datetime import timedelta

from io import BytesIO
import stripe
from django.contrib import messages
from django.contrib.postgres.lookups import Unaccent
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import F, Prefetch, Q
from django.http import FileResponse, Http404, HttpResponse, HttpResponseBadRequest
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
from .comprobantes import enviar_comprobante_confirmado, generar_comprobante
from .forms import ObjetoEncontradoForm, ReclamoForm
from .mixins import OrganizacionRequeridaMixin
from .models import (
    EtiquetaObjeto,
    ObjetoEncontrado,
    Reclamo,
    SolicitudEnvioPago,
)
from .pagos import (
    confirmar_pago_entrega,
    consultar_checkout_pagado,
    construir_y_validar_evento_webhook,
    crear_sesion_checkout_envio,
    mensaje_error_checkout,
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
        vencidos = qs.filter(
            estado__in=[ObjetoEncontrado.Estado.RECIBIDO, ObjetoEncontrado.Estado.EN_REVISION],
            fecha_hallazgo__lte=timezone.now() - timedelta(days=60),
        ).prefetch_related(None)
        for obj in vencidos:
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
            qs = qs.filter(etiquetas__id=int(etiqueta)) if etiqueta.isdecimal() and len(etiqueta) <= 18 else qs.none()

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

    def get_context_data(self, **kwargs):
        from django.conf import settings

        context = super().get_context_data(**kwargs)
        context["precio_envio"] = calcular_tarifa_envio(self.object)
        context["precio_recoleccion"] = settings.RECOLECCION_MXN
        return context

    def get_queryset(self):
        reclamos = Reclamo.objects.select_related("solicitante", "solicitud_envio_pago")
        if not self.tiene_rol(self.roles_gestion):
            visibles = Q(solicitante=self.request.user)
            if self.tiene_rol(self.roles_registro):
                visibles |= Q(estado=Reclamo.Estado.APROBADO)
            reclamos = reclamos.filter(visibles)
        return (
            ObjetoEncontrado.objects.filter(organizacion=self.organizacion)
            .select_related("organizacion", "registrado_por")
            .prefetch_related(
                "etiquetas", "historial__cambiado_por",
                Prefetch("reclamos", queryset=reclamos, to_attr="reclamos_visibles"),
            )
        )

    def get_object(self, queryset=None):
        objeto = super().get_object(queryset)
        objeto.sync_vencimiento_donacion(
            usuario=self.request.user if self.request.user.is_authenticated else None
        )
        if self.request.GET.get("pago") == "verificando":
            for reclamo in objeto.reclamos_visibles:
                if reclamo.solicitante_id != self.request.user.pk:
                    continue
                pago = getattr(reclamo, "solicitud_envio_pago", None)
                if (
                    pago and pago.estado == SolicitudEnvioPago.EstadoPago.PENDIENTE
                    and pago.stripe_session_id
                ):
                    self._verificar_pago(pago)
                    break
        return objeto

    def _verificar_pago(self, pago):
        sesion_id = pago.stripe_session_id
        try:
            datos = consultar_checkout_pagado(sesion_id)
            if datos and confirmar_pago_entrega(datos):
                pago.refresh_from_db()
                transaction.on_commit(lambda: enviar_comprobante_confirmado(sesion_id), robust=True)
                messages.success(self.request, "Pago de prueba confirmado. Tu comprobante ya está disponible.")
        except ValidationError as exc:
            messages.error(self.request, exc.messages[0])
        except stripe.StripeError as exc:
            messages.error(self.request, mensaje_error_checkout(exc, operacion="confirmar el pago"))


class FotoObjetoView(OrganizacionRequeridaMixin, View):
    def get(self, request, slug, uuid, tamano):
        objeto = get_object_or_404(ObjetoEncontrado, organizacion=self.organizacion, uuid=uuid)
        foto = (objeto.miniatura or objeto.foto) if tamano == "miniatura" else objeto.foto
        if not foto or tamano not in {"miniatura", "original"}:
            raise Http404
        try:
            respuesta = FileResponse(foto.open("rb"))
        except FileNotFoundError as exc:
            raise Http404 from exc
        respuesta["Cache-Control"] = "private, no-store"
        return respuesta


class CrearReclamoView(OrganizacionRequeridaMixin, View):
    def post(self, request, slug, uuid):
        objeto = get_object_or_404(
            ObjetoEncontrado,
            organizacion=self.organizacion,
            uuid=uuid,
        )
        formulario = ReclamoForm(request.POST, request.FILES)
        if not formulario.is_valid():
            for errores in formulario.errors.values():
                for error in errores:
                    messages.error(request, error)
            return redirect("objetos:detalle", slug=slug, uuid=uuid)
        try:
            crear_reclamo(objeto=objeto, solicitante=request.user, **formulario.cleaned_data)
            messages.success(request, "Tu reclamo fue registrado correctamente.")
        except ValidationError as exc:
            messages.error(request, "; ".join(exc.messages))
        return redirect(
            "objetos:detalle", slug=self.organizacion.slug, uuid=objeto.uuid
        )


class AprobarReclamoView(OrganizacionRequeridaMixin, View):
    roles_permitidos = OrganizacionRequeridaMixin.roles_gestion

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
        try:
            registrar_entrega(
                reclamo=reclamo,
                entregado_por=request.user,
                referencia_pago=request.POST.get("referencia_pago", ""),
            )
            messages.success(request, "Entrega registrada.")
        except ValidationError as exc:
            messages.error(request, "; ".join(exc.messages))
        return redirect(
            "objetos:detalle", slug=self.organizacion.slug, uuid=objeto.uuid
        )


@method_decorator(csrf_exempt, name="dispatch")
class WebhookStripeView(View):
    def post(self, request):
        sig_header = request.META.get("HTTP_STRIPE_SIGNATURE", "")
        try:
            evento = construir_y_validar_evento_webhook(request.body, sig_header)
        except (ValueError, stripe.SignatureVerificationError):
            return HttpResponseBadRequest("Firma o payload de webhook inválido.")

        procesar_evento_stripe(evento)
        if not evento.get("livemode") and evento.get("type") in {
            "checkout.session.completed", "checkout.session.async_payment_succeeded",
        }:
            datos = evento["data"]["object"]
            if datos.get("payment_status") == "paid" and datos.get("id"):
                enviar_comprobante_confirmado(datos["id"])
        return HttpResponse(status=200)


class PanelOrganizacionView(OrganizacionRequeridaMixin, TemplateView):
    template_name = "objetos/panel.html"
    roles_permitidos = OrganizacionRequeridaMixin.roles_gestion

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        resumen = obtener_resumen_organizacion(self.organizacion.id)
        context["resumen_general"] = resumen["resumen_general"]
        context["por_categoria"] = resumen["por_categoria"]
        context["por_mes"] = resumen["por_mes"]
        context["maximo_mensual"] = max((fila["total"] for fila in resumen["por_mes"][:6]), default=1)
        return context


class CrearObjetoOrganizacionView(OrganizacionRequeridaMixin, CreateView):
    model = ObjetoEncontrado
    form_class = ObjetoEncontradoForm
    template_name = "objetos/crear.html"
    roles_permitidos = (Membresia.Rol.PERSONAL, Membresia.Rol.ENCARGADO)

    @transaction.atomic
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


class AdjuntoReclamoView(OrganizacionRequeridaMixin, View):
    def get(self, request, slug, uuid, reclamo_uuid, tipo):
        reclamo = get_object_or_404(
            Reclamo, objeto__organizacion=self.organizacion, objeto__uuid=uuid, uuid=reclamo_uuid
        )
        if reclamo.solicitante_id != request.user.pk and not self.tiene_rol(self.roles_gestion):
            raise Http404
        adjunto = {"evidencia": reclamo.evidencia, "identificacion": reclamo.identificacion}.get(tipo)
        if not adjunto:
            raise Http404
        try:
            respuesta = FileResponse(adjunto.open("rb"), as_attachment=True, content_type="application/octet-stream")
        except FileNotFoundError as exc:
            raise Http404 from exc
        respuesta["Cache-Control"] = "private, no-store"
        return respuesta


class PagarEnvioView(OrganizacionRequeridaMixin, View):
    def post(self, request, slug, uuid, reclamo_uuid):
        reclamo = get_object_or_404(
            Reclamo, objeto__organizacion=self.organizacion, objeto__uuid=uuid,
            uuid=reclamo_uuid, solicitante=request.user,
        )
        url = reverse("objetos:detalle", kwargs={"slug": slug, "uuid": uuid})
        try:
            _, sesion = crear_sesion_checkout_envio(
                reclamo=reclamo,
                direccion_envio=request.POST.get("direccion_envio", ""),
                success_url=request.build_absolute_uri(f"{url}?pago=verificando"),
                cancel_url=request.build_absolute_uri(url),
                modalidad=request.POST.get("modalidad", SolicitudEnvioPago.Modalidad.ENVIO),
            )
            return redirect(sesion["url"])
        except ValidationError as exc:
            messages.error(request, exc.messages[0])
        except stripe.StripeError as exc:
            messages.error(request, mensaje_error_checkout(exc))
        return redirect(url)


class ComprobantePagoView(OrganizacionRequeridaMixin, View):
    def get(self, request, slug, uuid, reclamo_uuid):
        pago = get_object_or_404(
            SolicitudEnvioPago.objects.select_related("reclamo__solicitante", "reclamo__objeto__organizacion"),
            reclamo__objeto__organizacion=self.organizacion, reclamo__objeto__uuid=uuid,
            reclamo__uuid=reclamo_uuid, reclamo__solicitante=request.user,
            estado=SolicitudEnvioPago.EstadoPago.PAGADO, pagado_en__isnull=False,
        )
        if not pago.stripe_payment_intent_id:
            raise Http404
        respuesta = FileResponse(
            BytesIO(generar_comprobante(pago)), as_attachment=True,
            filename=f"obfinder-{reclamo_uuid}.pdf", content_type="application/pdf",
        )
        respuesta["Cache-Control"] = "private, no-store"
        return respuesta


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
