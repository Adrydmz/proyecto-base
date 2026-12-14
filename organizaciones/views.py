from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied
from django.core.mail import EmailMultiAlternatives
from django.shortcuts import get_object_or_404, redirect
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils.text import slugify
from django.views.generic import CreateView, FormView, ListView, View

from .models import InvitacionOrganizacion, Membresia, Organizacion


class ListaOrganizacionesView(ListView):
    template_name = "organizaciones/lista.html"
    context_object_name = "organizaciones"

    def get_queryset(self):
        return Organizacion.objects.filter(aprobada=True).order_by("nombre")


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
