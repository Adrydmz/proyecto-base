from django import forms

from .models import ObjetoEncontrado


class ObjetoEncontradoForm(forms.ModelForm):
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
            "descripcion": forms.Textarea(attrs={"rows": 3}),
            "fecha_hallazgo": forms.DateTimeInput(
                attrs={"type": "datetime-local"},
                format="%Y-%m-%dT%H:%M",
            ),
        }
