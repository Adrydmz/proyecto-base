from django import forms

from .models import EtiquetaObjeto, ObjetoEncontrado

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

    def save(self, commit=True):
        objeto = super().save(commit=commit)
        raw_nuevas = self.cleaned_data.get("nuevas_etiquetas", "")
        if raw_nuevas:
            for nombre in [n.strip() for n in raw_nuevas.split(",") if n.strip()]:
                etiqueta, _ = EtiquetaObjeto.objects.get_or_create(
                    nombre__iexact=nombre,
                    defaults={"nombre": nombre[:50]},
                )
                objeto.etiquetas.add(etiqueta)
        return objeto
