from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("organizaciones", "0004_vigencia_y_recoleccion")]

    operations = [
        migrations.AddField(
            model_name="organizacion",
            name="descripcion",
            field=models.TextField("descripción", blank=True, max_length=1200),
        ),
        migrations.AddField(
            model_name="organizacion",
            name="icono",
            field=models.ImageField("icono", blank=True, upload_to="organizaciones/iconos/"),
        ),
    ]
