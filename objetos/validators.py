from pathlib import Path
from django.core.exceptions import ValidationError

MAX_TAMANO_BYTES = 5 * 1024 * 1024  # 5 MB
EXTENSIONES_IMAGEN = {".jpg", ".jpeg", ".png", ".webp"}
EXTENSIONES_IDENTIFICACION = {".jpg", ".jpeg", ".png", ".webp", ".pdf"}


def validar_archivo_imagen(archivo):
    if archivo.size > MAX_TAMANO_BYTES:
        raise ValidationError("La imagen no puede superar los 5 MB.")
    ext = Path(archivo.name).suffix.lower()
    if ext not in EXTENSIONES_IMAGEN:
        raise ValidationError("Formato de imagen no permitido (usa JPG, PNG o WEBP).")


def validar_archivo_identificacion(archivo):
    if archivo.size > MAX_TAMANO_BYTES:
        raise ValidationError("El archivo de identificación no puede superar los 5 MB.")
    ext = Path(archivo.name).suffix.lower()
    if ext not in EXTENSIONES_IDENTIFICACION:
        raise ValidationError(
            "Formato de identificación no permitido (usa JPG, PNG, WEBP o PDF)."
        )
