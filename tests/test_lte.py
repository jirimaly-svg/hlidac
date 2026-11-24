"""LTE signál: měření s falešným routerem, dotazy, import CSV a webová stránka."""
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from hlidac import lte, queries
from hlidac.db import Database


@pytest.fixture()
def db(tmp_path):
    d = Database(tmp_path / "t.db")
    d.init()
    return d


class FakeReader:
    def __init__(self, fail_auth=False):
        self.calls = 0
        self.fail_auth = fail_auth

    def read(self, url, password):
        self.calls += 1
        if self.fail_auth:
            raise lte.AuthFailed("bad")
        return {"rsrp": -91, "rsrq": -12, "snr": 5.8, "network": "4G LTE"}


def test_parse_ping_cs_en_linux():
    cs = ("Odpověď od 1.1.1.1: bajty=32 čas=35ms TTL=57\n"
          "Odpověď od 1.1.1.1: bajty=32 čas=41ms TTL=57\n"
          "Odpověď od 1.1.1.1: bajty=32 čas<1ms TTL=57\n"
          "    Minimum = 1ms, Maximum = 41ms, Průměr = 25ms\n")
    assert lte.parse_ping(cs, 3) == 35.0
    en = "Reply from 1.1.1.1: bytes=32 time=20ms TTL=57\n    Minimum = 20ms, Maximum = 20ms, Average = 20ms"
    assert lte.parse_ping(en, 5) == 20.0
    lin = "64 bytes from 1.1.1.1: icmp_seq=1 ttl=57 time=18.4 ms\n64 bytes: time=22.0 ms\nrtt min/avg/max = 1/2/3 ms"
    assert lte.parse_ping(lin, 5) == 20.2
    assert lte.parse_ping("Request timed out.\nVypršel časový limit žádosti.", 5) is None


def test_protect_roundtrip():
    assert lte.unprotect(lte.protect("Heslo ěšč 123")) == "Heslo ěšč 123"
    assert lte.unprotect(None) == ""


def test_monitor_measures_and_stops_on_bad_password(db):
    db.set_setting("lte_enabled", "1")
    db.set_setting("lte_password", lte.protect("x"))
    db.set_setting("lte_place", "mezi okny")
    mon = lte.LteMonitor(db, reader=FakeReader(), pinger=lambda h: 42.0, downloader=lambda mb: 12.5)
    row = mon.measure_once(lte.LteSettings.load(db))
    assert row["snr"] == 5.8 and row["download_mbps"] == 12.5 and row["error"] is None
    row = mon.measure_once(lte.LteSettings.load(db))      # test rychlosti až za 30 min
    assert row["download_mbps"] is None

    bad = FakeReader(fail_auth=True)
    mon2 = lte.LteMonitor(db, reader=bad, pinger=lambda h: None, downloader=lambda mb: 1.0)
    st = lte.LteSettings.load(db)
    mon2.measure_once(st)
    mon2.measure_once(st)
    assert bad.calls == 1                                  # po odmítnutí už router nezkouší
    assert "pozastaven" in mon2.error
    mon2.wake()                                            # uživatel uložil nastavení / klikl
    mon2.measure_once(st)
    assert bad.calls == 2

    with db.session() as conn:
        rows = conn.execute("SELECT * FROM lte_samples ORDER BY id").fetchall()
    assert len(rows) == 5 and rows[0]["place"] == "mezi okny"
    assert rows[2]["latency_ms"] is None and "ping" in rows[2]["error"]


def test_import_csv_and_queries(db):
    text = ("time,rsrp,rsrq,snr,latency_ms,download_mbps,error\n"
            "2026-11-24T19:53:20,-91,-12,36,18.1,10.29,\n"        # stará verze: SNR v desetinách
            "2026-11-24T20:12:20,-91,-12,4.4,86.0,1.84,\n")
    assert lte.import_csv(db, text) == 2
    assert lte.import_csv(db, text) == 0                      # podruhé nic nezdvojí
    with db.session() as conn:
        snrs = [r[0] for r in conn.execute("SELECT snr FROM lte_samples ORDER BY ts")]
    assert snrs == [3.6, 4.4]

    base = int(datetime(2026, 11, 25, 10, 0).timestamp())
    rows = []
    for i in range(40):                                       # dvě místa po 20 minutách
        place, snr = ("parapet", 5.0) if i < 20 else ("mezi okny", 9.0)
        rows.append(f"{datetime.fromtimestamp(base + i * 60).isoformat()},{place},-90,-11,{snr},50,"
                    f"{'8' if i % 10 == 5 else ''},")
    assert lte.import_csv(db, "time,place,rsrp,rsrq,snr,latency_ms,download_mbps,error\n" + "\n".join(rows)) == 40
    with db.session() as conn:
        places = queries.lte_places(conn)
        assert [p["place"] for p in places] == ["mezi okny", "parapet"]
        assert places[0]["samples"] == 18                     # první 2 minuty po přesunu se nepočítají
        hourly = queries.lte_hourly(conn, days=3650)
        assert hourly["samples"][10] == 40
        assert queries.lte_latest(conn)["place"] == "mezi okny"
    with pytest.raises(ValueError):
        lte.import_csv(db, "a,b\n1,2\n")


def test_lte_page(tmp_path):
    (tmp_path / "hlidac.toml").write_text('[dns]\nport=0\n', encoding="utf-8")
    from hlidac.__main__ import Services
    from hlidac.web.app import create_app

    svc = Services(str(tmp_path))
    svc.lte.reader = FakeReader()
    svc.lte.pinger = lambda h: 30.0
    svc.lte.downloader = lambda mb: 9.0
    client = TestClient(create_app(svc))
    client.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})

    r = client.get("/lte")
    assert r.status_code == 200 and "Měření je vypnuté" in r.text
    client.post("/lte/settings", data={"enabled": "1", "router_url": "192.168.1.1", "password": "routerheslo",
                                       "interval": "60", "speed_every": "30", "speed_mb": "10"})
    assert svc.db.get_setting("lte_router_url") == "http://192.168.1.1"
    assert lte.unprotect(svc.db.get_setting("lte_password")) == "routerheslo"
    client.post("/lte/place", data={"place": "kuchyň"})
    svc.lte.measure_once(lte.LteSettings.load(svc.db))

    csv_text = "time,rsrp,rsrq,snr,latency_ms,download_mbps,error\n2026-11-24T20:12:20,-91,-12,4.4,86.0,1.84,\n"
    r = client.post("/lte/import", files={"file": ("lte_log.csv", csv_text.encode(), "text/csv")})
    assert "Načteno 1" in r.text

    for h in (1, 24, 168, 720):
        r = client.get(f"/lte?hours={h}")
        assert r.status_code == 200, h
    assert "kuchyň" in r.text and "routerheslo" not in r.text
    assert client.get("/api/lte/latest").json()["snr"] == 5.8
    assert client.get("/api/lte/series?hours=720").status_code == 200
    assert client.get("/api/lte/places").status_code == 200
    exp = client.get("/lte/export.csv")
    assert exp.status_code == 200 and "kuchyň" in exp.text and "None" not in exp.text
    assert client.get("/settings").status_code == 200


def test_router_wrong_password_is_auth_failure(db):
    from tplinkrouterc6u.common.exception import ClientException

    class Client:
        def __init__(self, exc):
            self.exc = exc

        def authorize(self):
            raise self.exc

    reader = lte.RouterReader(db)
    reader._client = lambda url, pw: Client(ClientException(
        "TP-Link MR - Login failed, wrong password. Auth times: 1/5, Forbid time: 0"))
    with pytest.raises(lte.AuthFailed):
        reader.read("http://192.168.1.1", "spatne")
    reader._client = lambda url, pw: Client(ConnectionError("router nedostupný"))
    with pytest.raises(ConnectionError):
        reader.read("http://192.168.1.1", "x")
