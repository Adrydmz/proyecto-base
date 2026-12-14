from django.contrib import admin

from .models import (
    EntregaObjeto,
    EtiquetaObjeto,
    HistorialEstadoObjeto,
    ObjetoEncontrado,
    PreguntaVerificacion,
    Reclamo,
)
from .services import cambiar_estado_objeto


class PreguntaVerificacionInline(admin.TabularInline):
    model = PreguntaVerificacion
    extra = 1


class HistorialEstadoInline(admin.TabularInline):
    model = HistorialEstadoObjeto
    extra = 0
    readonly_fields = [
        "estado_anterior",
        "estado_nuevo",
        "cambiado_por",
        "comentario",
        "cambiado_en",
    ]
    can_delete = False


@admin.action(description="Poner seleccionados en revisión")
def marcar_en_revision(modeladmin, request, queryset):
    for objeto in queryset:
        cambiar_estado_objeto(
            objeto=objeto,
            nuevo_estado=ObjetoEncontrado.Estado.EN_REVISION,
            usuario=request.user,
            comentario="Marcado en revisión desde el administrador.",
        )


@admin.register(ObjetoEncontrado)
class ObjetoEncontradoAdmin(admin.ModelAdmin):
    list_display = [
        "titulo",
        "organizacion",
        "categoria",
        "color",
        "estado",
        "fecha_hallazgo",
    ]
    list_filter = ["organizacion", "categoria", "estado", "tamano", "zona_envio"]
    search_fields = ["titulo", "descripcion", "color", "lugar_hallazgo"]
    inlines = [PreguntaVerificacionInline, HistorialEstadoInline]
    actions = [marcar_en_revision]


@admin.register(Reclamo)
class ReclamoAdmin(admin.ModelAdmin):
    list_display = [
        "uuid",
        "objeto",
        "solicitante",
        "estado",
        "revisado_por",
        "creado_en",
    ]
    list_filter = ["estado", "objeto__organizacion"]
    search_fields = ["solicitante__email", "solicitante__username", "objeto__titulo"]


@admin.register(HistorialEstadoObjeto)
class HistorialEstadoObjetoAdmin(admin.ModelAdmin):
    list_display = [
        "objeto",
        "estado_anterior",
        "estado_nuevo",
        "cambiado_por",
        "cambiado_en",
    ]
    list_filter = ["estado_nuevo", "objeto__organizacion"]
    search_fields = ["objeto__titulo", "comentario"]


@admin.register(EntregaObjeto)
class EntregaObjetoAdmin(admin.ModelAdmin):
    list_display = [
        "objeto",
        "reclamo",
        "entregado_por",
        "con_envio",
        "envio_pagado",
        "entregado_en",
    ]
    list_filter = ["con_envio", "envio_pagado"]
    search_fields = ["objeto__titulo", "direccion_envio"]


admin.site.register(EtiquetaObjeto)
