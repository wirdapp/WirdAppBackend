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

## AI assistant

Contest owners and super admins can chat with a read-only analytics assistant (OpenAI) at
`/admin_panel/<contest_id>/ai/`. It answers from the contest stats through function calling, the contest is always
injected server side. The conversation is stored in the `ai_assistant` app, and the quota is counted from the stored
user messages. Without `OPENAI_API_KEY` the chat answers 503 and `usage/` reports `enabled: false`.

| Env var | Purpose | Default |
| --- | --- | --- |
| `OPENAI_API_KEY` | OpenAI API key (keep it in the environment, never in git) | unset (feature disabled) |
| `OPENAI_MODEL` | OpenAI model used for the answers (Chat Completions API) | `gpt-6-luna` |
| `OPENAI_REASONING_EFFORT` | `reasoning_effort` sent with each request: `gpt-6-luna` accepts function tools on Chat Completions only with `none`. Set it empty (not sent) for a model without reasoning support, such as `gpt-4o` | `none` |
| `AI_DAILY_MESSAGE_LIMIT` | User messages allowed per contest per UTC day | `10` |
| `AI_TIMEOUT_SECONDS` | Total time budget of one answer, all model rounds included | `25` |
| `AI_MAX_OUTPUT_TOKENS` | `max_completion_tokens` of every model request, it bounds the length of an answer | `1500` |

The tokens of every answer (model requests, prompt, cached and completion tokens, summed over its tool rounds) are stored
on the assistant message, logged at INFO (numbers only) and listed read-only in the Django admin (`AI chat messages`),
to watch the consumption per contest and day. They are not part of the API.

Keep `AI_TIMEOUT_SECONDS` below the gunicorn worker timeout (30s in `gunicorn_prod.py`, sync workers), otherwise gunicorn
kills the worker before the answer is given up. A failed or timed out answer is not counted in the daily quota.

Privacy: the usernames, first and last names, country codes, points and group and criterion labels of the contest members
are sent to OpenAI to answer a question, never emails, phone numbers, IP addresses or photos. Requests are sent with
`store=False`, and OpenAI's own API data retention policy applies to them. Use `OPENAI_BASE_URL` (read by the OpenAI
SDK) to send the requests to another OpenAI compatible endpoint.

Logging: the OpenAI SDK logs the full request body (the conversation and the member data above) at DEBUG level. Never run
production with `LOGGING_LEVEL=DEBUG` (it is applied to the root logger), or set the `openai` and `httpx` loggers to
INFO or higher. Failed requests are logged at WARNING with the error type, status and code and a trimmed message, with API keys removed.
