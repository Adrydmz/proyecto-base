from decimal import Decimal
import stripe
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from .models import EventoWebhookStripe, ObjetoEncontrado, Reclamo, SolicitudEnvioPago
from .services import calcular_tarifa_envio


def configurar_stripe_pruebas():
    secret_key = getattr(settings, "STRIPE_SECRET_KEY", "") or ""
    if not secret_key.startswith(("sk_test_", "rk_test_")):
        raise ValidationError("Configura una clave de prueba de Stripe para abrir Checkout.")
    stripe.api_key = secret_key


def _descripcion_envio(objeto) -> str:
    partes = []
    if hasattr(objeto, "get_zona_envio_display"):
        partes.append(f"Zona: {objeto.get_zona_envio_display()}")
    if hasattr(objeto, "get_tamano_display"):
        partes.append(f"Tamaño: {objeto.get_tamano_display()}")
    return " · ".join(partes) if partes else f"Objeto #{objeto.pk}"


@transaction.atomic
def crear_sesion_checkout_envio(
    reclamo: Reclamo, direccion_envio: str, success_url: str, cancel_url: str
):
    reclamo = Reclamo.objects.select_for_update().select_related("objeto").get(pk=reclamo.pk)
    if (
        reclamo.estado != Reclamo.Estado.APROBADO
        or reclamo.objeto.estado != ObjetoEncontrado.Estado.RECLAMO_APROBADO
    ):
        raise ValidationError(
            "Solo se puede generar pago de envío para un reclamo aprobado."
        )

    existente = SolicitudEnvioPago.objects.filter(reclamo=reclamo).first()
    if existente and existente.estado == SolicitudEnvioPago.EstadoPago.PAGADO:
        raise ValidationError("El envío para este reclamo ya fue pagado.")

    direccion_limpia = (direccion_envio or "").strip()
    if not direccion_limpia:
        raise ValidationError("Debes indicar una dirección de envío.")
    if len(direccion_limpia) > 255:
        raise ValidationError("La dirección puede tener hasta 255 caracteres.")
    configurar_stripe_pruebas()
    if existente and existente.estado == SolicitudEnvioPago.EstadoPago.PENDIENTE and existente.stripe_session_id:
        sesion = stripe.checkout.Session.retrieve(existente.stripe_session_id)
        if sesion["status"] == "open":
            if direccion_limpia != existente.direccion_envio:
                raise ValidationError("Ya existe un pago iniciado con otra dirección.")
            return existente, sesion
        if sesion["status"] == "complete":
            raise ValidationError("El pago está pendiente de confirmación. Si elegiste OXXO, paga el cupón para completar el envío.")

    tarifa_raw = calcular_tarifa_envio(reclamo.objeto)
    monto_mxn = (
        tarifa_raw if isinstance(tarifa_raw, Decimal) else Decimal(str(tarifa_raw))
    )
    if monto_mxn <= Decimal("0"):
        raise ValidationError("El monto de envío debe ser mayor a cero.")
    monto_centavos = int((monto_mxn * Decimal("100")).quantize(Decimal("1")))

    solicitud, _ = SolicitudEnvioPago.objects.update_or_create(
        reclamo=reclamo,
        defaults={
            "direccion_envio": direccion_limpia,
            "monto_mxn": monto_mxn,
            "estado": SolicitudEnvioPago.EstadoPago.PENDIENTE,
        },
    )

    sesion = stripe.checkout.Session.create(
        mode="payment",
        payment_method_types=["card", "oxxo"],
        line_items=[
            {
                "price_data": {
                    "currency": "mxn",
                    "unit_amount": monto_centavos,
                    "product_data": {
                        "name": f"Envío: {reclamo.objeto.titulo}",
                        "description": _descripcion_envio(reclamo.objeto),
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

    sesion_id = (
        sesion.get("id") if isinstance(sesion, dict) else getattr(sesion, "id", "")
    )
    solicitud.stripe_session_id = sesion_id or ""
    solicitud.save(update_fields=["stripe_session_id"])
    return solicitud, sesion


def construir_y_validar_evento_webhook(payload_bytes: bytes, sig_header: str):
    webhook_secret = getattr(settings, "STRIPE_WEBHOOK_SECRET", "") or ""
    if not webhook_secret:
        raise ValueError("Falta STRIPE_WEBHOOK_SECRET")
    return stripe.Webhook.construct_event(
        payload=payload_bytes,
        sig_header=sig_header,
        secret=webhook_secret,
    )


@transaction.atomic
def procesar_evento_stripe(evento: dict) -> bool:
    """Devuelve True si el evento se procesó ahora; False si ya existía (idempotente)."""
    event_id = evento.get("id") or ""
    tipo = evento.get("type") or ""
    if not event_id or evento.get("livemode"):
        return False

    _, creado = EventoWebhookStripe.objects.get_or_create(
        stripe_event_id=event_id,
        defaults={"tipo_evento": tipo},
    )
    if not creado:
        return False

    data = evento.get("data") or {}
    data_obj = data.get("object") or {}
    from organizaciones.pagos import actualizar_plan_stripe

    actualizar_plan_stripe(tipo, data_obj)
    session_id = data_obj.get("id") or ""
    if not session_id:
        return True
    raw_pi = data_obj.get("payment_intent")
    payment_intent = raw_pi.get("id") if isinstance(raw_pi, dict) else (raw_pi or "")

    if data_obj.get("payment_status") == "paid" and tipo in {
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
