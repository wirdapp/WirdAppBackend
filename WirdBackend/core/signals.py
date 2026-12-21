import logging

from allauth.account.signals import user_signed_up
from django.contrib.auth.signals import user_logged_in
from django.dispatch import receiver

from core import geo

logger = logging.getLogger('django')


@receiver([user_logged_in, user_signed_up])
def update_person_geo(sender, request, user, **kwargs):
    """Remember the last login IP and, if the person has no country yet, the Cloudflare country of the request.
    Must never break a login or signup."""
    try:
        updated_fields = []
        ip = geo.get_client_ip(request)
        if ip and ip != user.last_login_ip:
            user.last_login_ip = ip
            updated_fields.append('last_login_ip')
        if not user.country:
            country = geo.country_from_request(request)
            if country:
                user.country = country
                updated_fields.append('country')
        if updated_fields:
            user.save(update_fields=updated_fields)
    except Exception:
        logger.warning("Could not store the geo data of the logged in person.", exc_info=True)
