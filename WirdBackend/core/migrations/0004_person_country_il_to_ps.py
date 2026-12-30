from django.db import migrations


def il_to_ps(apps, schema_editor):
    apps.get_model('core', 'Person').objects.filter(country='IL').update(country='PS')


class Migration(migrations.Migration):
    dependencies = [('core', '0003_person_country_last_login_ip')]

    operations = [migrations.RunPython(il_to_ps, migrations.RunPython.noop)]
