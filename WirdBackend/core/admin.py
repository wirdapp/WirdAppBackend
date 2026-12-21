from django.contrib import admin, messages
from django.db.models import Q
from django.utils.translation import gettext_lazy as _

# Register your models here.
from core import geo
from core.models import *


class CountryStatusFilter(admin.SimpleListFilter):
    title = _('country status')
    parameter_name = 'country_status'

    def lookups(self, request, model_admin):
        return [('empty', _('Empty')), ('filled', _('Filled'))]

    def queryset(self, request, queryset):
        empty = Q(country__isnull=True) | Q(country='')
        if self.value() == 'empty':
            return queryset.filter(empty)
        if self.value() == 'filled':
            return queryset.exclude(empty)
        return queryset


@admin.register(Person)
class PersonAdmin(admin.ModelAdmin):
    list_display = ('username', 'email', 'country', 'last_login_ip', 'date_joined')
    list_filter = (CountryStatusFilter, 'country')
    search_fields = ('username', 'email')
    readonly_fields = ('last_login_ip',)  # audit only
    actions = ['assign_country_from_last_login_ip']

    @admin.action(description=_('Assign country from last login IP (GeoLite database)'), permissions=['change'])
    def assign_country_from_last_login_ip(self, request, queryset):
        try:
            counts = geo.assign_countries_from_last_login_ip(queryset)
        except geo.GeoDatabaseUnavailable:
            self.message_user(request, _('The GeoLite2 database is missing or unreadable, nothing was changed.'),
                              level=messages.ERROR)
            return
        self.message_user(
            request,
            _('Assigned a country to %(assigned)d persons. Skipped: %(skipped_no_ip)d without a stored IP, '
              '%(not_resolved)d whose IP could not be resolved, %(already_set)d that already have a country.') % counts,
            level=messages.SUCCESS)


admin.site.register(Contest)
admin.site.register(ContestPerson)
