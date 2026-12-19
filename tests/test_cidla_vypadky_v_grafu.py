"""Výpadky proudu jako pruhy v grafech čidel (1.33.0)."""
import time

import pytest
from fastapi.testclient import TestClient

from hlidac import health, sensors
from hlidac.__main__ import Services
from hlidac.web import app as webapp

PW = {"password": "tajneheslo", "password2": "tajneheslo"}


@pytest.fixture
def svc(tmp_path):
    return Services(str(tmp_path))


def _vypadek(svc, od, do):
    with svc.db.session() as conn:
        conn.execute("INSERT INTO power_outages(start_ts, end_ts, related) VALUES(?,?,NULL)", (od, do))


def test_spany_jen_za_zadane_obdobi(svc):
    now = int(time.time())
    _vypadek(svc, now - 30 * 86400, now - 30 * 86400 + 600)
    _vypadek(svc, now - 3600, now - 1800)
    assert health.outage_spans(svc.db, 24 * 7, now=now) == [[now - 3600, now - 1800]]
    assert len(health.outage_spans(svc.db, 24 * 60, now=now)) == 2


def test_chyba_cteni_da_prazdny_seznam(svc, monkeypatch):
    def spatne():
        raise RuntimeError("db")
    monkeypatch.setattr(svc.db, "session", spatne)
    assert health.outage_spans(svc.db) == []


def test_stranka_cidel_preda_vypadky_grafu(svc):
    c = TestClient(webapp.create_app(svc))
    c.post("/setup", data=PW)
    now = int(time.time())
    sensors.ingest_internal(svc.db, "ul-1", "Úl 1", {"weight_kg": 41.5})
    _vypadek(svc, now - 7200, now - 3600)
    r = c.get("/cidla")
    assert r.status_code == 200
    assert f"[[{now - 7200}, {now - 3600}]]" in r.text
