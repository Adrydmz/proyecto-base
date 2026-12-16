from pathlib import Path
from django.core.exceptions import ValidationError
from PIL import Image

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
    try:
        if ext == ".pdf":
            if archivo.read(5) != b"%PDF-":
                raise ValidationError("El archivo no contiene un documento PDF válido.")
        else:
            imagen = Image.open(archivo)
            if imagen.format not in {"JPEG", "PNG", "WEBP"}:
                raise ValidationError("El archivo no contiene una imagen admitida.")
            imagen.verify()
    except (OSError, SyntaxError, Image.DecompressionBombError) as exc:
        raise ValidationError("La imagen es inválida o demasiado grande.") from exc
    finally:
        archivo.seek(0)
