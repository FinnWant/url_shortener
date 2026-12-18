"""Dashboard page: served without auth (token is entered in the page), uses only
local assets, and is built on the links + stats API whose shape it relies on."""
import re

import pytest
from fastapi.testclient import TestClient

from app.main import create_app

TOKEN = "s3cret"
H = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def client(tmp_path):
    return TestClient(create_app(db_path=str(tmp_path / "t.db"), admin_token=TOKEN),
                      follow_redirects=False)


def test_dashboard_page_served(client):
    r = client.get("/dashboard")
    assert r.status_code == 200 and "text/html" in r.headers["content-type"]
    for asset in re.findall(r'(?:src|href)="(/static/[^"]+)"', r.text):
        assert client.get(asset).status_code == 200, asset
    assert "/static/dashboard.js" in r.text and "/static/chart.js" in r.text


def test_dashboard_has_no_external_assets(client):
    for path in ["/dashboard", "/static/dashboard.js", "/static/dashboard.css"]:
        text = client.get(path).text
        assert not re.search(r"https?://(?!www\.w3\.org)", text), path


def test_dashboard_js_uses_stats_api_safely(client):
    js = client.get("/static/dashboard.js").text
    assert '"/api/links"' in js
    assert "/stats?days=" in js and "encodeURIComponent" in js
    assert "Authorization" in js and "sessionStorage" in js
    assert "innerHTML" not in js  # untrusted targets/referrers go via textContent
    # Every stats field the page reads exists in the real API response (below).
    for field in ["clicks_per_day", "countries", "top_referrers"]:
        assert f"s.{field}" in js


def test_dashboard_is_reserved_code(client):
    r = client.post("/api/links", json={"target": "https://e.com", "code": "Dashboard"}, headers=H)
    assert r.status_code == 422


@pytest.mark.parametrize("days", [7, 30, 90])
def test_stats_contract_for_dashboard_ranges(client, days):
    client.post("/api/links", json={"target": "https://e.com", "code": "a"}, headers=H)
    client.get("/a", headers={"CF-IPCountry": "SE", "Referer": "https://r.test/"})
    links = client.get("/api/links", headers=H).json()
    assert [l["code"] for l in links] == ["a"] and links[0]["target"] == "https://e.com"
    s = client.get(f"/api/links/a/stats?days={days}", headers=H).json()
    assert len(s["clicks_per_day"]) == days
    assert set(s["clicks_per_day"][0]) == {"date", "clicks"}
    assert s["clicks_per_day"][-1]["clicks"] == 1 and s["clicks"] == 1
    assert s["countries"] == [{"country": "SE", "clicks": 1}]
    assert s["top_referrers"] == [{"referrer": "https://r.test/", "clicks": 1}]


def test_admin_links_to_dashboard(client):
    assert 'href="/dashboard"' in client.get("/admin").text
