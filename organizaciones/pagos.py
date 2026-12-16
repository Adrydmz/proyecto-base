from datetime import datetime, timezone
import re

import stripe
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction

from objetos.pagos import configurar_stripe_pruebas, mensaje_error_checkout
from .models import Membresia, Organizacion


def precio_mensual_configurado():
    precio_id = settings.STRIPE_PRECIO_MENSUAL_ID.strip()
    if re.fullmatch(r"price_[A-Za-z0-9]+", precio_id):
        return precio_id
    return None


@transaction.atomic
def crear_checkout_mensual(organizacion_id, correo, url):
    org = Organizacion.objects.select_for_update().get(pk=organizacion_id)
    if not org.aprobada or org.plan_contratado:
        raise ValidationError("La organización requiere aprobación y solo puede tener un plan de Stripe a la vez.")
    precio_id = precio_mensual_configurado()
    if not precio_id:
        raise ValidationError("Configura STRIPE_PRECIO_MENSUAL_ID con el ID de un precio mensual de prueba de Stripe.")
    configurar_stripe_pruebas()
    if org.stripe_plan_checkout_id:
        sesion = stripe.checkout.Session.retrieve(org.stripe_plan_checkout_id)
        if sesion["status"] == "open":
            return sesion["url"]
        if sesion["status"] == "complete" and not org.stripe_plan_id:
            raise ValidationError("El pago se está verificando. Actualiza esta página en un momento.")

    try:
        precio = stripe.Price.retrieve(precio_id)
    except stripe.StripeError as exc:
        raise ValidationError(mensaje_error_checkout(
            exc, flujo="plan mensual", recurso_faltante="el precio mensual de STRIPE_PRECIO_MENSUAL_ID",
        )) from exc
    if not isinstance(precio, dict):
        precio = precio.to_dict()
    recurrente = precio.get("recurring") or {}
    if (
        not precio.get("active") or precio.get("livemode") or recurrente.get("interval") != "month"
        or recurrente.get("interval_count") != 1 or not precio.get("unit_amount")
    ):
        raise ValidationError("El precio configurado debe estar activo en el entorno de prueba y cobrarse cada mes.")
    sesion = stripe.checkout.Session.create(
        mode="subscription",
        allowed_payment_method_types=["card"],
        customer_email=correo or None,
        line_items=[{"price": precio_id, "quantity": 1}],
        metadata={"organizacion_id": str(org.pk)},
        success_url=f"{url}?pago=verificando",
        cancel_url=url,
    )
    org.stripe_plan_checkout_id = sesion["id"]
    org.save(update_fields=["stripe_plan_checkout_id"])
    return sesion["url"]


def actualizar_plan_stripe(tipo, datos):
    if tipo == "checkout.session.expired" and datos.get("mode") == "subscription":
        Organizacion.objects.filter(stripe_plan_checkout_id=datos["id"]).update(
            stripe_plan_checkout_id=""
        )
        return
    if tipo == "checkout.session.completed" and datos.get("mode") == "subscription":
        confirmar_pago_plan(datos)
    elif tipo == "invoice.paid" and datos.get("amount_paid", 0) > 0:
        parent = datos.get("parent") or {}
        plan_id = datos.get("subscription") or (parent.get("subscription_details") or {}).get("subscription")
        if not plan_id:
            return
        org = Organizacion.objects.select_for_update().filter(stripe_plan_id=plan_id).first()
        lineas = datos.get("lines", {}).get("data", [])
        fin = max((linea["period"]["end"] for linea in lineas if linea.get("period")), default=0)
        if org and fin:
            _ampliar_vigencia(org, fin)
            org.save(update_fields=["plan_pagado_hasta"])
    elif tipo in {"customer.subscription.updated", "customer.subscription.deleted"}:
        plan_id = datos["id"]
        org = Organizacion.objects.select_for_update().filter(stripe_plan_id=plan_id).first()
        if org:
            configurar_stripe_pruebas()
            plan = stripe.Subscription.retrieve(plan_id)
            org.stripe_plan_estado = plan["status"]
            org.save(update_fields=["stripe_plan_estado"])


@transaction.atomic
def confirmar_pago_plan(datos):
    sesion_id = datos.get("id")
    plan_id = datos.get("subscription")
    if (
        not sesion_id or not plan_id or datos.get("livemode") or datos.get("mode") != "subscription"
        or datos.get("payment_status") != "paid" or not datos.get("amount_total")
    ):
        return False
    org = Organizacion.objects.select_for_update().filter(
        stripe_plan_checkout_id=sesion_id, aprobada=True
    ).first()
    if not org:
        return False
    if org.stripe_plan_id == plan_id and org.plan_pagado_hasta:
        return True
    configurar_stripe_pruebas()
    plan = stripe.Subscription.retrieve(plan_id)
    if not isinstance(plan, dict):
        plan = plan.to_dict()
    items = plan.get("items", {}).get("data", [])
    fin = items[0].get("current_period_end") if items else None
    fin = fin or plan.get("current_period_end")
    if not fin:
        raise ValidationError("Stripe aún no informó el fin del período pagado.")
    org.stripe_plan_id = plan_id
    org.stripe_plan_estado = plan["status"]
    _ampliar_vigencia(org, fin)
    org.save(update_fields=["stripe_plan_id", "stripe_plan_estado", "plan_pagado_hasta"])
    Membresia.objects.update_or_create(
        organizacion=org, usuario_id=org.creada_por_id,
        defaults={"activa": True, "rol": Membresia.Rol.ENCARGADO},
    )
    return True


def _ampliar_vigencia(org, fin):
    fecha = datetime.fromtimestamp(fin, tz=timezone.utc)
    if org.plan_pagado_hasta is None or org.plan_pagado_hasta < fecha:
        org.plan_pagado_hasta = fecha
