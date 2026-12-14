import uuid
from django.conf import settings
from django.db import models
from django.utils import timezone


class Organizacion(models.Model):
    class TipoEspacio(models.TextChoices):
        CAMPUS = "campus", "Campus"
        CENTRO_COMERCIAL = "centro_comercial", "Centro comercial"
        TERMINAL = "terminal", "Terminal"

    nombre = models.CharField(max_length=120)
    slug = models.SlugField(max_length=140, unique=True)
    tipo = models.CharField(max_length=20, choices=TipoEspacio.choices)
    aprobada = models.BooleanField(default=False)
    aprobada_en = models.DateTimeField(null=True, blank=True)
    aprobada_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="organizaciones_aprobadas",
    )
    creada_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="organizaciones_creadas",
    )
    creada_en = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["nombre"]

    def __str__(self):
        return self.nombre


class Membresia(models.Model):
    class Rol(models.TextChoices):
        USUARIO = "usuario", "Usuario"
        PERSONAL = "personal", "Personal de la oficina"
        ENCARGADO = "encargado", "Encargado"

    organizacion = models.ForeignKey(
        Organizacion,
        on_delete=models.CASCADE,
        related_name="membresias",
    )
    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="membresias",
    )
    rol = models.CharField(max_length=20, choices=Rol.choices, default=Rol.USUARIO)
    activa = models.BooleanField(default=True)
    creada_en = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["organizacion", "usuario"],
                name="unique_membresia_organizacion_usuario",
            )
        ]

    def __str__(self):
        return f"{self.usuario} - {self.organizacion} ({self.get_rol_display()})"


class InvitacionOrganizacion(models.Model):
    token = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    organizacion = models.ForeignKey(
        Organizacion,
        on_delete=models.CASCADE,
        related_name="invitaciones",
    )
    correo = models.EmailField()
    rol = models.CharField(
        max_length=20,
        choices=Membresia.Rol.choices,
        default=Membresia.Rol.PERSONAL,
    )
    usada = models.BooleanField(default=False)
    usada_en = models.DateTimeField(null=True, blank=True)
    invitada_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="invitaciones_enviadas",
    )
    creada_en = models.DateTimeField(auto_now_add=True)

    def marcar_usada(self):
        self.usada = True
        self.usada_en = timezone.now()
        self.save(update_fields=["usada", "usada_en"])
