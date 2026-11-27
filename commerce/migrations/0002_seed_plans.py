from django.db import migrations

from ._initial_plans import INITIAL_PLANS


def seed_plans(apps, schema_editor):
    plan = apps.get_model("commerce", "Plan")
    for values in INITIAL_PLANS:
        plan.objects.using(schema_editor.connection.alias).get_or_create(
            name=values["name"], defaults=values,
        )


class Migration(migrations.Migration):
    dependencies = [("commerce", "0001_initial")]
    operations = [migrations.RunPython(seed_plans, migrations.RunPython.noop)]
