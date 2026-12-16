from django.contrib import admin
from django.contrib import messages

from .aprobaciones import PERMISO_APROBAR_ORGANIZACION, aprobar_solicitudes
from .models import InvitacionOrganizacion, Membresia, Organizacion


class MembresiaInline(admin.TabularInline):
    model = Membresia
    extra = 0


@admin.action(description="Aprobar organizaciones seleccionadas", permissions=["aprobar"])
def aprobar_organizaciones(modeladmin, request, queryset):
    total = aprobar_solicitudes(queryset, request)
    if total:
        modeladmin.message_user(request, f"Solicitudes aprobadas: {total}.", level=messages.SUCCESS)
    else:
        modeladmin.message_user(request, "La selección no tenía solicitudes pendientes.", level=messages.INFO)


@admin.register(Organizacion)
class OrganizacionAdmin(admin.ModelAdmin):
    change_form_template = "admin/organizaciones/organizacion/change_form.html"
    exclude = ("icono",)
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
        return request.user.has_perm(PERMISO_APROBAR_ORGANIZACION)

    def has_view_permission(self, request, obj=None):
        return super().has_view_permission(request, obj) or self.has_aprobar_permission(request)

    def render_change_form(self, request, context, add=False, change=False, form_url="", obj=None):
        context["puede_aprobar_solicitud"] = bool(
            obj and not obj.aprobada and self.has_aprobar_permission(request)
        )
        return super().render_change_form(request, context, add, change, form_url, obj)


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
