"""Member country detection from the Cloudflare country header or the local GeoLite2 file (no download, no network)."""
import ipaddress
import logging
import os
import threading
from collections import defaultdict

import geoip2.database
from django.conf import settings
from django.db.models import Q

from core.models import Person

logger = logging.getLogger('django')

UNKNOWN_COUNTRY_CODES = {'XX', 'T1'}  # Cloudflare: unknown / Tor
ASSIGN_BATCH_SIZE = 1000
NO_COUNTRY = Q(country__isnull=True) | Q(country='')

_reader = None
_reader_key = None  # (path, mtime) the cached reader was opened for
_reader_lock = threading.Lock()


class GeoDatabaseUnavailable(Exception):
    """The GeoLite2 database file is missing or unreadable."""


def get_client_ip(request):
    """The client IP: Cloudflare header, else the first X-Forwarded-For hop, else REMOTE_ADDR (None if invalid)."""
    candidates = [
        request.headers.get('CF-Connecting-IP'),
        (request.headers.get('X-Forwarded-For') or '').split(',')[0],
        request.META.get('REMOTE_ADDR'),
    ]
    for candidate in candidates:
        try:
            return str(ipaddress.ip_address((candidate or '').strip()))
        except ValueError:
            continue
    return None


def country_from_request(request):
    """The uppercase ISO alpha-2 code of the Cloudflare country header, or None if unknown."""
    code = (request.headers.get(settings.GEO_COUNTRY_HEADER) or '').strip().upper()
    if code in UNKNOWN_COUNTRY_CODES or not (len(code) == 2 and code.isascii() and code.isalpha()):
        return None
    return code


def _get_reader():
    """The GeoLite2 reader (None if the file is missing or unreadable), reopened when the file is replaced."""
    global _reader, _reader_key
    path = settings.GEOIP_DB_PATH
    try:
        key = (path, os.stat(path).st_mtime_ns)
    except OSError:
        return None
    with _reader_lock:
        if key != _reader_key:
            # the old reader is not closed on purpose, other threads may still be using it
            _reader, _reader_key = None, key
            try:
                _reader = geoip2.database.Reader(path)
            except Exception as e:
                logger.warning(f"Could not open the GeoLite2 database {path}: {e}")
        return _reader


def lookup_country(ip):
    """The ISO alpha-2 country code of an IP from the local GeoLite2 database, None if unknown (never raises)."""
    try:
        reader = _get_reader()
        code = reader.country(ip).country.iso_code if reader else None
        return code.upper() if code else None
    except Exception:  # unknown/private address
        return None


def country_for_signup(request):
    """The country of a new person: Cloudflare country header first, else the local database lookup of the IP."""
    country = country_from_request(request)
    if country:
        return country
    ip = get_client_ip(request)
    return lookup_country(ip) if ip else None


def assign_countries_from_last_login_ip(queryset):
    """Fills the empty countries of `queryset` from the stored last login IPs, a country already set is never touched.
    Returns the counts (assigned, skipped_no_ip, not_resolved, already_set).
    Raises GeoDatabaseUnavailable, changing nothing, when the database cannot be read."""
    if _get_reader() is None:
        raise GeoDatabaseUnavailable(settings.GEOIP_DB_PATH)
    empty = queryset.filter(NO_COUNTRY)
    with_ip = empty.filter(last_login_ip__isnull=False)
    counts = dict(assigned=0, not_resolved=0,
                  skipped_no_ip=empty.filter(last_login_ip__isnull=True).count(),
                  already_set=queryset.exclude(NO_COUNTRY).count())
    last_id = 0
    while True:
        batch = list(with_ip.filter(id__gt=last_id).order_by('id')
                     .values_list('id', 'last_login_ip')[:ASSIGN_BATCH_SIZE])
        if not batch:
            break
        last_id = batch[-1][0]
        ids_by_country = defaultdict(list)
        for person_id, ip in batch:
            country = lookup_country(ip)
            if country:
                ids_by_country[country].append(person_id)
        counts['not_resolved'] += len(batch) - sum(len(ids) for ids in ids_by_country.values())
        for country, ids in ids_by_country.items():
            # re-check the country in the UPDATE itself so a country set meanwhile is never overwritten
            counts['assigned'] += Person.objects.filter(NO_COUNTRY, id__in=ids).update(country=country)
    return counts
