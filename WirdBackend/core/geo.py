"""Member country at sign-up: the Cloudflare country header, else the local GeoLite2 database (no network)."""
import ipaddress

from django.contrib.gis.geoip2 import GeoIP2


def get_client_ip(request):
    """Cloudflare header, else the first X-Forwarded-For hop, else REMOTE_ADDR (None if it is not an IP)."""
    ip = (request.headers.get('CF-Connecting-IP') or request.headers.get('X-Forwarded-For', '').split(',')[0]
          or request.META.get('REMOTE_ADDR', ''))
    try:
        return str(ipaddress.ip_address(ip.strip()))
    except ValueError:
        return None


def recognized_country(code):
    """We don't recognise Israel as a country: its IPs count as Palestine"""
    return 'PS' if code == 'IL' else code


def lookup_country(ip, database=None):
    """ISO alpha-2 code of the IP, None when it is unknown or there is no database"""
    try:
        return recognized_country((database or GeoIP2()).country_code(ip))
    except Exception:
        return None


def set_signup_geo(person, request):
    """Sets (without saving) the sign-up IP and country of a new person"""
    person.last_login_ip = get_client_ip(request)
    country = request.headers.get('CF-IPCountry', '').upper()
    if len(country) != 2 or not country.isalpha() or country == 'XX':  # XX is Cloudflare's "unknown"
        country = lookup_country(person.last_login_ip)
    person.country = recognized_country(country)
