"""Vlastní čidla (sensors.py, fáze 5a): příjem, schvalování, upozornění, stránka Čidla."""
import json
import socket
import sqlite3
import urllib.error
import urllib.request

import pytest
from fastapi.testclient import TestClient

from hlidac import notify, sensors
from hlidac.__main__ import Services
from hlidac.db import SCHEMA_VERSION, Database
from hlidac.web import app as webapp

T0 = 1_780_000_000
TOKEN = "tajny-token-ulu-1234"
IP = "192.168.1.60"


def msg(values=None, sensor="ul-1", token=TOKEN, **kw):
    d = {"sensor": sensor, "token": token, "values": values if values is not None else {"weight_kg": 40.0}}
    d.update(kw)
    return d


@pytest.fixture
def svc(tmp_path):
    return Services(str(tmp_path))


def accept(db, sensor="ul-1", token=TOKEN, t=T0):
    assert sensors.handle(db, msg(sensor=sensor, token=token), IP, received=t) == "pending"
    with db.session() as conn:
        sid = conn.execute("SELECT id FROM sensors WHERE key=?", (sensor,)).fetchone()[0]
    assert sensors.approve(db, sid, "Úl 1")
    return sid


def readings(db, sid):
    with db.session() as conn:
        return conn.execute("SELECT COUNT(*) FROM sensor_readings WHERE sensor_id=?", (sid,)).fetchone()[0]


def alerts(db, type_=None):
    with db.session() as conn:
        q = "SELECT type, title FROM alerts" + (" WHERE type=?" if type_ else "") + " ORDER BY id"
        return [dict(r) for r in conn.execute(q, (type_,) if type_ else ())]


# ------------------------------------------------------------------ příjem a schválení
def test_nezname_cidlo_se_neuklada_dokud_neni_prijato(svc):
    db = svc.db
    assert sensors.handle(db, msg(), IP, received=T0) == "pending"
    with db.session() as conn:
        row = conn.execute("SELECT * FROM sensors").fetchone()
        assert row["status"] == "pending" and row["token_hash"] == sensors.token_hash(TOKEN)
        assert TOKEN not in json.dumps(dict(row))                  # token sám se neukládá
        assert conn.execute("SELECT COUNT(*) FROM sensor_readings").fetchone()[0] == 0
    sid = row["id"]
    assert sensors.approve(db, sid, "Úl 1")
    assert sensors.handle(db, msg({"weight_kg": 41.5, "temp_c": 8.0}, battery_v=3.3, rssi=-97), IP,
                          received=T0 + 60) == "ok"
    assert readings(db, sid) == 4                                   # 2 veličiny + baterie + signál
    r = sensors.listing(db, now=T0 + 60)[0]
    assert r["values"] == {"weight_kg": 41.5, "temp_c": 8.0} and r["battery_v"] == 3.3
    assert "token_hash" not in r


def test_cizi_token_se_ignoruje(svc):
    sid = accept(svc.db)
    assert sensors.handle(svc.db, msg(token="jiny-token-utocnika-99"), IP, received=T0 + 60) == "ignored"
    assert readings(svc.db, sid) == 0
    # čekající čidlo taky nepřepíše nikdo s jiným tokenem
    sensors.handle(svc.db, msg(sensor="ul-2"), IP, received=T0)
    assert sensors.handle(svc.db, msg(sensor="ul-2", token="jiny-token-utocnika-99"), IP, received=T0 + 120) == "ignored"


@pytest.mark.parametrize("bad", [
    None, [], {"sensor": "ul-1"}, msg(sensor="Úl 1"), msg(token="kratky"), msg(values={}),
    msg(values={"x": "abc"}), msg(values={"weight_kg": float("nan")}), msg(values={"BAD-name": 1}),
    msg(values={f"m{i}": i for i in range(20)}), msg(values={"weight_kg": True}),
])
def test_spatna_data_se_odmitnou(svc, bad):
    assert sensors.handle(svc.db, bad, IP, received=T0) == "bad"


def test_cas_ze_zarizeni_jen_kdyz_sedi(svc):
    assert sensors.parse(msg(ts=T0 - 60), T0)["ts"] == T0 - 60
    assert sensors.parse(msg(ts=T0 - 86400), T0)["ts"] == T0
    assert sensors.parse(msg(battery_v=99, rssi=-999), T0)["battery_v"] is None


def test_frekvence_a_strop_cekajicich(svc):
    st = sensors.State()
    sid = accept(svc.db)
    assert sensors.handle(svc.db, msg(), IP, received=T0 + 100, state=st) == "ok"
    assert sensors.handle(svc.db, msg(), IP, received=T0 + 105, state=st) == "rate"
    assert readings(svc.db, sid) == 1
    for i in range(sensors.MAX_PENDING):
        assert sensors.handle(svc.db, msg(sensor=f"x{i}"), IP, received=T0) == "pending"
    assert sensors.handle(svc.db, msg(sensor="dalsi"), IP, received=T0) == "full"


def test_odebrani_a_uklid(svc):
    sid = accept(svc.db)
    sensors.handle(svc.db, msg(), IP, received=T0 + 60)
    sensors.forget(svc.db, sid)
    assert sensors.listing(svc.db) == [] and readings(svc.db, sid) == 0
    sensors.handle(svc.db, msg(sensor="stare"), IP, received=T0)
    sensors.clean(svc.db, now=T0 + 8 * 86400)                      # nepřijaté čekající zmizí
    assert sensors.listing(svc.db) == []


# ------------------------------------------------------------------ upozornění
def test_nehlasi_a_zase_hlasi(svc):
    db = svc.db
    sid = accept(db)
    sensors.handle(db, msg(), IP, received=T0 + 60)
    assert sensors.check(db, now=T0 + 3600) == 0
    assert sensors.check(db, now=T0 + 3 * 3600) == 1
    assert sensors.check(db, now=T0 + 4 * 3600) == 0               # neopakovat hned
    assert alerts(db, "sensor_silent")[0]["title"] == "Čidlo Úl 1 nehlásí"
    sensors.handle(db, msg(), IP, received=T0 + 5 * 3600)
    sensors.check(db, now=T0 + 5 * 3600)
    assert len(alerts(db, "sensor_back")) == 1
    assert readings(db, sid) == 2


def test_baterie_s_hysterezi(svc):
    db = svc.db
    sid = accept(db)
    sensors.update(db, sid, "Úl 1", "", 0, "3.2")
    sensors.handle(db, msg(battery_v=3.1), IP, received=T0 + 60)
    assert sensors.check(db, now=T0 + 60) == 1
    sensors.handle(db, msg(battery_v=3.25), IP, received=T0 + 3600)   # nad hranicí, ale pod hysterezí
    sensors.check(db, now=T0 + 3600)
    sensors.handle(db, msg(battery_v=3.15), IP, received=T0 + 7200)
    assert sensors.check(db, now=T0 + 7200) == 0                    # pořád stejný problém, neopakovat
    sensors.handle(db, msg(battery_v=3.4), IP, received=T0 + 3 * 3600)
    sensors.check(db, now=T0 + 3 * 3600)
    sensors.handle(db, msg(battery_v=3.1), IP, received=T0 + 4 * 3600)
    assert sensors.check(db, now=T0 + 4 * 3600) == 1                # nabito a znovu vybito = nové


def test_rozsah_s_hysterezi_a_opakovanim(svc):
    db = svc.db
    sid = accept(db)
    sensors.update(db, sid, "Udírna", "temp_chamber_c 60 110", 0, "")
    sensors.handle(db, msg({"temp_chamber_c": 55}), IP, received=T0 + 60)
    assert sensors.check(db, now=T0 + 60) == 1
    assert "pod hranicí" in alerts(db, "sensor_range")[0]["title"]
    sensors.handle(db, msg({"temp_chamber_c": 60.5}), IP, received=T0 + 600)   # v hysterezi
    sensors.check(db, now=T0 + 600)
    sensors.handle(db, msg({"temp_chamber_c": 58}), IP, received=T0 + 1200)
    assert sensors.check(db, now=T0 + 1200) == 0
    assert sensors.check(db, now=T0 + 7 * 3600) == 1                # trvá = připomenout po REPEAT_H


def test_nahla_zmena_roj_a_udrzba(svc):
    db = svc.db
    sid = accept(db)
    sensors.update(db, sid, "Úl 1", "weight_kg - - 1.5", 0, "")
    sensors.handle(db, msg({"weight_kg": 42.0}), IP, received=T0 + 60)
    sensors.handle(db, msg({"weight_kg": 39.0}), IP, received=T0 + 1860)      # roj: -3 kg za 30 min
    assert sensors.check(db, now=T0 + 1900) == 1
    assert "-3" in alerts(db, "sensor_step")[0]["title"]
    assert sensors.check(db, now=T0 + 2200) == 0                    # stejný skok jen jednou
    # vytáčení medu při údržbě: bez upozornění
    sensors.mute(db, sid, 3, now=T0 + 3600)
    sensors.handle(db, msg({"weight_kg": 30.0}), IP, received=T0 + 4000)
    assert sensors.check(db, now=T0 + 4100) == 0
    # po skončení údržby se skok z doby údržby dodatečně nehlásí
    sensors.handle(db, msg({"weight_kg": 30.2}), IP, received=T0 + 3 * 3600 + 3700)
    assert sensors.check(db, now=T0 + 3 * 3600 + 3800) == 0


def test_limity_z_textu():
    lim = sensors.parse_limits("weight_kg 10 - 1,5\ntemp_c - 30\nspatne!! 1 2\nx")
    assert lim == {"weight_kg": {"min": 10.0, "step": 1.5}, "temp_c": {"max": 30.0}}
    assert sensors.parse_limits(sensors.limits_text(lim)) == lim


def test_notify_posila_cidla_a_strucny_rezim_bez_jmen(svc):
    st = notify.load_settings(svc.db)
    assert st.sensors
    a = {"type": "sensor_step", "severity": "warn", "title": "Úl za stodolou: váha se náhle změnila o -3 kg",
         "ts": T0, "detail": json.dumps({"před": "42 kg"})}
    assert notify.wanted(a, st)
    st.detail = "short"
    title, body = notify.format_alert(a, st)
    assert "stodolou" not in title + body and "náhlá změna" in body
    st.sensors = False
    assert not notify.wanted(a, st)


# ------------------------------------------------------------------ HTTP a databáze
def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def _post(url, data: bytes):
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    return urllib.request.urlopen(req, timeout=5)


def test_skutecny_http_prijem(svc):
    p = _free_port()
    svc.db.set_setting("sensors_enabled", "1")
    svc.db.set_setting("sensors_port", str(p))
    hub = sensors.Hub(svc.db, host="127.0.0.1")
    hub.apply()
    try:
        assert hub.running
        with _post(f"http://127.0.0.1:{p}/cidla", json.dumps(msg()).encode()) as r:
            assert r.status == 200 and r.read() == b"pending"
        for path, body, code in (("/jinde", b"{}", 404), ("/cidla", b"neni json", 400),
                                 ("/cidla", b"x" * (sensors.MAX_BODY + 1), 413)):
            with pytest.raises(urllib.error.HTTPError) as e:
                _post(f"http://127.0.0.1:{p}{path}", body)
            assert e.value.code == code
        svc.db.set_setting("sensors_enabled", "0")
        hub.apply()
        assert not hub.running
    finally:
        hub.stop()


def test_mimo_lan_a_cgnat_se_odmita():
    assert not sensors.is_lan("100.101.102.103")         # Tailscale / CGNAT
    assert not sensors.is_lan("8.8.8.8")
    assert sensors.is_lan("192.168.1.60")


def test_obsazeny_port_hlasi_chybu_a_nespadne(svc):
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen(1)
    try:
        svc.db.set_setting("sensors_enabled", "1")
        svc.db.set_setting("sensors_port", str(s.getsockname()[1]))
        hub = sensors.Hub(svc.db, host="127.0.0.1")
        hub.apply()
        assert not hub.running and "nejde otevřít" in svc.db.get_setting("sensors_error")
        hub.stop()
    finally:
        s.close()


def test_migrace_prida_tabulky_a_nezmeni_pocasi(tmp_path):
    path = tmp_path / "stara.db"
    Database(path).init()
    c = sqlite3.connect(path)
    c.execute("DROP TABLE sensor_readings")
    c.execute("DROP TABLE sensors")
    c.execute("INSERT INTO weather(ts, source, temp_c) VALUES(1, 'ecowitt', 5.0)")
    c.execute("PRAGMA user_version=7")
    c.commit()
    c.close()
    Database(path).init()
    c = sqlite3.connect(path)
    names = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"sensors", "sensor_readings", "weather", "ecowitt_raw"} <= names
    assert c.execute("SELECT temp_c FROM weather").fetchone()[0] == 5.0
    assert c.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION == 12


# ------------------------------------------------------------------ stránka
def test_stranka_cidla(svc):
    c = TestClient(webapp.create_app(svc))
    c.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    page = c.get("/cidla").text
    assert "Příjem dat z čidel" in page and "/cidla" in c.get("/").text
    sensors.handle(svc.db, msg({"weight_kg": 40.0}), IP, received=T0)
    page = c.get("/cidla").text
    assert "Ozvalo se nové čidlo" in page and TOKEN not in page
    sid = sensors.listing(svc.db)[0]["id"]
    r = c.post("/cidla", data={"action": "approve", "sensor_id": sid, "name": "Úl 1"})
    assert "Čidlo přijato" in r.text
    sensors.handle(svc.db, msg({"weight_kg": 41.0}), IP, received=T0 + 60)
    r = c.post("/cidla", data={"action": "update", "sensor_id": sid, "name": "Úl 1",
                                "limits": "weight_kg - - 1.5", "silent_min": "90", "battery_min": "3,2"})
    page = r.text
    assert "Nastavení čidla uloženo" in page and "sensor-chart-" in page and "weight_kg - - 1.5" in page
    r = c.post("/cidla", data={"action": "mute", "sensor_id": sid, "hours": "3"})
    assert "ztlumena na 3 h" in r.text and "údržba do" in r.text
    r = c.post("/cidla", data={"action": "save", "port": "8080"})
    assert "Port musí být" in r.text
    assert "vlastní čidla" in c.get("/mobil").text             # do 1.22.0 v Nastavení


# ------------------------------------------------------------------ 5e: přídavná čidla Ecowittu
from hlidac import ecowitt  # noqa: E402

ECO = {"PASSKEY": "ABC123", "model": "GW2000A", "dateutc": "now", "tempf": "32.0", "humidity": "85",
       "baromrelin": "29.92", "tempinf": "71.6", "humidityin": "45", "wh80batt": "3.28",
       "temp1f": "68.0", "humidity1": "50", "batt1": "0",
       "tf_ch1": "95.0", "tf_batt1": "1.42",
       "soilmoisture2": "37", "soilbatt2": "1.5",
       "leak_ch1": "0", "leakbatt1": "5",
       "lightning_num": "3", "lightning": "14", "lightning_time": "", "wh57batt": "5"}


def _eco_accept(db, ip="192.168.1.50", t=T0):
    db.set_setting("ecowitt_enabled", "1")
    assert ecowitt.handle(db, ECO, ip, received=t) == "pending"
    import json as _j
    assert ecowitt.approve(db, _j.loads(db.get_setting("ecowitt_pending"))["fp"])


def _by_key(db):
    return {r["key"]: r for r in sensors.listing(db, now=T0 + 120)}


def test_ecowitt_pridavna_cidla_v_cidlech(svc):
    db = svc.db
    _eco_accept(db)
    assert sensors.listing(db) == []                                # neschválená stanice nic nezakládá
    assert ecowitt.handle(db, ECO, "192.168.1.50", received=T0 + 60) == "ok"
    s = _by_key(db)
    assert {"ecowitt-venku", "ecowitt-brana", "ecowitt-teplota-1", "ecowitt-sonda-1", "ecowitt-puda-2",
            "ecowitt-unik-1", "ecowitt-blesky"} <= set(s)
    assert "ecowitt-teplota-2" not in s and "ecowitt-puda-1" not in s   # nepřipojené kanály ne
    assert s["ecowitt-teplota-1"]["values"] == {"temp_c": 20.0, "humidity": 50.0, "battery_low": 0}
    assert s["ecowitt-sonda-1"]["values"]["temp_c"] == 35.0 and s["ecowitt-sonda-1"]["battery_v"] == 1.42
    assert s["ecowitt-venku"]["battery_v"] == 3.28 and s["ecowitt-brana"]["values"]["temp_c"] == 22.0
    assert s["ecowitt-blesky"]["values"] == {"lightning_count": 3.0, "lightning_km": 14.0, "battery_low": 0}
    assert all(r["status"] == "ok" for r in s.values())             # stanici už uživatel přijal
    # hodinové řádky počasí se nemění (jen venkovní stanice v ecowitt_raw)
    with db.session() as conn:
        assert conn.execute("SELECT COUNT(*) FROM ecowitt_raw").fetchone()[0] == 1


def test_ecowitt_cidla_nejdou_podvrhnout_pres_http(svc):
    db = svc.db
    _eco_accept(db)
    ecowitt.handle(db, ECO, "192.168.1.50", received=T0 + 60)
    sid = _by_key(db)["ecowitt-unik-1"]["id"]
    fake = msg({"leak": 0}, sensor="ecowitt-unik-1", token="cokoliv-co-zna-utocnik")
    assert sensors.handle(db, fake, IP, received=T0 + 90) == "ignored"
    assert readings(db, sid) > 0 and _by_key(db)["ecowitt-unik-1"]["values"]["leak"] == 0


def test_ecowitt_historie_po_5_minutach_a_unik_vody(svc):
    db = svc.db
    _eco_accept(db)
    sensors._internal_last.clear()
    for k in range(6):                                               # 6 minut odesílání po minutě
        ecowitt.handle(db, dict(ECO, leak_ch1="1" if k == 5 else "0"), "192.168.1.50", received=T0 + 60 * (k + 1))
    s = _by_key(db)["ecowitt-unik-1"]
    with db.session() as conn:
        n = conn.execute("SELECT COUNT(DISTINCT ts) FROM sensor_readings WHERE sensor_id=?", (s["id"],)).fetchone()[0]
    assert n == 2                                                    # 0. a 5. minuta, ne každá
    assert s["values"]["leak"] == 1                                  # poslední hodnota je vždy čerstvá
    assert sensors.check(db, now=T0 + 400) >= 1
    assert any("únik vody" in a["title"] for a in alerts(db, "sensor_range"))


def test_ecowitt_slaba_baterie_jako_priznak(svc):
    db = svc.db
    _eco_accept(db)
    ecowitt.handle(db, dict(ECO, batt1="1"), "192.168.1.50", received=T0 + 60)
    sensors.check(db, now=T0 + 120)
    assert any(a["title"] == "Slabá baterie čidla Ecowitt teplota 1" for a in alerts(db, "sensor_battery"))
    sensors._internal_last.clear()
    ecowitt.handle(db, ECO, "192.168.1.50", received=T0 + 3600)
    sensors.check(db, now=T0 + 3600)
    ecowitt.handle(db, dict(ECO, batt1="1"), "192.168.1.50", received=T0 + 7200)
    n = len(alerts(db, "sensor_battery"))
    sensors.check(db, now=T0 + 7200)
    assert len(alerts(db, "sensor_battery")) == n + 1               # vyměněná a znovu slabá = nové


def test_ecowitt_vypnuta_stanice_nehlasi_nehlasici_cidla(svc):
    db = svc.db
    _eco_accept(db)
    ecowitt.handle(db, ECO, "192.168.1.50", received=T0 + 60)
    db.set_setting("ecowitt_enabled", "0")
    assert sensors.check(db, now=T0 + 6 * 3600) == 0
    db.set_setting("ecowitt_enabled", "1")
    assert sensors.check(db, now=T0 + 6 * 3600) >= 1
    assert alerts(db, "sensor_back") == []


def test_ecowitt_chyba_v_cidlech_nezastavi_pocasi(svc, monkeypatch):
    db = svc.db
    _eco_accept(db)
    monkeypatch.setattr(sensors, "ingest_internal", lambda *a, **k: 1 / 0)
    assert ecowitt.handle(db, ECO, "192.168.1.50", received=T0 + 60) == "ok"
    with db.session() as conn:
        assert conn.execute("SELECT COUNT(*) FROM ecowitt_raw").fetchone()[0] == 1


def test_ecowitt_cidla_na_strance(svc):
    c = TestClient(webapp.create_app(svc))
    c.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    _eco_accept(svc.db)
    ecowitt.handle(svc.db, dict(ECO, batt1="1"), "192.168.1.50", received=T0 + 60)
    page = c.get("/cidla").text
    assert "Ecowitt teplota 1" in page and "z meteostanice" in page and "slabá baterie" in page
    assert "Ozvalo se nové čidlo" not in page


def test_vceli_vaha_surova_hodnota_hx711_projde(svc):
    """Přijímač včelí váhy posílá surové hodnoty HX711 (24 bitů, až ±8,4 milionu)."""
    m = sensors.parse(msg({"raw": -8_388_000, "temp_c": -3.5, "snr": 9.5}, sensor="ul-1", battery_v=4.71, rssi=-88), T0)
    assert m["values"] == {"raw": -8388000.0, "temp_c": -3.5, "snr": 9.5} and m["battery_v"] == 4.71
    assert sensors.parse(msg({"raw": 2e9}), T0) is None


# ------------------------------------------------------------------ 5d: kalibrace včelí váhy
def _raw(db, raw, t, sensor="ul-1"):
    assert sensors.handle(db, msg({"raw": raw, "temp_c": 5.0}, sensor=sensor), IP, received=t) == "ok"


def test_kalibrace_tara_a_zavazi(svc):
    db = svc.db
    sid = accept(db)
    assert "nepřišlo žádné měření" in sensors.calibrate(db, sid, "tare", now=T0 + 10)
    for k, raw in enumerate((100_050, 99_950, 100_000)):           # prázdná podložka (šum)
        _raw(db, raw, T0 + 30 * (k + 1))
    assert "Tára uložena" in sensors.calibrate(db, sid, "tare", now=T0 + 100)
    assert "skoro neliší" in sensors.calibrate(db, sid, "known", "25", now=T0 + 100)
    for k in range(3):                                              # 25 kg = +500 000
        _raw(db, 600_000, T0 + 200 + 30 * k)
    assert "Kalibrace uložena: 25 kg" in sensors.calibrate(db, sid, "known", "25", now=T0 + 300)
    r = sensors.listing(db, now=T0 + 300)[0]
    assert r["values"]["weight_kg"] == 25.0 and r["calibration"]["scale"] == 20_000
    # další měření rovnou v kg, historie přepočtená
    _raw(db, 1_100_000, T0 + 400)                                   # úl 50 kg
    assert sensors.listing(db, now=T0 + 400)[0]["values"]["weight_kg"] == 50.0
    with db.session() as conn:
        kg = [v for _, v in sensors.history(conn, sid, "weight_kg", now=T0 + 500)]
    assert abs(kg[0]) < 0.01 and kg[-1] == 50.0 and len(kg) == 7


def test_kalibrace_spatne_vstupy_a_zruseni(svc):
    db = svc.db
    sid = accept(db)
    _raw(db, 100_000, T0 + 30)
    assert "Nejdřív ulož táru" in sensors.calibrate(db, sid, "known", "10", now=T0 + 40)
    sensors.calibrate(db, sid, "tare", now=T0 + 40)
    _raw(db, 300_000, T0 + 60)
    assert "v kg" in sensors.calibrate(db, sid, "known", "deset", now=T0 + 70)
    assert "0,5–500" in sensors.calibrate(db, sid, "known", "0", now=T0 + 70)
    assert "uložena: 10 kg" in sensors.calibrate(db, sid, "known", "10,0", now=T0 + 70)
    assert "zrušena" in sensors.calibrate(db, sid, "reset", now=T0 + 80)
    _raw(db, 300_000, T0 + 120)
    assert "weight_kg" not in sensors.listing(db, now=T0 + 120)[0]["values"]
    with db.session() as conn:
        assert sensors.history(conn, sid, "weight_kg", now=T0 + 200) == []
    assert "starší" not in sensors.calibrate(db, sid, "tare", now=T0 + 3600)   # stará data = nové měření chybí
    assert "nepřišlo" in sensors.calibrate(db, sid, "tare", now=T0 + 3600)


def test_kalibrovana_vaha_hlasi_roj(svc):
    db = svc.db
    sid = accept(db)
    _raw(db, 0, T0 + 30)
    sensors.calibrate(db, sid, "tare", now=T0 + 40)
    _raw(db, 200_000, T0 + 60)
    sensors.calibrate(db, sid, "known", "10", now=T0 + 70)          # 20 000 na kg
    sensors.update(db, sid, "Úl 1", "weight_kg - - 1.5", 0, "")
    _raw(db, 1_000_000, T0 + 1800)                                  # 50 kg
    _raw(db, 940_000, T0 + 3600)                                    # 47 kg: roj
    assert sensors.check(db, now=T0 + 3600) == 1
    assert "-3 kg" in alerts(db, "sensor_step")[0]["title"]


def test_kalibrace_na_strance_a_migrace(svc, tmp_path):
    c = TestClient(webapp.create_app(svc))
    c.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    sid = accept(svc.db)
    _raw(svc.db, 0, int(__import__("time").time()) - 60)
    page = c.get("/cidla").text
    assert "Kalibrace váhy" in page and "zatím jen surová hodnota" in page
    r = c.post("/cidla", data={"action": "calibrate", "sensor_id": sid, "cal": "tare"})
    assert "Tára uložena" in r.text
    # starší databáze (verze 8) dostane sloupec kalibrace
    path = tmp_path / "v8.db"
    Database(path).init()
    con = sqlite3.connect(path)
    cols = [r[1] for r in con.execute("PRAGMA table_info(sensors)") if r[1] != "calibration"]
    con.execute(f"CREATE TABLE sensors_v8 AS SELECT {', '.join(cols)} FROM sensors")   # bez DROP COLUMN
    con.execute("DROP TABLE sensor_readings")
    con.execute("DROP TABLE sensors")
    con.execute("ALTER TABLE sensors_v8 RENAME TO sensors")
    con.execute("PRAGMA user_version=8")
    con.commit(); con.close()
    Database(path).init()
    con = sqlite3.connect(path)
    assert "calibration" in {r[1] for r in con.execute("PRAGMA table_info(sensors)")}


# ------------------------------------------------------------------ 5d: poznámky a úly v denním souhrnu
def _kalibrovany_ul(db, sensor="ul-1", t=T0):
    sid = accept(db, sensor=sensor, t=t)
    _raw(db, 0, t + 30, sensor)
    sensors.calibrate(db, sid, "tare", now=t + 40)
    _raw(db, 100_000, t + 60, sensor)
    sensors.calibrate(db, sid, "known", "10", now=t + 70)          # 10 000 na kg
    return sid


def test_poznamky(svc):
    db = svc.db
    sid = accept(db)
    assert not sensors.add_note(db, sid, "   ")
    assert sensors.add_note(db, sid, "vytáčení  medu\n", now=T0 + 10)
    assert sensors.add_note(db, sid, "x" * 500, now=T0 + 20)
    with db.session() as conn:
        n = sensors.notes(conn, sid)
    assert len(n[0]["text"]) == 200 and n[1]["text"] == "vytáčení medu"
    sensors.delete_note(db, n[0]["id"])
    sensors.forget(db, sid)                                         # s čidlem zmizí i poznámky
    with db.session() as conn:
        assert conn.execute("SELECT COUNT(*) FROM sensor_notes").fetchone()[0] == 0


def test_ul_v_dennim_souhrnu(svc):
    from hlidac import summary
    db = svc.db
    sid = _kalibrovany_ul(db)
    _raw(db, 400_000, T0 + 3600, "ul-1")                            # 40 kg
    _raw(db, 412_000, T0 + 25 * 3600, "ul-1")                       # +1,2 kg za den
    sensors.add_note(db, sid, "krmení", now=T0 + 20 * 3600)
    sensors.add_note(db, sid, "stará poznámka", now=T0 - 3600)
    with db.session() as conn:
        h = sensors.hives_day(conn, T0 + 25 * 3600)
        w = summary.day(conn, T0 + 24 * 3600, T0 + 25 * 3600)
    assert h == [{"name": "Úl 1", "kg": 41.2, "delta": 1.2, "notes": ["krmení"]}]
    full, short = summary.day_text(w), summary.day_text(w, short=True)
    assert "• Úl 1 41,2 kg (+1,2 kg) – krmení" in full
    assert "Úly za 24 h: +1,2 kg" in short and "Úl 1" not in short and "krmení" not in short
    with db.session() as conn:                                      # stará data = úl se nevypisuje
        assert sensors.hives_day(conn, T0 + 60 * 3600) == []


def test_souhrn_bez_vah_a_s_chybou(svc, monkeypatch):
    from hlidac import summary
    with svc.db.session() as conn:
        w = summary.day(conn, T0, T0 + 3600)
    assert w["hives"] == [] and "Úly" not in summary.day_text(w)
    monkeypatch.setattr(sensors, "hives_day", lambda *a: 1 / 0)
    with svc.db.session() as conn:
        assert summary.day(conn, T0, T0 + 3600)["hives"] == []      # chyba vah souhrn nezastaví


def test_poznamky_na_strance(svc):
    c = TestClient(webapp.create_app(svc))
    c.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    import time as _t
    sid = accept(svc.db)
    _raw(svc.db, 0, int(_t.time()) - 60)
    assert "vytáčení medu" in c.get("/cidla").text                  # rychlá tlačítka u váhy
    r = c.post("/cidla", data={"action": "note", "sensor_id": sid, "note": "prohlídka, matka v pořádku"})
    assert "Poznámka uložena" in r.text and "matka v pořádku" in r.text


def test_davka_od_prijimace_vahy_projde(svc):
    """Přijímač váhy posílá 6 úlů hned po sobě - všechny se musí uložit (dřív 0,2 s mezi zápisy)."""
    st = sensors.State()
    ids = [accept(svc.db, sensor=f"ul-{i}") for i in range(1, 7)]
    for i in range(1, 7):
        assert sensors.handle(svc.db, msg({"raw": 1000 * i}, sensor=f"ul-{i}"), IP,
                              received=T0 + 60 + i * 0.02, state=st) == "ok"
    assert all(readings(svc.db, sid) == 1 for sid in ids)
    # zaplavení je pořád omezené: další čidla v té samé chvíli nad dávku neprojdou
    for i in range(7, 7 + sensors.BURST):
        accept(svc.db, sensor=f"x-{i}")
    res = [sensors.handle(svc.db, msg(sensor=f"x-{i}"), IP, received=T0 + 61, state=st)
           for i in range(7, 7 + sensors.BURST)]
    assert sensors.BURST - 6 <= res.count("ok") <= sensors.BURST - 4 and "rate" in res   # + doplnění za ~0,9 s
    # po chvíli se dávka zase doplní
    assert sensors.handle(svc.db, msg(sensor="ul-1"), IP, received=T0 + 120, state=st) == "ok"


def test_age_s_posune_cas_mereni_ne_prijmu(svc):
    """Včelí váha doposílá měření z fronty: age_s = před kolika sekundami se měřilo."""
    assert sensors.parse(msg(age_s=3600), T0)["ts"] == T0 - 3600
    assert sensors.parse(msg(age_s=0), T0)["ts"] == T0
    assert sensors.parse(msg(), T0)["ts"] == T0                            # bez pole = čas příjmu
    for bad in (-5, 8 * 86400, True, "3600", float("nan")):
        assert sensors.parse(msg(age_s=bad), T0)["ts"] == T0, bad          # neplatné se ignoruje
    sid = accept(svc.db)
    assert sensors.handle(svc.db, msg(age_s=1800), IP, received=T0) == "ok"
    with svc.db.session() as conn:
        ts = conn.execute("SELECT ts FROM sensor_readings WHERE sensor_id=?", (sid,)).fetchone()[0]
    assert ts == T0 - 1800


def test_doposlane_stare_mereni_neprepise_aktualni_hodnoty(svc):
    sid = accept(svc.db)
    assert sensors.handle(svc.db, msg(), IP, received=T0) == "ok"
    with svc.db.session() as conn:
        now_vals = conn.execute("SELECT last_values FROM sensors WHERE id=?", (sid,)).fetchone()[0]
    sensors.handle(svc.db, msg(age_s=3 * 3600), IP, received=T0 + 600)
    with svc.db.session() as conn:
        row = conn.execute("SELECT last_values, last_seen FROM sensors WHERE id=?", (sid,)).fetchone()
        n = conn.execute("SELECT COUNT(DISTINCT ts) FROM sensor_readings WHERE sensor_id=?", (sid,)).fetchone()[0]
    assert row[0] == now_vals and row[1] == T0 + 600 and n == 2


def test_graf_cidla_jen_s_wifi_ukaze_signal(svc):
    """Čidlo, které posílá jen sílu Wi-Fi, má mít v grafu signál (řada rssi / wifi_dbm)."""
    db = svc.db
    d = msg(values={"wifi_dbm": -61.0}, rssi=-60)
    assert sensors.handle(db, d, IP, received=T0) == "pending"    # nové čidlo se ukládat začne až po přijetí
    with db.session() as conn:
        sid = conn.execute("SELECT id FROM sensors WHERE key=?", ("ul-1",)).fetchone()[0]
    assert sensors.approve(db, sid, "Čidlo")
    sensors.handle(db, dict(d, values={"wifi_dbm": -62.0}, rssi=-63), IP, received=T0 + 60)
    with db.session() as conn:
        series = sensors.chart_series(conn, sid, {"wifi_dbm": -62.0}, now=T0 + 120)
    assert [v for _, v in series["wifi_dbm"]] == [-62.0]     # první zpráva čekala na přijetí, neuložila se
    assert [v for _, v in series["rssi"]] == [-63.0]
    assert "signál" in sensors.METRICS["rssi"][0]
