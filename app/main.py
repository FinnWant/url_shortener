import hashlib
import hmac
import os
import re
import secrets
import sqlite3
import time
from collections import defaultdict, deque
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel

STATIC_DIR = Path(__file__).parent / "static"
RESERVED_CODES = {"api", "admin", "dashboard", "static", "health"}
CODE_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
ALPHABET = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"

SCHEMA = """
CREATE TABLE IF NOT EXISTS links (
    code TEXT PRIMARY KEY,
    target TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS clicks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL,
    clicked_at TEXT NOT NULL,
    referrer TEXT,
    ua_family TEXT NOT NULL,
    ip_hash TEXT NOT NULL,
    country TEXT
);
CREATE INDEX IF NOT EXISTS clicks_code ON clicks(code);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


def ua_family(ua: str | None) -> str:
    """Coarse user-agent family (order matters: Edge/Opera contain 'Chrome')."""
    if not ua:
        return "Unknown"
    u = ua.lower()
    for needle, name in [
        ("bot", "Bot"), ("spider", "Bot"), ("crawler", "Bot"),
        ("curl", "curl"), ("python-requests", "Python"), ("python-httpx", "Python"),
        ("edg/", "Edge"), ("edge/", "Edge"), ("opr/", "Opera"), ("opera", "Opera"),
        ("firefox", "Firefox"), ("fxios", "Firefox"),
        ("chrome", "Chrome"), ("crios", "Chrome"),
        ("safari", "Safari"),
    ]:
        if needle in u:
            return name
    return "Other"


COUNTRY_RE = re.compile(r"^[A-Z]{2}$")
# Codes proxies/CDNs use for "unknown", Tor or anonymous traffic.
NOT_COUNTRIES = {"XX", "T1", "A1", "A2", "O1", "ZZ"}


def parse_country(value: str | None) -> str | None:
    """ISO 3166-1 alpha-2 code from a proxy header, or None if missing/invalid."""
    if not value:
        return None
    v = value.strip().upper()
    if not COUNTRY_RE.match(v) or v in NOT_COUNTRIES:
        return None
    return v


def validate_target(url: str) -> str:
    url = url.strip()
    try:
        parts = urlsplit(url)
        host = parts.hostname
    except ValueError:
        raise ValueError("invalid URL")
    if parts.scheme.lower() not in ("http", "https"):
        raise ValueError("target must be an http or https URL")
    if not host:
        raise ValueError("target must include a host")
    if len(url) > 2048 or any(c in url for c in "\r\n\x00") or any(c.isspace() for c in url):
        raise ValueError("invalid URL")
    return url


def validate_code(code: str) -> str:
    if not CODE_RE.match(code):
        raise ValueError("code must be 1-32 chars of letters, digits, '-' or '_'")
    if code.lower() in RESERVED_CODES:
        raise ValueError(f"'{code}' is a reserved code")
    return code


class LinkIn(BaseModel):
    target: str
    code: str | None = None


def create_app(db_path: str | None = None, admin_token: str | None = None,
               rate_limit: int | None = None, rate_window: float | None = None,
               country_header: str | None = None) -> FastAPI:
    # Header carrying the visitor's country, set by the reverse proxy / CDN
    # (Cloudflare: CF-IPCountry; nginx GeoIP2: any header you configure).
    # Empty string disables country recording.
    if country_header is None:
        country_header = os.environ.get("COUNTRY_HEADER", "CF-IPCountry")
    # Redirect rate limit per IP hash: at most `rate_limit` requests per
    # `rate_window` seconds (0 disables). In-memory, per process.
    if rate_limit is None:
        rate_limit = int(os.environ.get("RATE_LIMIT", "60"))
    if rate_window is None:
        rate_window = float(os.environ.get("RATE_WINDOW", "60"))
    hits: dict[str, deque] = defaultdict(deque)
    last_sweep = [time.monotonic()]

    def rate_limited(key: str) -> float | None:
        """Record a hit; return seconds to wait if over the limit, else None."""
        if rate_limit <= 0:
            return None
        t = time.monotonic()
        if t - last_sweep[0] > rate_window:  # drop idle keys to bound memory
            last_sweep[0] = t
            for k in [k for k, d in hits.items() if not d or t - d[-1] > rate_window]:
                del hits[k]
        d = hits[key]
        while d and t - d[0] > rate_window:
            d.popleft()
        if len(d) >= rate_limit:
            return max(0.0, rate_window - (t - d[0]))
        d.append(t)
        return None

    db_path = db_path or os.environ.get("DB_PATH")
    admin_token = admin_token or os.environ.get("ADMIN_TOKEN")
    if not admin_token:
        raise RuntimeError("ADMIN_TOKEN environment variable is required")
    if not db_path:
        raise RuntimeError("DB_PATH environment variable is required")

    def connect() -> sqlite3.Connection:
        conn = sqlite3.connect(db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    with closing(connect()) as c, c:
        c.executescript(SCHEMA)
        # Databases created before click analytics lack the country column.
        cols = {r["name"] for r in c.execute("PRAGMA table_info(clicks)")}
        if "country" not in cols:
            c.execute("ALTER TABLE clicks ADD COLUMN country TEXT")
        # Persistent random secret; the daily salt is derived from it, so
        # IP hashes can't be reversed by brute force without the DB secret.
        c.execute("INSERT OR IGNORE INTO meta VALUES ('salt_secret', ?)",
                  (secrets.token_hex(32),))
        secret = c.execute("SELECT value FROM meta WHERE key='salt_secret'").fetchone()[0]

    def ip_hash(ip: str, now: datetime) -> str:
        day = now.strftime("%Y-%m-%d")
        salt = hmac.new(secret.encode(), day.encode(), hashlib.sha256).digest()
        return hmac.new(salt, ip.encode(), hashlib.sha256).hexdigest()

    bearer = HTTPBearer(auto_error=False)

    def require_admin(cred: HTTPAuthorizationCredentials | None = Depends(bearer)):
        if cred is None or not hmac.compare_digest(
            cred.credentials.encode(), admin_token.encode()
        ):
            raise HTTPException(401, "invalid or missing token",
                                headers={"WWW-Authenticate": "Bearer"})

    app = FastAPI(title="URL Shortener")
    api = APIRouter(prefix="/api", dependencies=[Depends(require_admin)])

    def row(r):
        return {"code": r["code"], "target": r["target"], "created_at": r["created_at"],
                "clicks": r["clicks"]}

    q = ("SELECT l.*, (SELECT COUNT(*) FROM clicks c WHERE c.code=l.code) AS clicks "
         "FROM links l")

    @api.post("/links", status_code=201)
    def create_link(body: LinkIn):
        try:
            target = validate_target(body.target)
            code = validate_code(body.code) if body.code is not None else None
        except ValueError as e:
            raise HTTPException(422, str(e))
        now = datetime.now(timezone.utc).isoformat()
        with closing(connect()) as c, c:
            if code is not None:
                try:
                    c.execute("INSERT INTO links VALUES (?,?,?)", (code, target, now))
                except sqlite3.IntegrityError:
                    raise HTTPException(409, "code already exists")
            else:
                for _ in range(20):
                    code = "".join(secrets.choice(ALPHABET) for _ in range(6))
                    if code.lower() in RESERVED_CODES:
                        continue
                    try:
                        c.execute("INSERT INTO links VALUES (?,?,?)", (code, target, now))
                        break
                    except sqlite3.IntegrityError:
                        continue
                else:
                    raise HTTPException(500, "could not generate a unique code")
        return {"code": code, "target": target, "created_at": now, "clicks": 0}

    @api.get("/links")
    def list_links():
        with closing(connect()) as c:
            return [row(r) for r in c.execute(q + " ORDER BY created_at, code")]

    @api.delete("/links/{code}", status_code=204)
    def delete_link(code: str):
        with closing(connect()) as c, c:
            cur = c.execute("DELETE FROM links WHERE code=?", (code,))
            if cur.rowcount == 0:
                raise HTTPException(404, "link not found")
            c.execute("DELETE FROM clicks WHERE code=?", (code,))

    @api.get("/links/{code}/stats")
    def link_stats(code: str, days: int = 30):
        days = max(1, min(days, 365))
        today = datetime.now(timezone.utc).date()
        start = today - timedelta(days=days - 1)
        with closing(connect()) as c:
            link = c.execute(q + " WHERE l.code=?", (code,)).fetchone()
            if link is None:
                raise HTTPException(404, "link not found")
            # clicked_at is ISO-8601 UTC, so the first 10 chars are the date.
            per_day = dict(c.execute(
                "SELECT substr(clicked_at,1,10), COUNT(*) FROM clicks "
                "WHERE code=? AND substr(clicked_at,1,10)>=? GROUP BY 1",
                (code, start.isoformat())).fetchall())
            refs = c.execute(
                "SELECT COALESCE(NULLIF(referrer,''),'(direct)') AS r, COUNT(*) AS n "
                "FROM clicks WHERE code=? GROUP BY r ORDER BY n DESC, r LIMIT 10",
                (code,)).fetchall()
            countries = c.execute(
                "SELECT COALESCE(country,'(unknown)') AS k, COUNT(*) AS n FROM clicks "
                "WHERE code=? GROUP BY k ORDER BY n DESC, k", (code,)).fetchall()
            ua = c.execute(
                "SELECT ua_family AS f, COUNT(*) AS n FROM clicks WHERE code=? "
                "GROUP BY f ORDER BY n DESC, f", (code,)).fetchall()
        return {
            **row(link),
            "clicks_per_day": [
                {"date": (start + timedelta(days=i)).isoformat(),
                 "clicks": per_day.get((start + timedelta(days=i)).isoformat(), 0)}
                for i in range(days)],
            "top_referrers": [{"referrer": r["r"], "clicks": r["n"]} for r in refs],
            "countries": [{"country": r["k"], "clicks": r["n"]} for r in countries],
            "browsers": [{"family": r["f"], "clicks": r["n"]} for r in ua],
        }

    app.include_router(api)

    @app.get("/admin", include_in_schema=False)
    def admin_page():
        return FileResponse(STATIC_DIR / "admin.html")

    @app.get("/dashboard", include_in_schema=False)
    def dashboard_page():
        return FileResponse(STATIC_DIR / "dashboard.html")

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    @app.get("/health", response_class=PlainTextResponse)
    def health():
        return "ok"

    @app.get("/{code}")
    def follow(code: str, request: Request):
        if code.lower() in RESERVED_CODES:
            raise HTTPException(404, "not found")
        now = datetime.now(timezone.utc)
        ip = request.client.host if request.client else "unknown"
        h = ip_hash(ip, now)
        wait = rate_limited(h)
        if wait is not None:
            raise HTTPException(429, "too many requests",
                                headers={"Retry-After": str(int(wait) + 1)})
        with closing(connect()) as c, c:
            r = c.execute("SELECT target FROM links WHERE code=?", (code,)).fetchone()
            if r is None:
                raise HTTPException(404, "not found")
            c.execute(
                "INSERT INTO clicks (code, clicked_at, referrer, ua_family, ip_hash, country) "
                "VALUES (?,?,?,?,?,?)",
                (code, now.isoformat(), request.headers.get("referer"),
                 ua_family(request.headers.get("user-agent")), h,
                 parse_country(request.headers.get(country_header)) if country_header else None),
            )
        return RedirectResponse(r["target"], status_code=302)

    app.state.ip_hash = ip_hash
    app.state.connect = connect
    return app


# Module-level app for uvicorn; fails fast if ADMIN_TOKEN/DB_PATH are missing.
app = create_app()
