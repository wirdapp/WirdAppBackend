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

## AI assistant

Contest owners and super admins can ask an assistant (OpenAI, function calling over the contest stats and criteria)
at `/admin_panel/<contest_id>/ai/`. It only reads; criteria it proposes are saved when a human clicks Apply. The
conversation is shared per contest.

| Env var | Purpose | Default |
| --- | --- | --- |
| `OPENAI_API_KEY` | Without it the chat answers 503 and `usage/` reports `enabled: false` | unset |
| `OPENAI_MODEL` | Model of the Chat Completions API | `gpt-6-luna` |
| `AI_DAILY_MESSAGE_LIMIT` | User messages per contest per UTC day | `10` |

Privacy: usernames, names, country codes, points, group and criterion labels of the contest are sent to OpenAI (with
`store=False`), never emails, phone numbers, IP addresses or photos. The OpenAI SDK logs request bodies at DEBUG level:
do not run production with `LOGGING_LEVEL=DEBUG`.
