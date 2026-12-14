from decimal import Decimal
import stripe
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from .models import EventoWebhookStripe, Reclamo, SolicitudEnvioPago
from .services import calcular_tarifa_envio


def _configurar_stripe():
    if not settings.STRIPE_SECRET_KEY:
        raise ValidationError("Falta configurar STRIPE_SECRET_KEY en el entorno.")
    stripe.api_key = settings.STRIPE_SECRET_KEY


@transaction.atomic
def crear_sesion_checkout_envio(
    reclamo: Reclamo, direccion_envio: str, success_url: str, cancel_url: str
):
    if reclamo.estado != Reclamo.Estado.APROBADO:
        raise ValidationError(
            "Solo se puede generar pago de envío para un reclamo aprobado."
        )

    direccion_limpia = direccion_envio.strip()
    if not direccion_limpia:
        raise ValidationError("Debes indicar una dirección de envío.")

    monto_mxn = calcular_tarifa_envio(reclamo.objeto)
    monto_centavos = int((monto_mxn * Decimal("100")).quantize(Decimal("1")))

    solicitud, _ = SolicitudEnvioPago.objects.update_or_create(
        reclamo=reclamo,
        defaults={
            "direccion_envio": direccion_limpia,
            "monto_mxn": monto_mxn,
            "estado": SolicitudEnvioPago.EstadoPago.PENDIENTE,
        },
    )

    _configurar_stripe()
    sesion = stripe.checkout.Session.create(
        mode="payment",
        payment_method_types=["card", "oxxo"],
        currency="mxn",
        line_items=[
            {
                "price_data": {
                    "currency": "mxn",
                    "unit_amount": monto_centavos,
                    "product_data": {
                        "name": f"Envío: {reclamo.objeto.titulo}",
                        "description": f"Zona: {reclamo.objeto.get_zona_envio_display()} · Tamaño: {reclamo.objeto.get_tamano_display()}",
                    },
                },
                "quantity": 1,
            }
        ],
        metadata={
            "solicitud_envio_id": str(solicitud.pk),
            "reclamo_uuid": str(reclamo.uuid),
        },
        success_url=success_url,
        cancel_url=cancel_url,
    )

    solicitud.stripe_session_id = sesion.id
    solicitud.save(update_fields=["stripe_session_id"])
    return solicitud, sesion


def construir_y_validar_evento_webhook(payload_bytes: bytes, sig_header: str):
    if not settings.STRIPE_WEBHOOK_SECRET:
        raise ValueError("Falta STRIPE_WEBHOOK_SECRET")
    return stripe.Webhook.construct_event(
        payload=payload_bytes,
        sig_header=sig_header,
        secret=settings.STRIPE_WEBHOOK_SECRET,
    )


@transaction.atomic
def procesar_evento_stripe(evento: dict) -> bool:
    """Devuelve True si el evento se procesó ahora; False si ya existía (idempotente)."""
    event_id = evento.get("id", "")
    tipo = evento.get("type", "")
    if not event_id:
        return False

    _, creado = EventoWebhookStripe.objects.get_or_create(
        stripe_event_id=event_id,
        defaults={"tipo_evento": tipo},
    )
    if not creado:
        return False

    data_obj = evento.get("data", {}).get("object", {})
    session_id = data_obj.get("id", "")
    payment_intent = data_obj.get("payment_intent", "")

    if tipo in {
        "checkout.session.completed",
        "checkout.session.async_payment_succeeded",
    }:
        solicitud = (
            SolicitudEnvioPago.objects.select_for_update()
            .filter(stripe_session_id=session_id)
            .first()
        )
        if solicitud and solicitud.estado != SolicitudEnvioPago.EstadoPago.PAGADO:
            solicitud.estado = SolicitudEnvioPago.EstadoPago.PAGADO
            solicitud.stripe_payment_intent_id = (
                payment_intent or solicitud.stripe_payment_intent_id
            )
            solicitud.pagado_en = timezone.now()
            solicitud.save(
                update_fields=["estado", "stripe_payment_intent_id", "pagado_en"]
            )
    elif tipo == "checkout.session.async_payment_failed":
        solicitud = (
            SolicitudEnvioPago.objects.select_for_update()
            .filter(stripe_session_id=session_id)
            .first()
        )
        if solicitud and solicitud.estado == SolicitudEnvioPago.EstadoPago.PENDIENTE:
            solicitud.estado = SolicitudEnvioPago.EstadoPago.FALLIDO
            solicitud.save(update_fields=["estado"])
    elif tipo == "checkout.session.expired":
        solicitud = (
            SolicitudEnvioPago.objects.select_for_update()
            .filter(stripe_session_id=session_id)
            .first()
        )
        if solicitud and solicitud.estado == SolicitudEnvioPago.EstadoPago.PENDIENTE:
            solicitud.estado = SolicitudEnvioPago.EstadoPago.EXPIRADO
            solicitud.save(update_fields=["estado"])

    return True
