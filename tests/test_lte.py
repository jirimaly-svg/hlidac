"""Měření kvality LTE: parsování pingu, verdikty, import lte_log.csv, dotazy a stránka Připojení."""
import sys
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
    assert st.enabled is False and st.password == "" and st.speedtest_minutes == 180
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


NET_STATUS = {"smsUnreadCount": "2", "ussdStatus": "0", "sigLevel": "3", "rfInfoRsrp": "-92",
              "rfInfoRsrq": "-11", "rfInfoSnr": "54", "rfInfoBand": "20", "rfInfoChannel": "6300",
              "rfInfoPci": "211", "rfInfoDlBandwidth": "10", "imsi": "230031234567890"}


def test_cell_fields_pick_identity_and_hide_sim():
    info, names = lte.cell_fields(NET_STATUS)
    assert info == {"rfInfoBand": "20", "rfInfoChannel": "6300", "rfInfoPci": "211", "rfInfoDlBandwidth": "10"}
    assert "imsi" in names and "230031234567890" not in str(info)    # citlivé pole jen jménem, bez hodnoty
    key = lte.cell_key(info)
    assert key == "rfInfoBand=20|rfInfoChannel=6300|rfInfoPci=211"    # šířka pásma do identity nepatří
    assert lte.cell_key({}) == ""


def test_record_cell_only_on_change(svc):
    a = {"info": {"rfInfoPci": "211"}, "key": "rfInfoPci=211"}
    b = {"info": {"rfInfoPci": "99"}, "key": "rfInfoPci=99"}
    with svc.db.session() as conn:
        assert lte.record_cell(conn, 1000, a) is False                # první záznam není přepnutí
        assert lte.record_cell(conn, 1060, a) is False
        assert lte.record_cell(conn, 1120, b) is True
        assert lte.record_cell(conn, 1180, {"info": {}, "key": ""}) is False
        rows = conn.execute("SELECT first_ts, last_ts, key FROM lte_cells ORDER BY id").fetchall()
    assert [tuple(r) for r in rows] == [(1000, 1060, "rfInfoPci=211"), (1120, 1120, "rfInfoPci=99")]


def test_read_cell_uses_logged_in_client():
    class Client:
        ActItem = type("A", (), {"GET": 1, "__init__": lambda s, t, oid, stack=None, attrs=None:
                                 s.__dict__.update(t=t, oid=oid, attrs=attrs)})
        calls = []

        def req_act(self, acts):
            self.calls.append(acts)
            return "", dict(NET_STATUS)
    c = Client()
    cell = lte.read_cell(c)
    assert cell["key"].startswith("rfInfoBand=20") and c.calls[0][0].oid == "LTE_NET_STATUS"
    assert not c.calls[0][0].attrs                                       # celý blok, ne jen signál


def _fake_signal(cell):
    class Sig:
        model = None

        def __init__(self, *a, **kw):
            self.url, self.password = "http://192.168.1.1", "heslo"
            self.calls = []

        def read(self, with_clients=False, config_state=None, with_cell=False):
            out = {"rsrp": -92, "rsrq": -11, "snr": 5.4, "lte_total": None, "rx_speed": None, "tx_speed": None,
                   "clients": None, "stats": None}
            if with_cell:
                out["cell"] = cell
            return out

        def failed(self):
            pass
    return Sig


def test_measure_stores_cell_and_page(svc, monkeypatch):
    info, names = lte.cell_fields(NET_STATUS)
    monkeypatch.setattr(lte, "RouterSignal", _fake_signal({"info": info, "key": lte.cell_key(info), "fields": names}))
    monkeypatch.setattr(lte, "ping", lambda host, count=10: (42.0, 0, 3.0) if count == 10 else (2.0, 0, None))
    monkeypatch.setattr(lte, "dns_time", lambda server, timeout=3.0: 33)
    st = lte.load_settings(svc.db)
    st.password, st.router_url, st.speedtest_minutes = "heslo", "http://192.168.1.1", 0
    svc.lte.measure(st)
    svc.lte.measure(st)
    with svc.db.session() as conn:
        cells = queries.lte_cells(conn)
    assert len(cells) == 1 and cells[0]["info"]["rfInfoPci"] == "211"
    assert '"supported": true' in svc.db.get_setting("lte_cell_probe")

    from hlidac.web.app import create_app
    client = TestClient(create_app(svc))
    client.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    client.post("/connection/settings", data={"enabled": "", "router_url": "http://192.168.1.1", "password": "heslo"})
    r = client.get("/connection")
    assert r.status_code == 200 and "Buňka LTE" in r.text and "rfInfoPci" in r.text
    assert "žádné přepnutí" in r.text and "230031234567890" not in r.text


def test_router_without_cell_data_retries_daily(svc, monkeypatch):
    monkeypatch.setattr(lte, "RouterSignal", _fake_signal(
        {"info": {}, "key": "", "fields": ["rfInfoRsrp", "smsUnreadCount"]}))
    monkeypatch.setattr(lte, "ping", lambda host, count=10: (42.0, 0, 3.0) if count == 10 else (2.0, 0, None))
    monkeypatch.setattr(lte, "dns_time", lambda server, timeout=3.0: 33)
    st = lte.load_settings(svc.db)
    st.password, st.router_url, st.speedtest_minutes = "heslo", "http://192.168.1.1", 0
    svc.lte.measure(st)
    probe = svc.lte._cell_probe()
    assert probe["supported"] is False and probe["fields"] == ["rfInfoRsrp", "smsUnreadCount"]
    seen = []
    real = lte.RouterSignal.read
    monkeypatch.setattr(lte.RouterSignal, "read", lambda self, **kw: seen.append(kw["with_cell"]) or real(self, **kw))
    svc.lte.measure(st)
    assert seen == [False]                                                # další den teprve znovu
    svc.db.set_setting("lte_cell_probe", '{"supported": false, "ts": 0}')
    svc.lte.measure(st)
    assert seen == [False, True]


def test_cell_fields_exact_names_and_empty_values():
    info, names = lte.cell_fields({"attachStatus": "1", "contactX": "5", "rfInfoTac": "0x1A2B", "rfInfoPci": "0",
                                   "rfInfoCellId": "FFFFFFF", "rfInfoBand": "20", "simPin": "1234", "msisdn": "+420777"})
    assert info == {"rfInfoTac": "0x1A2B", "rfInfoBand": "20"}          # attach/contact nejsou tac, 0 a FFFFFFF = chybí
    assert "1234" not in str(info) and "+420777" not in str(info) and "simPin" in names
    assert lte.cell_fields([{"rfInfoPci": "211"}])[0] == {"rfInfoPci": "211"}   # odpověď jako seznam
    assert lte.cell_fields([]) == ({}, [])
    assert lte.cell_strong(["rfInfoBand", "rfInfoChannel"]) is False and lte.cell_strong(["rfInfoPci"]) is True


def test_record_cell_incomplete_read_and_gap(svc):
    full = {"info": {"rfInfoBand": "20", "rfInfoPci": "211"}, "key": "rfInfoBand=20|rfInfoPci=211"}
    part = {"info": {"rfInfoBand": "20"}, "key": "rfInfoBand=20"}
    exp = ["rfInfoBand", "rfInfoPci"]
    with svc.db.session() as conn:
        lte.record_cell(conn, 1000, full, exp)
        assert lte.record_cell(conn, 1060, part, exp) is False                  # chybí PCI: nic se nezapíše
        assert lte.record_cell(conn, 1000 + lte.CELL_GAP + 100, full, exp) is False   # po mezeře nový řádek, ne přepnutí
        n = conn.execute("SELECT COUNT(*) FROM lte_cells").fetchone()[0]
        cells = queries.lte_cells(conn, 10 ** 6)
    assert n == 2 and not any(c["switch"] for c in cells)


def test_cell_read_error_does_not_disable_reading(svc, monkeypatch):
    monkeypatch.setattr(lte, "RouterSignal", _fake_signal({"info": {}, "key": "", "fields": [], "error": "router neodpověděl včas"}))
    monkeypatch.setattr(lte, "ping", lambda host, count=10: (42.0, 0, 3.0) if count == 10 else (2.0, 0, None))
    monkeypatch.setattr(lte, "dns_time", lambda server, timeout=3.0: 33)
    st = lte.load_settings(svc.db)
    st.password, st.router_url, st.speedtest_minutes = "heslo", "http://192.168.1.1", 0
    for _ in range(lte.CELL_ERRORS - 1):
        res = svc.lte.measure(st)
        assert res["rsrp"] == -92 and res["error"] == ""                       # signál se uložil, žádná chyba
    assert svc.lte._cell_probe() == {}                                         # zatím se nic neodkládá
    svc.lte.measure(st)
    assert svc.lte._cell_probe()["supported"] is False                         # až po opakovaných chybách


def test_cell_page_weak_identity_banner_and_escaping(svc):
    from hlidac.web.app import create_app
    with svc.db.session() as conn:
        lte.save(conn, lte.now() - 60, {"latency_ms": 40.0, "loss_pct": 0, "jitter_ms": 3.0})  # sekce je u měření
        lte.record_cell(conn, lte.now() - 60, {"info": {"rfInfoBand": "20", "<script>x</script>": "1"},
                                                "key": "rfInfoBand=20"})
    svc.db.set_setting("lte_cell_probe", '{"supported": true, "id_fields": ["rfInfoBand"], "strong": false}')
    client = TestClient(create_app(svc))
    client.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    client.post("/connection/settings", data={"enabled": "", "router_url": "http://192.168.1.1", "password": "heslo"})
    r = client.get("/connection")
    assert "nejde poznat" in r.text and "<script>x</script>" not in r.text and "&lt;script&gt;" in r.text


def test_earfcn_and_cell_summary():
    assert lte.earfcn_info(6400) == {"band": 20, "mhz": 816.0}
    assert lte.earfcn_info("1300") == {"band": 3, "mhz": 1815.0}
    assert lte.earfcn_info("99999") is None and lte.earfcn_info("x") is None
    assert lte.cell_summary({"rfInfoChannel": "6400", "rfInfoBand": "145", "rfInfoRat": "3"}) == \
        "pásmo 20 · 816 MHz (kanál 6400)"
    assert lte.cell_summary({"rfInfoBand": "145"}) == "pásmo (kód routeru 145)"
    assert lte.cell_summary({"rfInfoChannel": "6400", "rfInfoPci": "211"}).endswith("· PCI 211")


def test_rsrp_jumps():
    t0 = 1_000_000
    steady = [(t0 + i * 60, -92 + (i % 2)) for i in range(20)]
    assert lte.rsrp_jumps(steady) == []
    spike = steady[:10] + [(t0 + 600, -80)] + [(t0 + 660 + i * 60, -92) for i in range(10)]
    assert lte.rsrp_jumps(spike) == []                                   # jedno ujeté měření není skok
    step = steady[:10] + [(t0 + 600 + i * 60, -84) for i in range(10)]
    j = lte.rsrp_jumps(step)
    assert len(j) == 1 and j[0]["before"] <= -91 and j[0]["after"] == -84
    gap = steady[:10] + [(t0 + 600 + 3 * 3600 + i * 60, -84) for i in range(10)]
    assert lte.rsrp_jumps(gap) == []                                     # přes mezeru v měření se neporovnává


# ------------------------------------------------------------------ špatné heslo k routeru (posudek S5)

WRONG_PW = "TP-Link MR - Login failed, wrong password. Auth times: 2/5, Forbid time: 0"


def _wrong_password_router(monkeypatch, calls):
    class WrongPassword:
        def __init__(self, url, password, model=None):
            self.url, self.password = url, password

        def read(self, **kw):
            calls.append(self.password)
            raise lte.LoginRejected(Exception(WRONG_PW))   # jako _authorize() ve skutečném read()

        def failed(self):
            pass

    monkeypatch.setattr(lte, "RouterSignal", WrongPassword)
    monkeypatch.setattr(lte, "ping", lambda host, count=10: (42.0, 0, 3.0) if count == 10 else (2.0, 0, None))
    monkeypatch.setattr(lte, "dns_time", lambda server, timeout=3.0: 33)


def test_wrong_router_password_stops_logins_until_changed(svc, monkeypatch):
    """Router po 5 špatných pokusech zablokuje přihlášení i uživateli - Hlídač to nesmí způsobit."""
    calls = []
    _wrong_password_router(monkeypatch, calls)
    st = lte.load_settings(svc.db)
    st.password, st.router_url, st.speedtest_minutes = "stare", "http://192.168.1.1", 0
    for _ in range(10):
        res = svc.lte.measure(st)
    assert calls == ["stare"]                                    # jediný pokus, pak ticho
    assert res["verdict"] == "OK" and "odmítl heslo" in res["error"]
    assert svc.lte.last_error is None                            # internet funguje = žádný poplach
    with svc.db.session() as conn:
        alerts = conn.execute("SELECT title FROM alerts WHERE type='router_password'").fetchall()
    assert len(alerts) == 1
    # pozastavení přežije restart (nová instance monitoru)
    svc.lte.__init__(svc.db)
    svc.lte.measure(st)
    assert calls == ["stare"]
    # nové heslo -> zkouší se znovu
    st.password = "nove"
    svc.lte.measure(st)
    assert calls == ["stare", "nove"]


def test_saving_settings_retries_rejected_password(svc, monkeypatch):
    from hlidac.web.app import create_app
    calls = []
    _wrong_password_router(monkeypatch, calls)
    svc.db.set_setting("lte_router_password", "heslo")
    st = lte.load_settings(svc.db)
    st.speedtest_minutes = 0
    svc.lte.measure(st)
    svc.lte.measure(st)
    assert len(calls) == 1
    client = TestClient(create_app(svc))
    client.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    client.post("/connection/settings", data={"enabled": "1", "router_url": "http://192.168.1.1",
                                              "interval": "60", "speedtest_minutes": "0", "speedtest_mb": "5"})
    svc.lte.measure(lte.load_settings(svc.db))                    # stejné heslo, ale výslovně uložené
    assert len(calls) == 2


def test_other_login_errors_are_not_wrong_password():
    assert lte.is_wrong_password(Exception(WRONG_PW))
    assert lte.is_wrong_password(Exception("MR - Login failed, wrong password"))
    assert not lte.is_wrong_password(Exception("MR - Login failed. Generic error code: 71234"))
    assert not lte.is_wrong_password(Exception("MR - Login failed. Unknown error code: 71235"))  # např. zámek
    assert not lte.is_wrong_password(Exception("Read timed out"))
    assert not lte.is_wrong_password(Exception("Login failed. Error code: 1712334"))     # 71233 uvnitř čísla
    assert not lte.is_wrong_password(Exception("500 <html>var x=71233;</html>"))       # mimo přihlášení


def test_errors_after_login_never_count_as_password():
    """Chyba čtení signálu po úspěšném přihlášení (i s 71233 v HTML) heslo nepozastaví."""
    class Client:
        def __init__(self, *a, **kw):
            pass

        def authorize(self):
            pass

        def get_lte_status(self):
            raise Exception("Login failed, wrong password 71233 v HTML stránce")

        def logout(self):
            pass
    sig = lte.RouterSignal("http://192.168.1.1", "heslo")
    sig._cls = Client
    with pytest.raises(Exception) as ei:
        sig.read()
    assert not isinstance(ei.value, lte.LoginRejected)


def test_locked_router_gets_backoff_not_minute_retries(svc, monkeypatch):
    calls = []

    class Locked:
        def __init__(self, url, password, model=None):
            self.url, self.password = url, password

        def read(self, **kw):
            calls.append(1)
            raise lte.LoginRejected(Exception("MR - Login failed. Unknown error code: 71235"))

        def failed(self):
            pass
    monkeypatch.setattr(lte, "RouterSignal", Locked)
    monkeypatch.setattr(lte, "ping", lambda host, count=10: (42.0, 0, 3.0) if count == 10 else (2.0, 0, None))
    monkeypatch.setattr(lte, "dns_time", lambda server, timeout=3.0: 33)
    st = lte.load_settings(svc.db)
    st.password, st.router_url, st.speedtest_minutes = "heslo", "http://192.168.1.1", 0
    clock = [1_000_000.0]
    monkeypatch.setattr(lte.time, "time", lambda: clock[0])
    for _ in range(10):                       # 10 minut
        res = svc.lte.measure(st)
        clock[0] += 60
    assert calls == [1] and "další pokus" in res["error"]
    assert svc.db.get_setting(lte.REJECTED_KEY) in (None, "")   # dočasné, ne trvalé pozastavení
    clock[0] += 15 * 60
    svc.lte.measure(st)
    assert len(calls) == 2
    assert svc.lte._login_backoff == 30 * 60   # 15 -> 30 min


def test_rejected_key_is_salted_and_cleared_after_success(svc, monkeypatch):
    calls = []
    _wrong_password_router(monkeypatch, calls)
    st = lte.load_settings(svc.db)
    st.password, st.router_url, st.speedtest_minutes = "spatne", "http://192.168.1.1", 0
    svc.lte.measure(st)
    import hashlib
    key = svc.db.get_setting(lte.REJECTED_KEY)
    assert key and "spatne" not in key
    assert hashlib.sha256(b"http://192.168.1.1\0spatne").hexdigest()[:len(key)] != key
    assert svc.db.get_setting("lte_router_pw_salt")


def test_router_password_alert_goes_to_phone():
    from hlidac import notify
    st = notify.NotifySettings.__new__(notify.NotifySettings)
    assert notify.wanted({"type": "router_password", "severity": "warn"}, st) is True


@pytest.mark.parametrize("err", [WRONG_PW, "MR - Login failed. Generic error code: 71234"])
def test_find_client_stops_at_login_rejection(monkeypatch, err):
    import types
    tried = []

    def make(name):
        class C:
            def __init__(self, *a, **kw):
                pass

            def authorize(self):
                tried.append(name)
                raise Exception(err)
        return C
    fake = types.SimpleNamespace(**{n: make(n) for n in lte.RouterSignal.CLIENTS})
    fake.TplinkRouterProvider = types.SimpleNamespace(get_client=lambda *a, **kw: (_ for _ in ()).throw(Exception("x")))
    monkeypatch.setitem(sys.modules, "tplinkrouterc6u", fake)
    with pytest.raises(lte.LoginRejected):
        lte.RouterSignal("http://192.168.1.1", "spatne")._find_client()
    assert tried == ["TPLinkMR6400v7Client"]


def test_find_client_stops_at_wrong_password(monkeypatch):
    """Bez známého modelu se dřív zkoušelo přihlásit postupně všemi ovladači = víc špatných pokusů."""
    import types
    tried = []

    def make(name):
        class C:
            def __init__(self, *a, **kw):
                pass

            def authorize(self):
                tried.append(name)
                raise Exception(WRONG_PW)
        return C
    fake = types.SimpleNamespace(**{n: make(n) for n in lte.RouterSignal.CLIENTS})
    fake.TplinkRouterProvider = types.SimpleNamespace(get_client=lambda *a, **kw: (_ for _ in ()).throw(Exception("x")))
    monkeypatch.setitem(sys.modules, "tplinkrouterc6u", fake)
    sig = lte.RouterSignal("http://192.168.1.1", "spatne")
    with pytest.raises(lte.LoginRejected, match="wrong password"):
        sig._find_client()
    assert len(tried) == 1


def test_speedtest_default_and_monthly_estimate(svc):
    from hlidac.web.app import create_app
    assert lte.load_settings(svc.db).speedtest_minutes == 180
    client = TestClient(create_app(svc))
    client.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    assert "80 MB/den, 2.4 GB/měsíc" in client.get("/connection").text


def test_successful_read_clears_rejection(svc, monkeypatch):
    class Ok:
        def __init__(self, url, password, model=None):
            self.url, self.password, self.model = url, password, None

        def read(self, **kw):
            return {"rsrp": -90, "rsrq": -10, "snr": 10, "clients": None}

        def failed(self):
            pass
    monkeypatch.setattr(lte, "RouterSignal", Ok)
    monkeypatch.setattr(lte, "ping", lambda host, count=10: (42.0, 0, 3.0) if count == 10 else (2.0, 0, None))
    monkeypatch.setattr(lte, "dns_time", lambda server, timeout=3.0: 33)
    svc.db.set_setting(lte.REJECTED_KEY, "stary-otisk-jineho-hesla")
    st = lte.load_settings(svc.db)
    st.password, st.router_url, st.speedtest_minutes = "dobre", "http://192.168.1.1", 0
    svc.lte.measure(st)
    assert svc.db.get_setting(lte.REJECTED_KEY) == ""
