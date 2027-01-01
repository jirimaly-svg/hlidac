"""Čtecí přístup pro Hub: token (hubtoken.py), /api/hub/* a jeho ochrana v auth_guard."""
import logging
import re
import time

import pytest
from fastapi.testclient import TestClient

from hlidac import hubtoken, sensors, store
from hlidac.__main__ import Services
from hlidac.web import app as webapp

PW = {"password": "tajneheslo", "password2": "tajneheslo"}
SMS_TEXT = "Kod z banky 482913"
SMS_CISLO = "+420777123456"


@pytest.fixture
def svc(tmp_path):
    return Services(str(tmp_path))


def _app(svc):
    return webapp.create_app(svc)


@pytest.fixture
def admin(svc):
    c = TestClient(_app(svc))
    c.post("/setup", data=PW)
    return c


def _token(admin):
    r = admin.post("/settings/hub/token", data={"password": "tajneheslo"})
    assert r.status_code == 200
    return re.search(r"hlh_[A-Za-z0-9_-]+", r.text).group(0)


def hub_client(svc, token=None, **kw):
    c = TestClient(_app(svc), **kw)
    if token:
        c.headers["Authorization"] = f"Bearer {token}"
    return c


def _data(svc):
    """SMS (nesmí k Hubu), zařízení s MAC a poznámkou, čidlo, výpadek proudu."""
    now = int(time.time())
    with svc.db.session() as conn:
        did = store.upsert_device(conn, "192.168.1.20", "aa:bb:cc:dd:ee:01", now)
        conn.execute("UPDATE devices SET notes='soukromá poznámka', name='Televize' WHERE id=?", (did,))
        store.add_alert(conn, "sms", "info", f"SMS od {SMS_CISLO}",
                        detail={"sender": SMS_CISLO, "content": SMS_TEXT}, ts=now)
        store.add_alert(conn, "health", "warn", "Raspberry Pi je přehřáté (80 °C)", ts=now)
        conn.execute("INSERT INTO power_outages(start_ts, end_ts, related) VALUES(?,?,?)",
                     (now - 7200, now - 7000, '[{"druh": "lte", "text": "výpadek LTE"}]'))
    sensors.ingest_internal(svc.db, "ul-1", "Úl 1", {"weight_kg": 41.5, "temp_c": 22.0}, battery_v=3.9)
    return did


def test_token_se_vydava_jednou_a_uklada_se_jen_otisk(svc, admin):
    assert not hubtoken.active(svc.db)
    token = _token(admin)
    assert token.startswith("hlh_") and len(token) > 40
    stored = svc.db.get_setting(hubtoken.KEY)
    assert stored and token not in stored and stored == sensors.token_hash(token)
    assert hubtoken.verify(svc.db, token)
    assert not hubtoken.verify(svc.db, token + "x")
    assert not hubtoken.verify(svc.db, "")


def test_token_chce_heslo_a_neni_v_adrese(svc, admin):
    r = admin.post("/settings/hub/token", data={"password": "spatne"}, follow_redirects=False)
    assert r.status_code == 303 and "hlh_" not in r.headers["location"]
    assert not hubtoken.active(svc.db)
    r = admin.post("/settings/hub/token", data={"password": "tajneheslo"}, follow_redirects=False)
    assert r.status_code == 200 and "Location" not in r.headers
    assert r.headers["cache-control"] == "no-store"


def test_platny_token_cte_hub_bez_cookie(svc, admin):
    _data(svc)
    token = _token(admin)
    h = hub_client(svc, token)
    for path in ("/api/hub/status", "/api/hub/snapshot", "/api/hub/devices", "/api/hub/alerts",
                 "/api/hub/sensors", "/api/hub/lte", "/api/hub/traffic", "/api/hub/weather",
                 "/api/hub/power/outages"):
        r = h.get(path)
        assert r.status_code == 200, path
        assert "set-cookie" not in r.headers, path
        assert token not in r.text and sensors.token_hash(token) not in r.text
    assert hubtoken.status(svc.db)["last_used"]


def test_bez_tokenu_spatny_nebo_zruseny_token(svc, admin):
    token = _token(admin)
    assert hub_client(svc).get("/api/hub/status").status_code == 401
    assert hub_client(svc, "hlh_neplatny").get("/api/hub/status").status_code == 401
    assert hub_client(svc, "").get("/api/hub/status").status_code == 401
    admin.post("/settings/hub/revoke", data={"password": "tajneheslo"})
    assert not hubtoken.active(svc.db)
    assert hub_client(svc, token).get("/api/hub/status").status_code == 401
    assert hub_client(svc, "").get("/api/hub/status").status_code == 401      # prázdný hash != prázdný token


def test_token_dovoluje_jen_get_na_api_hub(svc, admin):
    token = _token(admin)
    h = hub_client(svc, token)
    for method in ("post", "put", "delete", "patch"):
        assert getattr(h, method)("/api/hub/status").status_code == 403, method
    assert h.post("/settings/hub/revoke", data={"password": "tajneheslo"}).status_code == 403
    for path in ("/api/sms", "/api/alerts", "/api/devices", "/api/status", "/api/summary", "/api/router/clients",
                 "/api/docs", "/openapi.json", "/settings", "/api/hubx", "/api/hub", "/", "/cidla"):
        r = h.get(path, follow_redirects=False)
        assert r.status_code == 403, path
    assert hubtoken.active(svc.db)


def test_sms_a_soukrome_udaje_se_k_hubu_nedostanou(svc, admin):
    _data(svc)
    token = _token(admin)
    h = hub_client(svc, token)
    texty = "".join(h.get(p).text for p in (
        "/api/hub/snapshot", "/api/hub/alerts", "/api/hub/devices", "/api/hub/sensors", "/api/hub/status"))
    assert SMS_TEXT not in texty and SMS_CISLO not in texty and "482913" not in texty
    assert "aa:bb:cc:dd:ee:01" not in texty and "soukrom" not in texty
    alerts = h.get("/api/hub/alerts").json()
    assert [a["title"] for a in alerts] == ["Raspberry Pi je přehřáté (80 °C)"]
    d = h.get("/api/hub/devices").json()[0]
    assert d["name"] == "Televize" and "mac" not in d and "notes" not in d
    s = h.get("/api/hub/sensors").json()[0]
    assert s["name"] == "Úl 1" and s["values"]["weight_kg"] == 41.5
    assert not {"token_hash", "ip", "alert_state"} & set(s)


def test_chyby_sluzeb_se_nezverejni(svc, admin):
    token = _token(admin)
    svc.lte.last_error = "router 192.168.1.1 heslo=Tajne123 odmitnuto"
    svc.dns.error = "bind: heslo"
    h = hub_client(svc, token)
    r = h.get("/api/hub/status")
    assert "Tajne123" not in r.text and "heslo" not in r.text
    body = r.json()
    assert body["lte"]["ok"] is False and body["lte"]["problem"] == "lte_error"
    assert body["dns"]["ok"] is False


def test_rada_cidla_a_neznama_cidla(svc, admin):
    _data(svc)
    h = hub_client(svc, _token(admin))
    sid = h.get("/api/hub/sensors").json()[0]["id"]
    r = h.get(f"/api/hub/sensors/{sid}/series?hours=48").json()
    assert "weight_kg" in r["series"]
    assert h.get("/api/hub/sensors/9999/series").status_code == 404
    assert h.get("/api/hub/power/outages").json()[0]["related"] == ["výpadek LTE"]


def test_verejna_adresa_token_nema(svc, admin):
    token = _token(admin)
    c = hub_client(svc, token, client=("8.8.8.8", 50000))
    assert c.get("/api/hub/status").status_code == 403
    for ip in ("192.168.1.50", "100.101.102.103", "10.0.0.5", "127.0.0.1"):
        assert hub_client(svc, token, client=(ip, 50000)).get("/api/hub/status").status_code == 200, ip


def test_token_jen_z_zadane_adresy(svc, admin):
    token = _token(admin)
    r = admin.post("/settings/hub/ip", data={"ip": "192.168.1.50"}, follow_redirects=False)
    assert r.status_code == 303
    assert hub_client(svc, token, client=("192.168.1.50", 1)).get("/api/hub/status").status_code == 200
    assert hub_client(svc, token, client=("192.168.1.51", 1)).get("/api/hub/status").status_code == 403
    r = admin.post("/settings/hub/ip", data={"ip": "není adresa"}, follow_redirects=False)
    assert "platn" in r.headers["location"] or "platn" in __import__("urllib.parse").parse.unquote(r.headers["location"])
    assert svc.db.get_setting(hubtoken.KEY_IP) == "192.168.1.50"
    admin.post("/settings/hub/ip", data={"ip": ""})
    assert hub_client(svc, token, client=("192.168.1.51", 1)).get("/api/hub/status").status_code == 200


def test_spatne_tokeny_neblokuji_prihlaseni_do_gui(svc, admin):
    h = hub_client(svc, "hlh_spatny", client=("192.168.1.50", 1))
    kody = [h.get("/api/hub/status").status_code for _ in range(7)]
    assert kody[:5] == [401] * 5 and kody[5:] == [429, 429]
    for i in range(30):                         # i celkový strop (20) se počítá jen pro token
        hub_client(svc, "hlh_spatny", client=(f"192.168.1.{100 + i}", 1)).get("/api/hub/status")
    gui = TestClient(_app(svc), client=("192.168.1.50", 1))
    assert gui.post("/login", data={"password": "tajneheslo"}, follow_redirects=False).status_code == 303
    assert gui.get("/api/summary").status_code == 200


def test_chyba_pri_overeni_je_503_ne_500(svc, admin, monkeypatch):
    token = _token(admin)
    h = hub_client(svc, token)

    def boom(*a, **k):
        raise RuntimeError("databáze je zamčená")
    monkeypatch.setattr(hubtoken, "verify", boom)
    r = h.get("/api/hub/status")
    assert r.status_code == 503 and "zamčen" not in r.text


def test_token_neni_v_logu(svc, admin, caplog):
    token = _token(admin)
    with caplog.at_level(logging.DEBUG):
        hub_client(svc, token).get("/api/hub/status")
        hub_client(svc, token + "x").get("/api/hub/status")
        hub_client(svc, token, client=("8.8.8.8", 1)).get("/api/hub/status")
    assert token not in caplog.text and token[4:] not in caplog.text


def test_prihlaseny_uzivatel_ctou_hub_i_bez_tokenu(svc, admin):
    assert admin.get("/api/hub/status").status_code == 200


def test_bez_hesla_do_gui_se_hub_nedostane_k_nicemu(svc):
    assert TestClient(_app(svc)).get("/api/hub/status", follow_redirects=False).status_code in (303, 401)


def test_snapshot_nese_predpoved_po_dnech_bez_souradnic(svc, admin):
    token = _token(admin)
    svc.db.set_setting("weather_enabled", "1")
    zitra = int(time.time()) + 86400
    with svc.db.session() as conn:
        conn.execute("INSERT INTO weather_forecast (ts, temp_c, precip_mm, gust_kmh, code, fetched) VALUES (?,?,?,?,?,?)",
                     (zitra, -4.0, 1.5, 40.0, 3, int(time.time())))
    w = hub_client(svc, token).get("/api/hub/snapshot").json()["weather"]
    den = w["forecast"][0]
    assert den["tmin"] == -4.0 and den["precip"] == 1.5 and den["gust"] == 40.0
    assert "lat" not in str(w["forecast"])


def test_snapshot_nese_hodiny_vlastni_stanice(svc, admin):
    token = _token(admin)
    ted = int(time.time())
    with svc.db.session() as conn:
        for ts, zdroj in ((ted - 3600, "ecowitt"), (ted - 3600, "open-meteo"), (ted - 80 * 3600, "ecowitt")):
            conn.execute("INSERT INTO weather (ts, source, temp_c, pressure_hpa) VALUES (?,?,?,?)",
                         (ts, zdroj, 1.5, 1012.0))
    hodiny = hub_client(svc, token).get("/api/hub/snapshot").json()["weather"]["station_hours"]
    assert [(h["ts"], h["temp_c"], h["pressure_hpa"]) for h in hodiny] == [(ted - 3600, 1.5, 1012.0)]


def test_pocasi_po_dnech_jen_ze_stanice(svc, admin):
    now = int(time.time())
    with svc.db.session() as conn:
        for ts, source, tlak, teplota in ((now, "ecowitt", 1010.0, 1.0), (now - 1, "ecowitt", 1000.0, -3.0),
                                          (now - 2, "open-meteo", None, 40.0)):
            conn.execute("INSERT INTO weather(ts, source, temp_c, pressure_hpa, gust_kmh) VALUES(?,?,?,?,?)",
                         (ts, source, teplota, tlak, 30.0))
    r = hub_client(svc, _token(admin)).get("/api/hub/weather/daily")
    assert r.status_code == 200
    dny = r.json()
    assert sum(d["hours"] for d in dny) == 2          # Open-Meteo se nepočítá
    assert max(d["temp_max"] for d in dny) == 1.0 and min(d["pressure_min"] for d in dny) == 1000.0
    assert hub_client(svc).get("/api/hub/weather/daily").status_code in (401, 403)
