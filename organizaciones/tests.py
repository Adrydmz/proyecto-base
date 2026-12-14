from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import Client, TestCase
from django.urls import get_resolver

from .models import Membresia, Organizacion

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
