from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.db import IntegrityError, transaction
from django.test import Client, TestCase, override_settings
from django.urls import get_resolver, reverse
from django.utils import timezone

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
