from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.urls import reverse

from organizaciones.models import Membresia, Organizacion


class OrganizacionRequeridaMixin:
    """Resuelve la organización activa por slug y valida membresía/rol."""

    roles_permitidos = None
    roles_gestion = (Membresia.Rol.ENCARGADO,)
    roles_registro = (Membresia.Rol.PERSONAL, Membresia.Rol.ENCARGADO)

    def tiene_rol(self, roles):
        return self.request.user.is_superuser or (
            self.membresia is not None and self.membresia.rol in roles
        )

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path(), reverse("account_login"))
        self.organizacion = get_object_or_404(
            Organizacion,
            slug=kwargs["slug"],
            aprobada=True,
        )
        self.membresia = Membresia.objects.filter(
            organizacion=self.organizacion, usuario=request.user, activa=True
        ).first()

        if self.membresia is None and not request.user.is_superuser:
            raise Http404
        if self.roles_permitidos is not None and not self.tiene_rol(self.roles_permitidos):
            raise PermissionDenied("Tu rol no permite realizar esta acción.")

        return super().dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.setdefault("organizacion", getattr(self, "organizacion", None))
        context.setdefault("membresia", getattr(self, "membresia", None))
        context["puede_gestionar"] = self.tiene_rol(self.roles_gestion)
        context["puede_registrar"] = self.tiene_rol(self.roles_registro)
        return context
