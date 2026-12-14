from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver

from .cache_utils import invalidar_resumen_organizacion
from .models import ObjetoEncontrado


@receiver([post_save, post_delete], sender=ObjetoEncontrado)
def invalidar_cache_objeto(sender, instance, **kwargs):
    if instance.organizacion_id:
        invalidar_resumen_organizacion(instance.organizacion_id)
