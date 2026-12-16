from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("objetos", "0004_reclamo_evidencia")]

    operations = [
        migrations.AddField(
            model_name="solicitudenviopago", name="modalidad",
            field=models.CharField(
                choices=[("envio", "Envío a domicilio"), ("recoleccion", "Recolección en persona")],
                default="envio", max_length=12,
            ),
        ),
        migrations.AddField(
            model_name="solicitudenviopago", name="comprobante_enviado_en",
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
