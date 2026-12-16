from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404

from organizaciones.models import Membresia, Organizacion


class OrganizacionRequeridaMixin:
    """Resuelve la organización activa por slug y valida membresía/rol."""

    roles_permitidos = (
        None  # None = cualquier miembro activo; tupla/set = roles permitidos
    )

    def dispatch(self, request, *args, **kwargs):
        self.organizacion = get_object_or_404(
            Organizacion,
            slug=kwargs["slug"],
            aprobada=True,
        )
        self.membresia = None

        if request.user.is_authenticated:
            self.membresia = Membresia.objects.filter(
                organizacion=self.organizacion,
                usuario=request.user,
                activa=True,
            ).first()

        if self.roles_permitidos is not None:
            if not request.user.is_authenticated:
                raise PermissionDenied("Debes iniciar sesión.")
            if not request.user.is_superuser:
                if self.membresia is None:
                    raise PermissionDenied("No tienes permiso en esta organización.")
                if self.membresia.rol not in self.roles_permitidos:
                    raise PermissionDenied("Tu rol no permite realizar esta acción.")

        return super().dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.setdefault("organizacion", getattr(self, "organizacion", None))
        context.setdefault("membresia", getattr(self, "membresia", None))
        return context
