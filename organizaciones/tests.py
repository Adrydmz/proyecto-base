from datetime import timedelta
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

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
        membresia, creada = Membresia.objects.get_or_create(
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
        with self.assertRaises(Exception):
            Membresia.objects.create(
                organizacion=self.org,
                usuario=self.miembro,
                rol=Membresia.Rol.PERSONAL,
            )

    def test_acceso_restringido_a_usuario_externo_si_aplica(self):
        self.client.login(username="externo_user", password="PasswordSegura123!")
        # Cambia 'organizaciones:panel' por el name real de una vista protegida de organizaciones
        try:
            url = reverse("organizaciones:panel", kwargs={"slug": self.org.slug})
        except Exception:
            self.skipTest(
                "Ajusta el nombre de ruta en reverse() según organizaciones/urls.py"
            )

        resp = self.client.get(url)
        self.assertIn(resp.status_code, (302, 403))
