"""Známá zařízení a upozornění na neznámá (PR3) + migrace databáze (posudek S4)."""
import sqlite3

import pytest
from fastapi.testclient import TestClient

from hlidac import notify, wifi
from hlidac.db import SCHEMA_VERSION, Database
from hlidac.store import check_unknown_devices, upsert_device


@pytest.fixture()
def svc(tmp_path):
    (tmp_path / "hlidac.toml").write_text('[dns]\nport=53530\n', encoding="utf-8")
    from hlidac.__main__ import Services
    return Services(str(tmp_path))


def client(svc):
    c = TestClient(__import__("hlidac.web.app", fromlist=["create_app"]).create_app(svc))
    c.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    return c


def router_client(mac, ip, conn):
    return {"mac": mac, "ip": ip, "hostname": None, "conn": conn, "packets_sent": 1, "packets_received": 1}


# ------------------------------------------------------------------ migrace

def make_v5(path):
    """Databáze ve tvaru verze 5 (před známými zařízeními)."""
    Database(path).init()
    c = sqlite3.connect(path)
    c.execute("ALTER TABLE devices DROP COLUMN unknown_alerted")
    c.execute("ALTER TABLE devices DROP COLUMN known")
    c.execute("PRAGMA user_version=5")
    c.commit()
    return c


def test_old_database_is_migrated(tmp_path):
    """Databáze ze starší verze: nové sloupce se doplní, data zůstanou, stará zařízení jsou známá."""
    path = tmp_path / "hlidac.db"
    c = make_v5(path)
    c.execute("INSERT INTO devices(key, ip, first_seen, last_seen) VALUES('aa:bb:cc:00:00:01', '192.168.1.9', 100, 200)")
    c.execute("PRAGMA user_version=5")
    c.commit()
    c.close()
    db = Database(path)
    db.init()
    db.init()                                   # podruhé nic nerozbije
    with db.session() as conn:
        row = conn.execute("SELECT * FROM devices").fetchone()
        assert row["ip"] == "192.168.1.9" and row["known"] == 1 and row["unknown_alerted"] == 100
        assert conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        assert check_unknown_devices(conn, 10_000) == 0     # po aktualizaci žádná vlna upozornění


def test_fresh_database_has_columns(tmp_path):
    db = Database(tmp_path / "hlidac.db")
    db.init()
    with db.session() as conn:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(devices)")}
    assert {"known", "unknown_alerted"} <= cols


def test_restore_of_old_backup_is_migrated(tmp_path):
    """Obnova zálohy ze starší verze: po startu musí být databáze použitelná (dřív by spadla)."""
    from hlidac import backup
    old = tmp_path / "stara.db"
    make_v5(old).close()
    assert backup.check_db(old) is None
    (tmp_path / "hlidac.toml").write_text('[dns]\nport=53530\n', encoding="utf-8")
    (tmp_path / backup.PENDING_NAME).write_bytes(old.read_bytes())
    from hlidac.__main__ import Services
    svc = Services(str(tmp_path))
    assert svc.restored
    with svc.db.session() as conn:
        upsert_device(conn, "192.168.1.70", "aa:bb:cc:00:00:70", 1000)


# ------------------------------------------------------------------ neznámá zařízení

def test_first_scan_devices_are_known(svc):
    with svc.db.session() as conn:
        upsert_device(conn, "192.168.1.10", "aa:bb:cc:00:00:10", 1000, alert_new=False)
        assert check_unknown_devices(conn, 5000) == 0


def test_unknown_device_alert_by_connection(svc):
    with svc.db.session() as conn:
        upsert_device(conn, "192.168.1.10", "aa:bb:cc:00:00:10", 900, alert_new=False)   # základ
        wifi.sync(conn, [router_client("aa:bb:cc:00:00:10", "192.168.1.10", "wifi_5g")], 900)
        clients = [router_client("aa:bb:cc:00:00:10", "192.168.1.10", "wifi_5g"),
                   router_client("aa:bb:cc:00:00:20", "192.168.1.20", "wired"),
                   router_client("aa:bb:cc:00:00:30", "192.168.0.30", "guest_2g")]
        wifi.sync(conn, clients, 1000)
        assert check_unknown_devices(conn, 1000 + 120) == 2
        rows = {r["ip"]: (r["severity"], r["title"]) for r in conn.execute(
            "SELECT a.severity, a.title, d.ip FROM alerts a JOIN devices d ON d.id=a.device_id")}
    assert rows["192.168.1.20"][0] == "warn" and "kabel" in rows["192.168.1.20"][1]
    assert rows["192.168.0.30"][0] == "info" and "pro hosty" in rows["192.168.0.30"][1]
    st = notify.load_settings(svc.db)
    st.new_device = True
    assert notify.wanted({"type": "new_device", "severity": "warn"}, st)
    assert not notify.wanted({"type": "new_device", "severity": "info"}, st)    # hosté ne do mobilu


def test_dns_then_router_gives_one_alert(svc):
    """Zařízení se nejdřív ozve DNS (jen IP), pak ho router ohlásí s MAC: jedno upozornění (posudek N2)."""
    with svc.db.session() as conn:
        upsert_device(conn, "192.168.1.5", "aa:bb:cc:00:00:05", 900, alert_new=False)
        upsert_device(conn, "192.168.1.40", None, 1000)                  # DNS dotaz, MAC zatím neznámá
        wifi.sync(conn, [router_client("aa:bb:cc:00:00:05", "192.168.1.5", "wifi_5g")], 1000)
        wifi.sync(conn, [router_client("aa:bb:cc:00:00:05", "192.168.1.5", "wifi_5g"),
                         router_client("aa:bb:cc:00:00:40", "192.168.1.40", "wifi_2g")], 1060)
        for t in (1130, 1200, 1300):
            check_unknown_devices(conn, t)
        n = conn.execute("SELECT COUNT(*) FROM alerts WHERE type='new_device'").fetchone()[0]
        devs = conn.execute("SELECT COUNT(*) FROM devices WHERE ip='192.168.1.40'").fetchone()[0]
    assert n == 1 and devs == 1


def test_mark_known_in_gui(svc):
    with svc.db.session() as conn:
        upsert_device(conn, "192.168.1.5", "aa:bb:cc:00:00:05", 900, alert_new=False)
        a = upsert_device(conn, "192.168.1.60", "aa:bb:cc:00:00:60", 1000)
        b = upsert_device(conn, "192.168.1.61", "aa:bb:cc:00:00:61", 1000)
        c = upsert_device(conn, "192.168.1.62", "aa:bb:cc:00:00:62", 1000)
    web = client(svc)
    page = web.get("/devices").text
    assert "Neznámá zařízení: 3" in page and "neznámé" in page
    assert "Neznámé zařízení." in web.get(f"/devices/{a}").text
    web.post(f"/devices/{a}/known", data={"known": "1"})
    web.post(f"/devices/{b}", data={"name": "Mobil Jiří", "type": "phone", "notes": ""})   # pojmenování = známé
    with svc.db.session() as conn:
        known = dict(conn.execute("SELECT id, known FROM devices").fetchall())
        assert known[a] == 1 and known[b] == 1 and known[c] == 0
        assert check_unknown_devices(conn, 5000) == 1                   # jen to třetí
    web.post("/known-devices")
    with svc.db.session() as conn:
        assert conn.execute("SELECT COUNT(*) FROM devices WHERE known=0").fetchone()[0] == 0
    assert "Neznámá zařízení" not in web.get("/devices").text
    web.post(f"/devices/{a}/known", data={"known": "0"})                 # „Nepoznávám ho“
    with svc.db.session() as conn:
        assert conn.execute("SELECT known FROM devices WHERE id=?", (a,)).fetchone()[0] == 0
