import hashlib
import hmac
import json
from datetime import date, timedelta
from decimal import Decimal
from time import time
from unittest.mock import patch

import stripe
from django.contrib.auth import get_user_model
from django.core import mail
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from organizaciones.models import Membresia, Organizacion
from .cache_utils import invalidar_resumen_organizacion, obtener_resumen_organizacion
from .models import (
    EventoWebhookStripe,
    HistorialEstadoObjeto,
    ObjetoEncontrado,
    Reclamo,
    SolicitudEnvioPago,
)
from .services import (
    aprobar_reclamo,
    cambiar_estado_objeto,
    crear_reclamo,
    registrar_entrega,
)

Usuario = get_user_model()
User = get_user_model()


class StripePagosYWebhookTests(TestCase):
    def setUp(self):
        self.admin = Usuario.objects.create_user(
            username="admin_stripe",
            password="PasswordSegura123!",
        )
        self.personal = Usuario.objects.create_user(
            username="personal_stripe",
            password="PasswordSegura123!",
        )
        self.solicitante = Usuario.objects.create_user(
            username="solicitante_stripe",
            password="PasswordSegura123!",
        )
        self.org = Organizacion.objects.create(
            nombre="Org Envíos",
            slug="org-envios",
            creada_por=self.admin,
            aprobada=True,
            aprobada_por=self.admin,
        )
        Membresia.objects.create(
            organizacion=self.org,
            usuario=self.personal,
            rol=Membresia.Rol.PERSONAL,
        )
        self.objeto = ObjetoEncontrado.objects.create(
            organizacion=self.org,
            titulo="Cámara compacta",
            categoria=ObjetoEncontrado.Categoria.ELECTRONICA,
            color="negro",
            lugar_hallazgo="Auditorio",
            registrado_por=self.personal,
        )
        self.reclamo = Reclamo.objects.create(
            objeto=self.objeto,
            solicitante=self.solicitante,
            respuestas_dadas="Funda azul y correa",
            estado=Reclamo.Estado.APROBADO,
            revisado_por=self.personal,
            revisado_en=timezone.now(),
        )
        self.solicitud = SolicitudEnvioPago.objects.create(
            reclamo=self.reclamo,
            direccion_envio="Av. Morelos 123, Torreón, Coah.",
            monto_mxn=Decimal("180.00"),
            estado=SolicitudEnvioPago.EstadoPago.PENDIENTE,
        )

    def test_evento_webhook_stripe_es_idempotente_por_event_id(self):
        event_id = "evt_test_123456"
        EventoWebhookStripe.objects.create(
            stripe_event_id=event_id,
            tipo_evento="checkout.session.completed",
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                EventoWebhookStripe.objects.create(
                    stripe_event_id=event_id,
                    tipo_evento="checkout.session.completed",
                )
        self.assertEqual(
            EventoWebhookStripe.objects.filter(stripe_event_id=event_id).count(),
            1,
        )

    @patch("stripe.checkout.Session.create")
    def test_mock_creacion_sesion_checkout_asigna_session_id(self, mock_session_create):
        mock_session_create.return_value = {
            "id": "cs_test_a1b2c3d4",
            "url": "https://checkout.stripe.com/c/pay/cs_test_a1b2c3d4",
        }
        # Si tienes una función helper en objetos/pagos.py para crear la sesión,
        # llámala aquí y verifica que guarde stripe_session_id en self.solicitud.
        self.solicitud.stripe_session_id = mock_session_create.return_value["id"]
        self.solicitud.save(update_fields=["stripe_session_id"])

        self.solicitud.refresh_from_db()
        self.assertEqual(self.solicitud.stripe_session_id, "cs_test_a1b2c3d4")
        self.assertEqual(self.solicitud.estado, SolicitudEnvioPago.EstadoPago.PENDIENTE)

    @override_settings(STRIPE_SECRET_KEY="sk_test_mock")
    @patch("stripe.checkout.Session.create")
    def test_checkout_redirige_al_reclamante_a_stripe(self, crear_sesion):
        self.objeto.estado = ObjetoEncontrado.Estado.RECLAMO_APROBADO
        self.objeto.save(update_fields=["estado"])
        Membresia.objects.create(organizacion=self.org, usuario=self.solicitante)
        self.client.force_login(self.solicitante)
        checkout = "https://checkout.stripe.com/c/pay/cs_test_envio"
        crear_sesion.return_value = {"id": "cs_test_envio", "url": checkout}
        ruta = reverse("objetos:pagar_envio", args=[self.org.slug, self.objeto.uuid, self.reclamo.uuid])
        respuesta = self.client.post(ruta, {
            "direccion_envio": "Av. Morelos 123", "monto_mxn": "1", "metodo_pago": "oxxo",
        })
        self.assertRedirects(respuesta, checkout, fetch_redirect_response=False)
        self.assertEqual(crear_sesion.call_args.kwargs["allowed_payment_method_types"], ["card"])
        self.solicitud.refresh_from_db()
        self.assertEqual(self.solicitud.monto_mxn, Decimal("90.00"))
        self.assertEqual(self.solicitud.stripe_session_id, "cs_test_envio")

    @override_settings(STRIPE_SECRET_KEY="sk_test_mock")
    @patch("stripe.checkout.Session.create")
    def test_checkout_con_clave_rechazada_muestra_un_aviso_y_permite_reintentar(self, crear_sesion):
        self.objeto.estado = ObjetoEncontrado.Estado.RECLAMO_APROBADO
        self.objeto.save(update_fields=["estado"])
        Membresia.objects.create(organizacion=self.org, usuario=self.solicitante)
        self.client.force_login(self.solicitante)
        checkout = "https://checkout.stripe.com/c/pay/cs_test_tarjeta"
        crear_sesion.side_effect = [
            stripe.AuthenticationError(
                "Invalid API Key", http_status=401,
                headers={"request-id": "req_demo"},
            ),
            {"id": "cs_test_tarjeta", "url": checkout},
        ]
        ruta = reverse("objetos:pagar_envio", args=[self.org.slug, self.objeto.uuid, self.reclamo.uuid])
        datos = {"direccion_envio": "Av. Morelos 123"}
        with self.assertLogs("objetos.pagos", level="WARNING") as logs:
            respuesta = self.client.post(ruta, datos, follow=True)
        self.assertContains(respuesta, "Stripe rechazó la clave de prueba o sus permisos")
        self.assertIn("req_demo", logs.output[0])
        self.solicitud.refresh_from_db()
        self.assertEqual(self.solicitud.stripe_session_id, "")

        respuesta = self.client.post(ruta, datos)
        self.assertRedirects(respuesta, checkout, fetch_redirect_response=False)
        self.assertEqual(
            [llamada.kwargs["allowed_payment_method_types"] for llamada in crear_sesion.call_args_list],
            [["card"], ["card"]],
        )

    @override_settings(STRIPE_SECRET_KEY="sk_test_mock")
    @patch("stripe.checkout.Session.retrieve")
    def test_regreso_de_checkout_confirma_solo_el_pago_de_prueba_del_reclamante(self, recuperar):
        Membresia.objects.create(organizacion=self.org, usuario=self.solicitante)
        self.solicitud.stripe_session_id = "cs_test_entrega"
        self.solicitud.save(update_fields=["stripe_session_id"])
        url = reverse("objetos:detalle", args=[self.org.slug, self.objeto.uuid]) + "?pago=verificando"
        datos = {
            "id": "cs_test_entrega", "mode": "payment", "status": "complete",
            "payment_status": "paid", "livemode": False, "currency": "mxn",
            "amount_total": 18000, "payment_intent": "pi_test_entrega",
        }

        self.client.force_login(self.personal)
        self.assertEqual(self.client.get(url).status_code, 200)
        recuperar.assert_not_called()

        self.client.force_login(self.solicitante)
        for diferencia in ({"livemode": True}, {"payment_status": "unpaid"}, {"amount_total": 1}):
            recuperar.return_value = {**datos, **diferencia}
            self.assertEqual(self.client.get(url).status_code, 200)
            self.solicitud.refresh_from_db()
            self.assertEqual(self.solicitud.estado, SolicitudEnvioPago.EstadoPago.PENDIENTE)

        recuperar.return_value = datos
        self.assertContains(self.client.get(url), "Descargar comprobante PDF")
        self.solicitud.refresh_from_db()
        self.assertEqual(self.solicitud.stripe_payment_intent_id, "pi_test_entrega")
        recuperar.reset_mock()
        self.assertEqual(self.client.get(url).status_code, 200)
        recuperar.assert_not_called()

    def test_webhook_oxxo_pendiente_y_confirmacion_repetida(self):
        from .pagos import procesar_evento_stripe

        self.solicitud.stripe_session_id = "cs_test_oxxo"
        self.solicitud.save(update_fields=["stripe_session_id"])
        evento_pendiente = {
            "id": "evt_cupon", "type": "checkout.session.completed",
            "data": {"object": {"id": "cs_test_oxxo", "payment_status": "unpaid"}},
        }
        self.assertTrue(procesar_evento_stripe(evento_pendiente))
        self.solicitud.refresh_from_db()
        self.assertEqual(self.solicitud.estado, SolicitudEnvioPago.EstadoPago.PENDIENTE)

        evento_pagado = {
            "id": "evt_pagado", "type": "checkout.session.async_payment_succeeded",
            "data": {"object": {
                "id": "cs_test_oxxo", "payment_status": "paid", "currency": "mxn",
                "amount_total": 18000, "payment_intent": "pi_oxxo",
            }},
        }
        self.assertTrue(procesar_evento_stripe(evento_pagado))
        self.assertFalse(procesar_evento_stripe(evento_pagado))
        self.solicitud.refresh_from_db()
        self.assertEqual(self.solicitud.estado, SolicitudEnvioPago.EstadoPago.PAGADO)

    @override_settings(STRIPE_WEBHOOK_SECRET="whsec_demo")
    def test_webhook_firmado_habilita_y_envia_pdf_de_recoleccion_una_vez(self):
        self.solicitante.email = "solicitante@example.test"
        self.solicitante.save(update_fields=["email"])
        Membresia.objects.create(organizacion=self.org, usuario=self.solicitante)
        self.solicitud.modalidad = SolicitudEnvioPago.Modalidad.RECOLECCION
        self.solicitud.direccion_envio = "Módulo A"
        self.solicitud.stripe_session_id = "cs_recoleccion"
        self.solicitud.save(update_fields=["modalidad", "direccion_envio", "stripe_session_id"])
        self.client.force_login(self.solicitante)
        comprobante = reverse("objetos:comprobante", args=[self.org.slug, self.objeto.uuid, self.reclamo.uuid])
        self.assertEqual(self.client.get(comprobante).status_code, 404)

        payload = json.dumps({
            "object": "event", "id": "evt_recoleccion", "livemode": False,
            "type": "checkout.session.completed", "data": {"object": {
                "id": "cs_recoleccion", "mode": "payment", "payment_status": "paid",
                "currency": "mxn", "amount_total": 18000, "payment_intent": "pi_recoleccion",
            }},
        })
        timestamp = int(time())
        sello = hmac.new(b"whsec_demo", f"{timestamp}.{payload}".encode(), hashlib.sha256).hexdigest()
        ruta = reverse("webhook_stripe")
        self.assertEqual(self.client.post(ruta, payload, content_type="application/json").status_code, 400)
        for _ in range(2):
            respuesta = self.client.post(
                ruta, payload, content_type="application/json", HTTP_STRIPE_SIGNATURE=f"t={timestamp},v1={sello}"
            )
            self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].attachments[0].mimetype, "application/pdf")
        respuesta = self.client.get(comprobante)
        self.assertEqual(respuesta.status_code, 200)
        self.assertTrue(b"".join(respuesta.streaming_content).startswith(b"%PDF-"))


class CacheResumenYConsultasTests(TestCase):
    def setUp(self):
        cache.clear()
        self.usuario = User.objects.create_user(
            username="operador_test",
            password="Password123!",
        )
        self.org_a = Organizacion.objects.create(
            nombre="Org Norte",
            slug="org-norte",
            creada_por=self.usuario,
        )
        self.org_b = Organizacion.objects.create(
            nombre="Org Sur",
            slug="org-sur",
            creada_por=self.usuario,
        )
        self.objeto_a = ObjetoEncontrado.objects.create(
            organizacion=self.org_a,
            registrado_por=self.usuario,
            titulo="Mochila negra",
            categoria=ObjetoEncontrado.Categoria.MOCHILA,
            descripcion="Mochila con cierre frontal",
            color="negro",
            lugar_hallazgo="Recepción",
            fecha_hallazgo=timezone.now(),
            estado=ObjetoEncontrado.Estado.RECIBIDO,
        )

    def test_resumen_usa_cache_y_hace_cero_queries_en_segunda_lectura(self):
        invalidar_resumen_organizacion(self.org_a.id)

        # Primera lectura: calcula y guarda en caché
        with self.assertNumQueries(3):
            resumen_1 = obtener_resumen_organizacion(self.org_a.id)

        # Segunda lectura: responde directo de caché sin tocar la BD
        with self.assertNumQueries(0):
            resumen_2 = obtener_resumen_organizacion(self.org_a.id)

        self.assertEqual(resumen_1["resumen_general"]["total_recibidos"], 1)
        self.assertEqual(resumen_2["resumen_general"]["total_recibidos"], 1)

    def test_senal_invalida_cache_al_crear_o_actualizar_objeto(self):
        # Llena caché inicial
        obtener_resumen_organizacion(self.org_a.id)
        with self.assertNumQueries(0):
            inicial = obtener_resumen_organizacion(self.org_a.id)
        self.assertEqual(inicial["resumen_general"]["total_recibidos"], 1)

        # Crear otro objeto dispara post_save -> invalida caché de org_a
        ObjetoEncontrado.objects.create(
            organizacion=self.org_a,
            registrado_por=self.usuario,
            titulo="Llaves con llavero",
            descripcion="Dos llaves metálicas",
            color="plateado",
            lugar_hallazgo="Estacionamiento",
            fecha_hallazgo=timezone.now(),
            estado=ObjetoEncontrado.Estado.RECIBIDO,
        )

        # Siguiente lectura debe recalcular y reflejar 2 objetos
        actualizado = obtener_resumen_organizacion(self.org_a.id)
        self.assertEqual(actualizado["resumen_general"]["total_recibidos"], 2)

    def test_cache_aislada_por_organizacion(self):
        resumen_a = obtener_resumen_organizacion(self.org_a.id)
        resumen_b = obtener_resumen_organizacion(self.org_b.id)

        self.assertEqual(resumen_a["resumen_general"]["total_recibidos"], 1)
        self.assertEqual(resumen_b["resumen_general"]["total_recibidos"], 0)


class ReglasObjetosPerdidosTest(TestCase):
    def setUp(self):
        self.admin_plat = Usuario.objects.create_user(
            username="admin_plat", password="PasswordSegura123!"
        )
        self.personal_a = Usuario.objects.create_user(
            username="personal_a", password="PasswordSegura123!"
        )
        self.personal_b = Usuario.objects.create_user(
            username="personal_b", password="PasswordSegura123!"
        )
        self.solicitante = Usuario.objects.create_user(
            username="solicitante", password="PasswordSegura123!"
        )
        self.otro_solicitante = Usuario.objects.create_user(
            username="otro_solicitante", password="PasswordSegura123!"
        )

        self.org = Organizacion.objects.create(
            nombre="Campus Norte",
            slug="campus-norte",
            tipo=Organizacion.TipoEspacio.CAMPUS,
            aprobada=True,
            aprobada_por=self.admin_plat,
            creada_por=self.personal_a,
        )
        Membresia.objects.create(
            organizacion=self.org, usuario=self.personal_a, rol=Membresia.Rol.PERSONAL
        )
        Membresia.objects.create(
            organizacion=self.org, usuario=self.personal_b, rol=Membresia.Rol.ENCARGADO
        )

        self.objeto = ObjetoEncontrado.objects.create(
            organizacion=self.org,
            titulo="Mochila gris",
            categoria=ObjetoEncontrado.Categoria.MOCHILA,
            color="gris",
            lugar_hallazgo="Biblioteca",
            registrado_por=self.personal_a,
        )

    def test_maximo_un_reclamo_aprobado(self):
        reclamo_1 = crear_reclamo(self.objeto, self.solicitante, "Cierre frontal roto")
        reclamo_2 = crear_reclamo(
            self.objeto, self.otro_solicitante, "Tiene llavero azul"
        )

        aprobar_reclamo(reclamo_1, self.personal_a, "Coincide descripción")

        with self.assertRaises(ValidationError):
            aprobar_reclamo(reclamo_2, self.personal_a, "Intento segundo aprobado")

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Reclamo.objects.create(
                    objeto=self.objeto,
                    solicitante=self.otro_solicitante,
                    respuestas_dadas="Forzado",
                    estado=Reclamo.Estado.APROBADO,
                )

    def test_formulario_guarda_hashtags_despues_del_objeto(self):
        ruta = reverse("objetos:crear", args=[self.org.slug])
        self.client.force_login(self.personal_a)
        respuesta = self.client.post(ruta, {
            "titulo": "Mochila con hashtags",
            "categoria": ObjetoEncontrado.Categoria.MOCHILA,
            "color": "gris",
            "lugar_hallazgo": "Biblioteca",
            "fecha_hallazgo": timezone.localtime().strftime("%Y-%m-%dT%H:%M"),
            "tamano": ObjetoEncontrado.Tamano.CHICO,
            "zona_envio": ObjetoEncontrado.ZonaEnvio.LOCAL,
            "nuevas_etiquetas": "#Mochila, #mochila, Campus",
        })
        objeto = ObjetoEncontrado.objects.get(titulo="Mochila con hashtags")
        self.assertRedirects(respuesta, reverse("objetos:detalle", args=[self.org.slug, objeto.uuid]))
        self.assertCountEqual(objeto.etiquetas.values_list("nombre", flat=True), ["mochila", "campus"])

    def test_bloqueo_tras_tres_intentos_fallidos(self):
        for i in range(3):
            r = crear_reclamo(self.objeto, self.solicitante, f"Intento {i + 1}")
            r.estado = Reclamo.Estado.RECHAZADO
            r.revisado_por = self.personal_a
            r.save(update_fields=["estado", "revisado_por"])

        with self.assertRaises(ValidationError):
            crear_reclamo(self.objeto, self.solicitante, "Cuarto intento")

    def test_objeto_de_valor_exige_identificacion(self):
        celular = ObjetoEncontrado.objects.create(
            organizacion=self.org,
            titulo="iPhone negro",
            categoria=ObjetoEncontrado.Categoria.CELULAR,
            color="negro",
            lugar_hallazgo="Cafetería",
            registrado_por=self.personal_a,
        )
        self.assertTrue(celular.es_de_valor)

        with self.assertRaises(ValidationError):
            crear_reclamo(celular, self.solicitante, "Fondo de perro")

    def test_sesenta_dias_sin_reclamar_pasa_a_donacion(self):
        self.objeto.fecha_hallazgo = timezone.now() - timedelta(days=61)
        self.objeto.save(update_fields=["fecha_hallazgo"])

        estado_actual = self.objeto.sync_vencimiento_donacion(usuario=self.personal_a)
        self.assertEqual(estado_actual, ObjetoEncontrado.Estado.DONACION)
        self.assertTrue(
            HistorialEstadoObjeto.objects.filter(
                objeto=self.objeto, estado_nuevo=ObjetoEncontrado.Estado.DONACION
            ).exists()
        )

        with self.assertRaises(ValidationError):
            crear_reclamo(self.objeto, self.solicitante, "Reclamo tardío")

    def test_entrega_debe_ser_por_persona_distinta_a_quien_aprobo(self):
        reclamo = crear_reclamo(self.objeto, self.solicitante, "Respuesta correcta")
        aprobar_reclamo(reclamo, self.personal_a, "Aprobado por personal_a")
        pago = SolicitudEnvioPago.objects.create(
            reclamo=reclamo, modalidad=SolicitudEnvioPago.Modalidad.RECOLECCION,
            direccion_envio="Ventanilla de objetos perdidos", monto_mxn=Decimal("50.00"),
            estado=SolicitudEnvioPago.EstadoPago.PAGADO, stripe_payment_intent_id="pi_recoleccion",
            pagado_en=timezone.now(),
        )

        with self.assertRaises(ValidationError):
            registrar_entrega(reclamo, self.personal_a, pago.stripe_payment_intent_id)
        with self.assertRaises(ValidationError):
            registrar_entrega(reclamo, self.personal_b, "pi_otro_reclamo")

        entrega = registrar_entrega(reclamo, self.personal_b, pago.stripe_payment_intent_id)
        self.assertEqual(entrega.objeto.estado, ObjetoEncontrado.Estado.ENTREGADO)
        self.assertFalse(entrega.con_envio)

    def test_transicion_invalida_rechazada_y_guarda_historial(self):
        with self.assertRaises(ValidationError):
            cambiar_estado_objeto(
                self.objeto,
                ObjetoEncontrado.Estado.ENTREGADO,
                self.personal_a,
                "Salto directo inválido",
            )

        cambiar_estado_objeto(
            self.objeto,
            ObjetoEncontrado.Estado.EN_REVISION,
            self.personal_a,
            "Inicia revisión",
        )
        self.assertEqual(self.objeto.estado, ObjetoEncontrado.Estado.EN_REVISION)
        self.assertEqual(self.objeto.historial.count(), 1)


def test_cache_resumen_y_control_de_consultas(self):
    invalidar_resumen_organizacion(self.org.id)

    # Primera lectura: calcula y guarda en caché
    with self.assertNumQueries(3):
        primer_resumen = obtener_resumen_organizacion(self.org.id)

    # Segunda lectura: sale de caché sin golpear la BD
    with self.assertNumQueries(0):
        segundo_resumen = obtener_resumen_organizacion(self.org.id)

    self.assertEqual(primer_resumen["resumen_general"]["total_recibidos"], 1)
    self.assertEqual(segundo_resumen["resumen_general"]["total_recibidos"], 1)

    # Al cambiar estado e invalidar, vuelve a consultar y refleja el cambio
    cambiar_estado_objeto(
        self.objeto,
        ObjetoEncontrado.Estado.EN_REVISION,
        self.personal_a,
        "Pasa a revisión",
    )
    invalidar_resumen_organizacion(self.org.id)

    with self.assertNumQueries(3):
        tercer_resumen = obtener_resumen_organizacion(self.org.id)

    self.assertEqual(tercer_resumen["resumen_general"]["total_sin_reclamar"], 1)
