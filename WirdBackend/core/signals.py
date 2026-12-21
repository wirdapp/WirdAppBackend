import logging

from allauth.account.signals import user_signed_up
from django.contrib.auth.signals import user_logged_in
from django.dispatch import receiver

from core import geo

logger = logging.getLogger('django')


def _store_geo(request, user, with_country):
    """Single UPDATE with whatever changed. Must never break a login or signup."""
    try:
        updates = {}
        ip = geo.get_client_ip(request)
        if ip and ip != user.last_login_ip:
            updates['last_login_ip'] = ip
        if with_country and not user.country:
            country = geo.country_for_signup(request)
            if country:
                updates['country'] = country
        if updates:
            for field, value in updates.items():
                setattr(user, field, value)
            user.save(update_fields=list(updates))
    except Exception:
        logger.warning("Could not store the geo data of the person.", exc_info=True)


@receiver(user_logged_in)
def update_last_login_ip(sender, request, user, **kwargs):
    """Audit only: remember the last login IP. The country is never touched at login."""
    _store_geo(request, user, with_country=False)


@receiver(user_signed_up)
def update_signup_geo(sender, request, user, **kwargs):
    """The country is set once, at sign-up, together with the sign-up IP."""
    _store_geo(request, user, with_country=True)
