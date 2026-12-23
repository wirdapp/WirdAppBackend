from django.contrib import admin, messages
from django.contrib.gis.geoip2 import GeoIP2
from django.utils.translation import gettext_lazy as _

# Register your models here.
from core import geo
from core.models import *


@admin.register(Person)
class PersonAdmin(admin.ModelAdmin):
    list_display = ('username', 'email', 'country', 'last_login_ip', 'date_joined')
    list_filter = (('country', admin.EmptyFieldListFilter), 'country')
    search_fields = ('username', 'email')
    readonly_fields = ('last_login_ip',)  # audit only
    actions = ['assign_country_from_last_login_ip']

    @admin.action(description=_('Assign country from last login IP (GeoLite database)'), permissions=['change'])
    def assign_country_from_last_login_ip(self, request, queryset):
        try:
            database = GeoIP2()
        except Exception:
            self.message_user(request, _('The GeoLite2 database is missing or unreadable, nothing was changed.'),
                              level=messages.ERROR)
            return
        persons = list(queryset.filter(country=None, last_login_ip__isnull=False))
        for person in persons:
            person.country = geo.lookup_country(person.last_login_ip, database)
        persons = [person for person in persons if person.country]
        Person.objects.bulk_update(persons, ['country'], batch_size=1000)
        self.message_user(request, _('Assigned a country to %(count)d persons.') % {'count': len(persons)})


admin.site.register(Contest)
admin.site.register(ContestPerson)
