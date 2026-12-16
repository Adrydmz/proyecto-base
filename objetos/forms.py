from django import forms
from django.db import transaction

from .models import EtiquetaObjeto, ObjetoEncontrado
from .utils import generar_miniatura_imagen
from .validators import validar_archivo_identificacion, validar_archivo_imagen

COLORES_DISPONIBLES = [
    ("negro", "Negro", "#111827"),
    ("blanco", "Blanco", "#f9fafb"),
    ("gris", "Gris", "#6b7280"),
    ("plateado", "Plateado", "#cbd5e1"),
    ("rojo", "Rojo", "#ef4444"),
    ("azul", "Azul", "#2563eb"),
    ("verde", "Verde", "#16a34a"),
    ("amarillo", "Amarillo", "#eab308"),
    ("naranja", "Naranja", "#f97316"),
    ("morado", "Morado", "#9333ea"),
    ("rosa", "Rosa", "#ec4899"),
    ("cafe", "Café", "#78350f"),
]

COLOR_HEX_MAP = {clave: hex_val for clave, _, hex_val in COLORES_DISPONIBLES}
COLOR_NOMBRE_MAP = {clave: nombre for clave, nombre, _ in COLORES_DISPONIBLES}


class ColorSelectWidget(forms.Select):
    def create_option(
        self, name, value, label, selected, index, subindex=None, attrs=None
    ):
        option = super().create_option(
            name, value, label, selected, index, subindex=subindex, attrs=attrs
        )
        hex_val = COLOR_HEX_MAP.get(str(value or "").lower())
        if hex_val:
            option["attrs"]["data-hex"] = hex_val
        return option


class ObjetoEncontradoForm(forms.ModelForm):
    nuevas_etiquetas = forms.CharField(
        required=False,
        max_length=510,
        label="Nuevas etiquetas",
        help_text="Escribe etiquetas separadas por coma si aún no existen.",
        widget=forms.TextInput(
            attrs={"placeholder": "Ej. funda azul, llaves, cargador"}
        ),
    )

    class Meta:
        model = ObjetoEncontrado
        fields = [
            "titulo",
            "descripcion",
            "categoria",
            "color",
            "lugar_hallazgo",
            "fecha_hallazgo",
            "tamano",
            "zona_envio",
            "foto",
            "etiquetas",
        ]
        widgets = {
            "color": ColorSelectWidget(),
            "foto": forms.FileInput(attrs={"accept": ".jpg,.jpeg,.png,.webp"}),
            "descripcion": forms.Textarea(attrs={"rows": 3}),
            "fecha_hallazgo": forms.DateTimeInput(
                attrs={"type": "datetime-local"},
                format="%Y-%m-%dT%H:%M",
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        opciones = [(clave, nombre) for clave, nombre, _ in COLORES_DISPONIBLES]
        valor_actual = (
            self.initial.get("color") or getattr(self.instance, "color", "") or ""
        ).strip()
        if valor_actual and valor_actual.lower() not in COLOR_HEX_MAP:
            opciones.append((valor_actual, valor_actual.capitalize()))
        self.fields["color"].widget.choices = [
            ("", "Selecciona un color...")
        ] + opciones

    def clean_foto(self):
        foto = self.cleaned_data["foto"]
        if self.files.get(self.add_prefix("foto")):
            validar_archivo_imagen(foto)
        return foto

    def clean_nuevas_etiquetas(self):
        etiquetas = dict.fromkeys(
            parte.strip().lstrip("#").strip().lower()
            for parte in self.cleaned_data["nuevas_etiquetas"].split(",")
        )
        etiquetas.pop("", None)
        if len(etiquetas) > 10 or any(len(nombre) > 50 for nombre in etiquetas):
            raise forms.ValidationError("Agrega hasta 10 etiquetas de 50 caracteres cada una.")
        return etiquetas

    def save(self, commit=True):
        objeto = super().save(commit=False)
        if self.files.get(self.add_prefix("foto")):
            objeto.miniatura = generar_miniatura_imagen(objeto.foto)
        elif not objeto.foto:
            objeto.miniatura = None
        if commit:
            with transaction.atomic():
                objeto.save()
                self.save_m2m()
        return objeto

    @transaction.atomic
    def _save_m2m(self):
        super()._save_m2m()
        for nombre in self.cleaned_data["nuevas_etiquetas"]:
            etiqueta = EtiquetaObjeto.objects.filter(nombre__iexact=nombre).first()
            if etiqueta is None:
                etiqueta, _ = EtiquetaObjeto.objects.get_or_create(nombre=nombre)
            self.instance.etiquetas.add(etiqueta)


class ReclamoForm(forms.Form):
    respuestas_dadas = forms.CharField(min_length=10, max_length=2000)
    evidencia = forms.FileField(required=False, validators=[validar_archivo_identificacion])
    identificacion = forms.FileField(required=False, validators=[validar_archivo_identificacion])
