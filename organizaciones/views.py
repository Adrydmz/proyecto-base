from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied
from django.core.mail import EmailMultiAlternatives
from django.shortcuts import get_object_or_404, redirect
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils.text import slugify
from django.utils import timezone
from django.views.generic import CreateView, FormView, ListView, UpdateView, View

from .models import (
    InvitacionOrganizacion,
    Membresia,
    Organizacion,
    SolicitudSuscripcion,
)


class ListaOrganizacionesView(ListView):
    template_name = "organizaciones/lista.html"
    context_object_name = "organizaciones"

    def get_queryset(self):
        return Organizacion.objects.filter(aprobada=True).order_by("nombre")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        encargadas_ids = set()
        if self.request.user.is_authenticated:
            if self.request.user.is_superuser:
                encargadas_ids = set(self.get_queryset().values_list("id", flat=True))
            else:
                encargadas_ids = set(
                    Membresia.objects.filter(
                        usuario=self.request.user,
                        activa=True,
                        rol=Membresia.Rol.ENCARGADO,
                    ).values_list("organizacion_id", flat=True)
                )
        context["encargadas_ids"] = encargadas_ids
        return context


class CrearOrganizacionView(LoginRequiredMixin, CreateView):
    model = Organizacion
    fields = ["nombre", "tipo"]
    template_name = "organizaciones/crear.html"

    def form_valid(self, form):
        org = form.save(commit=False)
        base_slug = slugify(org.nombre) or "organizacion"
        slug = base_slug
        contador = 1
        while Organizacion.objects.filter(slug=slug).exists():
            contador += 1
            slug = f"{base_slug}-{contador}"
        org.slug = slug
        org.creada_por = self.request.user
        org.aprobada = False
        org.save()

        Membresia.objects.create(
            organizacion=org,
            usuario=self.request.user,
            rol=Membresia.Rol.ENCARGADO,
            activa=True,
        )
        messages.success(
            self.request,
            "Organización registrada. Queda pendiente de aprobación por administración.",
        )
        return redirect("organizaciones:lista")


class InvitarMiembroView(LoginRequiredMixin, View):
    def post(self, request, slug):
        organizacion = get_object_or_404(Organizacion, slug=slug, aprobada=True)
        membresia = Membresia.objects.filter(
            organizacion=organizacion,
            usuario=request.user,
            activa=True,
            rol=Membresia.Rol.ENCARGADO,
        ).first()
        if not membresia and not request.user.is_superuser:
            raise PermissionDenied("Solo el encargado puede invitar miembros.")

        correo = request.POST.get("correo", "").strip().lower()
        rol = request.POST.get("rol", Membresia.Rol.PERSONAL)
        if rol not in dict(Membresia.Rol.choices):
            rol = Membresia.Rol.PERSONAL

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
        return redirect("objetos:lista", slug=organizacion.slug)


class AceptarInvitacionView(LoginRequiredMixin, View):
    def get(self, request, token):
        invitacion = get_object_or_404(InvitacionOrganizacion, token=token)
        if invitacion.usada:
            messages.error(request, "Esta invitación ya fue utilizada.")
            return redirect("organizaciones:lista")

        Membresia.objects.update_or_create(
            organizacion=invitacion.organizacion,
            usuario=request.user,
            defaults={"rol": invitacion.rol, "activa": True},
        )
        invitacion.marcar_usada()
        messages.success(
            request,
            f"Te uniste a {invitacion.organizacion.nombre} como {invitacion.get_rol_display()}.",
        )
        return redirect("objetos:lista", slug=invitacion.organizacion.slug)


def _es_encargado_o_admin(user, organizacion):
    if not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    return Membresia.objects.filter(
        organizacion=organizacion,
        usuario=user,
        activa=True,
        rol=Membresia.Rol.ENCARGADO,
    ).exists()


class EditarOrganizacionView(LoginRequiredMixin, UpdateView):
    model = Organizacion
    fields = ["nombre", "tipo", "cupo_suscripciones"]
    template_name = "organizaciones/editar.html"
    slug_url_kwarg = "slug"
    slug_field = "slug"

    def dispatch(self, request, *args, **kwargs):
        org = self.get_object()
        if not _es_encargado_o_admin(request.user, org):
            raise PermissionDenied(
                "Solo el encargado o un administrador puede editar la organización."
            )
        return super().dispatch(request, *args, **kwargs)

    def get_success_url(self):
        messages.success(self.request, "Organización actualizada.")
        return reverse("organizaciones:lista")


class GestionarMiembrosView(LoginRequiredMixin, View):
    template_name = "organizaciones/miembros.html"

    def get(self, request, slug):
        from django.shortcuts import render

        organizacion = get_object_or_404(Organizacion, slug=slug)
        membresias = (
            Membresia.objects.filter(organizacion=organizacion)
            .select_related("usuario")
            .order_by("usuario__username")
        )
        membresia_actual = membresias.filter(usuario=request.user, activa=True).first()
        es_encargado = _es_encargado_o_admin(request.user, organizacion)
        solicitudes = (
            SolicitudSuscripcion.objects.filter(organizacion=organizacion)
            .select_related("usuario", "resuelta_por")
            .order_by("-creada_en")
        )
        contexto = {
            "organizacion": organizacion,
            "membresias": membresias,
            "membresia_actual": membresia_actual,
            "es_encargado": es_encargado,
            "solicitudes": solicitudes,
            "suscripciones_activas": organizacion.suscripciones_activas_count(),
            "cupo_disponible": organizacion.cupo_disponible(),
            "roles": Membresia.Rol.choices,
        }
        return render(request, self.template_name, contexto)


class SolicitarSuscripcionView(LoginRequiredMixin, View):
    def post(self, request, slug):
        organizacion = get_object_or_404(Organizacion, slug=slug, aprobada=True)
        membresia, _ = Membresia.objects.get_or_create(
            organizacion=organizacion,
            usuario=request.user,
            defaults={"rol": Membresia.Rol.USUARIO, "activa": True},
        )
        if not membresia.activa:
            membresia.activa = True
            membresia.save(update_fields=["activa"])

        if membresia.tiene_suscripcion:
            messages.info(
                request, "Ya cuentas con una suscripción activa en esta organización."
            )
            return redirect("organizaciones:miembros", slug=organizacion.slug)

        nota = request.POST.get("nota", "").strip()
        solicitud, creada = SolicitudSuscripcion.objects.get_or_create(
            organizacion=organizacion,
            usuario=request.user,
            estado=SolicitudSuscripcion.Estado.PENDIENTE,
            defaults={"nota": nota},
        )
        if not creada and nota:
            solicitud.nota = nota
            solicitud.save(update_fields=["nota"])

        messages.success(
            request, "Solicitud de suscripción enviada al encargado de la organización."
        )
        return redirect("organizaciones:miembros", slug=organizacion.slug)


class AsignarSuscripcionView(LoginRequiredMixin, View):
    def post(self, request, slug, membresia_id):
        organizacion = get_object_or_404(Organizacion, slug=slug)
        if not _es_encargado_o_admin(request.user, organizacion):
            raise PermissionDenied(
                "Solo el encargado o un administrador puede asignar suscripciones."
            )

        membresia = get_object_or_404(
            Membresia, pk=membresia_id, organizacion=organizacion
        )
        accion = request.POST.get("accion", "otorgar")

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
        from django.shortcuts import render

        organizacion = get_object_or_404(Organizacion, slug=slug)
        if not _es_encargado_o_admin(request.user, organizacion):
            raise PermissionDenied(
                "Solo el encargado o un administrador puede eliminar la organización."
            )
        return render(
            request, "organizaciones/eliminar.html", {"organizacion": organizacion}
        )

    def post(self, request, slug):
        organizacion = get_object_or_404(Organizacion, slug=slug)
        if not _es_encargado_o_admin(request.user, organizacion):
            raise PermissionDenied(
                "Solo el encargado o un administrador puede eliminar la organización."
            )
        nombre = organizacion.nombre
        organizacion.delete()
        messages.success(request, f"Organización «{nombre}» eliminada.")
        return redirect("organizaciones:lista")
