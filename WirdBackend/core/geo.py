"""
Member country detection: client IP / Cloudflare country header helpers and the local GeoLite2 country database.
"""
import ipaddress
import logging
import os
import shutil
import tarfile
import tempfile
import time
from collections import defaultdict

import geoip2.database
import requests
from django.conf import settings
from django.db.models import Q

from core.models import Person

logger = logging.getLogger('django')

GEOLITE_DOWNLOAD_URL = 'https://download.maxmind.com/geoip/databases/GeoLite2-Country/download?suffix=tar.gz'
GEOLITE_MAX_AGE_SECONDS = 7 * 24 * 60 * 60
GEOLITE_DOWNLOAD_TIMEOUT = 30
UNKNOWN_COUNTRY_CODES = {'XX', 'T1'}  # Cloudflare: unknown / Tor
RESOLVE_BATCH_SIZE = 1000


def get_client_ip(request):
    """Return the client IP: Cloudflare header first, then the first X-Forwarded-For hop, then REMOTE_ADDR.
    Returns None when none of them is a valid IP address."""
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
    """Return the uppercase ISO alpha-2 country code of the Cloudflare country header, or None if unknown."""
    code = (request.headers.get(settings.GEO_COUNTRY_HEADER) or '').strip().upper()
    if code in UNKNOWN_COUNTRY_CODES or not (len(code) == 2 and code.isascii() and code.isalpha()):
        return None
    return code


def lookup_country(ip, reader=None):
    """Return the ISO alpha-2 country code of an IP from the local GeoLite2 database, or None.
    Pass an open `reader` when looking up many IPs."""
    try:
        if reader is None:
            with geoip2.database.Reader(settings.GEOIP_DB_PATH) as own_reader:
                code = own_reader.country(ip).country.iso_code
        else:
            code = reader.country(ip).country.iso_code
        return code.upper() if code else None
    except Exception:  # unknown/private address, missing or corrupt database
        return None


def ensure_geolite_db():
    """Download the GeoLite2 country database unless a copy younger than 7 days exists.
    Never raises, a failed download keeps the old file. Returns True if a database file is available."""
    path = settings.GEOIP_DB_PATH
    try:
        if os.path.exists(path) and time.time() - os.path.getmtime(path) < GEOLITE_MAX_AGE_SECONDS:
            return True
        if not (settings.MAXMIND_ACCOUNT_ID and settings.MAXMIND_LICENSE_KEY):
            logger.warning("MAXMIND_ACCOUNT_ID / MAXMIND_LICENSE_KEY are not set, cannot refresh the GeoLite2 database.")
        else:
            _download_geolite_db(path)
    except Exception as e:
        logger.warning(f"Could not refresh the GeoLite2 database: {e}")
    return os.path.exists(path)


def _download_geolite_db(path):
    directory = os.path.dirname(path)
    os.makedirs(directory, exist_ok=True)
    response = requests.get(GEOLITE_DOWNLOAD_URL, stream=True, timeout=GEOLITE_DOWNLOAD_TIMEOUT,
                            auth=(settings.MAXMIND_ACCOUNT_ID, settings.MAXMIND_LICENSE_KEY))
    response.raise_for_status()
    with tempfile.NamedTemporaryFile(dir=directory, suffix='.tar.gz') as archive_file:
        for chunk in response.iter_content(chunk_size=1024 * 1024):
            archive_file.write(chunk)
        archive_file.flush()
        with tarfile.open(archive_file.name) as archive:
            member = next(m for m in archive.getmembers() if m.isfile() and m.name.endswith('.mmdb'))
            temp_path = os.path.join(directory, f'.{os.path.basename(path)}.{os.getpid()}.tmp')
            try:
                with open(temp_path, 'wb') as db_file:
                    shutil.copyfileobj(archive.extractfile(member), db_file)
                geoip2.database.Reader(temp_path).close()  # make sure the new file is readable before using it
                os.chmod(temp_path, 0o644)
                os.replace(temp_path, path)
            finally:
                if os.path.exists(temp_path):
                    os.unlink(temp_path)
    logger.info("Downloaded a fresh GeoLite2 country database.")


def resolve_missing_countries():
    """Scheduled task: set the country of persons that have none from their last login IP.
    Persons that already have a country are never touched."""
    if not ensure_geolite_db():
        return 0
    without_country = Q(country__isnull=True) | Q(country='')
    persons = Person.objects.filter(without_country, last_login_ip__isnull=False).values_list('id', 'last_login_ip')
    updated = 0
    with geoip2.database.Reader(settings.GEOIP_DB_PATH) as reader:
        for batch in _batches(persons.iterator(chunk_size=RESOLVE_BATCH_SIZE), RESOLVE_BATCH_SIZE):
            ids_by_country = defaultdict(list)
            for person_id, ip in batch:
                country = lookup_country(ip, reader)
                if country:
                    ids_by_country[country].append(person_id)
            for country, ids in ids_by_country.items():
                # re-check the country in the UPDATE itself so a login that set it meanwhile is not overwritten
                updated += Person.objects.filter(without_country, id__in=ids).update(country=country)
    logger.info(f"Resolved the country of {updated} persons from their last login IP.")
    return updated


def _batches(iterable, size):
    batch = []
    for item in iterable:
        batch.append(item)
        if len(batch) >= size:
            yield batch
            batch = []
    if batch:
        yield batch
