from django.db.models import Q
from django.views.generic import TemplateView

from organizaciones.models import Organizacion


class VistaInicio(TemplateView):
    template_name = "inicio.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        if self.request.user.is_authenticated:
            user = self.request.user
            context["recientes"] = Organizacion.objects.filter(
                Q(creada_por=user) | Q(membresias__usuario=user, membresias__activa=True)
            ).distinct().order_by("-creada_en")[:6]
        return context
