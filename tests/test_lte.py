"""Měření kvality LTE: parsování pingu, verdikty, import lte_log.csv, dotazy a stránka Připojení."""
import time

import pytest
from fastapi.testclient import TestClient

from hlidac import lte, queries

WIN_CZ = """Příkaz PING na 1.1.1.1 s délkou 32 bajtů:
Odpověď od 1.1.1.1: bajty=32 čas=54ms TTL=57
Vypršel časový limit žádosti.
Odpověď od 1.1.1.1: bajty=32 čas=61ms TTL=57
Odpověď od 1.1.1.1: bajty=32 čas<1ms TTL=57

Statistika ping pro 1.1.1.1:
    Pakety: Odeslané = 4, Přijaté = 3, Ztracené = 1 (25% ztráta),
Přibližná doba do přijetí odezvy v milisekundách:
    Minimum = 0ms, Maximum = 61ms, Průměr = 38ms
"""
LINUX = """PING 1.1.1.1 (1.1.1.1) 56(84) bytes of data.
64 bytes from 1.1.1.1: icmp_seq=1 ttl=57 time=35.2 ms
64 bytes from 1.1.1.1: icmp_seq=2 ttl=57 time=40.8 ms

--- 1.1.1.1 ping statistics ---
2 packets transmitted, 2 received, 0% packet loss, time 1001ms
rtt min/avg/max/mdev = 35.2/38.0/40.8/2.8 ms
"""


def test_parse_ping_ignores_summary_and_timeouts():
    assert lte.parse_ping(WIN_CZ) == [54.0, 61.0, 1.0]
    assert lte.parse_ping(LINUX) == [35.2, 40.8]


def test_verdict_and_grades():
    assert lte.verdict(10, 50, None, 0) == "OK"
    assert lte.verdict(10, 50, None, 20) == "ZHORŠENÉ"
    assert lte.verdict(-2, 50, None, 0) == "ZHORŠENÉ"
    assert lte.verdict(10, 50, 3.0, 0) == "POMALÉ"
    assert lte.verdict(10, 50, None, 40) == "POMALÉ"
    assert lte.verdict(10, None, None, 100) == "VÝPADEK"
    assert lte.verdict(6, 57, None, 0, 117.4) == "ZHORŠENÉ"    # skutečné měření z 27. 11.
    assert lte.verdict(9.8, 65, 8.14, 0, 37.8) == "OK"
    assert lte.grade("rsrp", -85) == "dobrý"
    assert lte.grade("snr", -3) == "špatný"
    assert lte.grade("loss_pct", 0) == "výborná"
    assert lte.grade("latency_ms", None) == ""


@pytest.fixture()
def svc(tmp_path):
    (tmp_path / "hlidac.toml").write_text('[dns]\nport=53530\n', encoding="utf-8")
    from hlidac.__main__ import Services
    return Services(str(tmp_path))


OLD_CSV = """time,place,rsrp,rsrq,snr,latency_ms,download_mbps,error
2026-11-20T10:00:00,,-95,-12,8.5,60,7.2,
2026-11-20T10:01:00,,-96,-13,7.0,,,bez internetu
nesmysl,,,,,,,
"""
NEW_CSV = ("time,place,rsrp,rsrq,snr,latency_ms,download_mbps,error,verdikt,loss_pct,jitter_ms,router_ms,dns_ms\n"
           "2026-11-20T10:01:00,,-96,-13,7.0,,,bez internetu,VÝPADEK,100,,12,\n"
           "2026-11-20T10:02:00,kuchyn okno,-90,-11,12.0,48,,,OK,10,6,11,35\n")


def test_import_csv_old_and_new_format(svc):
    added, skipped = lte.import_csv(svc.db, "﻿" + OLD_CSV)
    assert (added, skipped) == (2, 1)
    added, skipped = lte.import_csv(svc.db, NEW_CSV)   # první řádek už je -> přeskočen
    assert (added, skipped) == (1, 1)
    with svc.db.session() as conn:
        rows = conn.execute("SELECT * FROM lte_measurements ORDER BY ts").fetchall()
    assert [r["verdict"] for r in rows] == ["OK", "VÝPADEK", "OK"]
    assert rows[2]["place"] == "kuchyn okno" and rows[2]["loss_pct"] == 10
    with pytest.raises(ValueError):
        lte.import_csv(svc.db, "a,b\n1,2\n")


def _fill(svc, minutes=180):
    t0 = int(time.time()) - minutes * 60
    with svc.db.session() as conn:
        for i in range(minutes):
            down = 100 <= i < 104
            lte.save(conn, t0 + i * 60, {
                "rsrp": -95, "rsrq": -12, "snr": 8.0 + (i % 5),
                "latency_ms": None if down else 50 + i % 30, "loss_pct": 100 if down else (10 if i % 10 == 0 else 0),
                "jitter_ms": 5, "router_ms": 12, "dns_ms": 40,
                "download_mbps": 7.5 if i % 30 == 0 else None,
            }, "bez internetu" if down else "")


def test_queries(svc):
    _fill(svc)
    with svc.db.session() as conn:
        s = queries.lte_summary(conn, 24)
        assert s["count"] == 180 and s["verdicts"]["VÝPADEK"] == 4
        assert s["rsrp"] == -95 and s["download_mbps"] == 7.5
        out = queries.lte_outages(conn, 24)
        assert len(out) == 1 and out[0]["minutes"] == 4
        ser = queries.lte_series(conn, 24)
        assert ser["step"] == 600 and len(ser["buckets"]) == len(ser["series"]["latency_ms"]) == 144
        assert sum(n or 0 for n in ser["series"]["n"]) == 180
        hours = queries.lte_by_hour(conn, 30)
        assert len(hours) == 24 and sum(h["n"] for h in hours) == 180


def test_measure_without_router_password(svc, monkeypatch):
    monkeypatch.setattr(lte, "ping", lambda host, count=10: (42.0, 0, 3.0) if count == 10 else (2.0, 0, None))
    monkeypatch.setattr(lte, "dns_time", lambda server, timeout=3.0: 33)
    monkeypatch.setattr(lte, "download_mbps", lambda mb: 8.4)
    st = lte.load_settings(svc.db)
    assert st.enabled is False and st.password == "" and st.speedtest_minutes == 30
    res = svc.lte.measure(st)
    assert res["verdict"] == "OK" and res["download_mbps"] == 8.4 and res["error"] == ""
    res = svc.lte.measure(st)                     # test rychlosti jen jednou za interval
    assert res.get("download_mbps") is None
    with svc.db.session() as conn:
        assert conn.execute("SELECT COUNT(*) FROM lte_measurements").fetchone()[0] in (1, 2)


def test_connection_page_settings_and_import(svc):
    from hlidac.web.app import create_app
    client = TestClient(create_app(svc))
    client.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})

    r = client.get("/connection")
    assert r.status_code == 200 and "Měření je vypnuté" in r.text

    r = client.post("/connection/settings", data={
        "enabled": "1", "router_url": "http://192.168.1.1", "password": "routerheslo",
        "interval": "60", "speedtest_minutes": "60", "speedtest_mb": "5"})
    assert r.status_code == 200 and "Nastavení uloženo" in r.text
    st = lte.load_settings(svc.db)
    assert st.enabled and st.password == "routerheslo" and st.speedtest_mb == 5
    assert "routerheslo" not in r.text                         # heslo se do stránky nevypisuje
    client.post("/connection/settings", data={"enabled": "1", "password": ""})
    assert lte.load_settings(svc.db).password == "routerheslo"  # prázdné pole heslo nemaže
    client.post("/connection/settings", data={"enabled": "", "clear_password": "1"})
    st = lte.load_settings(svc.db)
    assert not st.enabled and st.password == ""

    r = client.post("/connection/import", files={"file": ("lte_log.csv", NEW_CSV.encode(), "text/csv")})
    assert r.status_code == 200 and "Importováno 2 měření" in r.text

    _fill(svc)
    for path in ["/connection", "/connection?hours=1", "/connection?hours=168", "/connection?hours=720"]:
        assert client.get(path).status_code == 200, path
    assert client.get("/api/lte/summary").json()["count"] == 180
    assert len(client.get("/api/lte/by-hour").json()) == 24
    assert client.get("/api/lte/outages").json()[0]["minutes"] == 4
    assert "lte" in client.get("/api/status").json()


def test_local_network_down_is_not_lte_outage(svc, monkeypatch):
    monkeypatch.setattr(lte, "ping", lambda host, count=10: (None, 100, None))
    monkeypatch.setattr(lte, "dns_time", lambda server, timeout=3.0: None)
    st = lte.load_settings(svc.db)
    st.speedtest_minutes = 0
    assert svc.lte.measure(st)["verdict"] == "BEZ SÍTĚ"
    with svc.db.session() as conn:
        assert queries.lte_outages(conn, 24) == []
        s = queries.lte_summary(conn, 24)
    assert s["verdicts"]["BEZ SÍTĚ"] == 1 and s["ok_pct"] is None


ROUTER_500 = ("TP Link Router MR - Response with error; Request 1&1&1&1\r\n[WAN_LTE_LINK_CFG#2,1,0,0,0,0#0,0,0,0,0,0]0,5"
              "\r\nenable\r\nconnectStatus - Response <html><head><title>500 Internal Server Error</title></head>"
              "<body><center><h1>500 Internal Server Error</h1></center></body></html>")


def test_router_error_text_is_short():
    assert lte.router_error_text(Exception(ROUTER_500)) == "router dočasně nevydal údaje o signálu (chyba 500)"
    assert "odmítl přihlášení" in lte.router_error_text(
        Exception("TP Link Router MR - Login failed. Generic error code: 71234"))
    assert lte.router_error_text(Exception(
        "HTTPConnectionPool(host='192.168.1.1', port=80): Read timed out. (read timeout=30)")) == "router neodpověděl včas"
    other = lte.router_error_text(Exception("x" * 500))
    assert len(other) <= 121 and other.endswith("…")


def test_router_read_error_is_not_alarm(svc, monkeypatch):
    class Broken:
        model = None

        def __init__(self, *a, **kw):
            self.url, self.password = "http://192.168.1.1", "heslo"

        def read(self, **kw):
            raise Exception(ROUTER_500)

        def failed(self):
            pass

    monkeypatch.setattr(lte, "RouterSignal", Broken)
    monkeypatch.setattr(lte, "ping", lambda host, count=10: (42.0, 0, 3.0) if count == 10 else (2.0, 0, None))
    monkeypatch.setattr(lte, "dns_time", lambda server, timeout=3.0: 33)
    st = lte.load_settings(svc.db)
    st.password, st.router_url, st.speedtest_minutes = "heslo", "http://192.168.1.1", 0
    res = svc.lte.measure(st)
    assert res["verdict"] == "OK"
    assert res["error"] == "router: router dočasně nevydal údaje o signálu (chyba 500)"
    assert svc.lte.last_error is None and "chyba 500" in svc.lte.last_router_error
    with svc.db.session() as conn:
        stored = conn.execute("SELECT error FROM lte_measurements ORDER BY ts DESC LIMIT 1").fetchone()[0]
    assert "<html>" not in stored and len(stored) < 100

    # bez internetu zůstává poplach i s chybou routeru
    monkeypatch.setattr(lte, "ping", lambda host, count=10: (None, 100, None) if count == 10 else (2.0, 0, None))
    svc.lte.measure(st)
    assert "bez internetu" in svc.lte.last_error and svc.lte.last_router_error is None


def test_connection_page_router_error_banner(svc):
    from hlidac.web.app import create_app
    client = TestClient(create_app(svc))
    client.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    svc.db.set_setting("lte_enabled", "1")
    svc.lte.last_router_error = "router: router dočasně nevydal údaje o signálu (chyba 500)"
    r = client.get("/connection")
    assert r.status_code == 200
    assert "Připojení k internetu je v pořádku" in r.text and "(chyba 500)" in r.text
    assert '<div class="alert-banner"><strong>Poslední měření' not in r.text
