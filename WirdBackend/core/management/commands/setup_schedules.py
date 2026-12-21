from django.core.management.base import BaseCommand
from django_q.models import Schedule


class Command(BaseCommand):
    help = 'Setup Django-Q schedules for notifications'

    def handle(self, *args, **options):
        Schedule.objects.update_or_create(
            name='send_daily_reminders',
            defaults={
                'func': 'notifications.tasks.send_daily_reminders',
                'schedule_type': Schedule.HOURLY,
                'repeats': -1,  # Repeat forever
            }
        )
        self.stdout.write(
            self.style.SUCCESS('Successfully created notification schedules')
        )

        Schedule.objects.update_or_create(
            name='cleanup_old_export_jobs',
            defaults={
                'func': 'admin_panel.export_helpers.cleanup_old_export_jobs',
                'schedule_type': Schedule.HOURLY,
                'repeats': -1,  # Repeat forever
            }
        )
        self.stdout.write(
            self.style.SUCCESS('Successfully created export job cleanup schedule')
        )

        Schedule.objects.update_or_create(
            name='resolve_missing_countries',
            defaults={
                'func': 'core.geo.resolve_missing_countries',
                'schedule_type': Schedule.DAILY,
                'repeats': -1,  # Repeat forever
            }
        )
        self.stdout.write(
            self.style.SUCCESS('Successfully created member country resolution schedule')
        )
