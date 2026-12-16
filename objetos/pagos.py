import json
import logging
from decimal import Decimal
import stripe
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from .models import EventoWebhookStripe, ObjetoEncontrado, Reclamo, SolicitudEnvioPago
from .services import calcular_tarifa_envio

logger = logging.getLogger(__name__)


def configurar_stripe_pruebas():
    secret_key = getattr(settings, "STRIPE_SECRET_KEY", "") or ""
    if not secret_key.startswith(("sk_test_", "rk_test_")):
        raise ValidationError("Configura una clave de prueba de Stripe para abrir Checkout.")
    stripe.api_key = secret_key


def consultar_checkout_pagado(sesion_id):
    configurar_stripe_pruebas()
    sesion = stripe.checkout.Session.retrieve(sesion_id)
    datos = sesion if isinstance(sesion, dict) else sesion.to_dict()
    if (
        datos.get("id") == sesion_id
        and datos.get("livemode") is False
        and datos.get("status") == "complete"
        and datos.get("payment_status") == "paid"
    ):
        return datos
    return None


def mensaje_error_checkout(exc, *, flujo="entrega", recurso_faltante="la sesión anterior", operacion="abrir Checkout"):
    parametro = getattr(exc, "param", None) or getattr(exc, "invalid_param", None)
    logger.warning(
        "Checkout de %s rechazado por Stripe: tipo=%s estado=%s codigo=%s parametro=%s solicitud=%s",
        flujo, type(exc).__name__, exc.http_status, exc.code,
        parametro, exc.request_id,
    )
    if isinstance(exc, (stripe.AuthenticationError, stripe.PermissionError)):
        return "Stripe rechazó la clave de prueba o sus permisos. Revisa la configuración del servidor."
    if isinstance(exc, stripe.APIConnectionError):
        return "Obfinder no pudo conectarse a Stripe. Inténtalo de nuevo en un momento."
    if exc.code == "resource_missing":
        detalle = f"Stripe no encontró {recurso_faltante}. Verifica que pertenece al mismo entorno de prueba que la clave de Stripe."
        if exc.request_id:
            detalle += f" Referencia: {exc.request_id}."
        return detalle
    return (
        f"Stripe no pudo {operacion}. Referencia del intento: {exc.request_id}."
        if exc.request_id else f"Stripe no pudo {operacion}. Intenta de nuevo o solicita ayuda al administrador."
    )


@transaction.atomic
def crear_sesion_checkout_envio(
    reclamo: Reclamo, direccion_envio: str, success_url: str, cancel_url: str,
    modalidad=SolicitudEnvioPago.Modalidad.ENVIO,
):
    reclamo = Reclamo.objects.select_for_update(of=("self",)).select_related("objeto__organizacion").get(pk=reclamo.pk)
    if (
        reclamo.estado != Reclamo.Estado.APROBADO
        or reclamo.objeto.estado != ObjetoEncontrado.Estado.RECLAMO_APROBADO
    ):
        raise ValidationError("Solo se puede pagar un reclamo aprobado.")

    existente = SolicitudEnvioPago.objects.filter(reclamo=reclamo).first()
    if (
        existente and existente.estado == SolicitudEnvioPago.EstadoPago.PAGADO
        and existente.stripe_payment_intent_id
    ):
        raise ValidationError("Este reclamo ya se pagó.")

    if modalidad not in SolicitudEnvioPago.Modalidad.values:
        raise ValidationError("Elige envío o recolección.")
    recoleccion = modalidad == SolicitudEnvioPago.Modalidad.RECOLECCION
    direccion_limpia = (
        reclamo.objeto.organizacion.punto_recoleccion if recoleccion else direccion_envio
    ).strip()
    if recoleccion and not direccion_limpia:
        raise ValidationError("La organización aún no configuró un punto de recolección.")
    if not direccion_limpia:
        raise ValidationError("Debes indicar una dirección de envío.")
    if len(direccion_limpia) > 255:
        raise ValidationError("La dirección puede tener hasta 255 caracteres.")
    configurar_stripe_pruebas()
    if existente and existente.estado == SolicitudEnvioPago.EstadoPago.PENDIENTE and existente.stripe_session_id:
        sesion = stripe.checkout.Session.retrieve(existente.stripe_session_id)
        if sesion["status"] == "open":
            if (
                direccion_limpia == existente.direccion_envio
                and modalidad == existente.modalidad
                and sesion["payment_method_types"] == ["card"]
            ):
                return existente, sesion
            stripe.checkout.Session.expire(existente.stripe_session_id)
        if sesion["status"] == "complete":
            raise ValidationError("Ya hay un pago pendiente de confirmación para este reclamo.")

    tarifa_raw = settings.RECOLECCION_MXN if recoleccion else calcular_tarifa_envio(reclamo.objeto)
    monto_mxn = (
        tarifa_raw if isinstance(tarifa_raw, Decimal) else Decimal(str(tarifa_raw))
    )
    if monto_mxn <= Decimal("0"):
        raise ValidationError("El importe debe ser mayor a cero.")
    monto_centavos = int((monto_mxn * Decimal("100")).quantize(Decimal("1")))

    solicitud, _ = SolicitudEnvioPago.objects.update_or_create(
        reclamo=reclamo,
        defaults={
            "direccion_envio": direccion_limpia,
            "modalidad": modalidad,
            "monto_mxn": monto_mxn,
            "estado": SolicitudEnvioPago.EstadoPago.PENDIENTE,
            "stripe_payment_intent_id": "",
            "pagado_en": None,
            "comprobante_enviado_en": None,
        },
    )

    sesion = stripe.checkout.Session.create(
        mode="payment",
        allowed_payment_method_types=["card"],
        line_items=[
            {
                "price_data": {
                    "currency": "mxn",
                    "unit_amount": monto_centavos,
                    "product_data": {
                        "name": f"{solicitud.get_modalidad_display()}: {reclamo.objeto.titulo}",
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
        customer_email=reclamo.solicitante.email or None,
    )

    solicitud.stripe_session_id = sesion["id"]
    solicitud.save(update_fields=["stripe_session_id"])
    return solicitud, sesion


def construir_y_validar_evento_webhook(payload_bytes: bytes, sig_header: str):
    webhook_secret = getattr(settings, "STRIPE_WEBHOOK_SECRET", "") or ""
    if not webhook_secret:
        raise ValueError("Falta STRIPE_WEBHOOK_SECRET")
    stripe.Webhook.construct_event(
        payload=payload_bytes,
        sig_header=sig_header,
        secret=webhook_secret,
    )
    return json.loads(payload_bytes)


@transaction.atomic
def confirmar_pago_entrega(datos):
    sesion_id = datos.get("id")
    referencia = datos.get("payment_intent")
    if isinstance(referencia, dict):
        referencia = referencia.get("id")
    if (
        not sesion_id or not isinstance(referencia, str) or not referencia
        or datos.get("mode") == "subscription" or datos.get("livemode")
        or datos.get("payment_status") != "paid" or datos.get("currency") != "mxn"
    ):
        return False
    pago = SolicitudEnvioPago.objects.select_for_update().filter(stripe_session_id=sesion_id).first()
    if not pago or datos.get("amount_total") != int(pago.monto_mxn * 100):
        return False
    if pago.estado == SolicitudEnvioPago.EstadoPago.PAGADO:
        return pago.stripe_payment_intent_id == referencia
    pago.estado = SolicitudEnvioPago.EstadoPago.PAGADO
    pago.stripe_payment_intent_id = referencia
    pago.pagado_en = timezone.now()
    pago.save(update_fields=["estado", "stripe_payment_intent_id", "pagado_en"])
    return True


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
    if tipo in {
        "checkout.session.completed",
        "checkout.session.async_payment_succeeded",
    }:
        confirmar_pago_entrega(data_obj)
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
