from django.core.cache import cache
from django.db.models import Count, Q
from django.db.models.functions import TruncMonth

from .models import ObjetoEncontrado

TTL_RESUMEN_SEGUNDOS = 300  # 5 minutos


def _clave_resumen_org(organizacion_id: int) -> str:
    return f"objetos:resumen:org:{organizacion_id}"


def obtener_resumen_organizacion(organizacion_id: int) -> dict:
    clave = _clave_resumen_org(organizacion_id)
    datos = cache.get(clave)
    if datos is not None:
        return datos

    base_qs = ObjetoEncontrado.objects.filter(organizacion_id=organizacion_id)

    resumen_general = base_qs.aggregate(
        total_recibidos=Count("id"),
        total_entregados=Count(
            "id", filter=Q(estado=ObjetoEncontrado.Estado.ENTREGADO)
        ),
        total_donacion=Count("id", filter=Q(estado=ObjetoEncontrado.Estado.DONACION)),
        total_sin_reclamar=Count(
            "id",
            filter=Q(
                estado__in=[
                    ObjetoEncontrado.Estado.RECIBIDO,
                    ObjetoEncontrado.Estado.EN_REVISION,
                ]
            ),
        ),
    )

    por_categoria = list(
        base_qs.values("categoria")
        .annotate(
            total=Count("id"),
            entregados=Count("id", filter=Q(estado=ObjetoEncontrado.Estado.ENTREGADO)),
            sin_reclamar=Count(
                "id",
                filter=Q(
                    estado__in=[
                        ObjetoEncontrado.Estado.RECIBIDO,
                        ObjetoEncontrado.Estado.EN_REVISION,
                    ]
                ),
            ),
        )
        .order_by("categoria")
    )

    por_mes = list(
        base_qs.annotate(periodo=TruncMonth("fecha_hallazgo"))
        .values("periodo")
        .annotate(
            total=Count("id"),
            entregados=Count("id", filter=Q(estado=ObjetoEncontrado.Estado.ENTREGADO)),
            donacion=Count("id", filter=Q(estado=ObjetoEncontrado.Estado.DONACION)),
        )
        .order_by("-periodo")
    )

    datos = {
        "resumen_general": resumen_general,
        "por_categoria": por_categoria,
        "por_mes": por_mes,
    }
    cache.set(clave, datos, timeout=TTL_RESUMEN_SEGUNDOS)
    return datos


def invalidar_resumen_organizacion(organizacion_id: int) -> None:
    cache.delete(_clave_resumen_org(organizacion_id))
