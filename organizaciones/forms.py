from io import BytesIO
from uuid import uuid4

from django import forms
from django.core.files.base import ContentFile
from PIL import Image, ImageOps

from .models import Organizacion


class EditarOrganizacionForm(forms.ModelForm):
    class Meta:
        model = Organizacion
        fields = ["nombre", "tipo", "descripcion", "punto_recoleccion", "cupo_suscripciones", "icono"]
        widgets = {
            "descripcion": forms.Textarea(attrs={"rows": 4}),
            "icono": forms.FileInput(attrs={"accept": "image/png,image/jpeg,image/webp"}),
        }
        help_texts = {
            "icono": "Usa PNG, JPEG o WebP de hasta 2 MB. El icono se reduce a 256 píxeles y conserva la transparencia.",
            "punto_recoleccion": "Dirección y oficina o ventanilla que aparecerán en el comprobante.",
        }
        labels = {
            "cupo_suscripciones": "Cupo de miembros con rol Usuario",
            "punto_recoleccion": "Punto de recolección",
        }

    def clean_icono(self):
        archivo = self.cleaned_data["icono"]
        if "icono" not in self.files:
            return archivo
        if archivo.size > 2 * 1024 * 1024:
            raise forms.ValidationError("El icono puede pesar hasta 2 MB.")
        try:
            with Image.open(archivo) as imagen:
                if imagen.format not in {"PNG", "JPEG", "WEBP"}:
                    raise forms.ValidationError("Usa una imagen PNG, JPEG o WebP.")
                if max(imagen.size) > 4096:
                    raise forms.ValidationError("El icono debe medir hasta 4096 píxeles por lado.")
                icono = ImageOps.exif_transpose(imagen).convert("RGBA")
                icono.thumbnail((256, 256))
                salida = BytesIO()
                icono.save(salida, format="WEBP", quality=82)
        except (OSError, Image.DecompressionBombError) as exc:
            raise forms.ValidationError("El archivo no contiene una imagen válida.") from exc
        return ContentFile(salida.getvalue(), name=f"{uuid4().hex}.webp")
