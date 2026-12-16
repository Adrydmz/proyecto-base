from django.contrib import admin
from django.core.mail import send_mail
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from .models import InvitacionOrganizacion, Membresia, Organizacion


class MembresiaInline(admin.TabularInline):
    model = Membresia
    extra = 0


@admin.action(description="Aprobar organizaciones seleccionadas", permissions=["aprobar"])
@transaction.atomic
def aprobar_organizaciones(modeladmin, request, queryset):
    for organizacion in queryset.select_related("creada_por").select_for_update().filter(aprobada=False):
        organizacion.aprobada = True
        organizacion.aprobada_en = timezone.now()
        organizacion.aprobada_por = request.user
        organizacion.save(update_fields=["aprobada", "aprobada_en", "aprobada_por"])
        if organizacion.requiere_plan and organizacion.creada_por.email:
            url = request.build_absolute_uri(
                reverse("organizaciones:miembros", args=[organizacion.slug])
            )
            correo = organizacion.creada_por.email
            transaction.on_commit(lambda correo=correo, url=url: send_mail(
                "Tu solicitud de organización fue aprobada",
                f"Revisa el plan mensual de Obfinder y completa el Checkout de prueba para activar el espacio.\n\n{url}",
                None, [correo], fail_silently=True,
            ))


@admin.register(Organizacion)
class OrganizacionAdmin(admin.ModelAdmin):
    list_display = ["nombre", "tipo", "creada_por", "aprobada", "plan_pagado_hasta", "creada_en"]
    list_filter = ["tipo", "aprobada"]
    search_fields = ["nombre", "slug"]
    prepopulated_fields = {"slug": ("nombre",)}
    inlines = [MembresiaInline]
    actions = [aprobar_organizaciones]
    readonly_fields = (
        "aprobada", "aprobada_en", "aprobada_por", "requiere_plan", "plan_pagado_hasta",
        "stripe_plan_checkout_id", "stripe_plan_id", "stripe_plan_estado",
    )

    def has_aprobar_permission(self, request):
        return request.user.has_perm("organizaciones.aprobar_solicitud_organizacion")


@admin.register(Membresia)
class MembresiaAdmin(admin.ModelAdmin):
    list_display = ["usuario", "organizacion", "rol", "activa", "creada_en"]
    list_filter = ["rol", "activa", "organizacion"]
    search_fields = ["usuario__email", "usuario__username", "organizacion__nombre"]


@admin.register(InvitacionOrganizacion)
class InvitacionOrganizacionAdmin(admin.ModelAdmin):
    list_display = ["correo", "organizacion", "rol", "usada", "creada_en"]
    list_filter = ["rol", "usada", "organizacion"]
    search_fields = ["correo", "organizacion__nombre"]
