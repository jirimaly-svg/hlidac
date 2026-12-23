"""Pole, která posílá brána GW2000 s venkovní jednotkou WS69 (7v1) a teploměry WH31 (kanály 1–8)."""
from hlidac import ecowitt

# Typické odeslání protokolem Ecowitt (imperiální jednotky). Názvy polí ověřit na skutečné bráně.
WS69 = {
    "PASSKEY": "ABCDEF0123456789", "stationtype": "GW2000A_V3.1.0", "model": "GW2000A",
    "dateutc": "now", "tempinf": "72.5", "humidityin": "45", "baromrelin": "29.92", "baromabsin": "29.50",
    "tempf": "50.0", "humidity": "70", "winddir": "180", "windspeedmph": "5.0", "windgustmph": "10.0",
    "solarradiation": "250.5", "uv": "3", "rainratein": "0.100", "hourlyrainin": "0.050",
    "totalrainin": "10.00", "wh65batt": "0",
    "temp1f": "68.0", "humidity1": "50", "batt1": "0",
    "temp2f": "32.0", "humidity2": "80", "batt2": "1",
}


def _by_key(form):
    return {s["key"]: s for s in ecowitt.extra_sensors(form)}


def test_ws69_zakladni_pole_se_prevedou():
    m = ecowitt.parse(WS69, received=1_780_000_000)
    assert m["temp_c"] == 10.0 and m["humidity"] == 70
    assert m["wind_kmh"] == 8.0 and m["gust_kmh"] == 16.1
    assert m["rain_rate_mm"] == 2.54 and m["rain_total_mm"] == 254.0
    assert m["pressure_hpa"] == 1013.2


def test_wh31_kanaly_a_venkovni_jednotka_jako_cidla():
    s = _by_key(WS69)
    assert s["ecowitt-venku"]["values"]["temp_c"] == 10.0
    assert s["ecowitt-venku"]["values"]["battery_low"] == 0          # wh65batt (WS69 je v bráně jako WH65)
    assert s["ecowitt-teplota-1"]["values"] == {"temp_c": 20.0, "humidity": 50, "battery_low": 0}
    assert s["ecowitt-teplota-2"]["values"] == {"temp_c": 0.0, "humidity": 80, "battery_low": 1}
    assert "ecowitt-teplota-3" not in s                              # nepřipojený kanál se nezakládá


def test_ws69_smer_vetru_uv_a_svetlo_se_ukladaji():
    venku = _by_key(WS69)["ecowitt-venku"]["values"]
    assert venku.get("uv") == 3
    assert venku.get("solar_wm2") == 250.5
    assert "wind_dir" not in venku      # směr větru jde jen do ecowitt_raw (graf by úhly průměroval)


def test_ws69_smer_vetru_neni_ve_vrstve_cidel():
    """Směr větru se nesmí průměrovat v grafu čidel (průměr 350° a 10° není 180°)."""
    assert "wind_dir" not in _by_key(WS69)["ecowitt-venku"]["values"]


def test_ws69_rozsahy_uv_zareni_smer():
    m = ecowitt.parse(WS69, received=1_780_000_000)
    assert (m["wind_dir"], m["uv"], m["solar_wm2"]) == (180, 3, 250.5)
    bad = dict(WS69, winddir="361", uv="25", solarradiation="2500")
    m = ecowitt.parse(bad, received=1_780_000_000)
    assert m["wind_dir"] is None and m["uv"] is None and m["solar_wm2"] is None
    v = _by_key(bad)["ecowitt-venku"]["values"]
    assert "uv" not in v and "solar_wm2" not in v
    m = ecowitt.parse({**WS69, "winddir": "abc", "uv": ""}, received=1_780_000_000)
    assert m["wind_dir"] is None and m["uv"] is None


def test_ws69_ulozeni_do_raw(tmp_path):
    from hlidac.db import Database
    db = Database(tmp_path / "h.db")
    db.init()
    ecowitt.store_raw(db, ecowitt.parse(WS69, received=1_780_000_000))
    with db.session() as c:
        r = c.execute("SELECT wind_dir, uv, solar_wm2 FROM ecowitt_raw").fetchone()
    assert tuple(r) == (180, 3, 250.5)


def test_migrace_ecowitt_raw_stara_db_zachova_data(tmp_path):
    import sqlite3
    from hlidac.db import SCHEMA_VERSION, Database
    path = tmp_path / "h.db"
    Database(path).init()
    c = sqlite3.connect(path)
    for col in ("wind_dir", "uv", "solar_wm2"):
        c.execute(f"ALTER TABLE ecowitt_raw DROP COLUMN {col}")
    c.execute("INSERT INTO ecowitt_raw(ts, temp_c, wind_kmh) VALUES(100, 5.5, 7.0)")
    c.execute("PRAGMA user_version=9")
    c.commit()
    c.close()
    db = Database(path)
    db.init()
    db.init()
    with db.session() as conn:
        r = conn.execute("SELECT * FROM ecowitt_raw").fetchone()
        assert r["ts"] == 100 and r["temp_c"] == 5.5 and r["wind_kmh"] == 7.0
        assert r["wind_dir"] is None and r["uv"] is None and r["solar_wm2"] is None
        assert conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION >= 10
    ecowitt.store_raw(db, ecowitt.parse(WS69, received=1_780_000_000))   # po migraci jde zapsat


def test_ws69_vitr_a_srazky_jsou_ve_vrstve_cidel():
    """Rychlost větru, nárazy a intenzita srážek se mají ukázat na kartě čidla (dřív chyběly)."""
    venku = _by_key(WS69)["ecowitt-venku"]["values"]
    assert venku["wind_kmh"] == 8.0
    assert venku["gust_kmh"] == 16.1
    assert venku["rain_rate_mm"] == 2.54
