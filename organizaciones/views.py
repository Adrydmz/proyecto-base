from uuid import uuid4

import stripe
from allauth.account.models import EmailAddress
from django import forms
from django.db import transaction
from django.db.models import Q
from django.http import FileResponse, Http404
from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin, PermissionRequiredMixin
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.mail import EmailMultiAlternatives
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils.text import slugify
from django.utils import timezone
from django.views.generic import CreateView, ListView, UpdateView, View

from objetos.pagos import consultar_checkout_pagado, mensaje_error_checkout
from .aprobaciones import PERMISO_APROBAR_ORGANIZACION, aprobar_solicitudes
from .forms import EditarOrganizacionForm
from .models import (
    InvitacionOrganizacion,
    Membresia,
    Organizacion,
    SolicitudSuscripcion,
)
from .pagos import confirmar_pago_plan, crear_checkout_mensual, precio_mensual_configurado


class ListaOrganizacionesView(ListView):
    template_name = "organizaciones/lista.html"
    context_object_name = "organizaciones"
    solo_objetos = False

    def get_queryset(self):
        user = self.request.user
        self.roles = {}
        operativas = Organizacion.operativas()
        if user.is_authenticated and not user.is_superuser:
            self.roles = dict(Membresia.objects.filter(
                usuario=user, activa=True
            ).values_list("organizacion_id", "rol"))
        if self.solo_objetos:
            return operativas if user.is_superuser else operativas.filter(pk__in=self.roles)
        if user.is_superuser:
            return Organizacion.objects.select_related("creada_por")
        if user.is_authenticated:
            visibles = Q(pk__in=operativas) | Q(creada_por=user) | Q(pk__in=self.roles)
            if user.has_perm(PERMISO_APROBAR_ORGANIZACION):
                return Organizacion.objects.filter(visibles | Q(aprobada=False)).select_related("creada_por")
            return Organizacion.objects.filter(visibles)
        return operativas

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["solo_objetos"] = self.solo_objetos
        context["miembro_ids"] = self.roles.keys()
        context["encargadas_ids"] = {
            pk for pk, rol in self.roles.items() if rol == Membresia.Rol.ENCARGADO
        }
        return context


class CatalogosView(LoginRequiredMixin, ListaOrganizacionesView):
    solo_objetos = True

    def get(self, request, *args, **kwargs):
        self.object_list = list(self.get_queryset())
        if len(self.object_list) == 1:
            return redirect("objetos:lista", slug=self.object_list[0].slug)
        return self.render_to_response(self.get_context_data())


class CrearOrganizacionView(LoginRequiredMixin, CreateView):
    model = Organizacion
    fields = ["nombre", "tipo", "descripcion"]
    template_name = "organizaciones/crear.html"

    @transaction.atomic
    def form_valid(self, form):
        org = form.save(commit=False)
        base_slug = slugify(org.nombre) or "organizacion"
        org.slug = f"{base_slug}-{uuid4().hex[:16]}"
        org.creada_por = self.request.user
        org.requiere_plan = True
        org.save()
        messages.success(self.request, "Recibimos tu solicitud. Podrás revisar el plan cuando la plataforma la apruebe.")
        return redirect("organizaciones:miembros", slug=org.slug)


class AprobarOrganizacionView(LoginRequiredMixin, PermissionRequiredMixin, View):
    permission_required = PERMISO_APROBAR_ORGANIZACION

    def post(self, request, slug):
        org = get_object_or_404(Organizacion, slug=slug)
        if aprobar_solicitudes(Organizacion.objects.filter(pk=org.pk), request):
            messages.success(request, "Solicitud aprobada. El titular ya puede abrir el Checkout del plan.")
        else:
            messages.info(request, "Esta solicitud ya está aprobada.")
        return redirect("organizaciones:lista")


class InvitarMiembroView(LoginRequiredMixin, View):
    def post(self, request, slug):
        organizacion = get_object_or_404(Organizacion.operativas(), slug=slug)
        _requerir_encargado(request.user, organizacion)
        formulario = forms.EmailField()
        try:
            correo = formulario.clean(request.POST.get("correo", "")).lower()
        except ValidationError:
            messages.error(request, "Introduce un correo válido.")
            return redirect("organizaciones:miembros", slug=slug)
        rol = request.POST.get("rol", Membresia.Rol.USUARIO)
        if rol not in dict(Membresia.Rol.choices):
            raise PermissionDenied

        invitacion = InvitacionOrganizacion.objects.create(
            organizacion=organizacion,
            correo=correo,
            rol=rol,
            invitada_por=request.user,
        )

        url_aceptar = request.build_absolute_uri(
            reverse(
                "organizaciones:aceptar_invitacion", kwargs={"token": invitacion.token}
            )
        )
        contexto = {
            "organizacion": organizacion,
            "rol": invitacion.get_rol_display(),
            "url_aceptar": url_aceptar,
        }
        cuerpo_texto = render_to_string(
            "organizaciones/correo_invitacion.txt", contexto
        )
        cuerpo_html = render_to_string(
            "organizaciones/correo_invitacion.html", contexto
        )

        mensaje = EmailMultiAlternatives(
            subject=f"Invitación a {organizacion.nombre}",
            body=cuerpo_texto,
            to=[correo],
        )
        mensaje.attach_alternative(cuerpo_html, "text/html")
        mensaje.send()

        messages.success(request, f"Invitación enviada a {correo}.")
        return redirect("organizaciones:miembros", slug=organizacion.slug)


class AceptarInvitacionView(LoginRequiredMixin, View):
    def get(self, request, token):
        invitacion = get_object_or_404(InvitacionOrganizacion, token=token, organizacion__in=Organizacion.operativas())
        return render(request, "organizaciones/aceptar.html", {"invitacion": invitacion})

    @transaction.atomic
    def post(self, request, token):
        pendiente = get_object_or_404(InvitacionOrganizacion, token=token)
        org = get_object_or_404(
            Organizacion.operativas().select_for_update(), pk=pendiente.organizacion_id
        )
        invitacion = get_object_or_404(
            InvitacionOrganizacion.objects.select_for_update(),
            token=token, organizacion=org,
        )
        if not EmailAddress.objects.filter(
            user=request.user, verified=True, email__iexact=invitacion.correo
        ).exists():
            raise PermissionDenied("Debes verificar el correo al que se envió esta invitación.")
        if not invitacion.usada:
            actual = _membresia_activa(request.user, org)
            if invitacion.rol == Membresia.Rol.USUARIO and not (
                actual and actual.rol == Membresia.Rol.USUARIO
            ) and not _hay_cupo(org):
                messages.error(request, "La organización alcanzó el cupo de miembros.")
                return redirect("organizaciones:miembros", slug=org.slug)
            if not actual:
                Membresia.objects.update_or_create(
                    organizacion=invitacion.organizacion,
                    usuario=request.user,
                    defaults={"rol": invitacion.rol, "activa": True},
                )
            invitacion.marcar_usada()
            messages.success(request, f"Te uniste a {invitacion.organizacion.nombre}.")
        else:
            messages.info(request, "Esta invitación ya se utilizó.")
        return redirect("organizaciones:miembros", slug=invitacion.organizacion.slug)


def _membresia_activa(user, organizacion):
    if not user.is_authenticated:
        return None
    return Membresia.objects.filter(organizacion=organizacion, usuario=user, activa=True).first()


def _hay_cupo(organizacion):
    activos = organizacion.membresias.filter(activa=True, rol=Membresia.Rol.USUARIO).count()
    return activos < organizacion.cupo_suscripciones


def _requerir_encargado(user, organizacion):
    if user.is_superuser:
        return
    membresia = _membresia_activa(user, organizacion)
    if membresia is None:
        raise Http404
    if not organizacion.operativa or membresia.rol != Membresia.Rol.ENCARGADO:
        raise PermissionDenied("Solo los líderes de la organización pueden realizar esta acción.")


class EditarOrganizacionView(LoginRequiredMixin, UpdateView):
    model = Organizacion
    form_class = EditarOrganizacionForm
    template_name = "organizaciones/editar.html"
    slug_url_kwarg = "slug"
    slug_field = "slug"

    def puede_subir_icono(self, organizacion):
        return organizacion.operativa and organizacion.membresias.filter(
            usuario=self.request.user, activa=True, rol=Membresia.Rol.ENCARGADO
        ).exists()

    def get_form(self, form_class=None):
        form = super().get_form(form_class)
        if not self.puede_subir_icono(self.object):
            if "icono" in self.request.FILES:
                raise PermissionDenied("El líder de la organización gestiona el icono.")
            form.fields.pop("icono")
        return form

    def get_object(self, queryset=None):
        org = super().get_object(queryset)
        _requerir_encargado(self.request.user, org)
        return org

    def get_success_url(self):
        messages.success(self.request, "Organización actualizada.")
        return reverse("organizaciones:lista")

    @transaction.atomic
    def form_valid(self, form):
        actual = Organizacion.objects.select_for_update().get(pk=form.instance.pk)
        if "icono" in form.changed_data:
            if not self.puede_subir_icono(actual):
                raise PermissionDenied("El líder de la organización gestiona el icono.")
            if actual.icono:
                storage, nombre = actual.icono.storage, actual.icono.name
                transaction.on_commit(lambda: storage.delete(nombre), robust=True)
        else:
            form.instance.icono = actual.icono.name
        return super().form_valid(form)


class IconoOrganizacionView(View):
    def get(self, request, slug):
        org = get_object_or_404(Organizacion.operativas().only("icono"), slug=slug)
        if not org.icono:
            raise Http404
        try:
            response = FileResponse(org.icono.open("rb"), content_type="image/webp")
        except FileNotFoundError as exc:
            raise Http404 from exc
        response["Cache-Control"] = "public, max-age=300"
        return response


class GestionarMiembrosView(LoginRequiredMixin, View):
    def get(self, request, slug):
        org = get_object_or_404(Organizacion.objects.select_related("creada_por"), slug=slug)
        propietario = org.creada_por_id == request.user.pk
        puede_pagar = propietario or request.user.is_superuser
        if (
            request.GET.get("pago") == "verificando" and puede_pagar and org.aprobada
            and org.stripe_plan_checkout_id and not org.stripe_plan_id
        ):
            self._verificar_pago(request, org)
        membresia = _membresia_activa(request.user, org)
        puede_aprobar = request.user.has_perm(PERMISO_APROBAR_ORGANIZACION)
        puede_revisar = puede_aprobar and not org.aprobada
        gestor = org.operativa and (
            request.user.is_superuser or (membresia and membresia.rol == Membresia.Rol.ENCARGADO)
        )
        if not org.operativa and not (propietario or membresia or request.user.is_superuser or puede_revisar):
            raise Http404
        solicitudes = org.solicitudes_suscripcion.select_related("usuario")
        return render(request, "organizaciones/miembros.html", {
            "organizacion": org,
            "membresia_actual": membresia,
            "es_encargado": gestor,
            "puede_pagar_plan": puede_pagar,
            "puede_ver_solicitante": propietario or puede_aprobar,
            "puede_aprobar": puede_revisar,
            "precio_mensual_configurado": bool(precio_mensual_configurado()),
            "solicitud_propia": solicitudes.filter(usuario=request.user).first(),
            "solicitudes": solicitudes.filter(estado=SolicitudSuscripcion.Estado.PENDIENTE) if gestor else (),
            "membresias": org.membresias.filter(activa=True).select_related("usuario") if gestor else (),
            "roles": Membresia.Rol.choices,
        })

    def _verificar_pago(self, request, org):
        try:
            datos = consultar_checkout_pagado(org.stripe_plan_checkout_id)
            if datos and confirmar_pago_plan(datos):
                org.refresh_from_db()
                messages.success(request, "Pago de prueba confirmado. Tu organización ya está activa.")
        except ValidationError as exc:
            messages.error(request, exc.messages[0])
        except stripe.StripeError as exc:
            messages.error(request, mensaje_error_checkout(
                exc, flujo="plan mensual", operacion="confirmar el pago",
            ))


class SolicitarSuscripcionView(LoginRequiredMixin, View):
    @transaction.atomic
    def post(self, request, slug):
        org = get_object_or_404(Organizacion.operativas().select_for_update(), slug=slug)
        if _membresia_activa(request.user, org) is None:
            nota = request.POST.get("nota", "").strip()
            if len(nota) > 200:
                messages.error(request, "La nota puede tener hasta 200 caracteres.")
            elif not org.solicitudes_suscripcion.filter(
                usuario=request.user, estado=SolicitudSuscripcion.Estado.PENDIENTE
            ).exists():
                org.solicitudes_suscripcion.create(usuario=request.user, nota=nota)
                messages.success(request, "Tu solicitud de membresía está pendiente de revisión.")
        return redirect("organizaciones:miembros", slug=slug)


class ResolverMembresiaView(LoginRequiredMixin, View):
    @transaction.atomic
    def post(self, request, slug, solicitud_id):
        org = get_object_or_404(Organizacion.operativas().select_for_update(), slug=slug)
        _requerir_encargado(request.user, org)
        solicitud = get_object_or_404(org.solicitudes_suscripcion, pk=solicitud_id)
        accion = request.POST.get("accion")
        if accion not in {"aceptar", "rechazar"}:
            raise PermissionDenied
        if solicitud.estado != SolicitudSuscripcion.Estado.PENDIENTE:
            messages.info(request, "Esta solicitud ya se resolvió.")
            return redirect("organizaciones:miembros", slug=slug)
        if accion == "aceptar":
            if _membresia_activa(solicitud.usuario, org) is None and not _hay_cupo(org):
                messages.error(request, "La organización alcanzó el cupo de miembros.")
                return redirect("organizaciones:miembros", slug=slug)
            membresia, _ = org.membresias.get_or_create(usuario=solicitud.usuario)
            if not membresia.activa:
                membresia.activa = True
                membresia.rol = Membresia.Rol.USUARIO
                membresia.save(update_fields=["activa", "rol"])
            solicitud.estado = SolicitudSuscripcion.Estado.APROBADA
        else:
            solicitud.estado = SolicitudSuscripcion.Estado.RECHAZADA
        solicitud.resuelta_por = request.user
        solicitud.resuelta_en = timezone.now()
        solicitud.save(update_fields=["estado", "resuelta_por", "resuelta_en"])
        messages.success(request, f"Solicitud {solicitud.get_estado_display().lower()}.")
        return redirect("organizaciones:miembros", slug=slug)


class PagarPlanView(LoginRequiredMixin, View):
    def post(self, request, slug):
        org = get_object_or_404(Organizacion, slug=slug, aprobada=True)
        if org.creada_por_id != request.user.pk and not request.user.is_superuser:
            _requerir_encargado(request.user, org)
            raise PermissionDenied("El titular de la organización gestiona el cobro del plan.")
        url = request.build_absolute_uri(reverse("organizaciones:miembros", kwargs={"slug": slug}))
        try:
            return redirect(crear_checkout_mensual(org.pk, request.user.email, url))
        except ValidationError as exc:
            messages.error(request, exc.messages[0])
        except stripe.StripeError as exc:
            messages.error(request, mensaje_error_checkout(exc, flujo="plan mensual"))
        return redirect("organizaciones:miembros", slug=slug)


class CambiarRolMiembroView(LoginRequiredMixin, View):
    @transaction.atomic
    def post(self, request, slug, membresia_id):
        org = get_object_or_404(Organizacion.operativas().select_for_update(), slug=slug)
        _requerir_encargado(request.user, org)
        miembro = get_object_or_404(org.membresias, pk=membresia_id, activa=True)
        nuevo_rol = request.POST.get("rol")
        if miembro.usuario_id in {request.user.pk, org.creada_por_id}:
            raise PermissionDenied("El rol del titular y el propio se gestionan por separado.")
        if nuevo_rol not in Membresia.Rol.values:
            raise PermissionDenied
        if nuevo_rol == Membresia.Rol.USUARIO and miembro.rol != nuevo_rol and not _hay_cupo(org):
            messages.error(request, "La organización alcanzó el cupo de miembros con rol Usuario.")
        else:
            miembro.rol = nuevo_rol
            miembro.save(update_fields=["rol"])
            messages.success(request, "Rol actualizado.")
        return redirect("organizaciones:miembros", slug=slug)


class AsignarSuscripcionView(LoginRequiredMixin, View):
    @transaction.atomic
    def post(self, request, slug, membresia_id):
        organizacion = get_object_or_404(Organizacion.objects.select_for_update(), slug=slug)
        _requerir_encargado(request.user, organizacion)

        membresia = get_object_or_404(
            Membresia, pk=membresia_id, organizacion=organizacion
        )
        accion = request.POST.get("accion", "otorgar")
        if accion not in {"otorgar", "revocar"}:
            raise PermissionDenied

        if accion == "revocar":
            membresia.tiene_suscripcion = False
            membresia.suscripcion_asignada_en = None
            membresia.save(
                update_fields=["tiene_suscripcion", "suscripcion_asignada_en"]
            )
            messages.success(request, f"Suscripción revocada a {membresia.usuario}.")
        else:
            if not membresia.activa:
                membresia.activa = True
            if not membresia.tiene_suscripcion and organizacion.cupo_disponible() <= 0:
                messages.error(
                    request,
                    f"No hay cupo disponible ({organizacion.suscripciones_activas_count()}/{organizacion.cupo_suscripciones} usadas).",
                )
                return redirect("organizaciones:miembros", slug=organizacion.slug)

            membresia.tiene_suscripcion = True
            membresia.suscripcion_asignada_en = timezone.now()
            membresia.save(
                update_fields=["activa", "tiene_suscripcion", "suscripcion_asignada_en"]
            )
            SolicitudSuscripcion.objects.filter(
                organizacion=organizacion,
                usuario=membresia.usuario,
                estado=SolicitudSuscripcion.Estado.PENDIENTE,
            ).update(
                estado=SolicitudSuscripcion.Estado.APROBADA,
                resuelta_en=timezone.now(),
                resuelta_por=request.user,
            )
            messages.success(request, f"Suscripción asignada a {membresia.usuario}.")

        return redirect("organizaciones:miembros", slug=organizacion.slug)


class EliminarOrganizacionView(LoginRequiredMixin, View):
    def get(self, request, slug):
        organizacion = get_object_or_404(Organizacion, slug=slug)
        _requerir_encargado(request.user, organizacion)
        return render(
            request, "organizaciones/eliminar.html", {"organizacion": organizacion}
        )

    @transaction.atomic
    def post(self, request, slug):
        organizacion = get_object_or_404(Organizacion.objects.select_for_update(), slug=slug)
        _requerir_encargado(request.user, organizacion)
        if organizacion.plan_contratado or (
            organizacion.stripe_plan_checkout_id and not organizacion.stripe_plan_id
        ):
            messages.error(request, "Resuelve el plan en Stripe antes de eliminar la organización.")
            return redirect("organizaciones:miembros", slug=slug)
        nombre = organizacion.nombre
        organizacion.delete()
        messages.success(request, f"Organización «{nombre}» eliminada.")
        return redirect("organizaciones:lista")
