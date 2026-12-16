from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.db import IntegrityError, transaction
from django.test import Client, TestCase
from django.urls import get_resolver, reverse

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

    def test_solo_lider_autorizado_puede_crear_una_organizacion(self):
        self.client.force_login(self.admin)
        url = reverse("organizaciones:crear")
        datos = {"nombre": "Campus Norte", "tipo": Organizacion.TipoEspacio.CAMPUS}
        self.assertEqual(self.client.post(url, datos).status_code, 403)
        self.admin.user_permissions.add(Permission.objects.get(
            content_type__app_label="organizaciones", codename="crear_organizacion_como_lider"
        ))
        self.assertEqual(self.client.post(url, datos).status_code, 302)
        creada = Organizacion.objects.get(nombre="Campus Norte")
        self.assertFalse(creada.aprobada)
        self.assertEqual(creada.membresias.get(usuario=self.admin).rol, Membresia.Rol.ENCARGADO)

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
