# WirdBackend
RESTful version of 'Ramadan Competition' using Django Rest framework

Check the description of the website at wird.app/

Admin API at admin.wird.app/api

Student API at student.wird.app/api


## Member country

`Person.country` is set once, at sign-up, from the Cloudflare `CF-IPCountry` header, else from a local lookup of the
client IP in a GeoLite2 Country database. `Person.last_login_ip` is kept for auditing only.

The database is licensed by MaxMind and this repository is public, so the `.mmdb` file is **never committed**: put
`GeoLite2-Country.mmdb` in `./geoip` next to the compose file (or set `GEOIP_HOST_DIR` in `.env`), it is mounted
read-only into the container. `GEOIP_DB_PATH` overrides the path inside the container. Without the file the app works
and the country stays empty.

For members without a country, the Django admin (`ENABLE_ADMIN=true`) has the Persons action "Assign country from last
login IP (GeoLite database)", which only fills empty countries.
