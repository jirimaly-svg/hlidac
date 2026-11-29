"""Spotřeba dat: počítadla z routeru (skutečné hodnoty z Archer MR600 v5, 27. 11. 2026)."""
import time

import pytest
from fastapi.testclient import TestClient

from hlidac import lte, traffic, wifi

STAT_1 = [  # STAT_ENTRY, 1. čtení
    {"hostType": "2.4g", "macAddress": "EC:4C:8C:75:97:2F", "totalBytesRx": "450853", "totalBytesTx": "565285"},
    {"hostType": "2.4g", "macAddress": "A2:22:D1:7A:E9:DC", "totalBytesRx": "181", "totalBytesTx": "247"},
]
STAT_2 = [  # o pár sekund později
    {"macAddress": "EC:4C:8C:75:97:2F", "totalBytesRx": "451932", "totalBytesTx": "566611"},
    {"macAddress": "A2:22:D1:7A:E9:DC", "totalBytesRx": "181", "totalBytesTx": "247"},
]
LTE_1, LTE_2 = 92427271358, 92427415534  # totalStatistics s odstupem 20 s


@pytest.fixture()
def svc(tmp_path):
    (tmp_path / "hlidac.toml").write_text('[dns]\nport=53530\n', encoding="utf-8")
    from hlidac.__main__ import Services
    return Services(str(tmp_path))


def test_parse_stats():
    s = traffic.parse_stats(STAT_1)
    assert s == {"ec:4c:8c:75:97:2f": {"rx": 450853, "tx": 565285}, "a2:22:d1:7a:e9:dc": {"rx": 181, "tx": 247}}
    assert traffic.parse_stats(None) == {} and traffic.parse_stats(STAT_1[0]) == {"ec:4c:8c:75:97:2f": {"rx": 450853, "tx": 565285}}


def test_fmt_bytes():
    assert traffic.fmt_bytes(92427271358) == "92,43 GB"
    assert traffic.fmt_bytes(463442317) == "463,4 MB"
    assert traffic.fmt_bytes(1536) == "1,5 kB" and traffic.fmt_bytes(12) == "12 B" and traffic.fmt_bytes(None) == "—"


def test_lte_counter_deltas_and_reset(svc):
    t = int(time.time()) - 3600
    with svc.db.session() as conn:
        assert traffic.record_lte(conn, t, LTE_1, 2332, 1900) is None          # první měření = základ
        assert traffic.record_lte(conn, t + 20, LTE_2, 3263, 6348) == 144176   # skutečný přírůstek za 20 s
        assert traffic.record_lte(conn, t + 80, LTE_2 + 10_000_000, own_bytes=10_000_000) == 10_000_000
        assert traffic.record_lte(conn, t + 140, 5_000) == 5_000               # router se restartoval
        s = traffic.summary(conn)
        assert s["today"]["total"] in (0, 10_149_176) or s["week"]["total"] == 10_149_176
        assert s["week"]["own"] == 10_000_000 and s["week"]["household"] == 149_176
        assert s["last"]["total_bytes"] == 5000 and s["counting_since"] == t
        days = traffic.daily(conn, 30)
        assert len(days) == 30 and sum(d["total"] for d in days) == 10_149_176
        assert sum(h["total"] for h in traffic.hourly(conn, 48)) == 10_149_176


def test_device_deltas(svc):
    t = int(time.time()) - 120
    with svc.db.session() as conn:
        from hlidac.store import upsert_device
        upsert_device(conn, "192.168.1.100", "ec:4c:8c:75:97:2f", t, is_self=False, alert_new=False)
        assert traffic.record_devices(conn, t, traffic.parse_stats(STAT_1)) == 0        # základ
        assert traffic.record_devices(conn, t + 20, traffic.parse_stats(STAT_2)) == 1   # jen notebook měl provoz
        row = conn.execute("SELECT * FROM device_traffic").fetchone()
        assert (row["rx_bytes"], row["tx_bytes"], row["span"]) == (1079, 1326, 20) and row["device_id"]
        # vynulování (vypnuté a zapnuté statistiky)
        assert traffic.record_devices(conn, t + 80, {"ec:4c:8c:75:97:2f": {"rx": 100, "tx": 50}}) == 1
        top = traffic.by_device(conn, t - 10)
        assert top[0]["mac"] == "ec:4c:8c:75:97:2f" and top[0]["total"] == 1079 + 1326 + 150
        assert traffic.device_usage(conn, row["device_id"])["day"]["total"] == 2555
        now = traffic.now_by_device(conn)
        assert now and now[0]["mac"] == "ec:4c:8c:75:97:2f"


def test_measure_stores_traffic_in_same_login(svc, monkeypatch):
    monkeypatch.setattr(lte, "ping", lambda host, count=10: (40.0, 0, 5.0))
    monkeypatch.setattr(lte, "dns_time", lambda server, timeout=3.0: 30)
    monkeypatch.setattr(lte, "download_mbps", lambda mb: 8.0)
    reads = iter([(LTE_1, STAT_1), (LTE_2, STAT_2)])

    class FakeSignal:
        url, password, model = "http://192.168.1.1", "x", "Fake"

        def read(self, with_clients=False, config_state=None, with_cell=False):
            total, stat = next(reads)
            return {"rsrp": -92, "rsrq": -12, "snr": 4.0, "lte_total": total, "rx_speed": 3263, "tx_speed": 6348,
                    "clients": [], "stats": traffic.parse_stats(stat)}
    svc.db.set_setting("lte_router_password", "x")
    st = lte.load_settings(svc.db)
    svc.lte._signal = FakeSignal()
    svc.lte.measure(st)                       # test rychlosti hned při prvním měření
    time.sleep(1.1)
    st.speedtest_minutes = 0
    svc.lte.measure(st)
    with svc.db.session() as conn:
        rows = conn.execute("SELECT * FROM lte_traffic ORDER BY ts").fetchall()
        # test rychlosti při 1. měření se v počítadle projeví až ve 2. měření
        assert [r["own_bytes"] for r in rows] == [0, 10_000_000] and rows[1]["delta_bytes"] == 144176
        assert conn.execute("SELECT COUNT(*) FROM device_traffic").fetchone()[0] == 1

    from hlidac.web.app import create_app
    client = TestClient(create_app(svc))
    client.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    r = client.get("/connection")
    assert r.status_code == 200 and "Spotřeba dat" in r.text and "Teď zatěžuje linku" in r.text
    assert len(client.get("/api/traffic/daily").json()) == 30
    assert client.get("/api/traffic/devices").json()["devices"]
    assert client.get("/api/traffic/summary").json()["last"]["total_bytes"] == LTE_2


def test_import_lte_log_with_counter(svc):
    csv_text = ("time,place,rsrp,rsrq,snr,latency_ms,download_mbps,error,verdikt,loss_pct,jitter_ms,router_ms,dns_ms,"
                "lte_total,lte_rx_speed,lte_tx_speed\n"
                "2026-11-27T19:20:00,,-92,-12,4.0,45,7.5,,OK,0,10,1,30,92427271358,2332,1900\n"
                "2026-11-27T19:21:00,,-92,-12,4.0,45,,,OK,0,10,1,30,92437415534,3263,6348\n"
                "2026-11-27T19:22:00,,-92,-12,4.0,45,,,OK,0,10,1,30,,,\n")
    added, skipped = lte.import_csv(svc.db, csv_text)
    assert (added, skipped) == (3, 0)
    with svc.db.session() as conn:
        rows = conn.execute("SELECT * FROM lte_traffic ORDER BY ts").fetchall()
    assert len(rows) == 2 and rows[1]["delta_bytes"] == 10_144_176 and rows[0]["own_bytes"] == 10_000_000


def test_retention_rolls_up_device_traffic(svc):
    from hlidac.store import apply_retention
    old = int(time.time()) - 40 * 86400
    hour = (old // 3600) * 3600
    with svc.db.session() as conn:
        for i in range(5):
            conn.execute("INSERT INTO device_traffic(ts, mac, rx_bytes, tx_bytes, span) VALUES(?,?,?,?,60)",
                         (hour + i * 60, "aa:bb:cc:dd:ee:ff", 100, 10))
    apply_retention(svc.db, 30)
    with svc.db.session() as conn:
        rows = conn.execute("SELECT * FROM device_traffic").fetchall()
    assert len(rows) == 1 and (rows[0]["rx_bytes"], rows[0]["tx_bytes"], rows[0]["span"]) == (500, 50, 3600)
