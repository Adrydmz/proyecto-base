from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("organizaciones", "0002_membresia_suscripcion_asignada_en_and_more")]

    operations = [
        migrations.AlterModelOptions(
            name="organizacion",
            options={
                "ordering": ["nombre"],
                "permissions": [
                    ("crear_organizacion_como_lider", "Puede crear organizaciones como líder"),
                ],
            },
        ),
        migrations.AddField(
            model_name="organizacion",
            name="stripe_plan_checkout_id",
            field=models.CharField(blank=True, max_length=255),
        ),
        migrations.AddField(
            model_name="organizacion",
            name="stripe_plan_id",
            field=models.CharField(blank=True, max_length=255),
        ),
        migrations.AddField(
            model_name="organizacion",
            name="stripe_plan_estado",
            field=models.CharField(blank=True, max_length=32),
        ),
    ]
