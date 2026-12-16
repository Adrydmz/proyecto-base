from decimal import Decimal
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from .models import EntregaObjeto, HistorialEstadoObjeto, ObjetoEncontrado, Reclamo, SolicitudEnvioPago

TARIFAS_ENVIO = {
    (ObjetoEncontrado.Tamano.CHICO, ObjetoEncontrado.ZonaEnvio.LOCAL): Decimal("90.00"),
    (ObjetoEncontrado.Tamano.CHICO, ObjetoEncontrado.ZonaEnvio.REGIONAL): Decimal(
        "140.00"
    ),
    (ObjetoEncontrado.Tamano.CHICO, ObjetoEncontrado.ZonaEnvio.NACIONAL): Decimal(
        "210.00"
    ),
    (ObjetoEncontrado.Tamano.MEDIANO, ObjetoEncontrado.ZonaEnvio.LOCAL): Decimal(
        "130.00"
    ),
    (ObjetoEncontrado.Tamano.MEDIANO, ObjetoEncontrado.ZonaEnvio.REGIONAL): Decimal(
        "190.00"
    ),
    (ObjetoEncontrado.Tamano.MEDIANO, ObjetoEncontrado.ZonaEnvio.NACIONAL): Decimal(
        "280.00"
    ),
    (ObjetoEncontrado.Tamano.GRANDE, ObjetoEncontrado.ZonaEnvio.LOCAL): Decimal(
        "190.00"
    ),
    (ObjetoEncontrado.Tamano.GRANDE, ObjetoEncontrado.ZonaEnvio.REGIONAL): Decimal(
        "270.00"
    ),
    (ObjetoEncontrado.Tamano.GRANDE, ObjetoEncontrado.ZonaEnvio.NACIONAL): Decimal(
        "390.00"
    ),
}

TRANSICIONES_VALIDAS = {
    ObjetoEncontrado.Estado.RECIBIDO: {
        ObjetoEncontrado.Estado.EN_REVISION,
        ObjetoEncontrado.Estado.RECLAMO_APROBADO,
        ObjetoEncontrado.Estado.DONACION,
    },
    ObjetoEncontrado.Estado.EN_REVISION: {
        ObjetoEncontrado.Estado.RECLAMO_APROBADO,
        ObjetoEncontrado.Estado.RECIBIDO,
        ObjetoEncontrado.Estado.DONACION,
    },
    ObjetoEncontrado.Estado.RECLAMO_APROBADO: {
        ObjetoEncontrado.Estado.ENTREGADO,
    },
    ObjetoEncontrado.Estado.ENTREGADO: set(),
    ObjetoEncontrado.Estado.DONACION: set(),
}


def calcular_tarifa_envio(objeto: ObjetoEncontrado) -> Decimal:
    return TARIFAS_ENVIO.get((objeto.tamano, objeto.zona_envio), Decimal("150.00"))


@transaction.atomic
def cambiar_estado_objeto(
    objeto: ObjetoEncontrado,
    nuevo_estado: str,
    usuario,
    comentario: str,
) -> ObjetoEncontrado:
    objeto.sync_vencimiento_donacion(usuario=usuario)
    estado_actual = objeto.estado

    if nuevo_estado == estado_actual:
        return objeto

    if nuevo_estado not in TRANSICIONES_VALIDAS.get(estado_actual, set()):
        raise ValidationError(
            f"Transición no permitida de '{estado_actual}' a '{nuevo_estado}'."
        )

    if not comentario or not comentario.strip():
        raise ValidationError("Debe indicarse un comentario para el historial.")

    objeto.estado = nuevo_estado
    objeto.save(update_fields=["estado"])

    HistorialEstadoObjeto.objects.create(
        objeto=objeto,
        estado_anterior=estado_actual,
        estado_nuevo=nuevo_estado,
        cambiado_por=usuario,
        comentario=comentario.strip(),
    )
    return objeto


@transaction.atomic
def crear_reclamo(
    objeto: ObjetoEncontrado,
    solicitante,
    respuestas_dadas: str,
    identificacion=None,
    evidencia=None,
) -> Reclamo:
    objeto = ObjetoEncontrado.objects.select_for_update().get(pk=objeto.pk)
    objeto.sync_vencimiento_donacion(usuario=solicitante)

    if objeto.estado == ObjetoEncontrado.Estado.DONACION:
        raise ValidationError("El objeto está en donación y ya no acepta reclamos.")

    if objeto.reclamos.filter(estado=Reclamo.Estado.APROBADO).exists():
        raise ValidationError("Este objeto ya cuenta con un reclamo aprobado.")

    intentos_fallidos = objeto.reclamos.filter(
        solicitante=solicitante,
        estado=Reclamo.Estado.RECHAZADO,
    ).count()
    if intentos_fallidos >= 3:
        raise ValidationError(
            "Se alcanzó el límite de 3 intentos fallidos para reclamar este objeto."
        )

    if objeto.es_de_valor and not identificacion:
        raise ValidationError(
            "Los objetos de valor requieren subir una identificación para reclamar."
        )

    if objeto.reclamos.filter(solicitante=solicitante, estado=Reclamo.Estado.PENDIENTE).exists():
        raise ValidationError("Ya tienes un reclamo pendiente para este objeto.")

    reclamo = Reclamo.objects.create(
        objeto=objeto,
        solicitante=solicitante,
        respuestas_dadas=respuestas_dadas.strip(),
        identificacion=identificacion,
        evidencia=evidencia or "",
    )
    if objeto.estado == ObjetoEncontrado.Estado.RECIBIDO:
        cambiar_estado_objeto(
            objeto, ObjetoEncontrado.Estado.EN_REVISION, solicitante, "Reclamo recibido."
        )
    return reclamo


@transaction.atomic
def aprobar_reclamo(
    reclamo: Reclamo, revisor, comentario: str = "Reclamo aprobado."
) -> Reclamo:
    objeto = ObjetoEncontrado.objects.select_for_update().get(pk=reclamo.objeto_id)
    reclamo.refresh_from_db()
    if reclamo.estado != Reclamo.Estado.PENDIENTE:
        raise ValidationError("Solo se puede aprobar un reclamo pendiente.")
    objeto.sync_vencimiento_donacion(usuario=revisor)

    if objeto.estado == ObjetoEncontrado.Estado.DONACION:
        raise ValidationError(
            "No se puede aprobar un reclamo de un objeto en donación."
        )

    if (
        objeto.reclamos.filter(estado=Reclamo.Estado.APROBADO)
        .exclude(pk=reclamo.pk)
        .exists()
    ):
        raise ValidationError("El objeto ya tiene otro reclamo aprobado.")

    reclamo.estado = Reclamo.Estado.APROBADO
    reclamo.revisado_por = revisor
    reclamo.revisado_en = timezone.now()
    reclamo.save(update_fields=["estado", "revisado_por", "revisado_en"])

    cambiar_estado_objeto(
        objeto=objeto,
        nuevo_estado=ObjetoEncontrado.Estado.RECLAMO_APROBADO,
        usuario=revisor,
        comentario=comentario,
    )
    return reclamo


@transaction.atomic
def registrar_entrega(
    reclamo: Reclamo,
    entregado_por,
    referencia_pago: str = "",
) -> EntregaObjeto:
    reclamo = Reclamo.objects.select_for_update().select_related("objeto").get(pk=reclamo.pk)
    if reclamo.estado != Reclamo.Estado.APROBADO:
        raise ValidationError(
            "Solo se puede registrar entrega para un reclamo aprobado."
        )
    if reclamo.objeto.estado != ObjetoEncontrado.Estado.RECLAMO_APROBADO:
        raise ValidationError("El objeto ya no está pendiente de entrega.")

    if reclamo.revisado_por_id and reclamo.revisado_por_id == entregado_por.id:
        raise ValidationError(
            "Quien registra la entrega debe ser una persona distinta de quien aprobó el reclamo."
        )

    pago = SolicitudEnvioPago.objects.filter(
        reclamo=reclamo, estado=SolicitudEnvioPago.EstadoPago.PAGADO,
        stripe_payment_intent_id=referencia_pago.strip(),
    ).exclude(stripe_payment_intent_id="").first()
    if not pago:
        raise ValidationError("El ID del comprobante debe coincidir con el pago confirmado para este reclamo.")
    con_envio = pago.modalidad == SolicitudEnvioPago.Modalidad.ENVIO

    entrega = EntregaObjeto.objects.create(
        objeto=reclamo.objeto,
        reclamo=reclamo,
        entregado_por=entregado_por,
        con_envio=con_envio,
        direccion_envio=pago.direccion_envio if con_envio else "",
        monto_envio_mxn=pago.monto_mxn if con_envio else Decimal("0.00"),
        envio_pagado=con_envio,
    )

    cambiar_estado_objeto(
        objeto=reclamo.objeto,
        nuevo_estado=ObjetoEncontrado.Estado.ENTREGADO,
        usuario=entregado_por,
        comentario="Entrega registrada.",
    )
    return entrega
