"""Vysílač LTE na mapě a srážky na trase k němu (weather_path.tower, fetch_path, podmínka dest_trasa)."""
import io
import json
import urllib.error
import urllib.parse

import pytest
from fastapi.testclient import TestClient

from hlidac import weather, weather_path
from hlidac.web import app as webapp
from test_pocasi import DAY, H, T0, Resp, _lte, _set_place, _wx, forecast_json, svc  # noqa: F401


@pytest.fixture
def net(monkeypatch):
    """Open-Meteo: jedno místo -> objekt, víc míst (čárky v latitude) -> seznam objektů."""
    seen = {"urls": [], "fail_path": None, "path_rain": 0.0}

    def fake(req, timeout):
        seen["urls"].append(req.full_url)
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(req.full_url).query)
        lats = q["latitude"][0].split(",")
        if len(lats) > 1 or "current" not in q:            # požadavek na trasu
            if seen["fail_path"]:
                raise seen["fail_path"]
            body = [forecast_json(T0 - 2 * DAY, 3 * 24, precip=seen["path_rain"] * (i + 1)) for i in range(len(lats))]
            if len(lats) == 1:
                body = body[0]
        else:
            body = forecast_json(T0 - 2 * DAY, 3 * 24)
        return Resp(json.dumps(body).encode())
    monkeypatch.setattr(weather.urllib.request, "urlopen", fake)
    return seen


def test_parse_coords():
    assert weather_path.parse_coords("49.3712, 15.3998") == (49.3712, 15.3998)
    assert weather_path.parse_coords("49,3712 15,3998") == (49.3712, 15.3998)
    assert weather_path.parse_coords("49.3712N, 15.3998E") == (49.3712, 15.3998)
    assert weather_path.parse_coords("49.37° 15.40°") == (49.37, 15.40)
    for bad in ("", "49.37", "1 2 3", "95, 15"):
        with pytest.raises(ValueError):
            weather_path.parse_coords(bad)


def test_set_tower_checks_and_geometry(svc):
    with pytest.raises(ValueError, match="obec"):
        weather_path.set_tower(svc.db, 49.4, 15.4)
    _set_place(svc, 49.37, 15.37)
    with pytest.raises(ValueError, match="moc"):
        weather_path.set_tower(svc.db, 50.37, 15.37)              # 111 km
    tw = weather_path.set_tower(svc.db, 49.40123, 15.32956, "  Kopec  ")
    assert (tw["lat"], tw["lon"], tw["name"]) == (49.401, 15.33, "Kopec")
    assert tw["km"] == pytest.approx(4.5, abs=0.2) and tw["dir"] == "SZ"
    assert weather_path.compass(0) == "S" and weather_path.compass(90) == "V" and weather_path.compass(350) == "S"
    pts = weather_path.path_points(weather.location(svc.db), tw)
    assert len(pts) == len(set(pts)) and pts[-1] == (49.40, 15.33) and (49.37, 15.37) not in pts
    weather_path.clear_tower(svc.db)
    assert weather_path.tower(svc.db) is None


def test_fetch_path_backfill_and_errors(svc, net):
    _set_place(svc, 49.37, 15.37)
    svc.db.set_setting("weather_enabled", "1")
    weather.fetch(svc.db, T0)
    assert len(net["urls"]) == 1                             # bez vysílače žádný požadavek na trasu
    weather_path.set_tower(svc.db, 49.46, 15.28)
    net["path_rain"] = 1.0
    weather.fetch(svc.db, T0 + H)
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(net["urls"][-1]).query)
    assert q["latitude"] == ["49.40,49.43,49.46"] and q["past_days"] == ["92"]
    st = weather_path.path_status(svc.db)
    assert st["hours"] == 2 * 24 + 2 and st["error"] == ""   # hodiny do T0 + H
    with svc.db.session() as conn:
        r = conn.execute("SELECT * FROM weather_path WHERE ts=?", (T0,)).fetchone()
    assert (r["precip_max"], r["precip_mean"], r["points"]) == (3.0, 2.0, 3)
    # chyba na trase: hlavní počasí se stáhne, chyba trasy zvlášť
    net["fail_path"] = urllib.error.URLError("x")
    assert weather.fetch(svc.db, T0 + 2 * H) > 0
    assert weather.status(svc.db)["error"] == "" and "internetu" in weather_path.path_status(svc.db)["error"]
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(net["urls"][-1]).query)
    assert q["past_days"] == ["2"]                           # zpětná data trasy už má
    # nový vysílač = stará data trasy pryč a znovu zpětně
    weather_path.set_tower(svc.db, 49.30, 15.45)
    assert weather_path.path_status(svc.db)["hours"] == 0
    assert svc.db.get_setting("weather_path_backfilled") == "0"


def test_rain_only_on_path(svc):
    """Doma sucho, k vysílači prší: vlastní podmínka a nezapočítá se do klidného počasí."""
    with svc.db.session() as conn:
        for d in range(6):
            day = T0 - (d + 1) * DAY
            for h in range(12):
                end = day + (h + 1) * H
                _wx(conn, end)                                 # doma vždy sucho a klid
                rain = h % 3 == 0
                conn.execute("INSERT INTO weather_path(ts, precip_max, precip_mean, gust_max, points) "
                             "VALUES(?,?,?,?,3)", (end, 2.5 if rain else 0.0, 1.0 if rain else 0.0, 20.0))
                for k in range(4):
                    _lte(conn, day + h * H + k * 600 + 60, "POMALÉ" if rain and k else "OK",
                         snr=9.0 if rain else 15.0)
        r = weather.lte_effect(conn, days=30, now=T0)
    row = next(x for x in r["rows"] if x["key"] == "dest_trasa")
    assert row["n"] == 6 * 4 * 4 and r["baseline"]["n"] == 6 * 8 * 4
    assert r["baseline"]["bad_pct"] == 0.0 and row["bad_pct"] == 75.0
    assert row["snr_diff"] == -6.0 and row["verdict"] == "zhorsuje" and r["path_hours"] == 72


def test_web_tower(svc, net):
    c = TestClient(webapp.create_app(svc))
    c.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    r = c.post("/pocasi/vysilac", data={"coords": "49.40, 15.33"})
    assert "Nejdřív nastav obec" in r.text
    _set_place(svc, 49.37, 15.37)
    page = c.get("/pocasi").text
    assert "Vysílač LTE:" in page and "nezadaný" in page and "null," in page
    assert "Déšť jen na trase" not in page
    r = c.post("/pocasi/vysilac", data={"coords": "49.40, 15.33", "name": "Kopec"})
    assert "Vysílač uložen: 4,4 km směrem SZ" in r.text
    assert '"name": "Kopec"' in r.text and "49.400, 15.330" in r.text and '"dir": "SZ"' in r.text
    r = c.post("/pocasi/vysilac", data={"coords": "nesmysl"})
    assert "Zadej dvě čísla" in r.text and weather_path.tower(svc.db)["name"] == "Kopec"
    r = c.post("/pocasi/vysilac", data={"action": "clear"})
    assert "smazána" in r.text and weather_path.tower(svc.db) is None
    assert net["urls"] == []                                  # vypnuté počasí: nic se nestahuje
