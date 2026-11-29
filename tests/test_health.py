"""Hlídač hlídá sám sebe: mezery v běhu, nefunkční DNS senzor, volání hlídací služby."""
import json

import pytest

from hlidac import health, notify
from hlidac.__main__ import Services


class FakeDNS:
    def __init__(self):
        self.running = True
        self.error = None


@pytest.fixture
def svc(tmp_path):
    return Services(str(tmp_path))


def alerts(svc):
    with svc.db.session() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM alerts WHERE type='health' ORDER BY id")]


def test_startup_gap_crash_vs_clean(svc):
    db = svc.db
    assert health.check_startup_gap(db, 1_000_000) is None          # první start
    db.set_setting("alive_ts", str(1_000_000))
    assert health.check_startup_gap(db, 1_000_000 + 300) is None    # krátká mezera (restart)
    db.set_setting("alive_ts", str(1_000_000))
    assert health.check_startup_gap(db, 1_000_000 + 3 * 3600) == 3 * 3600
    a = alerts(svc)[-1]
    assert a["severity"] == "warn" and "3 h" in a["title"] and "spadl" in a["detail"]
    db.set_setting("alive_ts", str(2_000_000))
    db.set_setting("clean_stop", "1")
    health.check_startup_gap(db, 2_000_000 + 7200)
    assert alerts(svc)[-1]["severity"] == "info"


def test_services_stop_marks_clean(svc):
    svc.health.stop(clean=True)
    assert svc.db.get_setting("clean_stop") == "1"


def test_dns_down_alert_once_and_recovery(svc):
    dns = FakeDNS()
    h = health.HealthMonitor(svc.db, dns)
    dns.running, dns.error = False, "port 53 obsazený"
    h.tick(1000)
    h.tick(1000 + 200)
    assert not alerts(svc)
    h.tick(1000 + 400)
    h.tick(1000 + 460)
    a = alerts(svc)
    assert len(a) == 1 and a[0]["severity"] == "high" and "port 53" in a[0]["detail"]
    dns.running = True
    h.tick(1000 + 520)
    assert "znovu běží" in alerts(svc)[-1]["title"]


def test_ping_only_when_healthy_and_fail_for_healthchecks(svc, monkeypatch):
    calls = []

    class Resp:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self, n=-1): return b"OK"
    monkeypatch.setattr(health.urllib.request, "urlopen", lambda req, timeout: calls.append(req.full_url) or Resp())
    dns = FakeDNS()
    h = health.HealthMonitor(svc.db, dns)
    svc.db.set_setting("health_ping_url", "https://hc-ping.com/abc")
    h.tick(10_000)
    h.tick(10_060)                                   # do 5 minut znovu nevolá
    assert calls == ["https://hc-ping.com/abc"] and h.last_ping_ok
    dns.running = False
    h.tick(10_400)
    assert calls[-1] == "https://hc-ping.com/abc/fail"
    svc.db.set_setting("health_ping_url", "https://kuma.local/api/push/x")
    h.tick(11_000)
    assert calls[-1].endswith("/fail")               # jiná služba: při problému se nevolá vůbec


def test_health_alert_is_sent_and_formatted(svc):
    st = notify.load_settings(svc.db)
    assert notify.wanted({"type": "health", "severity": "warn"}, st)
    svc.db.set_setting("notify_health", "0")
    st = notify.load_settings(svc.db)
    assert not notify.wanted({"type": "health", "severity": "warn"}, st)
    assert notify.wanted({"type": "health", "severity": "high"}, st)
    a = {"type": "health", "ts": 1_000_000, "title": "Hlídač neběžel 3 h", "device": None,
         "detail": json.dumps({"od": "1.1. 10:00", "do": "1.1. 13:00", "příčina": "pád"}, ensure_ascii=False)}
    title, body = notify.format_alert(a, st)
    assert title == "Hlídač: Stav Hlídače" and "Od: 1.1. 10:00" in body and "Příčina: pád" in body


def test_settings_save_ping_url(svc):
    from fastapi.testclient import TestClient
    from hlidac.web import app as webapp
    c = TestClient(webapp.create_app(svc))
    c.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    c.post("/settings/notify", data={"health_url": "https://hc-ping.com/abc", "health": "1", "gui_password": "tajneheslo"})
    assert svc.db.get_setting("health_ping_url") == "https://hc-ping.com/abc"
    assert "hc-ping.com" in c.get("/settings").text
    c.post("/settings/notify", data={"health_url": "javascript:alert(1)", "gui_password": "tajneheslo"})
    assert svc.db.get_setting("health_ping_url") == "https://hc-ping.com/abc"
