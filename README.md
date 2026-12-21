# WirdBackend
RESTful version of 'Ramadan Competition' using Django Rest framework

Check the description of the website at wird.app/

Admin API at admin.wird.app/api

Student API at student.wird.app/api


## Member country

A member's country (`Person.country`, ISO 3166-1 alpha-2) is determined **once, at sign-up only** (email registration or
a new Google/social account), never at login and never by a scheduled job:

1. the Cloudflare `CF-IPCountry` header of the sign-up request, if present;
2. otherwise a local lookup of the client IP in the GeoLite2 Country database (`GeoLite2-Country.mmdb`).

The lookup is completely local (no download, no account, no network access). If the database file is missing the
app works as usual and the country just stays empty. A country that is already set is never overwritten.

`Person.last_login_ip` is written at every login and at sign-up, for auditing only. It does not trigger any lookup.

### GeoLite2 database

The database is licensed by MaxMind (GeoLite EULA) and the repository is public, so the `.mmdb` file must **never be
committed** (`geoip/` and `*.mmdb` are git-ignored). The server owner provides it:

1. Get the `GeoLite2-Country.mmdb` file (GeoLite2 Country database, MMDB format) from MaxMind.
2. Upload it to a directory on the server, for example `/srv/wird/geoip/GeoLite2-Country.mmdb`, readable by all
   (`chmod 644`).
3. Add `GEOIP_HOST_DIR=/srv/wird/geoip` to the `.env` file next to `docker-compose.yml` (or export it). It is mounted
   read-only into the backend container at `/home/app/web/geoip`. Without it the directory `./geoip` next to the compose
   file is used.
4. Only if the file or directory inside the container differs, add to `backend_vars.env`:
   `GEOIP_DB_PATH=/home/app/web/geoip/GeoLite2-Country.mmdb` (this is the default).
5. `docker compose up -d backend`.

To refresh the database, replace the file with a newer one. It is picked up on the next lookup, no restart needed.

| Env var | Where | Purpose | Default |
| --- | --- | --- | --- |
| `GEOIP_DB_PATH` | `backend_vars.env` | Path of `GeoLite2-Country.mmdb` inside the container | `/home/app/web/geoip/GeoLite2-Country.mmdb` |
| `GEOIP_HOST_DIR` | `.env` next to the compose file | Host directory mounted read-only at `/home/app/web/geoip` | `./geoip` |
| `GEO_COUNTRY_HEADER` | `backend_vars.env` | Request header carrying the visitor's country | `CF-IPCountry` |

### Members without a country

Members who registered before this feature have no country (and no stored IP until their next login). In the Django
admin (only served when `ENABLE_ADMIN=true`), open the Persons list, filter by "country status: Empty", select the
persons (or "Select all") and run the action "Assign country from last login IP (GeoLite database)". It only fills
empty countries of persons that have a stored last login IP, never overwrites a country, and reports how many were
assigned or skipped.
