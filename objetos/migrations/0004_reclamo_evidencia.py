from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("objetos", "0003_eventowebhookstripe_solicitudenviopago")]

    operations = [
        migrations.AddField(
            model_name="reclamo",
            name="evidencia",
            field=models.FileField(blank=True, upload_to="reclamos/evidencias/"),
        ),
    ]
