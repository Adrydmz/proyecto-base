from django.db import migrations, models


def aplicar_flujo_a_solicitudes_pendientes(apps, schema_editor):
    Organizacion = apps.get_model("organizaciones", "Organizacion")
    Organizacion.objects.using(schema_editor.connection.alias).filter(aprobada=False).update(
        requiere_plan=True
    )


class Migration(migrations.Migration):
    dependencies = [("organizaciones", "0003_plan_stripe")]

    operations = [
        migrations.AlterModelOptions(
            name="organizacion",
            options={
                "ordering": ["nombre"],
                "permissions": [
                    ("aprobar_solicitud_organizacion", "Puede aprobar solicitudes de organización"),
                ],
            },
        ),
        migrations.AddField(
            model_name="organizacion", name="requiere_plan",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="organizacion", name="plan_pagado_hasta",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="organizacion", name="punto_recoleccion",
            field=models.CharField(blank=True, max_length=255),
        ),
        migrations.RunPython(aplicar_flujo_a_solicitudes_pendientes, migrations.RunPython.noop),
    ]
