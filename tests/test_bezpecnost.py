"""Přihlášení, relace, omezení pokusů, původ formulářů, srozumitelné chyby a údržba dat."""
import io
import socket
import time
import urllib.error

import pytest
from fastapi.testclient import TestClient

from hlidac import notify
from hlidac.__main__ import Services
from hlidac.web import app as webapp

PW = {"password": "tajneheslo", "password2": "tajneheslo"}


@pytest.fixture
def svc(tmp_path):
    return Services(str(tmp_path))


def client_for(svc, **kw):
    return TestClient(webapp.create_app(svc), **kw)


def test_logout_invalidates_old_cookie(svc):
    c = client_for(svc)
    c.post("/setup", data=PW)
    stolen = dict(c.cookies)
    assert c.get("/api/summary").status_code == 200
    c.post("/logout")
    other = client_for(svc)
    other.cookies.update(stolen)
    assert other.get("/api/summary").status_code == 401


def test_password_change_logs_out_other_devices(svc):
    a = client_for(svc)
    a.post("/setup", data=PW)
    b = client_for(svc)
    b.post("/login", data={"password": "tajneheslo"})
    assert b.get("/api/summary").status_code == 200
    r = a.post("/settings/password", data={"old": "tajneheslo", "new": "noveheslo123"})
    assert "odhl" in r.text
    assert a.get("/api/summary").status_code == 200      # kdo heslo měnil, zůstává přihlášen
    assert b.get("/api/summary").status_code == 401


def test_login_rate_limit(svc):
    client_for(svc).post("/setup", data=PW)
    c = client_for(svc)
    for _ in range(webapp.LOGIN_MAX_PER_CLIENT):
        assert c.post("/login", data={"password": "spatne"}).status_code == 401
    r = c.post("/login", data={"password": "tajneheslo"})
    assert r.status_code == 429 and "Příliš mnoho" in r.text


def test_setup_only_from_local_computer(svc):
    c = client_for(svc, client=("192.168.1.50", 50000))
    r = c.post("/setup", data=PW)
    assert r.status_code == 403 and "localhost" in r.text
    assert svc.db.get_setting("password_hash") is None


def test_foreign_origin_post_rejected(svc):
    c = client_for(svc)
    c.post("/setup", data=PW)
    r = c.post("/settings/notify", data={"channel": "ntfy"}, headers={"Origin": "http://evil.example"})
    assert r.status_code == 403
    r = c.post("/settings/notify", data={"channel": "ntfy"}, headers={"Origin": "http://testserver"})
    assert r.status_code == 200


def test_bad_number_in_form_shows_message(svc):
    c = client_for(svc)
    c.post("/setup", data=PW)
    r = c.post("/settings/notify", data={"channel": "ntfy", "outage_min": "abc"},
               headers={"Referer": "http://testserver/settings#notify"}, follow_redirects=False)
    assert r.status_code == 303
    # oddíl se v 1.23.0 přestěhoval na /mobil – stará záložka vede tam, kotva zůstává
    assert r.headers["location"].startswith("/mobil?msg=") and r.headers["location"].endswith("#notify")
    # cizí Referer nesmí přesměrovat ven
    r = c.post("/settings/notify", data={"outage_min": "abc"}, follow_redirects=False,
               headers={"Referer": "http://testserver//evil.example/x"})
    assert r.headers["location"].startswith("/settings")


@pytest.mark.parametrize("exc,channel,expect", [
    (urllib.error.HTTPError("u", 401, "x", {}, io.BytesIO()), "telegram", "token"),
    (urllib.error.HTTPError("u", 400, "x", {}, io.BytesIO()), "telegram", "chat ID"),
    (urllib.error.HTTPError("u", 403, "x", {}, io.BytesIO()), "ntfy", "token"),
    (urllib.error.URLError(socket.gaierror(-2, "x")), "ntfy", "internetu"),
    (urllib.error.URLError(ConnectionResetError(10054, "x")), "telegram", "přerušeno"),
    (TimeoutError(), "telegram", "včas"),
])
def test_describe_error(exc, channel, expect):
    assert expect in notify.describe_error(exc, channel)


def test_retention_keeps_two_years_of_lte(svc):
    from hlidac.store import apply_retention
    t = int(time.time())
    with svc.db.session() as conn:
        for age_days in (10, 400, 800):
            conn.execute("INSERT INTO lte_measurements(ts, snr, verdict, source) VALUES(?, 5, 'OK', 'test')", (t - age_days * 86400,))
            conn.execute("INSERT INTO stats_hourly(bucket, device_id, category, queries) VALUES(?, 1, 'x', 1)",
                         (t - age_days * 86400,))
    apply_retention(svc.db, 30)
    with svc.db.session() as conn:
        assert conn.execute("SELECT COUNT(*) FROM lte_measurements").fetchone()[0] == 2
        assert conn.execute("SELECT COUNT(*) FROM stats_hourly").fetchone()[0] == 2


def test_workflows_pinned_and_least_privilege():
    """Bezpečnostní analýza 12. 12. 2026: cizí akce jen na pevný commit (tag se dá přesunout),
    každý workflow má vlastní oprávnění a zápis má jen posun větve stabilni."""
    import re
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent / ".github" / "workflows"
    for wf in root.glob("*.yml"):
        text = wf.read_text(encoding="utf-8")
        for ref in re.findall(r"uses:\s*(\S+)", text):
            assert re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", ref), f"{wf.name}: {ref} není připnutá na commit"
        assert re.search(r"^permissions:", text, re.M), f"{wf.name}: chybí permissions"
        if wf.name == "uklid-vetvi.yml":
            # jediná výjimka (23. 12. 2026): ruční úklid větví, spouští se jen tlačítkem, nikdy z pull requestu
            trigger = text.split("on:", 1)[1].split("permissions:")[0]
            assert "workflow_dispatch" in trigger and not re.search(r"\b(push|pull_request\w*|schedule):", trigger), \
                "uklid-vetvi.yml smí mít právo zápisu jen při ručním spuštění"
        elif wf.name != "stabilni.yml":
            assert "write" not in text.split("jobs:")[0], f"{wf.name}: zápis jen pro stabilni.yml"
