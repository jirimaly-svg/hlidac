"""Zahrada a včelín: pravidla z předpovědi, teplota půdy, deník, upozornění a stránka (garden*.py)."""
import sqlite3
import time
from datetime import date, datetime

import pytest
from fastapi.testclient import TestClient

from hlidac import garden, garden_notify, weather
from hlidac.db import SCHEMA_VERSION, Database

SAT = datetime(2027, 5, 8)          # sobota
SUN = datetime(2027, 5, 9)
FRI = datetime(2027, 5, 7)


@pytest.fixture(autouse=True)
def _prague_tz(monkeypatch):
    """Hlídač běží v Europe/Prague; chyby kolem půlnoci a letního času se v UTC neprojeví."""
    monkeypatch.setenv("TZ", "Europe/Prague")
    time.tzset()
    yield
    monkeypatch.delenv("TZ", raising=False)
    time.tzset()


def ts_of(day: datetime, h: int) -> int:
    """Konec hodiny začínající v daný místní čas (předpověď je značená koncem hodiny)."""
    return int(day.replace(hour=h).timestamp()) + 3600


def hour(day, h, temp=18.0, wind=10.0, precip=0.0, **kw):
    return {"ts": ts_of(day, h), "temp_c": temp, "wind_kmh": wind, "precip_mm": precip, **kw}


def day_rows(day, good=range(9, 14)):
    return [hour(day, h) if h in good else hour(day, h, temp=8.0, wind=30.0, precip=1.0) for h in range(24)]




def before():
    return ts_of(SAT, 0) - 86400       # pátek (po nastavení TZ)


@pytest.fixture
def db(tmp_path):
    d = Database(tmp_path / "h.db")
    d.init()
    return d


# ------------------------------------------------------------------ včely
def test_vikendove_okno_je_nalezeno():
    okna = garden.bee_windows(day_rows(SAT), before())
    assert len(okna) == 1 and okna[0]["weekday"] == "sobota"
    assert (okna[0]["from_h"], okna[0]["to_h"]) == (9, 14) and okna[0]["fresh"]


def test_nedele_taky():
    assert garden.bee_windows(day_rows(SUN), before())[0]["weekday"] == "neděle"


def test_pracovni_den_nedava_okno():
    assert garden.bee_windows(day_rows(FRI, good=range(9, 18)), before() - 86400) == []


def test_jedna_dobra_hodina_nestaci_a_preruseni_rozdeli():
    assert garden.bee_windows(day_rows(SAT, good=[11]), before()) == []
    assert garden.bee_windows(day_rows(SAT, good=[10, 12]), before()) == []


def test_vitr_nad_prahem_okno_zrusi_a_na_hrane_projde():
    assert garden.bee_windows([hour(SAT, h, wind=25.0) for h in range(9, 14)], before()) == []
    okna = garden.bee_windows([hour(SAT, h, wind=18.0, temp=15.0) for h in range(9, 11)], before())
    assert okna and (okna[0]["from_h"], okna[0]["to_h"]) == (9, 11)


def test_naraz_bourka_a_pravdepodobnost_srazek_okno_zrusi():
    for extra in ({"gust_kmh": 40.0}, {"code": 95}, {"precip_prob": 60.0}):
        assert garden.bee_windows([hour(SAT, h, **extra) for h in range(9, 14)], before()) == [], extra


def test_chybejici_srazky_nejsou_potvrzene():
    assert garden.bee_windows([hour(SAT, h, precip=None) for h in range(9, 14)], before()) == []


def test_mimo_sezonu_vcel_nic():
    unor = datetime(2027, 2, 13)     # sobota, teplý den
    rows = [hour(unor, h) for h in range(9, 14)]
    assert garden.bee_windows(rows, ts_of(unor, 0) - 86400) == []


def test_okno_za_48_hodin_neni_spolehlive():
    okna = garden.bee_windows(day_rows(SAT), ts_of(SAT, 0) - 5 * 86400)
    assert okna and okna[0]["fresh"] is False


def test_zacata_hodina_a_minulost_se_nepocitaji():
    assert garden.bee_windows(day_rows(SAT), ts_of(SAT, 20)) == []
    okna = garden.bee_windows(day_rows(SAT), ts_of(SAT, 9) - 1800)    # 9:30
    assert okna and okna[0]["from_h"] == 10


# ------------------------------------------------------------------ noci a plodiny
def nights(day_temps, hours=range(0, 7)):
    """Noc dne D = hodiny 0–6 dne D+1."""
    rows = []
    for d, t in day_temps:
        nxt = datetime.fromordinal(d.toordinal() + 1)
        rows += [{"ts": ts_of(nxt, h), "temp_c": t, "wind_kmh": 0, "precip_mm": 0} for h in hours]
    return rows


TOM = garden.CROPS_BY_ID["rajcata"]


def test_neuplna_posledni_noc_se_nepocita():
    rows = nights([(date(2027, 5, 20), 12.0)]) + nights([(date(2027, 5, 21), 20.0)], hours=[0])
    assert set(garden.night_minima(rows)) == {"2027-05-20"}


def test_rajcata_po_dvou_teplych_nocich():
    rows = nights([(date(2027, 5, 20), 12.0), (date(2027, 5, 21), 11.0)])
    st = garden.crop_status(rows, TOM, 14.0, date(2027, 5, 20))
    assert st["ok"] and st["day"] == "2027-05-20" and st["night_min"] == 11.0


def test_tepla_noc_a_po_ni_mrazive_nic():
    rows = nights([(date(2027, 5, 20), 12.0), (date(2027, 5, 21), 2.0)])
    assert not garden.crop_status(rows, TOM, 14.0, date(2027, 5, 20))["ok"]


def test_jedna_uplna_noc_nestaci():
    rows = nights([(date(2027, 5, 20), 15.0)])
    st = garden.crop_status(rows, TOM, 14.0, date(2027, 5, 20))
    assert not st["ok"] and "úplných nocí" in st["reason"]


def test_studena_puda_nebo_neznama_nic():
    rows = nights([(date(2027, 5, 20), 12.0), (date(2027, 5, 21), 12.0)])
    assert not garden.crop_status(rows, TOM, 9.0, date(2027, 5, 20))["ok"]
    st = garden.crop_status(rows, TOM, None, date(2027, 5, 20))
    assert not st["ok"] and st["reason"] == "teplota půdy neznámá"


def test_sezony_plodin():
    cib = garden.CROPS_BY_ID["cibule"]
    assert garden.crop_status([], cib, 10.0, date(2026, 12, 22)) is None       # cibule v prosinci
    assert garden.crop_status([], TOM, 20.0, date(2027, 9, 10)) is None        # rajčata v září
    assert garden.crop_status([], TOM, 20.0, date(2027, 5, 15)) is None        # 15. 5. ještě ledoví muži
    assert garden.crop_status([], TOM, 20.0, date(2027, 6, 15)) is not None    # poslední den sezóny
    assert garden.crop_status([], TOM, 20.0, date(2027, 6, 16)) is None
    assert garden.in_season(cib, date(2027, 1, 1)) is False                     # přes Nový rok nic


def test_ve_31_12_se_lednove_noci_nepusti():
    rows = nights([(date(2026, 12, 31), 5.0), (date(2027, 1, 1), 5.0)])
    for c in garden.CROPS:
        assert garden.crop_status(rows, c, 10.0, date(2026, 12, 31)) is None


# ------------------------------------------------------------------ teplota půdy
def _sensor(conn, key="puda-1", status="ok"):
    cur = conn.execute("INSERT INTO sensors(key, token_hash, status, first_seen, last_seen) VALUES(?,?,?,0,0)",
                       (key, "x", status))
    return cur.lastrowid


def _fc_soil(conn, now, t, hours=48):
    for h in range(1, hours + 1):
        conn.execute("INSERT INTO weather_forecast(ts, temp_c, fetched, soil_temp_c) VALUES(?,?,?,?)",
                     (now - now % 3600 + h * 3600, 10.0, now, t))


def test_cidlo_pudy_ma_prednost(db):
    now = int(SAT.timestamp())
    with db.session() as conn:
        sid = _sensor(conn)
        for i in range(8):
            conn.execute("INSERT INTO sensor_readings VALUES(?,?,?,?)", (sid, now - i * 1800, "soil_temp_c", 11.0))
        _fc_soil(conn, now, 6.0)
        assert garden.soil_temp(conn, now) == (11.0, "čidlo")


def test_stare_cidlo_nebo_malo_mereni_bere_predpoved(db):
    now = int(SAT.timestamp())
    with db.session() as conn:
        sid = _sensor(conn)
        for i in range(8):           # poslední měření před 4 h
            conn.execute("INSERT INTO sensor_readings VALUES(?,?,?,?)",
                         (sid, now - 4 * 3600 - i * 1800, "soil_temp_c", 11.0))
        sid2 = _sensor(conn, "puda-2")
        conn.execute("INSERT INTO sensor_readings VALUES(?,?,?,?)", (sid2, now - 60, "soil_temp_c", 12.0))
        _fc_soil(conn, now, 6.0)
        assert garden.soil_temp(conn, now) == (6.0, "předpověď")


def test_bez_pudy_nic(db):
    now = int(SAT.timestamp())
    with db.session() as conn:
        _fc_soil(conn, now, 6.0, hours=20)      # málo hodin
        assert garden.soil_temp(conn, now) == (None, None)


# ------------------------------------------------------------------ předpověď a databáze
def test_parse_forecast_pridava_pudu_na_konec():
    now = 1_000_000 * 3600
    data = {"hourly": {"time": [now + 3600], "temperature_2m": [10], "soil_temperature_6cm": [7.5],
                       "soil_moisture_3_to_9cm": [0.31], "precipitation_probability": [20]}}
    r = weather.parse_forecast(data, now)[0]
    assert len(r) == 11 and r[8] == 20 and r[9] == 7.5 and r[10] == 0.31
    bez = weather.parse_forecast({"hourly": {"time": [now + 3600], "temperature_2m": [10]}}, now)[0]
    assert bez[9] is None and bez[10] is None
    assert "soil_temperature_6cm" in weather.FORECAST_EXTRA


def test_archiv_predpovedi_se_nezmenil(db):
    from hlidac import forecast
    now = 1_780_000_000 - 1_780_000_000 % 3600
    data = {"hourly": {"time": [now + 3600], "temperature_2m": [10], "relative_humidity_2m": [80],
                       "precipitation": [0.5], "precipitation_probability": [40], "soil_temperature_6cm": [7.0]}}
    rows = weather.parse_forecast(data, now)
    with db.session() as conn:
        weather.store_forecast(conn, rows, now)
        forecast.archive(conn, rows, now)
        a = dict(conn.execute("SELECT * FROM weather_forecast_archive").fetchone())
        f = dict(conn.execute("SELECT * FROM weather_forecast").fetchone())
    assert (a["temp_c"], a["humidity"], a["precip_mm"], a["precip_prob"]) == (10, 80, 0.5, 40)
    assert f["soil_temp_c"] == 7.0 and f["precip_prob"] == 40


def test_databaze_verze_13_dostane_sloupce_a_tabulku(tmp_path):
    path = tmp_path / "stara.db"
    Database(path).init()                 # pak databázi vrátíme do tvaru verze 13
    conn = sqlite3.connect(path)
    conn.executescript("""ALTER TABLE weather_forecast DROP COLUMN soil_temp_c;
        ALTER TABLE weather_forecast DROP COLUMN soil_moisture; DROP TABLE garden_log;
        INSERT INTO weather_forecast(ts, temp_c, fetched) VALUES (3600, 5.0, 1); PRAGMA user_version=13;""")
    conn.commit()
    conn.close()
    d = Database(path)
    d.init()
    with d.session() as c:
        cols = {r[1] for r in c.execute("PRAGMA table_info(weather_forecast)")}
        assert {"soil_temp_c", "soil_moisture"} <= cols
        assert c.execute("SELECT temp_c FROM weather_forecast").fetchone()[0] == 5.0
        assert c.execute("SELECT COUNT(*) FROM garden_log").fetchone()[0] == 0
        assert c.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION == 15
        # návrat na 1.38.0: starý zápis předpovědi bez sloupců půdy projde
        c.execute("DELETE FROM weather_forecast")
        c.execute("INSERT INTO weather_forecast(ts, temp_c, humidity, precip_mm, snow_cm, code, wind_kmh, "
                  "gust_kmh, precip_prob, fetched) VALUES(7200,1,1,1,1,1,1,1,1,1)")


# ------------------------------------------------------------------ připomínky a deník
def test_zimni_pripominky_podle_mesice():
    unor = dict(garden.reminders(date(2027, 2, 10)))
    assert {"rez_jabloni", "rez_revy"} <= set(unor)
    assert garden.reminders(date(2027, 7, 1)) == []
    assert "cesnek" in dict(garden.reminders(date(2027, 10, 5)))


def test_zapis_do_deniku_a_vypis(db):
    garden.log_add(db, "prohlidka_ulu", "úl 2", "klid", ts=ts_of(SAT, 10))
    garden.log_add(db, "vysev", "rajčata", ts=ts_of(SAT, 11))
    z = garden.log_list(db)
    assert [x["kind"] for x in z] == ["vysev", "prohlidka_ulu"] and z[1]["label"] == "prohlídka úlu"
    with pytest.raises(ValueError):
        garden.log_add(db, "cokoli")
    db.init()
    assert len(garden.log_list(db)) == 2


# ------------------------------------------------------------------ upozornění
def ev(**kw):
    base = {"fresh": True, "windows": [], "crops": [], "soil": 14.0, "soil_source": "předpověď", "reminders": []}
    base.update(kw)
    return base


WIN = {"day": "2027-05-08", "weekday": "sobota", "from_h": 9, "to_h": 14, "tmax": 20.0, "wind_max": 10.0,
       "fresh": False}
CROP_OK = {"id": "rajcata", "name": "Rajčata", "action": "výsadba ven", "ok": True, "day": "2027-05-20",
           "night_min": 11.0, "soil": 14.0}
EMPTY = {"rem": {}, "crop": {}, "bee": {}}


def test_okno_pro_vcely_jen_nove_nebo_zmenene():
    now = ts_of(datetime(2027, 5, 5), 9)
    lines, st = garden_notify.build(ev(windows=[WIN]), EMPTY, now)
    assert len(lines) == 1 and "orientačně" in lines[0]
    assert garden_notify.build(ev(windows=[WIN]), st, now + 86400)[0] == []
    posun = dict(WIN, from_h=10)
    assert len(garden_notify.build(ev(windows=[posun]), st, now + 86400)[0]) == 1
    spolehlive = dict(WIN, fresh=True)
    assert len(garden_notify.build(ev(windows=[spolehlive]), st, now + 86400)[0]) == 1


def test_plodina_jen_pri_prechodu_a_ne_casteji_nez_tyden():
    now = ts_of(datetime(2027, 5, 20), 9)
    lines, st = garden_notify.build(ev(crops=[CROP_OK]), EMPTY, now)
    assert any("Rajčata" in x for x in lines) and garden_notify.GROUND_NOTE in lines
    assert "(předpověď)" in lines[0]
    assert garden_notify.build(ev(crops=[CROP_OK]), st, now + 86400)[0] == []
    _, st2 = garden_notify.build(ev(crops=[dict(CROP_OK, ok=False)]), st, now + 2 * 86400)
    assert garden_notify.build(ev(crops=[CROP_OK]), st2, now + 3 * 86400)[0] == []      # do týdne ne
    assert garden_notify.build(ev(crops=[CROP_OK]), st2, now + 8 * 86400)[0]


def test_pripominka_jednou_za_rok():
    now = ts_of(datetime(2027, 2, 1), 9)
    rem = [("rez_revy", "Řez vinné révy")]
    lines, st = garden_notify.build(ev(reminders=rem), EMPTY, now)
    assert lines == ["Připomínka: Řez vinné révy"]
    assert garden_notify.build(ev(reminders=rem), st, now + 86400)[0] == []
    assert garden_notify.build(ev(reminders=rem), st, ts_of(datetime(2028, 2, 1), 9))[0]


def test_bez_cerstve_predpovedi_jen_pripominky():
    now = ts_of(datetime(2027, 5, 20), 9)
    lines, _ = garden_notify.build(ev(fresh=False, crops=[CROP_OK], reminders=[("x", "Pozor")]), EMPTY, now)
    assert lines == ["Připomínka: Pozor"]


def _insert_forecast(db, rows, fetched):
    with db.session() as conn:
        for r in rows:
            conn.execute("INSERT INTO weather_forecast (ts, temp_c, precip_mm, wind_kmh, fetched) VALUES (?,?,?,?,?)",
                         (r["ts"], r["temp_c"], r["precip_mm"], r["wind_kmh"], fetched))


def _setup(db, now, enabled=True, fetched_ago=600):
    db.set_setting("garden_enabled", "1" if enabled else "0")
    db.set_setting("notify_channel", "ntfy")
    db.set_setting("notify_ntfy_url", "https://ntfy.example/hlidac")
    db.set_setting("notify_quiet", "0")
    db.set_setting("weather_enabled", "1")
    db.set_setting("weather_fetched", str(int(now - fetched_ago)))
    _insert_forecast(db, day_rows(SAT), now - fetched_ago)


@pytest.fixture
def sent(monkeypatch):
    out = []
    monkeypatch.setattr(garden_notify.notify, "send", lambda st, t, m, severity="warn": out.append((t, m, severity)))
    return out


def fri9():
    """Pátek 9:00 místního času – počítat až v testu, po nastavení TZ (konstanta by vznikla v UTC)."""
    return datetime(2027, 5, 7, 9, 0).timestamp()


def test_denni_odeslani_jednou_a_jen_zapnute(db, sent):
    _setup(db, fri9(), enabled=False)
    assert garden_notify.daily(db, fri9()) is False
    db.set_setting("garden_enabled", "1")
    assert garden_notify.daily(db, datetime(2027, 5, 7, 7, 0).timestamp()) is False      # brzy ráno
    assert garden_notify.daily(db, fri9()) is True
    assert garden_notify.daily(db, fri9() + 6 * 3600) is False                              # dnes už bylo
    assert len(sent) == 1 and sent[0][2] == "info" and garden_notify.DISCLAIMER in sent[0][1]
    assert garden_notify.daily(db, fri9() + 86400) is False          # zítra: stejné okno se neopakuje


def test_stara_predpoved_nebo_vypnute_pocasi_nic(db, sent):
    _setup(db, fri9(), fetched_ago=8 * 3600)
    assert garden_notify.daily(db, fri9()) is False
    assert db.get_setting("garden_sent_day") in (None, "")       # dnešek není vyřízený, zkusí se znovu
    db.set_setting("weather_fetched", str(int(fri9() - 600)))
    db.set_setting("weather_enabled", "0")
    assert garden_notify.daily(db, fri9()) is False
    db.set_setting("weather_enabled", "1")
    assert garden_notify.daily(db, fri9() + 3600) is True            # předpověď dorazila později
    assert sent


def test_neuplny_kanal_nic_neodesle(db, monkeypatch):
    monkeypatch.setattr(garden_notify.notify, "send", lambda *a, **k: pytest.fail("neměl by odejít"))
    _setup(db, fri9())
    db.set_setting("notify_ntfy_url", "")
    assert garden_notify.daily(db, fri9()) is False


def test_chyba_odeslani_zkusi_znovu(db, monkeypatch):
    _setup(db, fri9())

    def boom(*a, **k):
        raise OSError("síť")
    monkeypatch.setattr(garden_notify.notify, "send", boom)
    assert garden_notify.daily(db, fri9()) is False
    out = []
    monkeypatch.setattr(garden_notify.notify, "send", lambda st, t, m, severity="warn": out.append(m))
    assert garden_notify.daily(db, fri9() + 3600) is True and out


def test_nocni_klid_rano_odejde(db, sent):
    _setup(db, fri9())
    db.set_setting("notify_quiet", "1")
    db.set_setting("notify_quiet_from", "22:00")
    db.set_setting("notify_quiet_to", "09:30")
    assert garden_notify.daily(db, fri9()) is False and not sent
    assert garden_notify.daily(db, fri9() + 3600) is True


# ------------------------------------------------------------------ stránka
def test_stranka_prepinac_a_denik(tmp_path):
    from hlidac.__main__ import Services
    from hlidac.web import app as webapp
    svc = Services(str(tmp_path))
    client = TestClient(webapp.create_app(svc))
    client.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    r = client.get("/pocasi")
    assert r.status_code == 200 and 'id="zahrada"' in r.text and "Deník je zatím prázdný" in r.text
    client.post("/pocasi/zahrada", data={"enabled": "1"}, follow_redirects=False)
    assert svc.db.get_setting("garden_enabled") == "1"
    client.post("/pocasi/denik", data={"kind": "rez", "subject": "jabloň", "note": "u plotu"}, follow_redirects=False)
    assert "jabloň" in client.get("/pocasi").text
