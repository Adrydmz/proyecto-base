from django.core.mail import send_mail
from django.db import transaction
from django.urls import reverse
from django.utils import timezone


PERMISO_APROBAR_ORGANIZACION = "organizaciones.aprobar_solicitud_organizacion"


@transaction.atomic
def aprobar_solicitudes(queryset, request):
    pendientes = queryset.filter(aprobada=False).select_related("creada_por").select_for_update(of=("self",))
    total = 0
    for organizacion in pendientes:
        organizacion.aprobada = True
        organizacion.aprobada_en = timezone.now()
        organizacion.aprobada_por = request.user
        organizacion.save(update_fields=["aprobada", "aprobada_en", "aprobada_por"])
        total += 1
        correo = organizacion.creada_por.email
        if organizacion.requiere_plan and correo:
            url = request.build_absolute_uri(
                reverse("organizaciones:miembros", args=[organizacion.slug])
            )
            transaction.on_commit(lambda correo=correo, url=url: send_mail(
                "Tu solicitud de organización fue aprobada",
                f"Revisa el plan mensual de Obfinder y completa el Checkout de prueba para activar el espacio.\n\n{url}",
                None, [correo], fail_silently=True,
            ))
    return total
