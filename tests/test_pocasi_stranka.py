"""Stránka Počasí: předpověď, aktuální stav, historie s LTE a varování do mobilu."""
import json

from fastapi.testclient import TestClient

from hlidac import notify, weather
from hlidac.web import app as webapp
from test_pocasi import DAY, H, T0, _lte, _set_place, _wx, forecast_json, net, svc  # noqa: F401 (fixtures)


def _forecast(now, storm_at=None, gust=20.0, rain=0.0):
    """Odpověď Open-Meteo: 2 dny zpět + 3 dny dopředu, volitelně bouřka v hodině storm_at."""
    data = forecast_json(now - 2 * DAY, 5 * 24, precip=rain)
    h = data["hourly"]
    h["precipitation_probability"] = [10] * len(h["time"])
    h["wind_gusts_10m"] = [gust] * len(h["time"])
    if storm_at is not None:
        i = h["time"].index(storm_at)
        h["weather_code"][i], h["precipitation"][i], h["precipitation_probability"][i] = 95, 6.0, 80
    data["current"] = {"time": now - 900, "interval": 900, "temperature_2m": 3.5, "relative_humidity_2m": 91,
                       "precipitation": 0.2, "snowfall": 0.0, "weather_code": 61,
                       "wind_speed_10m": 12.0, "wind_gusts_10m": 30.0}
    return data


def _alerts(svc):
    with svc.db.session() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM alerts WHERE type='weather_warning' ORDER BY id")]


def test_fetch_stores_forecast_and_current(svc, net):
    _set_place(svc)
    svc.db.set_setting("weather_enabled", "1")
    net["forecast"] = _forecast(T0)
    weather.fetch(svc.db, T0)
    with svc.db.session() as conn:
        fc = weather.forecast_rows(conn)
        assert len(fc) == 3 * 24 - 1 and fc[0]["ts"] == T0 + H and fc[0]["precip_prob"] == 10
        assert conn.execute("SELECT MAX(ts) FROM weather").fetchone()[0] == T0   # minulost zvlášť
    cur = weather.current(svc.db)
    assert cur["temperature_2m"] == 3.5 and cur["desc"] == "slabý déšť"
    net["forecast"] = _forecast(T0 + 2 * H)                   # nová předpověď nahradí starou
    weather.fetch(svc.db, T0 + 2 * H)
    with svc.db.session() as conn:
        assert conn.execute("SELECT MIN(ts) FROM weather_forecast").fetchone()[0] == T0 + 3 * H
    q = net["urls"][0]
    assert "forecast_days=3" in q and "current=" in q and "precipitation_probability" in q


def test_forecast_days_summary():
    rows = [{"ts": T0 + i * H, "temp_c": float(i % 24), "precip_mm": 0.5 if i == 5 else 0.0, "snow_cm": 0.0,
             "gust_kmh": 40.0 if i == 30 else 10.0, "precip_prob": 30.0, "code": 3 if i != 30 else 63}
            for i in range(1, 49)]
    days = weather.forecast_days(rows)
    assert len(days) in (2, 3)          # podle časového pásma stroje
    assert sum(d["hours"] for d in days) == 48
    assert sum(d["precip"] for d in days) == 0.5
    assert max(d["gust"] for d in days) == 40.0
    assert "déšť" in [d["desc"] for d in days if d["gust"] == 40.0][0]


def test_warnings_off_by_default_then_once(svc, net):
    _set_place(svc)
    svc.db.set_setting("weather_enabled", "1")
    net["forecast"] = _forecast(T0, storm_at=T0 + 3 * H)
    weather.fetch(svc.db, T0)
    assert _alerts(svc) == []                                 # varování si uživatel nezapnul
    svc.db.set_setting("weather_warn", "1")
    assert weather.check_warnings(svc.db, T0) == ["bourka", "dest"]
    a = _alerts(svc)
    assert len(a) == 2 and "Bouřka" in a[0]["title"] and a[0]["severity"] == "warn"
    assert json.loads(a[1]["detail"])["nejvíc"] == "6 mm/h"
    assert weather.check_warnings(svc.db, T0 + H) == []       # do 12 hodin znovu ne
    assert weather.check_warnings(svc.db, T0 + 13 * H) == []  # bouřka už je pryč (mimo 6 h dopředu)


def test_warning_far_ahead_and_wind(svc, net):
    _set_place(svc)
    svc.db.set_setting("weather_enabled", "1")
    svc.db.set_setting("weather_warn", "1")
    net["forecast"] = _forecast(T0, storm_at=T0 + 10 * H)     # za 10 h: mimo okno 6 h
    weather.fetch(svc.db, T0)
    assert _alerts(svc) == []
    net["forecast"] = _forecast(T0, gust=75.0)
    weather.fetch(svc.db, T0)
    a = _alerts(svc)
    assert [x["title"].split()[0] for x in a] == ["Silný"] and "75 km/h" in a[0]["detail"]


def test_warning_mentions_lte_effect(svc, net):
    from test_pocasi import _scenario
    _set_place(svc)
    svc.db.set_setting("weather_enabled", "1")
    svc.db.set_setting("weather_warn", "1")
    with svc.db.session() as conn:
        _scenario(conn, rain_bad=True)
    later = T0 + 20 * DAY                                   # stažení nepřepíše data scénáře
    net["forecast"] = _forecast(later, storm_at=later + 2 * H)
    weather.fetch(svc.db, later)
    d = json.loads(_alerts(svc)[0]["detail"])
    assert "víc problémů" in d["vliv na LTE"]


def test_notify_weather_warning():
    a = {"type": "weather_warning", "severity": "warn", "ts": T0, "title": "Bouřka kolem 18:00–19:00 – internet může zlobit",
         "detail": json.dumps({"kdy": "18:00–19:00", "nejvíc": "6 mm/h"})}
    st = notify.NotifySettings(channel="telegram", ntfy_url="", ntfy_token="", tg_token="x", tg_chat="1",
                               detail="full", new_device=True, malware=True, domains=False, router=False,
                               sms=False, health=False, outage_min=0, data_daily_mb=0)
    assert notify.wanted(a, st)
    title, body = notify.format_alert(a, st)
    assert title == "Hlídač: Počasí" and "Kdy: 18:00–19:00" in body


def test_history_with_lte(svc):
    with svc.db.session() as conn:
        _wx(conn, T0 - H, precip=2.5, gust=40.0)
        _wx(conn, T0, precip=0.0)
        _lte(conn, T0 - H - 600, "POMALÉ", snr=5.0)     # patří k hodině končící T0-H
        _lte(conn, T0 - H - 300, "OK", snr=7.0)
        h = weather.history(conn, days=1, now=T0 + 60)
    assert h["hours"] == [T0 - H, T0]
    assert h["series"]["precip_mm"] == [2.5, 0.0] and h["series"]["snr"] == [6.0, None]
    assert h["series"]["bad_pct"] == [50.0, None] and h["totals"]["precip_mm"] == 2.5


def test_weather_page(svc, net):
    c = TestClient(webapp.create_app(svc))
    c.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    page = c.get("/pocasi").text
    assert "Stahování počasí je vypnuté" in page and 'href="/pocasi"' in page
    assert "Slunce a Měsíc" not in page          # bez polohy se nepočítá
    net["forecast"] = _forecast(int(__import__("time").time()) // H * H)
    r = c.post("/connection/weather", data={"enabled": "1", "warn": "1", "place": "Kamenice", "back": "pocasi"})
    assert r.url.path == "/pocasi" and weather.warnings_enabled(svc.db)
    weather.fetch(svc.db)
    page = c.get("/pocasi?days=3").text
    assert "Předpověď" in page and "slabý déšť" in page and "drawWeather(3)" in page
    assert "upozornit na bouřku" in page
    assert "Slunce a Měsíc" in page and "Příští úplňky" in page and "východ slunce" in page
    # uložení z Připojení drží varování (formulář je stejný)
    c.post("/connection/weather", data={"enabled": "1", "warn": "1", "place": weather.location(svc.db)["place"],
                                        "back": "connection"})
    assert weather.warnings_enabled(svc.db)
    f = c.get("/api/weather/forecast").json()
    assert f["current"]["temperature_2m"] == 3.5 and len(f["days"]) >= 3
    assert c.get("/api/weather/history?days=2").json()["days"] == 2
    assert c.get("/pocasi?days=999").status_code == 200


def test_radar_map_panel(svc, net):
    """Mapu stahuje až prohlížeč po kliknutí; Hlídač sám nikam nevolá a Leaflet je přibalený."""
    c = TestClient(webapp.create_app(svc))
    c.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    page = c.get("/pocasi").text
    assert "Mapa se ukáže po nastavení obce" in page and "initRadarMap" not in page
    _set_place(svc)
    page = c.get("/pocasi").text
    assert 'initRadarMap(49.37, 15.37, "Kamenice",' in page and 'id="radar-load"' in page
    assert "/static/leaflet.js" in page and "unpkg" not in page and "cdn" not in page.lower()
    assert 'href="#mapa"' in page                           # řádek „Na stránce“ (od 1.25.0 není v menu)
    assert net["urls"] == []                                   # server kvůli mapě nic nestahuje
    js = c.get("/static/app.js").text
    assert "api.rainviewer.com/public/weather-maps.json" in js and "maxNativeZoom: 7" in js
    assert c.get("/static/leaflet.js").status_code == 200 and c.get("/static/leaflet.css").status_code == 200


def test_radar_setri_limit_rainvieweru():
    """RainViewer od 2026: zoom nejvýš 7, 100 požadavků/min. Snímky se stahují postupně a přehrává se
    jen stažené; „zobrazovat vždy“ čeká, až je mapa vidět (grafy stránky mají přednost)."""
    from pathlib import Path
    js = (Path(__file__).parent.parent / "hlidac" / "web" / "static" / "app.js").read_text(encoding="utf-8")
    radar = js[js.index("function initRadarMap"):]
    assert "maxNativeZoom: 7" in radar and "/256/" in radar
    assert "preload" in radar and "nextReady" in radar and "IntersectionObserver" in radar
