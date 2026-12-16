import stripe
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction

from objetos.pagos import configurar_stripe_pruebas
from .models import Organizacion


@transaction.atomic
def crear_checkout_mensual(organizacion_id, correo, url):
    org = Organizacion.objects.select_for_update().get(pk=organizacion_id)
    if org.plan_contratado:
        raise ValidationError("Esta organización ya tiene un plan registrado en Stripe.")
    precio_id = settings.STRIPE_PRECIO_MENSUAL_ID
    if not precio_id.startswith("price_"):
        raise ValidationError("El plan mensual de prueba requiere configurar su precio en Stripe.")
    configurar_stripe_pruebas()
    if org.stripe_plan_checkout_id:
        sesion = stripe.checkout.Session.retrieve(org.stripe_plan_checkout_id)
        if sesion["status"] == "open":
            return sesion["url"]
        if sesion["status"] == "complete" and not org.stripe_plan_id:
            raise ValidationError("El pago se está verificando. Actualiza esta página en un momento.")

    precio = stripe.Price.retrieve(precio_id)
    recurrente = precio.get("recurring") or {}
    if not precio.get("active") or recurrente.get("interval") != "month" or recurrente.get("interval_count") != 1:
        raise ValidationError("Configura un precio activo con un intervalo de un mes.")
    sesion = stripe.checkout.Session.create(
        mode="subscription",
        payment_method_types=["card"],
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
        org = Organizacion.objects.select_for_update().filter(
            stripe_plan_checkout_id=datos["id"]
        ).first()
        plan_id = datos.get("subscription")
    elif tipo in {"customer.subscription.updated", "customer.subscription.deleted"}:
        plan_id = datos["id"]
        org = Organizacion.objects.select_for_update().filter(stripe_plan_id=plan_id).first()
    else:
        return

    if org and plan_id:
        configurar_stripe_pruebas()
        plan = stripe.Subscription.retrieve(plan_id)
        org.stripe_plan_id = plan_id
        org.stripe_plan_estado = plan["status"]
        org.save(update_fields=["stripe_plan_id", "stripe_plan_estado"])
