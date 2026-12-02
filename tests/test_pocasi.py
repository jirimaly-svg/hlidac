"""Počasí u měření LTE (weather.py): stahování z Open-Meteo a vyhodnocení vlivu na LTE."""
import io
import json
import urllib.parse

import pytest
from fastapi.testclient import TestClient

from hlidac import weather
from hlidac.__main__ import Services
from hlidac.web import app as webapp

H = 3600
DAY = 86400
T0 = 1_780_000_000 - 1_780_000_000 % DAY     # půlnoc UTC, pevný „dnešek“ testů


class Resp(io.BytesIO):
    def __enter__(self): return self
    def __exit__(self, *a): return False


def forecast_json(start, hours, precip=0.0, now=None):
    times = [start + i * H for i in range(hours)]
    return {"hourly": {"time": times,
                       "temperature_2m": [5.0] * hours, "relative_humidity_2m": [80] * hours,
                       "precipitation": [precip] * hours, "snowfall": [0.0] * hours,
                       "weather_code": [61 if precip else 1] * hours,
                       "wind_speed_10m": [10.0] * hours, "wind_gusts_10m": [20.0] * hours}}


@pytest.fixture
def svc(tmp_path):
    return Services(str(tmp_path))


@pytest.fixture
def net(monkeypatch):
    seen = {"urls": [], "fail": None,
            "geo": {"results": [{"name": "Kamenice", "latitude": 49.36791, "longitude": 15.37412,
                                 "country_code": "CZ", "admin1": "Kraj Vysočina", "admin2": "Jihlava"}]},
            "forecast": forecast_json(T0 - 2 * DAY, 3 * 24)}

    def fake(req, timeout):
        seen["urls"].append(req.full_url)
        if seen["fail"]:
            raise seen["fail"]
        data = seen["geo"] if "geocoding" in req.full_url else seen["forecast"]
        return Resp(json.dumps(data).encode())
    monkeypatch.setattr(weather.urllib.request, "urlopen", fake)
    return seen


def _set_place(svc, lat=49.37, lon=15.37):
    svc.db.set_setting("weather_lat", str(lat))
    svc.db.set_setting("weather_lon", str(lon))
    svc.db.set_setting("weather_place", "Kamenice")


def _lte(conn, ts, verdict="OK", snr=15.0, rsrp=-90.0):
    conn.execute("INSERT INTO lte_measurements(ts, rsrp, snr, latency_ms, verdict, source) "
                 "VALUES(?,?,?,?,?, 'hlidac')", (ts, rsrp, snr, 40.0, verdict))


def _wx(conn, ts_end, precip=0.0, gust=20.0, temp=5.0, source="open-meteo"):
    weather.store(conn, [(ts_end, temp, 80.0, precip, 0.0, 1, 10.0, gust)], source)


# ------------------------------------------------------------------ stahování
def test_disabled_by_default_no_outbound(svc, net):
    _set_place(svc)
    assert not weather.enabled(svc.db)
    assert weather.hourly_update(svc.db, T0) is None
    assert net["urls"] == []


def test_parse_hourly_only_past_full_hours():
    data = forecast_json(T0 - 3 * H, 6)
    data["hourly"]["time"][1] = T0 - 2 * H + 5          # ne celá hodina
    data["hourly"]["precipitation"][0] = "x"             # nečíslo -> None, řádek zůstane
    rows = weather.parse_hourly(data, now=T0)
    assert [r[0] for r in rows] == [T0 - 3 * H, T0 - H, T0]   # budoucí hodiny (předpověď) ne
    assert rows[0][3] is None and rows[0][1] == 5.0
    with pytest.raises(RuntimeError):
        weather.parse_hourly({"hourly": {"time": "nic"}}, now=T0)


def test_fetch_backfill_then_recent_and_upsert(svc, net):
    _set_place(svc)
    svc.db.set_setting("weather_enabled", "1")
    n = weather.hourly_update(svc.db, T0)
    assert n == 2 * 24 + 1                               # jen hodiny do „teď“
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(net["urls"][0]).query)
    assert q["past_days"] == ["92"] and q["latitude"] == ["49.37"] and q["timeformat"] == ["unixtime"]
    assert weather.hourly_update(svc.db, T0 + 60) is None   # hodina ještě neuběhla
    net["forecast"] = forecast_json(T0 - 2 * DAY, 3 * 24, precip=1.5)
    weather.hourly_update(svc.db, T0 + H)
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(net["urls"][1]).query)
    assert q["past_days"] == ["2"]
    with svc.db.session() as conn:
        rows = conn.execute("SELECT COUNT(*), MAX(precip_mm) FROM weather").fetchone()
    assert rows[0] == 2 * 24 + 2 and rows[1] == 1.5      # přepsané, ne zdvojené
    assert weather.status(svc.db)["error"] == ""


def test_errors_are_stored_not_raised(svc, net):
    import urllib.error
    svc.db.set_setting("weather_enabled", "1")
    assert weather.fetch(svc.db, T0) == 0
    assert "obec" in weather.status(svc.db)["error"]
    _set_place(svc)
    net["fail"] = urllib.error.URLError("offline")
    assert weather.fetch(svc.db, T0) == 0
    assert "internetu" in weather.status(svc.db)["error"]
    assert svc.db.get_setting("weather_backfilled") != "1"   # zpětná data se stáhnou příště
    net["fail"] = urllib.error.HTTPError(
        "https://api.open-meteo.com/v1/forecast", 400, "Bad Request", {},
        io.BytesIO(b'{"error": true, "reason": "Latitude must be in range"}'))
    weather.fetch(svc.db, T0)
    assert "chybu 400: Latitude" in weather.status(svc.db)["error"]
    net["fail"] = None
    net["forecast"] = {"error": True, "reason": "Parameter past_days"}
    weather.fetch(svc.db, T0)
    assert "past_days" in weather.status(svc.db)["error"]


def test_geocode_prefers_czech_and_rounds(net):
    net["geo"]["results"].insert(0, {"name": "Kamenice", "latitude": 44.1, "longitude": 18.2, "country_code": "BA"})
    g = weather.geocode("  Kamenice ")
    assert g == {"place": "Kamenice, Jihlava, Kraj Vysočina", "lat": 49.37, "lon": 15.37}
    net["geo"] = {}
    with pytest.raises(RuntimeError, match="nenašel"):
        weather.geocode("Xyzzy")


# ------------------------------------------------------------------ vyhodnocení
def test_hour_of_and_conditions():
    assert weather.hour_of(T0 + 1) == T0 + H and weather.hour_of(T0) == T0
    assert weather.conditions_of({"precip_mm": 3.0, "gust_kmh": 60, "temp_c": 5}) == {"silny_dest", "vitr"}
    assert weather.conditions_of({"precip_mm": 0.5, "temp_c": -2, "gust_kmh": 10}) == {"dest", "mraz"}
    assert weather.conditions_of({"precip_mm": 1.0, "snow_cm": 0.4, "temp_c": -1}) == {"snih", "mraz"}
    assert weather.is_calm({"precip_mm": 0, "gust_kmh": 10, "temp_c": 3})
    assert not weather.is_calm({"precip_mm": None, "gust_kmh": 10, "temp_c": 3})


def _scenario(conn, rain_bad, days=10):
    """Každý den: ráno (hodiny 6-8) klid a vše OK, večer (18-20) přetížená buňka.
    Večer v klidu je problémová třetina měření. Déšť je jen večer: buď stejně problémový
    jako večerní klid (rain_bad=False), nebo skoro vždy (rain_bad=True)."""
    for d in range(days):
        day = T0 - (d + 1) * DAY
        for h in (6, 7, 8):
            _wx(conn, day + (h + 1) * H)
            for k in range(4):
                _lte(conn, day + h * H + k * 600 + 60)
        for h in (18, 19, 20):
            rain = h == 20
            _wx(conn, day + (h + 1) * H, precip=3.0 if rain else 0.0)
            for k in range(6):
                bad = (k < 5) if (rain and rain_bad) else (k < 2)
                _lte(conn, day + h * H + k * 600 + 60, "POMALÉ" if bad else "OK")


def test_rain_only_in_evening_is_not_blamed(svc):
    """Déšť jen večer, kdy je buňka přetížená vždycky: srovnání se stejnými hodinami -> bez vlivu."""
    with svc.db.session() as conn:
        _scenario(conn, rain_bad=False)
        r = weather.lte_effect(conn, days=30, now=T0)
    row = next(x for x in r["rows"] if x["key"] == "silny_dest")
    assert row["n"] == 60 and row["days"] == 10
    assert row["bad_pct"] == pytest.approx(33.3, abs=0.1)
    assert row["bad_pct"] > r["baseline"]["bad_pct"]          # naivní srovnání by déšť obvinilo
    assert row["expected_pct"] == pytest.approx(33.3, abs=0.1)
    assert row["verdict"] == "bez_vlivu"


def test_rain_that_really_hurts(svc):
    with svc.db.session() as conn:
        _scenario(conn, rain_bad=True)
        r = weather.lte_effect(conn, days=30, now=T0)
    row = next(x for x in r["rows"] if x["key"] == "silny_dest")
    assert row["bad_pct"] == pytest.approx(83.3, abs=0.1) and row["verdict"] == "zhorsuje"


def test_little_data_and_weaker_signal(svc):
    with svc.db.session() as conn:
        _scenario(conn, rain_bad=False, days=2)
        r = weather.lte_effect(conn, days=30, now=T0)
        assert next(x for x in r["rows"] if x["key"] == "silny_dest")["verdict"] == "malo_dat"
    with svc.db.session() as conn:
        for d in range(5):
            day = T0 - (20 + d) * DAY
            for h in range(10):
                _wx(conn, day + (h + 1) * H, gust=70.0 if h % 2 else 10.0)
                for k in range(4):
                    _lte(conn, day + h * H + k * 600, snr=8.0 if h % 2 else 15.0)
        r = weather.lte_effect(conn, days=30, now=T0)
    wind = next(x for x in r["rows"] if x["key"] == "vitr")
    assert wind["snr_diff"] == -7.0 and wind["verdict"] == "slabsi_signal"


def test_own_station_has_priority(svc):
    with svc.db.session() as conn:
        _wx(conn, T0 + H, precip=0.0)
        _wx(conn, T0 + H, precip=4.0, source="ecowitt")
        _wx(conn, T0 + H, precip=9.0, source="neznamy")
        _lte(conn, T0 + 60)
        r = weather.lte_effect(conn, days=30, now=T0 + DAY)
    assert r["matched"] == 1
    assert next(x for x in r["rows"] if x["key"] == "silny_dest")["n"] == 1


# ------------------------------------------------------------------ web
def test_web_settings_flow(svc, net):
    c = TestClient(webapp.create_app(svc))
    c.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    assert "Počasí a LTE" in c.get("/connection").text
    r = c.post("/connection/weather", data={"place": "Kamenice"})
    assert "zaškrtni" in r.text and net["urls"] == []            # vypnuto = nic ven
    r = c.post("/connection/weather", data={"enabled": "1", "place": "Kamenice"})
    assert "Kamenice, Jihlava" in r.text
    assert weather.enabled(svc.db) and weather.location(svc.db)["lat"] == 49.37
    assert any("geocoding" in u for u in net["urls"])
    with svc.db.session() as conn:
        now = int(__import__("time").time()) // H * H
        for d in range(5):
            for h in range(8):
                _wx(conn, now - d * DAY - h * H, precip=3.0 if h % 2 else 0.0)
                for k in range(4):
                    _lte(conn, now - d * DAY - h * H - k * 600 - 60, "POMALÉ" if h % 2 and k else "OK")
    page = c.get("/connection").text
    assert "Silný déšť" in page and "víc problémů než za klidného počasí" in page
    # jiné místo: stará data se smažou a zpětné stažení proběhne znovu
    with svc.db.session() as conn:
        _wx(conn, T0 + 30 * DAY)
    net["geo"]["results"][0].update(name="Bystřice", latitude=49.52, longitude=16.26)
    c.post("/connection/weather", data={"enabled": "1", "place": "Bystřice"})
    assert weather.location(svc.db)["lat"] == 49.52
    with svc.db.session() as conn:
        assert conn.execute("SELECT COUNT(*) FROM weather WHERE ts=?", (T0 + 30 * DAY,)).fetchone()[0] == 0
    r = c.post("/connection/weather", data={"place": weather.location(svc.db)["place"]})
    assert "vypnuto" in r.text and not weather.enabled(svc.db)
    api = c.get("/api/lte/weather").json()
    assert {x["key"] for x in api["rows"]} == set(weather.CONDITIONS)
