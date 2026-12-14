from django.contrib import admin
from django.utils import timezone

from .models import InvitacionOrganizacion, Membresia, Organizacion


class MembresiaInline(admin.TabularInline):
    model = Membresia
    extra = 0


@admin.action(description="Aprobar organizaciones seleccionadas")
def aprobar_organizaciones(modeladmin, request, queryset):
    queryset.update(
        aprobada=True,
        aprobada_en=timezone.now(),
        aprobada_por=request.user,
    )


@admin.register(Organizacion)
class OrganizacionAdmin(admin.ModelAdmin):
    list_display = ["nombre", "slug", "tipo", "aprobada", "creada_en"]
    list_filter = ["tipo", "aprobada"]
    search_fields = ["nombre", "slug"]
    prepopulated_fields = {"slug": ("nombre",)}
    inlines = [MembresiaInline]
    actions = [aprobar_organizaciones]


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
