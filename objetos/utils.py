from io import BytesIO
from pathlib import Path

from django.core.files.base import ContentFile
from PIL import Image


def generar_miniatura_imagen(imagen_field, tamano=(300, 300)):
    if not imagen_field:
        return None

    imagen_field.seek(0)
    with Image.open(imagen_field) as img:
        img = img.convert("RGB")
        img.thumbnail(tamano)
        buffer = BytesIO()
        img.save(buffer, format="JPEG", quality=85)
        buffer.seek(0)
        nombre_base = Path(imagen_field.name).stem
        return ContentFile(buffer.read(), name=f"{nombre_base}_thumb.jpg")
