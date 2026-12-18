# Shared contract for the analytics / dashboard / CLI work

All admin API calls use header `Authorization: Bearer $ADMIN_TOKEN`; 401 on a bad/missing token.

## Links API (exists, unchanged)
- `POST /api/links` body `{"target": "https://...", "code": "optional"}` -> 201
  `{"code","target","created_at","clicks"}`; 422 invalid target/code (JSON `{"detail": "..."}`), 409 code exists.
- `GET /api/links` -> 200 list of `{"code","target","created_at","clicks"}` (clicks = all-time total).
- `DELETE /api/links/{code}` -> 204; 404 if unknown.

## Stats API: `GET /api/links/{code}/stats?days=N`
`days` defaults to 30, clamped to 1..365. 404 `{"detail": "link not found"}` for unknown code.
```json
{
  "code": "abc", "target": "https://...", "created_at": "ISO-8601", "clicks": 12,
  "clicks_per_day": [{"date": "YYYY-MM-DD", "clicks": 0}],   // exactly `days` entries, oldest first, UTC, zero-filled, last = today
  "top_referrers": [{"referrer": "https://x/ or (direct)", "clicks": 3}],  // top 10, all-time
  "browsers":  [{"family": "Firefox", "clicks": 5}],                       // all-time
  "countries": [{"country": "DE or (unknown)", "clicks": 4}]               // all-time, desc by clicks then name  (NEW)
}
```

## Recording (redirect `GET /{code}`)
Each redirect stores time (UTC ISO-8601), referrer, UA family, salted IP hash, and
**country**: ISO 3166-1 alpha-2 from a proxy header (default `CF-IPCountry`; env
`COUNTRY_HEADER`, `create_app(country_header=...)`; empty string disables). Value is
upper-cased; anything not two letters, or XX/T1/A1/A2/O1/ZZ, is stored as NULL and
reported as `(unknown)`. Existing databases get the new column on startup.

## Dashboard
Served at `GET /dashboard` (route already exists, serves `app/static/dashboard.html`).
`dashboard` is a reserved short code. Static, no external assets/CDN; uses the same
`sessionStorage` token key as `/admin` (see `app/static/admin.js`).

## CLI
`python -m cli` (package `cli/`), standard library only. Server URL from `--url` or env
`SHORTENER_URL` (default `http://127.0.0.1:8000`), token from `--token` or env `SHORTENER_TOKEN`.
Subcommands: `create TARGET [--code C]`, `list [--json]`, `delete CODE`.
Exit codes: 0 ok, 1 API/network error (message on stderr), 2 usage error / missing token.
