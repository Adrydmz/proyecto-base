from datetime import timedelta
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.utils import timezone

from organizaciones.models import Membresia, Organizacion
from .models import HistorialEstadoObjeto, ObjetoEncontrado, Reclamo
from .services import (
    aprobar_reclamo,
    cambiar_estado_objeto,
    crear_reclamo,
    registrar_entrega,
)

Usuario = get_user_model()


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

        with self.assertRaises(ValidationError):
            registrar_entrega(reclamo, entregado_por=self.personal_a)

        entrega = registrar_entrega(reclamo, entregado_por=self.personal_b)
        self.assertEqual(entrega.objeto.estado, ObjetoEncontrado.Estado.ENTREGADO)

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
