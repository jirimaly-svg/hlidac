"""Export hodnot čidla do CSV (1.32.0): pro Excel, jen jedno čidlo, jen vybrané období."""
import time

import pytest
from fastapi.testclient import TestClient

from hlidac import sensors
from hlidac.__main__ import Services
from hlidac.web import app as webapp

PW = {"password": "tajneheslo", "password2": "tajneheslo"}


@pytest.fixture
def svc(tmp_path):
    return Services(str(tmp_path))


@pytest.fixture
def admin(svc):
    c = TestClient(webapp.create_app(svc))
    c.post("/setup", data=PW)
    return c


def _sid(svc, key):
    with svc.db.session() as conn:
        return conn.execute("SELECT id FROM sensors WHERE key=?", (key,)).fetchone()[0]


def test_export_ma_hlavicku_cesky_a_desetinnou_carku(svc):
    sensors.ingest_internal(svc.db, "ul-1", "Úl 1", {"weight_kg": 41.5, "temp_c": 22.25}, battery_v=3.9)
    with svc.db.session() as conn:
        text = sensors.export_csv(conn, _sid(svc, "ul-1"))
    radky = text.strip().split("\r\n")
    assert radky[0].startswith("čas;")
    assert "váha (kg)" in radky[0] and "teplota (°C)" in radky[0]
    assert len(radky) == 2
    assert "41,5" in radky[1] and "22,25" in radky[1]


def test_export_zahodi_stare_hodnoty_a_cizi_cidla(svc):
    sensors.ingest_internal(svc.db, "ul-1", "Úl 1", {"weight_kg": 41.5})
    sensors.ingest_internal(svc.db, "ul-2", "Úl 2", {"weight_kg": 99.0})
    sid = _sid(svc, "ul-1")
    with svc.db.session() as conn:
        conn.execute("INSERT INTO sensor_readings(sensor_id, metric, ts, value) VALUES(?,?,?,?)",
                     (sid, "weight_kg", int(time.time()) - 10 * 86400, 30.0))
        text = sensors.export_csv(conn, sid, hours=48)
        vse = sensors.export_csv(conn, sid, hours=24 * 30)
    # Porovnává se jen sloupec s hodnotou, ne celý text: čas řádku může obsahovat „30“ nebo „99“.
    hodnoty = [r.split(";")[1] for r in text.strip().split("\r\n")[1:]]
    assert hodnoty == ["41,5"]
    assert len(vse.strip().split("\r\n")) == 3


def test_export_prazdneho_cidla_je_jen_hlavicka(svc):
    sensors.ingest_internal(svc.db, "ul-1", "Úl 1", {"weight_kg": 41.5})
    sid = _sid(svc, "ul-1")
    with svc.db.session() as conn:
        conn.execute("DELETE FROM sensor_readings")
        assert sensors.export_csv(conn, sid) == "čas\r\n"


def test_stranka_exportu_je_za_prihlasenim_a_stahuje_soubor(svc, admin):
    sensors.ingest_internal(svc.db, "ul-1", "Úl 1", {"weight_kg": 41.5})
    sid = _sid(svc, "ul-1")
    r = admin.get(f"/cidla/{sid}/export.csv?hours=24")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/csv")
    assert f"cidlo-{sid}.csv" in r.headers["content-disposition"]
    assert r.content.startswith(b"\xef\xbb\xbf")          # BOM, aby Excel poznal UTF-8
    assert "41,5" in r.text
    assert admin.get("/cidla/9999/export.csv").status_code == 404
    assert f"/cidla/{sid}/export.csv" in admin.get("/cidla").text
    cizi = TestClient(webapp.create_app(svc))
    assert cizi.get(f"/cidla/{sid}/export.csv", follow_redirects=False).status_code in (302, 303, 401)
