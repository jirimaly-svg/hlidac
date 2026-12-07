"""Hlubší rozbor počasí a LTE: zpoždění po dešti, námraza, sezóna, přepínání buněk."""
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from hlidac import weather, weather_deep
from hlidac.web import app as webapp
from test_pocasi import DAY, H, T0, _lte, _set_place, net, svc  # noqa: F401


def _w(conn, end, precip=0.0, temp=5.0, hum=80.0, gust=20.0, code=1):
    weather.store(conn, [(end, temp, hum, precip, 0.0, code, 10.0, gust)])


def _ts(y, mo, d, h=0):
    return int(datetime(y, mo, d, h, tzinfo=timezone.utc).timestamp())


def test_lag_after_rain(svc):
    """Prší každý druhý den v 6:00; 1–2 h po dešti je slabší signál, pak zase normální."""
    with svc.db.session() as conn:
        for d in range(12):
            day = T0 - (d + 1) * DAY
            rainy = d % 2 == 0
            for h in range(24):
                end = day + (h + 1) * H
                _w(conn, end, precip=2.0 if rainy and h == 6 else 0.0)
                wet = rainy and h in (7, 8)
                for k in range(6):
                    _lte(conn, day + h * H + k * 600 + 60, snr=8.0 if wet else 15.0)
        r = weather_deep.deep(conn, days=30, now=T0)
    lag = {x["label"]: x for x in r["lag"]["rows"]}
    assert r["lag"]["baseline"]["n"] > 100 and r["lag"]["baseline"]["snr"] == 15.0
    assert lag["1 h po dešti"]["n"] == 36 and lag["1 h po dešti"]["snr_diff"] == -7.0
    assert lag["1 h po dešti"]["verdict"] == "slabsi_signal"
    assert lag["3 h po dešti"]["snr_diff"] == 0.0 and lag["3 h po dešti"]["verdict"] == "bez_vlivu"
    assert lag["7–24 h po dešti"]["verdict"] == "bez_vlivu"


def test_icing(svc):
    with svc.db.session() as conn:
        for d in range(6):
            day = T0 - (d + 1) * DAY
            for h in range(12):
                end = day + (h + 1) * H
                ice = h < 3
                _w(conn, end, temp=-1.0 if ice else (-5.0 if h < 6 else 5.0), hum=95.0 if ice else 70.0)
                for k in range(4):
                    _lte(conn, day + h * H + k * 600, "POMALÉ" if ice and k else "OK")
        r = weather_deep.deep(conn, days=30, now=T0)
    ice, frost = r["icing"]["rows"]
    assert ice["key"] == "namraza" and ice["n"] == 72 and ice["verdict"] == "zhorsuje"
    assert frost["n"] == 72 and frost["bad_pct"] == 0.0 and frost["verdict"] == "bez_vlivu"


def test_season_leaf_effect(svc):
    """V červenci déšť srazí SNR o 6 dB, v lednu o 2 dB -> s listím o 4 dB víc."""
    with svc.db.session() as conn:
        for start, drop in ((_ts(2026, 7, 1), 6.0), (_ts(2026, 1, 5), 2.0)):
            for d in range(8):
                for h in range(10):
                    end = start + d * DAY + (h + 10) * H
                    rain = h % 2 == 0
                    _w(conn, end, precip=1.0 if rain else 0.0)
                    for k in range(4):
                        _lte(conn, end - H + k * 600 + 60, snr=15.0 - (drop if rain else 0.0))
        r = weather_deep.deep(conn, days=400, now=_ts(2026, 8, 15))
    s = r["season"]
    assert [m["name"] for m in s["months"]] == ["leden", "červenec"]
    assert [m["rain_snr_diff"] for m in s["months"]] == [-2.0, -6.0]
    leaf, bare = s["seasons"]
    assert leaf["snr_diff"] == -6.0 and bare["snr_diff"] == -2.0 and leaf["calm_snr"] == 15.0
    assert s["leaf_extra_db"] == -4.0


def test_cell_switches_in_wind(svc):
    with svc.db.session() as conn:
        for d in range(5):
            day = T0 - (d + 1) * DAY
            for h in range(24):
                end = day + (h + 1) * H
                windy = h in (12, 13, 14, 15, 16)
                _w(conn, end, gust=70.0 if windy else 20.0)
                _lte(conn, day + h * H + 60)
                if windy:          # za větru přeskočí na buňku B a zpět
                    for k, key in enumerate(("B", "A")):
                        conn.execute("INSERT INTO lte_cells(first_ts, last_ts, key, info) VALUES(?,?,?, '{}')",
                                     (day + h * H + 600 + k * 900, day + h * H + 600 + k * 900 + 300, key))
        conn.execute("INSERT INTO lte_cells(first_ts, last_ts, key, info) VALUES(?,?, 'A', '{}')",
                     (T0 - 6 * DAY, T0 - 6 * DAY + 60))
        r = weather_deep.deep(conn, days=30, now=T0)
    sw = {x["key"]: x for x in r["switches"]["rows"]}
    assert r["switches"]["supported"] and r["switches"]["events"] == 50
    assert sw["vitr"]["hours"] == 25 and sw["vitr"]["per100"] == 200.0 and sw["vitr"]["verdict"] == "casteji"
    assert sw["klid"]["events"] == 0 and sw["dest"]["verdict"] == "malo_dat"


def test_no_data_and_no_cells(svc):
    with svc.db.session() as conn:
        r = weather_deep.deep(conn, now=T0)
    assert r["switches"]["supported"] is False
    assert all(x["verdict"] == "malo_dat" for x in r["lag"]["rows"] + r["icing"]["rows"] + r["season"]["seasons"])
    assert r["season"]["leaf_extra_db"] is None and r["season"]["months"] == []


def test_cache_and_web(svc, net):
    c = TestClient(webapp.create_app(svc))
    c.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    assert "Hlubší rozbor" not in c.get("/pocasi").text          # bez zapnutého počasí ne
    _set_place(svc)
    svc.db.set_setting("weather_enabled", "1")
    a = weather_deep.deep_cached(svc.db, now=T0)
    with svc.db.session() as conn:
        _w(conn, T0 - H)
        _lte(conn, T0 - H - 60)
    assert weather_deep.deep_cached(svc.db, now=T0 + 60)["matched"] == a["matched"] == 0   # z cache
    assert weather_deep.deep_cached(svc.db, now=T0 + 60, force=True)["matched"] == 1
    page = c.get("/pocasi").text
    assert "Hlubší rozbor" in page and "Zpoždění po dešti" in page and "Přepínání buněk" in page
    assert "1 h po dešti" in page and "zatím málo dat" in page
    assert "prepocitat=1" in page and c.get("/pocasi?prepocitat=1").status_code == 200
    assert set(c.get("/api/weather/deep").json()) >= {"lag", "icing", "season", "switches", "computed"}


def test_maintenance_precomputes(svc, net):
    _set_place(svc)
    svc.db.set_setting("weather_enabled", "1")
    assert svc.db.get_setting("weather_deep") is None
    weather.hourly_update(svc.db, T0)
    import json
    assert json.loads(svc.db.get_setting("weather_deep"))["computed"] == T0


def _local(hour):
    """Unixový čas v místní hodině ``hour`` (údržba rozhoduje podle místního času)."""
    import time
    lt = time.localtime(T0)
    return int(time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, hour, 0, 0, 0, 0, -1)))


def test_rozbor_jen_jednou_denne_v_noci(svc, net):
    """Rozbor za rok stojí sekundy CPU ve stejném procesu jako DNS - ne každou hodinu."""
    import json
    _set_place(svc)
    svc.db.set_setting("weather_enabled", "1")
    t = _local(14)
    assert weather_deep.deep_due(svc.db, t)                                  # chybí -> hned
    weather_deep.deep_cached(svc.db, now=t, force=True)
    assert not weather_deep.deep_due(svc.db, t + 3600)                       # odpoledne znovu ne
    assert not weather_deep.deep_due(svc.db, t + 10 * 3600)                  # 0:00 - ještě není noc
    assert weather_deep.deep_due(svc.db, t + 13 * 3600)                      # 3:00 další den
    assert not weather_deep.deep_due(svc.db, t + 13 * 3600 - 3 * 3600)       # 0:00 ne
    weather_deep.deep_cached(svc.db, now=t + 13 * 3600, force=True)
    assert not weather_deep.deep_due(svc.db, t + 14 * 3600)                  # tutéž noc jen jednou
    assert weather_deep.deep_due(svc.db, t + 13 * 3600 + weather_deep.DEEP_MAX_AGE)   # PC v noci neběželo
    # hodinová údržba bez nového rozboru, když není čas
    weather.hourly_update(svc.db, t + 15 * 3600)
    assert json.loads(svc.db.get_setting("weather_deep"))["computed"] == t + 13 * 3600
    # stránka bere výsledek z cache celý den (nepočítá v požadavku)
    assert weather_deep.deep_cached(svc.db, now=t + 13 * 3600 + 20 * 3600)["computed"] == t + 13 * 3600


def test_mereni_v_rozboru_jako_slovnik():
    m = weather._M((T0, "OK", -95.0, 12.5, 40.0, 7, 12, "2026-05-28"), T0 + H, {"temp_c": 5}, None, "2026-05-28")
    assert m["snr"] == 12.5 and m["bad"] is False and m.get("path") is None and m["w"]["temp_c"] == 5
    assert not hasattr(m, "__dict__")                                   # __slots__: žádný dict na měření
