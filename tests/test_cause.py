"""Příčiny problémových měření: plná linka doma vs. síť operátora vs. signál."""
import time

import pytest
from fastapi.testclient import TestClient

from hlidac import cause, queries
from hlidac.__main__ import Services
from hlidac.web import app as webapp

MB = 1_000_000


@pytest.fixture
def svc(tmp_path):
    return Services(str(tmp_path))


def meas(conn, ts, verdict="OK", snr=6.0, rsrp=-92.0, lat=45.0, loss=0.0, dl=None):
    conn.execute("INSERT INTO lte_measurements(ts, rsrp, snr, latency_ms, loss_pct, download_mbps, verdict, source) "
                 "VALUES(?,?,?,?,?,?,?, 'hlidac')", (ts, rsrp, snr, lat, loss, dl, verdict))


def traf(conn, ts, delta, span=60, own=0, rx=None, tx=None):
    conn.execute("INSERT INTO lte_traffic(ts, total_bytes, delta_bytes, span, rx_speed, tx_speed, own_bytes) "
                 "VALUES(?,?,?,?,?,?,?)", (ts, 0, delta, span, rx, tx, own))


def test_classify_rules():
    thr = 5.0
    assert cause.classify({"verdict": "OK"}, 50, thr) is None
    assert cause.classify({"verdict": "BEZ SÍTĚ"}, 50, thr) is None
    assert cause.classify({"verdict": "VÝPADEK"}, 50, thr) == "výpadek"
    assert cause.classify({"verdict": "ZHORŠENÉ", "snr": 6}, 8, thr) == "doma"
    assert cause.classify({"verdict": "ZHORŠENÉ", "snr": -2}, 1, thr) == "signál"
    assert cause.classify({"verdict": "ZHORŠENÉ", "snr": 6, "rsrp": -115}, 1, thr) == "signál"
    assert cause.classify({"verdict": "POMALÉ", "snr": 6}, 1, thr) == "operátor"
    assert cause.classify({"verdict": "POMALÉ", "snr": 6}, None, thr) == "neznámo"


def test_threshold_from_speedtests(svc):
    now = int(time.time())
    with svc.db.session() as conn:
        assert cause.capacity_mbps(conn) == cause.DEFAULT_CAPACITY
        for i, dl in enumerate((6, 8, 10)):
            meas(conn, now - 1000 - i, dl=dl)
        assert cause.capacity_mbps(conn) == 8
    assert cause.busy_threshold(8) == 4
    assert cause.busy_threshold(2) == cause.BUSY_MIN_MBPS


def test_home_load_uses_minute_before_after_and_ignores_own_speedtest(svc):
    now = int(time.time()) // 60 * 60 - 3600
    with svc.db.session() as conn:
        traf(conn, now, 1 * MB)                       # před měřením: ~0,13 Mbit/s
        traf(conn, now + 60, 60 * MB)                 # po měření: 8 Mbit/s
        traf(conn, now + 120, 60 * MB, own=60 * MB)   # jen vlastní test rychlosti -> 0
        load = cause.HomeLoad(conn, now - 600, now + 600)
    assert load.at(now) == 8.0
    assert load.at(now + 60) == 8.0
    assert load.at(now + 120) == 0.0
    assert load.at(now + 3000) is None                # žádný záznam počítadla


def test_analyze_and_devices(svc):
    now = int(time.time()) // 60 * 60 - 1800
    with svc.db.session() as conn:
        for i, dl in enumerate((10, 10, 10)):
            meas(conn, now - 5000 - i, dl=dl)        # kapacita 10 -> práh 5 Mbit/s
        meas(conn, now, "ZHORŠENÉ", lat=140, loss=12)
        traf(conn, now, 60 * MB)                      # 8 Mbit/s -> doma
        conn.execute("INSERT INTO device_traffic(ts, mac, device_id, rx_bytes, tx_bytes, span) "
                     "VALUES(?, 'aa:bb:cc:dd:ee:ff', NULL, ?, 0, 60)", (now, 55 * MB))
        meas(conn, now + 600, "ZHORŠENÉ", lat=130)
        traf(conn, now + 600, 1 * MB)                 # linka volná -> operátor
        meas(conn, now + 1200, "VÝPADEK", lat=None)
        meas(conn, now + 1260, "BEZ SÍTĚ", lat=None)
        res = cause.analyze(conn, hours=24)
    assert res["threshold"] == 5.0
    assert res["counts"]["doma"] == 1 and res["counts"]["operátor"] == 1 and res["counts"]["výpadek"] == 1
    assert res["total"] == 3
    home = [m for m in res["items"] if m["cause"] == "doma"][0]
    assert home["devices"][0]["label"] == "aa:bb:cc:dd:ee:ff" and home["devices"][0]["mbps"] > 7


def test_series_and_page(svc):
    now = int(time.time()) // 600 * 600 - 1200
    with svc.db.session() as conn:
        meas(conn, now + 30, "ZHORŠENÉ", lat=150)
        traf(conn, now + 30, 75 * MB)                 # 10 Mbit/s
        series = queries.lte_series(conn, 24)
    vals = [v for v in series["series"]["home_mbps"] if v is not None]
    assert vals == [10.0]
    assert series["capacity"] == cause.DEFAULT_CAPACITY
    c = TestClient(webapp.create_app(svc))
    c.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    page = c.get("/connection").text
    assert "Proč to drhlo" in page and "Plná linka doma" in page
    assert c.get("/api/lte/causes").json()["counts"]["doma"] == 1
