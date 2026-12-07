"""5g: Hlídač na telefonu – ikona na plochu (manifest) a obsah stránky před menu."""
import json

from fastapi.testclient import TestClient


def _svc(tmp_path):
    (tmp_path / "hlidac.toml").write_text('[dns]\nport=53532\n', encoding="utf-8")
    from hlidac.__main__ import Services
    return Services(str(tmp_path))


def test_manifest_a_ikony_bez_prihlaseni(tmp_path):
    from hlidac.web.app import create_app
    anon = TestClient(create_app(_svc(tmp_path)))
    r = anon.get("/static/manifest.webmanifest")
    assert r.status_code == 200 and "manifest+json" in r.headers["content-type"]
    m = json.loads(r.content)
    assert m["start_url"] == "/" and m["display"] == "standalone"
    assert set(m) <= {"name", "short_name", "description", "start_url", "scope", "display",
                      "background_color", "theme_color", "lang", "icons"}       # žádná data o síti
    for icon in m["icons"] + [{"src": "/static/apple-touch-icon.png"}]:
        res = anon.get(icon["src"])
        assert res.status_code == 200 and res.content[:4] == b"\x89PNG"
    assert anon.get("/", follow_redirects=False).status_code in (303, 307, 401)   # data dál jen po přihlášení


def test_stranky_odkazuji_manifest_a_menu(tmp_path):
    from hlidac.web.app import create_app
    c = TestClient(create_app(_svc(tmp_path)))
    c.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    html = c.get("/stav").text
    assert 'rel="manifest" href="/static/manifest.webmanifest"' in html
    assert 'href="#menu"' in html and 'id="menu"' in html
    css = c.get("/static/app.css").text
    assert "main { order: -1" in css
