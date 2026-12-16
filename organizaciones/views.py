from uuid import uuid4

import stripe
from allauth.account.models import EmailAddress
from django import forms
from django.db import transaction
from django.db.models import Q
from django.http import Http404
from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.mail import EmailMultiAlternatives
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils.text import slugify
from django.utils import timezone
from django.views.generic import CreateView, ListView, UpdateView, View

from .models import (
    InvitacionOrganizacion,
    Membresia,
    Organizacion,
    SolicitudSuscripcion,
)


class ListaOrganizacionesView(ListView):
    template_name = "organizaciones/lista.html"
    context_object_name = "organizaciones"
    solo_objetos = False

    def get_queryset(self):
        user = self.request.user
        self.roles = {}
        organizaciones = Organizacion.objects.all()
        if user.is_authenticated and not user.is_superuser:
            self.roles = dict(Membresia.objects.filter(
                usuario=user, activa=True
            ).values_list("organizacion_id", "rol"))
        if self.solo_objetos:
            if not user.is_superuser:
                organizaciones = organizaciones.filter(pk__in=self.roles)
            return organizaciones.filter(aprobada=True)
        if user.is_superuser:
            return organizaciones
        encargadas = [pk for pk, rol in self.roles.items() if rol == Membresia.Rol.ENCARGADO]
        return organizaciones.filter(Q(aprobada=True) | Q(pk__in=encargadas))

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


class CrearOrganizacionView(LoginRequiredMixin, CreateView):
    model = Organizacion
    fields = ["nombre", "tipo"]
    template_name = "organizaciones/crear.html"

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated and not request.user.has_perm(
            "organizaciones.crear_organizacion_como_lider"
        ):
            raise PermissionDenied("La plataforma debe autorizarte como líder.")
        return super().dispatch(request, *args, **kwargs)

    @transaction.atomic
    def form_valid(self, form):
        org = form.save(commit=False)
        base_slug = slugify(org.nombre) or "organizacion"
        org.slug = f"{base_slug}-{uuid4().hex[:16]}"
        org.creada_por = self.request.user
        org.save()
        Membresia.objects.create(
            organizacion=org, usuario=self.request.user, rol=Membresia.Rol.ENCARGADO
        )
        messages.success(
            self.request, "Organización registrada. La plataforma debe aprobar su publicación."
        )
        return redirect("organizaciones:lista")


class InvitarMiembroView(LoginRequiredMixin, View):
    def post(self, request, slug):
        organizacion = get_object_or_404(Organizacion, slug=slug, aprobada=True)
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
        if rol == Membresia.Rol.ENCARGADO and not request.user.is_superuser:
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
        invitacion = get_object_or_404(InvitacionOrganizacion, token=token, organizacion__aprobada=True)
        return render(request, "organizaciones/aceptar.html", {"invitacion": invitacion})

    @transaction.atomic
    def post(self, request, token):
        pendiente = get_object_or_404(InvitacionOrganizacion, token=token)
        org = get_object_or_404(
            Organizacion.objects.select_for_update(), pk=pendiente.organizacion_id, aprobada=True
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
    if membresia.rol != Membresia.Rol.ENCARGADO:
        raise PermissionDenied("Solo los líderes de la organización pueden realizar esta acción.")


class EditarOrganizacionView(LoginRequiredMixin, UpdateView):
    model = Organizacion
    fields = ["nombre", "tipo", "cupo_suscripciones"]
    template_name = "organizaciones/editar.html"
    slug_url_kwarg = "slug"
    slug_field = "slug"

    def get_form(self, form_class=None):
        form = super().get_form(form_class)
        form.fields["cupo_suscripciones"].label = "Cupo de miembros con rol Usuario"
        return form

    def get_object(self, queryset=None):
        org = super().get_object(queryset)
        _requerir_encargado(self.request.user, org)
        return org

    def get_success_url(self):
        messages.success(self.request, "Organización actualizada.")
        return reverse("organizaciones:lista")


class GestionarMiembrosView(LoginRequiredMixin, View):
    def get(self, request, slug):
        org = get_object_or_404(Organizacion, slug=slug)
        membresia = _membresia_activa(request.user, org)
        gestor = request.user.is_superuser or (membresia and membresia.rol == Membresia.Rol.ENCARGADO)
        if not org.aprobada and not gestor:
            raise Http404
        solicitudes = org.solicitudes_suscripcion.select_related("usuario")
        return render(request, "organizaciones/miembros.html", {
            "organizacion": org,
            "membresia_actual": membresia,
            "es_encargado": gestor,
            "solicitud_propia": solicitudes.filter(usuario=request.user).first(),
            "solicitudes": solicitudes.filter(estado=SolicitudSuscripcion.Estado.PENDIENTE) if gestor else (),
            "membresias": org.membresias.filter(activa=True).select_related("usuario") if gestor else (),
            "roles": Membresia.Rol.choices,
        })


class SolicitarSuscripcionView(LoginRequiredMixin, View):
    @transaction.atomic
    def post(self, request, slug):
        org = get_object_or_404(Organizacion.objects.select_for_update(), slug=slug, aprobada=True)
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
        org = get_object_or_404(Organizacion.objects.select_for_update(), slug=slug, aprobada=True)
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
        from .pagos import crear_checkout_mensual

        org = get_object_or_404(Organizacion, slug=slug, aprobada=True)
        _requerir_encargado(request.user, org)
        url = request.build_absolute_uri(reverse("organizaciones:miembros", kwargs={"slug": slug}))
        try:
            return redirect(crear_checkout_mensual(org.pk, request.user.email, url))
        except ValidationError as exc:
            messages.error(request, exc.messages[0])
        except stripe.StripeError:
            messages.error(request, "Stripe no pudo abrir el pago. Intenta de nuevo.")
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
