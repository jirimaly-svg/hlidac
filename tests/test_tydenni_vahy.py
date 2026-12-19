"""Včelí váhy v týdenním souhrnu (1.34.0)."""
import time

import pytest
from fastapi.testclient import TestClient

from hlidac import sensors, summary
from hlidac.__main__ import Services
from hlidac.web import app as webapp

PW = {"password": "tajneheslo", "password2": "tajneheslo"}


@pytest.fixture
def svc(tmp_path):
    return Services(str(tmp_path))


def _vaha(svc, sid_key="ul-1", ted=41.5, pred_tydnem=40.3):
    sensors.ingest_internal(svc.db, sid_key, "Úl 1", {"weight_kg": ted})
    now = int(time.time())
    with svc.db.session() as conn:
        sid = conn.execute("SELECT id FROM sensors WHERE key=?", (sid_key,)).fetchone()[0]
        conn.execute("INSERT INTO sensor_readings(sensor_id, ts, metric, value) VALUES(?,?,?,?)",
                     (sid, now - 7 * 86400 - 600, "weight_kg", pred_tydnem))
        conn.execute("INSERT INTO sensor_notes(sensor_id, ts, text) VALUES(?,?,?)", (sid, now - 3 * 86400, "krmení"))
    return now


def test_tyden_ma_vahy_se_zmenou_a_poznamkou(svc):
    now = _vaha(svc)
    with svc.db.session() as conn:
        w = summary.week(conn, now - 7 * 86400, now + 60)
    assert w["hives"][0]["kg"] == 41.5
    assert w["hives"][0]["delta"] == 1.2
    assert w["hives"][0]["notes"] == ["krmení"]


def test_text_tydne_ukazuje_uly_i_kratce(svc):
    now = _vaha(svc)
    with svc.db.session() as conn:
        w = summary.week(conn, now - 7 * 86400, now + 60)
    dlouhy = summary.text(w)
    assert "Úly za týden:" in dlouhy and "Úl 1 41,5 kg (+1,2 kg) – krmení" in dlouhy
    kratky = summary.text(w, short=True)
    assert "Úly za týden: +1,2 kg" in kratky and "Úl 1" not in kratky


def test_bez_vah_se_text_nemeni(svc):
    now = int(time.time())
    with svc.db.session() as conn:
        w = summary.week(conn, now - 7 * 86400, now)
    assert w["hives"] == [] and "Úly" not in summary.text(w)


def test_chyba_ve_vahach_nezastavi_souhrn(svc, monkeypatch):
    import hlidac.sensors as s

    def spatne(*a, **k):
        raise RuntimeError("x")
    monkeypatch.setattr(s, "hives_day", spatne)
    now = int(time.time())
    with svc.db.session() as conn:
        assert summary.week(conn, now - 7 * 86400, now)["hives"] == []


def test_stranka_souhrnu_ukaze_uly(svc):
    c = TestClient(webapp.create_app(svc))
    c.post("/setup", data=PW)
    _vaha(svc)
    r = c.get("/souhrny")
    assert r.status_code == 200 and "Úly za týden" in r.text and "41,5 kg" in r.text
