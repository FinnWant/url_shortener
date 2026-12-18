"""Click analytics: each redirect records time, referrer and country."""
import sqlite3
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from app.main import create_app, parse_country

TOKEN = "s3cret"
H = {"Authorization": f"Bearer {TOKEN}"}


def make(tmp_path, **kw):
    db = str(tmp_path / "t.db")
    c = TestClient(create_app(db_path=db, admin_token=TOKEN, **kw), follow_redirects=False)
    c.db = db
    assert c.post("/api/links", json={"target": "https://example.com", "code": "abc"},
                  headers=H).status_code == 201
    return c


def clicks(client):
    with sqlite3.connect(client.db) as c:
        c.row_factory = sqlite3.Row
        return [dict(r) for r in c.execute("SELECT * FROM clicks ORDER BY id")]


@pytest.fixture
def client(tmp_path):
    return make(tmp_path)


def test_redirect_records_time_referrer_country(client):
    before = datetime.now(timezone.utc)
    r = client.get("/abc", headers={"Referer": "https://ref.test/x", "CF-IPCountry": "de"})
    after = datetime.now(timezone.utc)
    assert r.status_code == 302
    [row] = clicks(client)
    assert row["referrer"] == "https://ref.test/x"
    assert row["country"] == "DE"
    assert before <= datetime.fromisoformat(row["clicked_at"]) <= after


def test_missing_or_bogus_country_is_unknown(client):
    client.get("/abc")
    client.get("/abc", headers={"CF-IPCountry": "XX"})
    client.get("/abc", headers={"CF-IPCountry": "<script>"})
    assert [r["country"] for r in clicks(client)] == [None, None, None]


@pytest.mark.parametrize("raw,expected", [
    ("us", "US"), (" GB ", "GB"), ("T1", None), ("", None), (None, None),
    ("USA", None), ("1A", None),
])
def test_parse_country(raw, expected):
    assert parse_country(raw) == expected


def test_country_header_configurable(tmp_path):
    c = make(tmp_path, country_header="X-Country-Code")
    c.get("/abc", headers={"CF-IPCountry": "FR", "X-Country-Code": "NL"})
    assert clicks(c)[0]["country"] == "NL"


def test_country_header_disabled(tmp_path):
    c = make(tmp_path, country_header="")
    c.get("/abc", headers={"CF-IPCountry": "FR"})
    assert clicks(c)[0]["country"] is None


def test_unknown_code_records_nothing(client):
    assert client.get("/nope", headers={"CF-IPCountry": "DE"}).status_code == 404
    assert clicks(client) == []


def test_stats_endpoint_reports_countries(client):
    for cc in ["DE", "DE", "US", None]:
        client.get("/abc", headers={"CF-IPCountry": cc} if cc else {})
    s = client.get("/api/links/abc/stats", headers=H).json()
    assert s["clicks"] == 4
    assert s["countries"] == [{"country": "DE", "clicks": 2},
                              {"country": "(unknown)", "clicks": 1},
                              {"country": "US", "clicks": 1}]
    assert s["clicks_per_day"][-1]["clicks"] == 4
    assert s["top_referrers"] == [{"referrer": "(direct)", "clicks": 4}]


def test_stats_requires_token_and_known_code(client):
    assert client.get("/api/links/abc/stats").status_code == 401
    assert client.get("/api/links/zzz/stats", headers=H).status_code == 404


def test_old_database_is_migrated(tmp_path):
    db = str(tmp_path / "old.db")
    with sqlite3.connect(db) as c:  # schema from before country tracking
        c.executescript("""
            CREATE TABLE links (code TEXT PRIMARY KEY, target TEXT NOT NULL, created_at TEXT NOT NULL);
            CREATE TABLE clicks (id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT NOT NULL,
                clicked_at TEXT NOT NULL, referrer TEXT, ua_family TEXT NOT NULL, ip_hash TEXT NOT NULL);
            INSERT INTO links VALUES ('old', 'https://example.org', '2026-01-01T00:00:00+00:00');
            INSERT INTO clicks (code, clicked_at, referrer, ua_family, ip_hash)
                VALUES ('old', '2026-01-01T00:00:00+00:00', NULL, 'Chrome', 'h');
        """)
    c = TestClient(create_app(db_path=db, admin_token=TOKEN), follow_redirects=False)
    c.get("/old", headers={"CF-IPCountry": "JP"})
    s = c.get("/api/links/old/stats", headers=H).json()
    assert s["clicks"] == 2
    assert {"country": "JP", "clicks": 1} in s["countries"]
    assert {"country": "(unknown)", "clicks": 1} in s["countries"]
    # Restarting on an already-migrated DB is fine.
    create_app(db_path=db, admin_token=TOKEN)
