"""Mapa „Kdy je LTE horší“ (1.35.0): den v týdnu × hodina."""
import time
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from hlidac import queries
from hlidac.__main__ import Services
from hlidac.web import app as webapp

PW = {"password": "tajneheslo", "password2": "tajneheslo"}


@pytest.fixture
def svc(tmp_path):
    return Services(str(tmp_path))


def _mereni(conn, ts, verdikt, lat=40.0):
    conn.execute("INSERT INTO lte_measurements(ts, latency_ms, verdict, source) VALUES(?,?,?,?)",
                 (int(ts), lat, verdikt, "hlidac"))


def _pondeli_20h(offset_tydnu=1):
    """Poslední pondělí (místní čas) ve 20:30, `offset_tydnu` týdnů zpět od posledního."""
    d = datetime.now().replace(hour=20, minute=30, second=0, microsecond=0)
    d = d.fromtimestamp(d.timestamp() - ((d.weekday()) * 86400))
    return d.timestamp() - (offset_tydnu - 1) * 7 * 86400


def test_mrizka_ma_7_dni_24_hodin_a_spravne_zarazeni(svc):
    base = _pondeli_20h()
    if base > time.time():
        base -= 7 * 86400
    with svc.db.session() as conn:
        for i in range(6):
            _mereni(conn, base + i, "POMALÉ" if i < 3 else "OK")
        _mereni(conn, base + 60, "BEZ SÍTĚ")
        h = queries.lte_heatmap(conn)
    assert [g["den"] for g in h["grid"]] == list(queries.DNY)
    assert all(len(g["hodiny"]) == 24 for g in h["grid"])
    bunka = h["grid"][0]["hodiny"][20]
    assert bunka["n"] == 6 and bunka["bad_pct"] == 50.0 and bunka["latency_ms"] == 40
    assert h["total"] == 6                                    # „bez sítě“ se nepočítá
    assert h["horsi"][0]["den"] == "Po" and h["horsi"][0]["hodina"] == 20


def test_malo_mereni_neni_mezi_nejhorsimi_a_stare_se_zahodi(svc):
    base = _pondeli_20h()
    if base > time.time():
        base -= 7 * 86400
    with svc.db.session() as conn:
        _mereni(conn, base, "VÝPADEK")
        _mereni(conn, time.time() - 60 * 86400, "VÝPADEK")
        h = queries.lte_heatmap(conn)
    assert h["total"] == 1 and h["horsi"] == []


def test_prazdna_databaze_a_stranka(svc):
    with svc.db.session() as conn:
        assert queries.lte_heatmap(conn)["total"] == 0
    c = TestClient(webapp.create_app(svc))
    c.post("/setup", data=PW)
    assert "Kdy je LTE horší" not in c.get("/connection").text      # bez měření stránka ukáže jen prázdný stav
    with svc.db.session() as conn:
        for i in range(6):
            _mereni(conn, time.time() - 3600 - i, "OK")
    r = c.get("/connection")
    assert r.status_code == 200 and "Kdy je LTE horší" in r.text and 'class="heat"' in r.text
