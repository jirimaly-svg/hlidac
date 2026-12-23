"""Stránka „Dnes doma“ (dnes.py), limit tří úkolů a nová upozornění na hlavní stránce (1.43.1)."""
import json
import time
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from hlidac import dnes
from hlidac.db import Database


@pytest.fixture
def db(tmp_path):
    d = Database(tmp_path / "h.db")
    d.init()
    return d


def test_dnes_bez_dat_je_prazdne_a_nespadne(db):
    assert dnes.build(db) == []


def test_dnes_venku_a_noc(db):
    now = datetime(2027, 5, 10, 17, 0).timestamp()
    db.set_setting("ecowitt_last", json.dumps({"ts": now - 20, "temp_c": 11.3, "humidity": 70}))
    with db.session() as conn:
        for i, t in enumerate([8, 6, 4, 2, 1, -1, 0, 1, 3], start=1):
            conn.execute("INSERT INTO weather_forecast(ts, temp_c, fetched) VALUES(?,?,?)", (int(now) + i * 3600, t, int(now)))
    lines = {x["label"]: x for x in dnes.build(db, now)}
    assert "11.3 °C" in lines["Venku teď"]["text"]
    assert lines["V noci"]["tone"] == "bad" and "mráz" in lines["V noci"]["text"]


def _client(tmp_path):
    from hlidac.__main__ import Services
    from hlidac.web import app as webapp
    svc = Services(str(tmp_path))
    c = TestClient(webapp.create_app(svc))
    c.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    return svc, c


def test_hlavni_stranka_dnes_doma_a_limit_tri_ukoly(tmp_path):
    svc, c = _client(tmp_path)
    now = int(time.time())
    svc.db.set_setting("ecowitt_last", json.dumps({"ts": now - 5, "temp_c": 4.0}))
    svc.db.set_setting("ecowitt_enabled", "1")
    with svc.db.session() as conn:
        for i in range(5):
            conn.execute("INSERT INTO devices(key, mac, first_seen, last_seen, known, is_self) VALUES(?,?,?,?,0,0)",
                         (f"mac:aa:bb:cc:dd:ee:0{i}", f"aa:bb:cc:dd:ee:0{i}", now, now))
        conn.execute("INSERT INTO alerts(ts, type, severity, title) VALUES(?, 'sensor_silent', 'warn', 'ul-1 nehlásí')", (now,))
        conn.execute("INSERT INTO settings(key, value) VALUES('backup_last', ?)", (str(now - 10 * 86400),))
    page = c.get("/").text
    assert "Čidlo nehlásí" in page and "Záloha je stará" in page
    assert "Další věci k vyřešení" in page            # víc než tři úkoly: zbytek je sbalený


def test_stara_zaloha_nehlasi_kdyz_je_cerstva(tmp_path):
    svc, c = _client(tmp_path)
    with svc.db.session() as conn:
        conn.execute("INSERT INTO settings(key, value) VALUES('backup_last', ?)", (str(int(time.time()) - 3600),))
    assert "Záloha je stará" not in c.get("/").text


def test_vyrazene_polozky_menu_jsou_dostupne_jinak(tmp_path):
    svc, c = _client(tmp_path)
    assert c.get("/porovnani").status_code == 200 and c.get("/zmeny").status_code == 200   # staré adresy fungují
    assert 'href="/porovnani"' in c.get("/connection").text
    assert 'href="/zmeny"' in c.get("/aktualizace").text and 'href="/zmeny"' in c.get("/").text    # číslo verze v hlavičce
    kde = c.get("/kde").text
    assert "/porovnani" in kde and "/zmeny" in kde
