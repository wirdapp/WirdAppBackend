from django.db import migrations


def add_option_points(apps, schema_editor):
    """Every option now carries its points. Scores stay as before: a correct option gets the criterion's points,
    except that a radio criterion only ever paid its first correct option."""
    for name in ("RadioCriterion", "MultiCheckboxCriterion"):
        for criterion in apps.get_model("admin_panel", name).objects.all():
            correct = [option for option in criterion.options if option.get("is_correct")]
            paying = correct[:1] if name == "RadioCriterion" else correct
            for option in criterion.options:
                option["points"] = criterion.points if option in paying else 0
            criterion.save(update_fields=["options"])


class Migration(migrations.Migration):

    dependencies = [
        ('admin_panel', '0008_contestcriterion_non_polymorphic_cascade'),
    ]

    operations = [
        migrations.RunPython(add_option_points, migrations.RunPython.noop),
    ]
