import uuid
from datetime import timedelta
from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone
from organizaciones.models import Organizacion


class EtiquetaObjeto(models.Model):
    nombre = models.CharField(max_length=50, unique=True)

    def __str__(self):
        return self.nombre


class ObjetoEncontrado(models.Model):
    class Categoria(models.TextChoices):
        CELULAR = "celular", "Celular"
        CARTERA = "cartera", "Cartera"
        CREDENCIAL = "credencial", "Credencial"
        MOCHILA = "mochila", "Mochila"
        ELECTRONICA = "electronica", "Electrónica"
        OTRO = "otro", "Otro"

    class Tamano(models.TextChoices):
        CHICO = "chico", "Chico"
        MEDIANO = "mediano", "Mediano"
        GRANDE = "grande", "Grande"

    class ZonaEnvio(models.TextChoices):
        LOCAL = "local", "Zona local"
        REGIONAL = "regional", "Zona regional"
        NACIONAL = "nacional", "Zona nacional"

    class Estado(models.TextChoices):
        RECIBIDO = "recibido", "Recibido"
        EN_REVISION = "en_revision", "En revisión"
        RECLAMO_APROBADO = "reclamo_aprobado", "Reclamo aprobado"
        ENTREGADO = "entregado", "Entregado"
        DONACION = "donacion", "Donación"

    CATEGORIAS_VALOR = {
        Categoria.CELULAR,
        Categoria.CARTERA,
        Categoria.CREDENCIAL,
    }

    uuid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    organizacion = models.ForeignKey(
        Organizacion,
        on_delete=models.CASCADE,
        related_name="objetos",
    )
    titulo = models.CharField(max_length=120)
    descripcion = models.TextField(blank=True)
    categoria = models.CharField(max_length=20, choices=Categoria.choices)
    color = models.CharField(max_length=40)
    lugar_hallazgo = models.CharField(max_length=140)
    fecha_hallazgo = models.DateTimeField(default=timezone.now)
    tamano = models.CharField(
        max_length=15, choices=Tamano.choices, default=Tamano.CHICO
    )
    zona_envio = models.CharField(
        max_length=15, choices=ZonaEnvio.choices, default=ZonaEnvio.LOCAL
    )
    estado = models.CharField(
        max_length=20, choices=Estado.choices, default=Estado.RECIBIDO
    )
    foto = models.ImageField(upload_to="objetos/fotos/", blank=True, null=True)
    miniatura = models.ImageField(
        upload_to="objetos/miniaturas/", blank=True, null=True
    )
    etiquetas = models.ManyToManyField(
        EtiquetaObjeto, blank=True, related_name="objetos"
    )
    registrado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="objetos_registrados",
    )
    creado_en = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-fecha_hallazgo"]
        indexes = [
            models.Index(fields=["organizacion", "estado"]),
            models.Index(fields=["organizacion", "categoria"]),
            models.Index(fields=["fecha_hallazgo"]),
        ]

    @property
    def es_de_valor(self):
        return self.categoria in self.CATEGORIAS_VALOR

    @property
    def color_hex(self):
        from .forms import COLOR_HEX_MAP

        return COLOR_HEX_MAP.get(self.color.strip().lower(), "#9ca3af")

    @property
    def color_display(self):
        from .forms import COLOR_NOMBRE_MAP

        return COLOR_NOMBRE_MAP.get(self.color.strip().lower(), self.color.capitalize())

    def sync_vencimiento_donacion(self, usuario=None):
        """Calcula al consultar si cumple 60 días sin reclamo aprobado y pasa a donación."""
        limite = timezone.now() - timedelta(days=60)
        if (
            self.estado in {self.Estado.RECIBIDO, self.Estado.EN_REVISION}
            and self.fecha_hallazgo <= limite
            and not self.reclamos.filter(estado=Reclamo.Estado.APROBADO).exists()
        ):
            estado_anterior = self.estado
            self.estado = self.Estado.DONACION
            self.save(update_fields=["estado"])
            HistorialEstadoObjeto.objects.create(
                objeto=self,
                estado_anterior=estado_anterior,
                estado_nuevo=self.Estado.DONACION,
                cambiado_por=usuario,
                comentario="Cumplió 60 días sin reclamo aprobado; pasa a donación.",
            )
        return self.estado

    def __str__(self):
        return f"{self.titulo} ({self.get_estado_display()})"


class PreguntaVerificacion(models.Model):
    objeto = models.ForeignKey(
        ObjetoEncontrado,
        on_delete=models.CASCADE,
        related_name="preguntas",
    )
    pregunta = models.CharField(max_length=200)
    respuesta_esperada = models.CharField(max_length=200)

    def __str__(self):
        return self.pregunta


class Reclamo(models.Model):
    class Estado(models.TextChoices):
        PENDIENTE = "pendiente", "Pendiente"
        APROBADO = "aprobado", "Aprobado"
        RECHAZADO = "rechazado", "Rechazado"

    uuid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    objeto = models.ForeignKey(
        ObjetoEncontrado,
        on_delete=models.CASCADE,
        related_name="reclamos",
    )
    solicitante = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="reclamos",
    )
    respuestas_dadas = models.TextField()
    identificacion = models.FileField(
        upload_to="reclamos/identificaciones/", blank=True, null=True
    )
    evidencia = models.FileField(upload_to="reclamos/evidencias/", blank=True)
    estado = models.CharField(
        max_length=15, choices=Estado.choices, default=Estado.PENDIENTE
    )
    revisado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reclamos_revisados",
    )
    revisado_en = models.DateTimeField(null=True, blank=True)
    creado_en = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["objeto"],
                condition=Q(estado="aprobado"),
                name="unico_reclamo_aprobado_por_objeto",
            )
        ]


class HistorialEstadoObjeto(models.Model):
    objeto = models.ForeignKey(
        ObjetoEncontrado,
        on_delete=models.CASCADE,
        related_name="historial",
    )
    estado_anterior = models.CharField(max_length=20, blank=True)
    estado_nuevo = models.CharField(max_length=20)
    cambiado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
    )
    comentario = models.CharField(max_length=255)
    cambiado_en = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-cambiado_en"]


class EntregaObjeto(models.Model):
    objeto = models.OneToOneField(
        ObjetoEncontrado,
        on_delete=models.CASCADE,
        related_name="entrega",
    )
    reclamo = models.OneToOneField(
        Reclamo,
        on_delete=models.PROTECT,
        related_name="entrega",
    )
    entregado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="entregas_registradas",
    )
    con_envio = models.BooleanField(default=False)
    direccion_envio = models.CharField(max_length=255, blank=True)
    monto_envio_mxn = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    envio_pagado = models.BooleanField(default=False)
    entregado_en = models.DateTimeField(auto_now_add=True)


class SolicitudEnvioPago(models.Model):
    class Modalidad(models.TextChoices):
        ENVIO = "envio", "Envío a domicilio"
        RECOLECCION = "recoleccion", "Recolección en persona"

    class EstadoPago(models.TextChoices):
        PENDIENTE = "pendiente", "Pendiente"
        PAGADO = "pagado", "Pagado"
        FALLIDO = "fallido", "Fallido"
        EXPIRADO = "expirado", "Expirado"

    reclamo = models.OneToOneField(
        Reclamo,
        on_delete=models.CASCADE,
        related_name="solicitud_envio_pago",
    )
    direccion_envio = models.CharField(max_length=255)
    modalidad = models.CharField(max_length=12, choices=Modalidad.choices, default=Modalidad.ENVIO)
    comprobante_enviado_en = models.DateTimeField(null=True, blank=True)
    monto_mxn = models.DecimalField(max_digits=8, decimal_places=2)
    estado = models.CharField(
        max_length=15, choices=EstadoPago.choices, default=EstadoPago.PENDIENTE
    )
    stripe_session_id = models.CharField(max_length=255, blank=True, db_index=True)
    stripe_payment_intent_id = models.CharField(max_length=255, blank=True)
    pagado_en = models.DateTimeField(null=True, blank=True)
    creado_en = models.DateTimeField(auto_now_add=True)


class EventoWebhookStripe(models.Model):
    stripe_event_id = models.CharField(max_length=255, unique=True)
    tipo_evento = models.CharField(max_length=120)
    procesado_en = models.DateTimeField(auto_now_add=True)
