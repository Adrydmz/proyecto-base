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
    descripcion = models.TextField("descripción", max_length=1200, blank=True)
    icono = models.ImageField("icono", upload_to="organizaciones/iconos/", blank=True)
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
    stripe_plan_checkout_id = models.CharField(max_length=255, blank=True)
    stripe_plan_id = models.CharField(max_length=255, blank=True)
    stripe_plan_estado = models.CharField(max_length=32, blank=True)
    requiere_plan = models.BooleanField(default=False)
    plan_pagado_hasta = models.DateTimeField(null=True, blank=True)
    punto_recoleccion = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["nombre"]
        permissions = [
            ("aprobar_solicitud_organizacion", "Puede aprobar solicitudes de organización"),
        ]

    @property
    def plan_contratado(self):
        return bool(self.stripe_plan_id) and self.stripe_plan_estado not in {
            "canceled", "incomplete_expired",
        }

    @property
    def operativa(self):
        return self.aprobada and (
            not self.requiere_plan
            or (self.plan_pagado_hasta is not None and self.plan_pagado_hasta > timezone.now())
        )

    @classmethod
    def operativas(cls):
        return cls.objects.filter(aprobada=True).filter(
            models.Q(requiere_plan=False) | models.Q(plan_pagado_hasta__gt=timezone.now())
        )

    def __str__(self):
        return self.nombre

    cupo_suscripciones = models.PositiveIntegerField(default=20)

    def suscripciones_activas_count(self):
        return self.membresias.filter(activa=True, tiene_suscripcion=True).count()

    def cupo_disponible(self):
        return max(0, self.cupo_suscripciones - self.suscripciones_activas_count())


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
    tiene_suscripcion = models.BooleanField(default=False)
    suscripcion_asignada_en = models.DateTimeField(null=True, blank=True)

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


class SolicitudSuscripcion(models.Model):
    class Estado(models.TextChoices):
        PENDIENTE = "pendiente", "Pendiente"
        APROBADA = "aprobada", "Aprobada"
        RECHAZADA = "rechazada", "Rechazada"

    organizacion = models.ForeignKey(
        Organizacion,
        on_delete=models.CASCADE,
        related_name="solicitudes_suscripcion",
    )
    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="solicitudes_suscripcion",
    )
    estado = models.CharField(
        max_length=15,
        choices=Estado.choices,
        default=Estado.PENDIENTE,
    )
    nota = models.CharField(max_length=200, blank=True)
    creada_en = models.DateTimeField(auto_now_add=True)
    resuelta_en = models.DateTimeField(null=True, blank=True)
    resuelta_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="solicitudes_suscripcion_resueltas",
    )

    class Meta:
        ordering = ["-creada_en"]
