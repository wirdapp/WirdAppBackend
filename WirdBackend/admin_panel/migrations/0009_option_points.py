from django.db import migrations


def add_option_points(apps, schema_editor):
    """Every option now carries its points and the criterion's points become its maximum. Scores stay as before:
    a correct option gets the old criterion points, except that a radio criterion only paid its first correct one."""
    for name in ("RadioCriterion", "MultiCheckboxCriterion"):
        for criterion in apps.get_model("admin_panel", name).objects.all():
            correct = [option for option in criterion.options if option.get("is_correct")]
            paying = correct[:1] if name == "RadioCriterion" else correct
            for option in criterion.options:
                option["points"] = criterion.points if option in paying else 0
                option["is_correct"] = option["points"] > 0  # as the serializer stores it
            # store what the model's save() would: otherwise a later unrelated edit changes `points`
            points = [max(0, option["points"]) for option in criterion.options]
            if name == "RadioCriterion":
                criterion.points = max(points, default=0)
            elif criterion.partial_points:
                criterion.points = sum(points)
            criterion.save(update_fields=["options", "points"])


class Migration(migrations.Migration):

    dependencies = [
        ('admin_panel', '0008_contestcriterion_non_polymorphic_cascade'),
    ]

    operations = [
        migrations.RunPython(add_option_points, migrations.RunPython.noop),
    ]
