"""Trvalý denní archiv (archiv.py) a reakce na upozornění (verze 1.43.0)."""
import time
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from hlidac import archiv, sensors
from hlidac.db import Database


@pytest.fixture
def db(tmp_path):
    d = Database(tmp_path / "h.db")
    d.init()
    return d


def at(days_ago: int, hour: int = 12) -> int:
    d = (datetime.now() - timedelta(days=days_ago)).replace(hour=hour, minute=0, second=0, microsecond=0)
    return int(d.timestamp())


def put_sensor(db, sid=1):
    with db.session() as conn:
        conn.execute("INSERT INTO sensors(id, key, token_hash, status, first_seen, last_seen) VALUES(?, ?, 'x', 'ok', 0, 0)",
                     (sid, f"ul-{sid}"))


def put_reading(db, sid, ts, metric, value):
    with db.session() as conn:
        conn.execute("INSERT INTO sensor_readings(sensor_id, ts, metric, value) VALUES(?,?,?,?)", (sid, ts, metric, value))


def test_archiv_zapise_uplynule_dny_ne_dnesek(db):
    put_sensor(db)
    for h, v in ((8, 40.0), (12, 41.0), (16, 45.0)):
        put_reading(db, 1, at(3, h), "weight_kg", v)
    put_reading(db, 1, at(0, 0) + 60, "weight_kg", 50.0)       # dnešek se nearchivuje
    assert archiv.run(db) > 0
    rows = archiv.series(db, "sensor", "ul-1:weight_kg")
    assert len(rows) == 1
    r = rows[0]
    assert (r["n"], r["min"], r["median"], r["max"]) == (3, 40.0, 41.0, 45.0)
    assert r["avg"] == pytest.approx(42.0)


def test_archiv_je_opakovatelny_a_neprepisuje_poznovu(db):
    put_sensor(db)
    put_reading(db, 1, at(2), "temp_c", 5.0)
    archiv.run(db)
    assert archiv.run(db) == 0                                  # den už je hotový
    with db.session() as conn:
        assert conn.execute("SELECT COUNT(*) FROM daily_archive").fetchone()[0] == 1


def test_archiv_prezije_smazani_podrobnych_dat(db):
    put_sensor(db)
    put_reading(db, 1, at(500), "weight_kg", 30.0)             # starší než RAW_DAYS (400)
    archiv.run(db)
    sensors.clean(db)
    with db.session() as conn:
        assert conn.execute("SELECT COUNT(*) FROM sensor_readings").fetchone()[0] == 0
    assert archiv.series(db, "sensor", "ul-1:weight_kg")[0]["median"] == 30.0


def test_archiv_lte_provoz_a_vypadky_proudu(db):
    t = at(1)
    with db.session() as conn:
        for i, (verdict, rsrp) in enumerate((("OK", -90.0), ("OK", -100.0), ("VÝPADEK", None), ("POMALÉ", -110.0), ("BEZ SÍTĚ", None))):
            conn.execute("INSERT INTO lte_measurements(ts, rsrp, verdict, source) VALUES(?,?,?,'hlidac')",
                         (t + i * 60, rsrp, verdict))
        conn.execute("INSERT INTO lte_traffic(ts, total_bytes, delta_bytes, own_bytes) VALUES(?,?,?,?)", (t, 10, 1000, 100))
        conn.execute("INSERT INTO lte_traffic(ts, total_bytes, delta_bytes, own_bytes) VALUES(?,?,?,?)", (t + 60, 20, 500, 0))
        conn.execute("INSERT INTO power_outages(start_ts, end_ts) VALUES(?,?)", (t, t + 1800))
    archiv.run(db)
    assert archiv.series(db, "lte", "rsrp")[0]["median"] == -100.0
    assert archiv.series(db, "lte", "horsi_podil_pct")[0]["avg"] == 50.0      # BEZ SÍTĚ se nepočítá
    assert archiv.series(db, "lte", "mereni_vypadek")[0]["avg"] == 1.0
    assert archiv.series(db, "lte_traffic", "bytes")[0]["avg"] == 1500.0
    assert archiv.series(db, "lte_traffic", "bytes_vlastni")[0]["avg"] == 100.0
    assert archiv.series(db, "power", "minuty")[0]["avg"] == pytest.approx(30.0)


def test_chyba_casti_neposune_znacku_hotovo(db, monkeypatch):
    put_sensor(db)
    put_reading(db, 1, at(2), "temp_c", 5.0)
    monkeypatch.setattr(archiv, "_compute_day", lambda *a: 1 / 0)
    archiv.run(db)
    assert db.get_setting(archiv.DONE_KEY) is None
    monkeypatch.undo()
    assert archiv.run(db) > 0 and db.get_setting(archiv.DONE_KEY)


def test_odebrani_cidla_smaze_i_jeho_archiv(db):
    put_sensor(db, 1)
    put_sensor(db, 2)
    put_reading(db, 1, at(2), "temp_c", 5.0)
    put_reading(db, 2, at(2), "temp_c", 6.0)
    archiv.run(db)
    sensors.forget(db, 1)
    assert archiv.series(db, "sensor", "ul-1:temp_c") == []
    assert archiv.series(db, "sensor", "ul-2:temp_c")


def test_migrace_pridava_sloupec_do_stare_databaze(tmp_path):
    import sqlite3
    p = tmp_path / "stara.db"
    c = sqlite3.connect(p)
    c.executescript("CREATE TABLE devices (id INTEGER PRIMARY KEY, mac TEXT, first_seen INTEGER, known INTEGER NOT NULL DEFAULT 0, unknown_alerted INTEGER);"
                    "CREATE TABLE alerts (id INTEGER PRIMARY KEY, ts INTEGER NOT NULL, device_id INTEGER, type TEXT NOT NULL,"
                    " severity TEXT NOT NULL, title TEXT NOT NULL, detail TEXT, acknowledged INTEGER NOT NULL DEFAULT 0);"
                    "INSERT INTO alerts(ts,type,severity,title) VALUES(1,'x','info','t'); PRAGMA user_version=14;")
    c.commit(); c.close()
    d = Database(p)
    d.init()
    with d.session() as conn:
        assert "feedback" in [r[1] for r in conn.execute("PRAGMA table_info(alerts)")]
        assert conn.execute("SELECT title FROM alerts").fetchone()[0] == "t"


def test_reakce_na_upozorneni(tmp_path):
    from hlidac.__main__ import Services
    from hlidac.web import app as webapp
    svc = Services(str(tmp_path))
    client = TestClient(webapp.create_app(svc))
    client.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    with svc.db.session() as conn:
        for i in range(3):
            conn.execute("INSERT INTO alerts(ts, type, severity, title) VALUES(?, 'new_device', 'info', ?)", (int(time.time()), f"a{i}"))
        ids = [r[0] for r in conn.execute("SELECT id FROM alerts ORDER BY id")]
    page = client.get("/alerts").text
    assert "Planý poplach" in page and "Užitečné" in page
    client.post(f"/alerts/{ids[0]}/ack", data={"feedback": "useful"}, follow_redirects=False)
    client.post(f"/alerts/{ids[1]}/ack", data={"feedback": "noise"}, follow_redirects=False)
    client.post(f"/alerts/{ids[2]}/ack", data={"feedback": "hack"}, follow_redirects=False)     # neznámá hodnota se zahodí
    with svc.db.session() as conn:
        got = {r[0]: (r[1], r[2]) for r in conn.execute("SELECT id, acknowledged, feedback FROM alerts")}
    assert got == {ids[0]: (1, "useful"), ids[1]: (1, "noise"), ids[2]: (1, None)}
    assert "planý poplach" in client.get("/alerts?all=1").text


def test_pozdni_data_se_dopocitaji_a_uplny_den_se_neprepise(db):
    put_sensor(db)
    put_reading(db, 1, at(3, 8), "temp_c", 1.0)
    put_reading(db, 1, at(3, 9), "temp_c", 3.0)
    archiv.run(db, now=time.time())
    assert archiv.series(db, "sensor", "ul-1:temp_c")[0]["n"] == 2
    put_reading(db, 1, at(3, 10), "temp_c", 8.0)                     # čidlo doposlalo měření až později
    db.set_setting(archiv.DONE_KEY, (datetime.now() - timedelta(days=2)).strftime("%Y-%m-%d"))
    archiv.run(db)
    r = archiv.series(db, "sensor", "ul-1:temp_c")[0]
    assert (r["n"], r["max"]) == (3, 8.0)
    with db.session() as conn:                                        # částečně smazaný den nesmí zničit úplný záznam
        conn.execute("DELETE FROM sensor_readings WHERE value > 1.5")
    db.set_setting(archiv.DONE_KEY, (datetime.now() - timedelta(days=2)).strftime("%Y-%m-%d"))
    archiv.run(db)
    assert archiv.series(db, "sensor", "ul-1:temp_c")[0]["n"] == 3


def test_prerusene_dohanuti_navaze(db):
    put_sensor(db)
    for d in (5, 4, 3):
        put_reading(db, 1, at(d), "temp_c", float(d))
    import threading
    ev = threading.Event()
    real = archiv._compute_day
    calls = []

    def once(conn, day):
        calls.append(day)
        if len(calls) == 2:
            ev.set()
        return real(conn, day)
    archiv._compute_day = once
    try:
        archiv.run(db, stop=ev)
    finally:
        archiv._compute_day = real
    assert 0 < len(archiv.series(db, "sensor", "ul-1:temp_c")) < 3
    archiv.run(db)
    assert len(archiv.series(db, "sensor", "ul-1:temp_c")) == 3


def test_nove_cidlo_se_stejnym_id_nezdedi_historii(db):
    put_sensor(db, 1)
    put_reading(db, 1, at(2), "temp_c", 5.0)
    archiv.run(db)
    with db.session() as conn:
        conn.execute("DELETE FROM sensors WHERE id=1")                # jako sensors.clean u čekajícího čidla
        conn.execute("INSERT INTO sensors(id, key, token_hash, status, first_seen, last_seen) VALUES(1,'ul-novy','x','ok',0,0)")
    put_reading(db, 1, at(1), "temp_c", 9.0)
    db.set_setting(archiv.DONE_KEY, (datetime.now() - timedelta(days=2)).strftime("%Y-%m-%d"))
    archiv.run(db)
    assert [r["median"] for r in archiv.series(db, "sensor", "ul-novy:temp_c")] == [9.0]
    assert [r["median"] for r in archiv.series(db, "sensor", "ul-1:temp_c")] == [5.0]


def test_zapis_jineho_spojeni_neni_blokovan_a_dotazy_pouzivaji_index(db):
    put_sensor(db)
    put_reading(db, 1, at(2), "temp_c", 5.0)
    other = db.connect()
    other.execute("INSERT INTO settings(key, value) VALUES('x', '1')")      # cizí zápis, ještě necommitnutý
    other.commit()
    assert archiv.run(db) > 0                                              # archiv se nezasekne na zámku
    other.close()
    with db.session() as conn:
        for sql in ("SELECT 1 FROM lte_measurements WHERE ts >= 1 AND ts < 2",
                    "SELECT 1 FROM sensor_readings WHERE ts >= 1 AND ts < 2"):
            plan = " ".join(str(r) for r in conn.execute("EXPLAIN QUERY PLAN " + sql))
            assert "SCAN" not in plan.replace("SCAN lte_measurements USING", ""), plan


def test_dny_s_23_a_25_hodinami(db, monkeypatch):
    import os
    monkeypatch.setenv("TZ", "Europe/Prague")
    time.tzset()
    try:
        a, b = archiv._bounds(datetime(2026, 3, 29).date())
        assert b - a == 23 * 3600
        a, b = archiv._bounds(datetime(2026, 10, 25).date())
        assert b - a == 25 * 3600
    finally:
        monkeypatch.undo()
        time.tzset()


def test_reakce_se_pocitaji_trvale(tmp_path):
    from hlidac.__main__ import Services
    from hlidac.web import app as webapp
    svc = Services(str(tmp_path))
    client = TestClient(webapp.create_app(svc))
    client.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    with svc.db.session() as conn:
        conn.execute("INSERT INTO alerts(ts, type, severity, title) VALUES(?, 'new_device', 'info', 'a')", (int(time.time()),))
        aid = conn.execute("SELECT id FROM alerts").fetchone()[0]
    for _ in range(3):                                                    # opakované klikání se nepočítá
        client.post(f"/alerts/{aid}/ack", data={"feedback": "noise"}, follow_redirects=False)
    rows = archiv.series(svc.db, "feedback", "new_device:noise")
    assert len(rows) == 1 and rows[0]["n"] == 1


# ------------------------------------------------------------------ varování před mrazem (frost.py)
def _forecast(db, now, temps):
    with db.session() as conn:
        for i, t in enumerate(temps, start=1):
            conn.execute("INSERT INTO weather_forecast(ts, temp_c, fetched) VALUES(?,?,?)", (int(now) + i * 3600, t, int(now)))


def _types(db):
    with db.session() as conn:
        return [r[0] for r in conn.execute("SELECT type FROM alerts")]


def test_mraz_z_predpovedi_jednou_za_noc(db):
    from hlidac import frost
    now = datetime(2027, 5, 10, 17, 0).timestamp()
    db.set_setting("garden_enabled", "1")
    _forecast(db, now, [12, 10, 8, 6, 5, 4, 3, 2, 1, 0.5, 0, -1, -1, 0, 1, 2, 4, 7, 10])
    assert frost.check(db, now) == ["forecast"]
    assert _types(db) == ["frost"]
    assert frost.check(db, now + 3600) == []                    # stejná noc, předpověď se nezhoršila
    assert len(_types(db)) == 1


def test_mraz_znovu_az_pri_zhorseni_a_ne_bez_zapnuti_ani_v_zime(db):
    from hlidac import frost
    now = datetime(2027, 5, 10, 17, 0).timestamp()
    _forecast(db, now, [0] * 12)
    assert frost.check(db, now) == []                           # zahrada vypnutá
    db.set_setting("garden_enabled", "1")
    assert frost.check(db, now) == ["forecast"]
    with db.session() as conn:
        conn.execute("UPDATE weather_forecast SET temp_c=-4")
    assert frost.check(db, now + 600) == ["forecast"]           # zhoršení o 3 °C a víc
    summer = datetime(2027, 1, 10, 17, 0).timestamp()
    with db.session() as conn:
        conn.execute("DELETE FROM weather_forecast")
    _forecast(db, summer, [0] * 12)
    assert frost.check(db, summer) == []


def test_mraz_ze_stanice_v_noci_a_projde_klidem(db):
    import json
    from hlidac import frost, notify
    now = datetime(2027, 10, 5, 23, 30).timestamp()
    db.set_setting("garden_enabled", "1")
    db.set_setting("ecowitt_last", json.dumps({"ts": now - 30, "temp_c": 0.4, "humidity": 90}))
    assert frost.check(db, now) == ["live"]
    assert frost.check(db, now + 1800) == []
    assert notify.quiet_exception({"type": "frost", "severity": "warn"})
    assert notify.wanted({"type": "frost", "severity": "warn"}, notify.load_settings(db))
