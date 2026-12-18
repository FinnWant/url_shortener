import re
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import create_app

STATIC = Path(__file__).resolve().parent.parent / "app" / "static"


def client(tmp_path):
    return TestClient(create_app(db_path=str(tmp_path / "t.db"), admin_token="x"),
                      follow_redirects=False)


def test_dashboard_page_served(tmp_path):
    r = client(tmp_path).get("/dashboard")
    assert r.status_code == 200
    assert "/static/dashboard.js" in r.text and "/static/chart.js" in r.text
    assert "/static/dashboard.css" in r.text


def test_assets_served(tmp_path):
    c = client(tmp_path)
    for name in ("dashboard.js", "dashboard.css", "chart.js"):
        assert c.get(f"/static/{name}").status_code == 200


def test_js_uses_stats_api_and_shared_key():
    js = (STATIC / "dashboard.js").read_text()
    assert "/api/links" in js and "/stats?days=" in js
    key = re.search(r'const KEY = "([^"]+)"', (STATIC / "admin.js").read_text()).group(1)
    assert f'KEY = "{key}"' in js
    for days in ("7", "30", "90"):
        assert f'value="{days}"' in (STATIC / "dashboard.html").read_text()


def test_no_external_urls():
    for name in ("dashboard.html", "dashboard.js", "dashboard.css"):
        assert not re.search(r"(https?:)?//[a-z0-9]", (STATIC / name).read_text(), re.I), name


def test_admin_links_to_dashboard():
    assert 'href="/dashboard"' in (STATIC / "admin.html").read_text()
