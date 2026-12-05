"""Po aktualizaci nesmí prohlížeč použít staré app.css / app.js z mezipaměti."""
import re

from fastapi.testclient import TestClient

from hlidac.__main__ import Services
from hlidac.web import app as webapp


def test_styly_maji_otisk_v_adrese(tmp_path):
    c = TestClient(webapp.create_app(Services(str(tmp_path))))
    v = webapp.asset_version()
    assert re.fullmatch(r"[0-9a-f]{10}", v)
    setup = c.get("/setup").text
    assert f"/static/app.css?v={v}" in setup
    c.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    page = c.get("/").text
    assert f"/static/app.css?v={v}" in page and f"/static/app.js?v={v}" in page
    assert c.get(f"/static/app.css?v={v}").status_code == 200
