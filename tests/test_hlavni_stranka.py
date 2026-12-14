"""Nová hlavní stránka: „Vše v pořádku“ / „N věcí k vyřešení“ a levé menu podrobností."""
import time

import pytest
from fastapi.testclient import TestClient

from hlidac import home, wifi
from hlidac.store import upsert_device


@pytest.fixture()
def svc(tmp_path):
    (tmp_path / "hlidac.toml").write_text('[dns]\nport=53530\n', encoding="utf-8")
    from hlidac.__main__ import Services
    s = Services(str(tmp_path))
    s.db.set_setting("devices_baseline_until", "0")
    return s


def client(svc):
    from hlidac.web.app import create_app
    c = TestClient(create_app(svc))
    c.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    return c


def measure(svc, ts, verdict, latency=40.0, rsrp=-90.0, snr=12.0):
    with svc.db.session() as conn:
        conn.execute("INSERT INTO lte_measurements(ts, rsrp, snr, latency_ms, verdict, source) VALUES(?,?,?,?,?,?)",
                     (ts, rsrp, snr, latency, verdict, "hlidac"))


def build(svc, now=None):
    with svc.db.session() as conn:
        return home.build(conn, svc, now)


def test_all_ok(svc):
    h = build(svc)
    assert h["ok"] and h["headline"] == "Vše v pořádku" and not h["issues"]
    labels = [c["label"] for c in h["checks"]]
    assert labels == ["Internet", "Signál LTE", "Zařízení v síti", "Hlídač"]
    hl = next(c for c in h["checks"] if c["label"] == "Hlídač")
    assert hl["note"] == "Upozornění do mobilu nejsou nastavená" and hl["tone"] == "warn"


@pytest.fixture(autouse=True)
def dns_running(monkeypatch):
    from hlidac.dns_sensor import DNSSensor
    monkeypatch.setattr(DNSSensor, "running", property(lambda self: True))


def test_unknown_device_is_an_issue_with_action(svc):
    with svc.db.session() as conn:
        upsert_device(conn, "192.168.1.2", "aa:bb:cc:00:00:01", 900, alert_new=False)
        wifi.sync(conn, [{"mac": "aa:bb:cc:00:00:01", "ip": "192.168.1.2", "hostname": None, "conn": "wifi_5g"}], 900)
        wifi.sync(conn, [{"mac": "aa:bb:cc:00:00:01", "ip": "192.168.1.2", "hostname": None, "conn": "wifi_5g"},
                         {"mac": "aa:bb:cc:00:00:57", "ip": "192.168.1.57", "hostname": "Galaxy-S24", "conn": "wifi_5g"},
                         {"mac": "aa:bb:cc:00:00:99", "ip": "192.168.0.9", "hostname": None, "conn": "guest_2g"}], 1000)
    h = build(svc)
    assert h["headline"] == "1 věc k vyřešení"                       # host v síti pro hosty se nepočítá
    issue = h["issues"][0]
    assert issue["level"] == "high" and "Wi-Fi 5 GHz" in issue["title"] and "Galaxy-S24" in issue["text"]
    web = client(svc)
    page = web.get("/").text
    assert "1 věc k vyřešení" in page and "Je to moje zařízení" in page
    assert "1 neznámé" in page                                        # odznak v levém menu
    dev_id = int(issue["actions"][0]["post"].split("/")[2])
    r = web.post(f"/devices/{dev_id}/known", data={"known": "1", "next": "/"}, follow_redirects=False)
    assert r.headers["location"] == "/"
    assert "Vše v pořádku" in web.get("/").text
    # „next“ jinam než na hlavní stránku se ignoruje (žádné přesměrování podle formuláře)
    r = web.post(f"/devices/{dev_id}/known", data={"known": "1", "next": "https://evil.example"}, follow_redirects=False)
    assert r.headers["location"] == f"/devices/{dev_id}"


def test_degraded_connection_since_first_bad_measurement(svc):
    svc.db.set_setting("lte_enabled", "1")
    now = int(time.time())
    for i, v in enumerate(["OK", "OK", "ZHORŠENÉ", "ZHORŠENÉ", "ZHORŠENÉ"]):
        measure(svc, now - 300 + i * 60, v, latency=40 if v == "OK" else 180)
    h = build(svc, now)
    issue = next(i for i in h["issues"] if i["key"] == "signal")
    since = time.strftime("%H:%M", time.localtime(now - 300 + 120))
    assert issue["level"] == "warn" and since in issue["title"] and "180 ms" in issue["text"]
    assert "obvyklých 40 ms" in issue["text"] and h["internet_ok"]


def test_outage_is_high_and_first(svc):
    svc.db.set_setting("lte_enabled", "1")
    svc.lte.router_auth_paused = True
    now = int(time.time())
    measure(svc, now - 120, "OK")
    measure(svc, now - 60, "VÝPADEK", latency=None)
    h = build(svc, now)
    assert [i["key"] for i in h["issues"]] == ["internet", "router"]
    assert not h["internet_ok"] and h["headline"] == "2 věci k vyřešení"
    assert next(c for c in h["checks"] if c["label"] == "Signál LTE")["value"] == "Nečte se"


def test_stale_measurement_says_nothing_about_now(svc):
    svc.db.set_setting("lte_enabled", "1")
    now = int(time.time())
    measure(svc, now - 3600, "VÝPADEK", latency=None)
    h = build(svc, now)
    assert h["ok"] and h["checks"][0]["value"] == "Neměří se"


def test_dns_not_running_is_an_issue(svc, monkeypatch):
    from hlidac.dns_sensor import DNSSensor
    monkeypatch.setattr(DNSSensor, "running", property(lambda self: False))
    h = build(svc)
    assert h["issues"][0]["key"] == "dns" and not h["internet_ok"]


def test_sidebar_on_every_page(svc):
    svc.db.set_setting("lte_enabled", "1")
    measure(svc, int(time.time()) - 60, "OK")
    web = client(svc)
    for path, active in [("/", "Přehled"), ("/devices", "Zařízení"), ("/sit", "Provoz sítě"),
                         ("/domains", "Domény"), ("/domains?category=privacy", "Domény"),     # Telemetrie je od 1.25.0 záložka Domén
                         ("/connection", "Připojení"), ("/router", "Router"), ("/alerts", "Upozornění"),
                         ("/settings", "Nastavení")]:
        page = web.get(path).text
        assert 'aria-label="Podrobnosti"' in page, path
        assert f'aria-current="page"><span>{active}</span>' in page, path
    conn_page = web.get("/connection").text
    for anchor in ('id="signal"', 'id="vypadky"'):
        assert anchor in conn_page
    router_page = web.get("/router").text                 # od 1.22.0 nastavení měření a SMS na stránce Router
    for anchor in ('id="nastaveni"', 'id="sms"'):
        assert anchor in router_page
    # od 1.24.0 Aktualizace a Zálohy na vlastních stránkách (stejná id oddílů)
    assert 'id="update"' in web.get("/aktualizace").text and 'id="backup"' in web.get("/zalohy").text
