# WirdBackend
RESTful version of 'Ramadan Competition' using Django Rest framework

Check the description of the website at wird.app/

Admin API at admin.wird.app/api

Student API at student.wird.app/api


## Member country

A member's country is taken from Cloudflare's `CF-IPCountry` header on login/signup, and the remaining ones are
resolved daily (django-q `resolve_missing_countries`) from the last login IP using the free MaxMind GeoLite2 Country
database, which is downloaded automatically and refreshed weekly.

| Env var | Purpose | Default |
| --- | --- | --- |
| `MAXMIND_ACCOUNT_ID` / `MAXMIND_LICENSE_KEY` | MaxMind credentials used to download GeoLite2 (without them only the header is used) | unset |
| `GEOIP_DB_PATH` | Where the `GeoLite2-Country.mmdb` file is stored (a docker volume, mounted at `/home/app/web/geoip`) | `WirdBackend/geoip/GeoLite2-Country.mmdb` |
| `GEO_COUNTRY_HEADER` | Request header carrying the visitor's country | `CF-IPCountry` |
