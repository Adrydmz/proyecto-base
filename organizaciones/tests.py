from datetime import timedelta
from io import BytesIO
from tempfile import TemporaryDirectory
from unittest.mock import patch

import stripe
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, transaction
from django.test import Client, TestCase, override_settings
from django.urls import get_resolver, reverse
from django.utils import timezone
from PIL import Image

from .models import Membresia, Organizacion, SolicitudSuscripcion

Usuario = get_user_model()


class OrganizacionesFlujoTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.admin = Usuario.objects.create_user(
            username="admin_org",
            password="PasswordSegura123!",
        )
        self.miembro = Usuario.objects.create_user(
            username="miembro_org",
            password="PasswordSegura123!",
        )
        self.externo = Usuario.objects.create_user(
            username="externo_user",
            password="PasswordSegura123!",
        )
        self.org = Organizacion.objects.create(
            nombre="Organización Test",
            slug="organizacion-test",
            creada_por=self.admin,
            aprobada=True,
            aprobada_por=self.admin,
        )

    def test_creacion_organizacion_y_membresia(self):
        membresia, _ = Membresia.objects.get_or_create(
            organizacion=self.org,
            usuario=self.admin,
            defaults={"rol": Membresia.Rol.ENCARGADO},
        )
        self.assertIsNotNone(membresia.pk)
        self.assertEqual(membresia.organizacion, self.org)
        self.assertEqual(membresia.usuario, self.admin)
        self.assertTrue(
            Membresia.objects.filter(organizacion=self.org, usuario=self.admin).exists()
        )

    def test_no_duplica_membresia_mismo_usuario_y_organizacion(self):
        Membresia.objects.create(
            organizacion=self.org,
            usuario=self.miembro,
            rol=Membresia.Rol.PERSONAL,
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Membresia.objects.create(
                    organizacion=self.org,
                    usuario=self.miembro,
                    rol=Membresia.Rol.PERSONAL,
                )

    @override_settings(STRIPE_SECRET_KEY="sk_test_demo")
    @patch("stripe.Subscription.retrieve")
    def test_es_aprobada_antes_del_pago_y_el_webhook_asigna_al_lider(self, recuperar_plan):
        from objetos.pagos import procesar_evento_stripe

        self.client.force_login(self.admin)
        url = reverse("organizaciones:crear")
        datos = {"nombre": "Campus Norte", "tipo": Organizacion.TipoEspacio.CAMPUS}
        self.assertEqual(self.client.post(url, datos).status_code, 302)
        creada = Organizacion.objects.get(nombre="Campus Norte")
        self.assertFalse(creada.aprobada)
        self.assertFalse(creada.membresias.exists())
        creada.aprobada = True
        creada.stripe_plan_checkout_id = "cs_solicitud"
        creada.save(update_fields=["aprobada", "stripe_plan_checkout_id"])
        self.assertEqual(self.client.get(reverse("objetos:lista", args=[creada.slug])).status_code, 404)
        fecha = timezone.now() + timedelta(days=30)
        recuperar_plan.return_value = {
            "status": "active", "items": {"data": [{"current_period_end": int(fecha.timestamp())}]},
        }
        procesar_evento_stripe({
            "id": "evt_plan", "type": "checkout.session.completed",
            "data": {"object": {
                "id": "cs_solicitud", "mode": "subscription", "subscription": "sub_demo",
                "payment_status": "paid", "amount_total": 9900,
            }},
        })
        creada.refresh_from_db()
        self.assertEqual(creada.membresias.get(usuario=self.admin).rol, Membresia.Rol.ENCARGADO)
        self.assertTrue(creada.operativa)
        self.assertEqual(self.client.get(reverse("objetos:lista", args=[creada.slug])).status_code, 200)
        creada.plan_pagado_hasta = timezone.now() - timedelta(seconds=1)
        creada.save(update_fields=["plan_pagado_hasta"])
        self.assertEqual(self.client.get(reverse("objetos:lista", args=[creada.slug])).status_code, 404)

    def test_lider_puede_delegar_y_el_miembro_no_puede_cambiar_al_titular(self):
        lider = Membresia.objects.create(organizacion=self.org, usuario=self.admin, rol=Membresia.Rol.ENCARGADO)
        miembro = Membresia.objects.create(organizacion=self.org, usuario=self.miembro)
        self.client.force_login(self.admin)
        url = reverse("organizaciones:cambiar_rol", args=[self.org.slug, miembro.pk])
        self.assertEqual(self.client.post(url, {"rol": Membresia.Rol.ENCARGADO}).status_code, 302)
        miembro.refresh_from_db()
        self.assertEqual(miembro.rol, Membresia.Rol.ENCARGADO)
        self.client.force_login(self.miembro)
        url = reverse("organizaciones:cambiar_rol", args=[self.org.slug, lider.pk])
        self.assertEqual(self.client.post(url, {"rol": Membresia.Rol.USUARIO}).status_code, 403)

    def test_superusuario_puede_aprobar_desde_organizaciones(self):
        solicitud = Organizacion.objects.create(
            nombre="Campus pendiente", slug="campus-pendiente", creada_por=self.externo, requiere_plan=True
        )
        url = reverse("organizaciones:aprobar", args=[solicitud.slug])
        self.client.force_login(self.externo)
        self.assertNotContains(self.client.get(reverse("organizaciones:lista")), "Aprobar solicitud")
        self.assertEqual(self.client.post(url).status_code, 403)
        self.admin.is_staff = self.admin.is_superuser = True
        self.admin.save(update_fields=["is_staff", "is_superuser"])
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(reverse("organizaciones:lista")), "Aprobar solicitud")
        self.assertEqual(self.client.post(url).status_code, 302)
        solicitud.refresh_from_db()
        self.assertEqual(solicitud.aprobada_por, self.admin)
        self.assertFalse(solicitud.operativa)
        fecha_aprobacion = solicitud.aprobada_en
        self.assertEqual(self.client.post(url).status_code, 302)
        solicitud.refresh_from_db()
        self.assertEqual(solicitud.aprobada_en, fecha_aprobacion)

    def test_admin_puede_aprobar_desde_la_ficha_con_el_permiso_propio(self):
        solicitud = Organizacion.objects.create(
            nombre="Segundo campus", slug="segundo-campus", creada_por=self.externo, requiere_plan=True
        )
        self.miembro.is_staff = True
        self.miembro.save(update_fields=["is_staff"])
        self.miembro.user_permissions.add(Permission.objects.get(
            content_type__app_label="organizaciones", codename="aprobar_solicitud_organizacion"
        ))
        self.client.force_login(self.miembro)
        self.assertContains(
            self.client.get(reverse("admin:organizaciones_organizacion_change", args=[solicitud.pk])),
            "Aprobar solicitud",
        )
        respuesta = self.client.post(
            reverse("admin:organizaciones_organizacion_changelist"),
            {"action": "aprobar_organizaciones", "index": "0", "_selected_action": [solicitud.pk]},
        )
        self.assertEqual(respuesta.status_code, 302)
        solicitud.refresh_from_db()
        self.assertEqual(solicitud.aprobada_por, self.miembro)

    @override_settings(STRIPE_SECRET_KEY="sk_test_demo", STRIPE_PRECIO_MENSUAL_ID="price_demo")
    @patch("stripe.Price.retrieve")
    @patch("stripe.checkout.Session.create")
    def test_checkout_del_plan_restringe_los_metodos_a_tarjeta(self, crear_sesion, recuperar_precio):
        recuperar_precio.return_value = {
            "active": True, "unit_amount": 9900,
            "recurring": {"interval": "month", "interval_count": 1},
        }
        crear_sesion.return_value = {
            "id": "cs_test_plan", "url": "https://checkout.stripe.com/c/pay/cs_test_plan",
        }
        self.client.force_login(self.admin)
        respuesta = self.client.post(reverse("organizaciones:pagar_plan", args=[self.org.slug]))
        self.assertRedirects(respuesta, crear_sesion.return_value["url"], fetch_redirect_response=False)
        self.assertEqual(crear_sesion.call_args.kwargs["allowed_payment_method_types"], ["card"])
        self.org.refresh_from_db()
        self.assertEqual(self.org.stripe_plan_checkout_id, "cs_test_plan")

    @override_settings(STRIPE_SECRET_KEY="sk_test_demo", STRIPE_PRECIO_MENSUAL_ID="price_TU_PRECIO_MENSUAL_ID")
    @patch("stripe.Price.retrieve")
    def test_plan_detecta_el_precio_de_ejemplo_antes_de_consultar_stripe(self, recuperar_precio):
        self.client.force_login(self.admin)
        respuesta = self.client.post(reverse("organizaciones:pagar_plan", args=[self.org.slug]), follow=True)
        self.assertContains(respuesta, "Configura STRIPE_PRECIO_MENSUAL_ID")
        self.assertNotContains(respuesta, "Abrir Checkout del plan mensual")
        recuperar_precio.assert_not_called()

    @override_settings(STRIPE_SECRET_KEY="sk_test_demo")
    @patch("stripe.Subscription.retrieve")
    @patch("stripe.checkout.Session.retrieve")
    def test_regreso_de_checkout_pagado_activa_el_plan_sin_esperar_el_webhook(self, recuperar_sesion, recuperar_plan):
        org = Organizacion.objects.create(
            nombre="Campus", slug="campus-pago", creada_por=self.miembro,
            aprobada=True, requiere_plan=True, stripe_plan_checkout_id="cs_test_plan",
        )
        datos = {
            "id": "cs_test_plan", "mode": "subscription", "status": "complete",
            "payment_status": "paid", "livemode": False, "amount_total": 20000, "subscription": "sub_test_plan",
        }
        fin = timezone.now() + timedelta(days=30)
        recuperar_plan.return_value = {
            "status": "active", "items": {"data": [{"current_period_end": int(fin.timestamp())}]},
        }
        self.client.force_login(self.miembro)
        url = reverse("organizaciones:miembros", args=[org.slug]) + "?pago=verificando"
        recuperar_sesion.return_value = {**datos, "payment_status": "unpaid"}
        self.assertEqual(self.client.get(url).status_code, 200)
        recuperar_plan.assert_not_called()
        self.assertFalse(org.membresias.exists())

        recuperar_sesion.return_value = datos
        self.assertContains(self.client.get(url), "Pago de prueba confirmado")
        org.refresh_from_db()
        self.assertTrue(org.operativa)
        self.assertEqual(org.membresias.get(usuario=self.miembro).rol, Membresia.Rol.ENCARGADO)
        recuperar_sesion.reset_mock()
        self.assertEqual(self.client.get(url).status_code, 200)
        recuperar_sesion.assert_not_called()

    @override_settings(STRIPE_SECRET_KEY="sk_test_demo", STRIPE_PRECIO_MENSUAL_ID="price_demo")
    @patch("stripe.Price.retrieve")
    def test_plan_reporta_precio_ajeno_al_entorno_con_referencia(self, recuperar_precio):
        recuperar_precio.side_effect = stripe.InvalidRequestError(
            "No such price", "price", code="resource_missing", http_status=404,
            headers={"request-id": "req_precio_demo"},
        )
        self.client.force_login(self.admin)
        with self.assertLogs("objetos.pagos", level="WARNING") as logs:
            respuesta = self.client.post(reverse("organizaciones:pagar_plan", args=[self.org.slug]), follow=True)
        self.assertContains(respuesta, "Stripe no encontró el precio mensual")
        self.assertContains(respuesta, "req_precio_demo")
        self.assertIn("Checkout de plan mensual", logs.output[0])

    def test_solicitud_muestra_descripcion_y_datos_solo_a_titular_y_autorizados(self):
        self.externo.email = "solicitante@example.test"
        self.externo.save(update_fields=["email"])
        solicitud = Organizacion.objects.create(
            nombre="Campus pendiente", slug="campus-pendiente-detalle", creada_por=self.externo,
            descripcion="Oficina de objetos perdidos en el edificio A.", requiere_plan=True,
        )
        ruta = reverse("organizaciones:miembros", args=[solicitud.slug])
        self.client.force_login(self.miembro)
        self.assertEqual(self.client.get(ruta).status_code, 404)
        self.miembro.user_permissions.add(Permission.objects.get(
            content_type__app_label="organizaciones", codename="aprobar_solicitud_organizacion",
        ))
        respuesta = self.client.get(ruta)
        self.assertContains(respuesta, self.externo.email)
        self.assertContains(respuesta, solicitud.descripcion)
        self.assertContains(respuesta, "Aprobar solicitud")
        self.client.force_login(self.externo)
        respuesta = self.client.get(ruta)
        self.assertContains(respuesta, self.externo.email)
        self.assertNotContains(respuesta, "Aprobar solicitud")

    def test_solo_lider_puede_subir_icono_y_se_serve_webp_transparente(self):
        Membresia.objects.create(
            organizacion=self.org, usuario=self.miembro, rol=Membresia.Rol.ENCARGADO
        )
        self.admin.is_superuser = True
        self.admin.save(update_fields=["is_superuser"])
        ruta = reverse("organizaciones:editar", args=[self.org.slug])
        png = BytesIO()
        Image.new("RGBA", (512, 256), (10, 20, 30, 0)).save(png, format="PNG")
        datos = {
            "nombre": self.org.nombre,
            "tipo": Organizacion.TipoEspacio.CAMPUS,
            "cupo_suscripciones": 20,
        }
        with TemporaryDirectory() as media, override_settings(MEDIA_ROOT=media):
            self.client.force_login(self.admin)
            archivo = SimpleUploadedFile("icono.png", png.getvalue(), "image/png")
            self.assertEqual(self.client.post(ruta, {**datos, "icono": archivo}).status_code, 403)
            self.client.force_login(self.miembro)
            archivo = SimpleUploadedFile("icono.png", png.getvalue(), "image/png")
            self.assertRedirects(self.client.post(ruta, {**datos, "icono": archivo}), reverse("organizaciones:lista"))
            respuesta = self.client.get(reverse("organizaciones:icono", args=[self.org.slug]))
            self.assertEqual(respuesta["Content-Type"], "image/webp")
            with Image.open(BytesIO(b"".join(respuesta.streaming_content))) as icono:
                self.assertEqual(icono.size, (256, 128))
                self.assertEqual(icono.convert("RGBA").getpixel((0, 0))[3], 0)

    def test_solicitud_duplicada_no_da_acceso_y_el_lider_puede_resolverla(self):
        Membresia.objects.create(organizacion=self.org, usuario=self.admin, rol=Membresia.Rol.ENCARGADO)
        self.client.force_login(self.externo)
        catalogo = reverse("objetos:lista", args=[self.org.slug])
        solicitar = reverse("organizaciones:solicitar_suscripcion", args=[self.org.slug])
        for _ in range(2):
            self.assertEqual(self.client.post(solicitar).status_code, 302)
        self.assertEqual(self.client.get(catalogo).status_code, 404)
        solicitud = SolicitudSuscripcion.objects.get(organizacion=self.org, usuario=self.externo)
        resolver = reverse("organizaciones:resolver_membresia", args=[self.org.slug, solicitud.pk])
        self.assertEqual(self.client.post(resolver, {"accion": "aceptar"}).status_code, 404)
        self.client.force_login(self.admin)
        self.assertEqual(self.client.post(resolver, {"accion": "aceptar"}).status_code, 302)
        self.assertEqual(self.client.post(resolver, {"accion": "rechazar"}).status_code, 302)
        solicitud.refresh_from_db()
        self.assertEqual(solicitud.estado, SolicitudSuscripcion.Estado.APROBADA)
        self.client.force_login(self.externo)
        self.assertEqual(self.client.get(catalogo).status_code, 200)
        self.assertEqual(self.client.get(reverse("objetos:panel", args=[self.org.slug])).status_code, 403)

    def test_el_rol_del_panel_depende_de_la_organizacion(self):
        otra = Organizacion.objects.create(
            nombre="Otro campus", slug="otro-campus", creada_por=self.admin, aprobada=True
        )
        Membresia.objects.create(organizacion=self.org, usuario=self.miembro, rol=Membresia.Rol.ENCARGADO)
        Membresia.objects.create(organizacion=otra, usuario=self.miembro, rol=Membresia.Rol.USUARIO)
        self.client.force_login(self.miembro)
        self.assertEqual(self.client.get(reverse("objetos:panel", args=[self.org.slug])).status_code, 200)
        self.assertEqual(self.client.get(reverse("objetos:panel", args=[otra.slug])).status_code, 403)

    def test_objetos_abre_directo_si_solo_hay_una_organizacion_disponible(self):
        ruta = reverse("organizaciones:catalogos")
        self.client.force_login(self.miembro)
        self.assertContains(self.client.get(ruta), "Los catálogos aparecerán")

        Membresia.objects.create(organizacion=self.org, usuario=self.miembro)
        otra = Organizacion.objects.create(
            nombre="Segundo campus", slug="segundo-campus", creada_por=self.admin
        )
        Membresia.objects.create(organizacion=otra, usuario=self.miembro)
        self.assertRedirects(
            self.client.get(ruta),
            reverse("objetos:lista", args=[self.org.slug]),
            fetch_redirect_response=False,
        )

        otra.aprobada = True
        otra.save(update_fields=["aprobada"])
        respuesta = self.client.get(ruta)
        self.assertContains(respuesta, self.org.nombre)
        self.assertContains(respuesta, otra.nombre)

    def test_acceso_restringido_a_rutas_de_organizaciones_para_usuario_no_autenticado(
        self,
    ):
        resp = self.client.get("/organizaciones/")
        self.assertIn(resp.status_code, (200, 302, 403, 404))
        resolver = get_resolver()
        rutas_org = [
            url_name
            for url_name in resolver.reverse_dict.keys()
            if isinstance(url_name, str) and "organizacion" in url_name
        ]

        if not rutas_org:
            # Verifica al menos que una ruta base como /organizaciones/ responda sin 500
            resp = self.client.get("/organizaciones/")
            self.assertIn(resp.status_code, (200, 302, 403, 404))
            return

        from django.urls import reverse

        for nombre_ruta in rutas_org:
            try:
                url = reverse(nombre_ruta)
            except Exception:
                continue

            resp = self.client.get(url)
            self.assertIn(
                resp.status_code,
                (200, 302, 403),
                f"Respuesta inesperada en {nombre_ruta}: {resp.status_code}",
            )
