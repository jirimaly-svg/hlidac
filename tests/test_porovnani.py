"""Stránka LTE, nebo Starlink?: výpočet z měření a zobrazení."""
import pytest
from fastapi.testclient import TestClient

from hlidac import porovnani

NOW = 1_800_000_000


@pytest.fixture()
def svc(tmp_path):
    (tmp_path / "hlidac.toml").write_text('[dns]\nport=53537\n', encoding="utf-8")
    from hlidac.__main__ import Services
    return Services(str(tmp_path))


def _fill(svc, days=20, down=8.8, loss=2.0, outages=11):
    with svc.db.session() as conn:
        ts0 = NOW - days * 86400
        for i in range(days * 24):
            ts = ts0 + i * 3600
            conn.execute("INSERT INTO lte_measurements(ts, latency_ms, loss_pct, download_mbps, snr, rsrp, verdict, source)"
                         " VALUES(?,?,?,?,?,?,?, 'hlidac')", (ts, 46, loss if i % 10 == 0 else 0, down, 4.8, -92, "OK"))
        for k in range(outages):
            base = ts0 + k * 86400 + 1800
            for j in range(2):
                conn.execute("INSERT INTO lte_measurements(ts, verdict, source) VALUES(?, 'VÝPADEK', 'hlidac')",
                             (base + j * 60,))


def test_slow_lte_points_to_starlink(svc):
    _fill(svc)
    with svc.db.session() as conn:
        c = porovnani.compare(conn, lte_price=500, now=NOW)
    l = c["lte"]
    assert l["down"] == 8.8 and l["latency"] == 46
    assert round(l["h100"]) == 25 and c["sl_h100"] < 2
    assert abs(l["outages_month"] - 11 * 30 / c["days"]) <= 1
    assert any("100 GB" in r for r in c["reasons"])
    assert any("stojí navíc 245 Kč" in r for r in c["pro_lte"])
    assert any("anténa" in h for h in c["hints"])
    assert c["verdict"] in ("zalezi", "starlink") and not c["preliminary"]


def test_fast_reliable_lte_stays(svc):
    _fill(svc, down=60, loss=0, outages=0)
    with svc.db.session() as conn:
        c = porovnani.compare(conn, lte_price=500, now=NOW)
    assert c["verdict"] == "lte" and not c["reasons"]


def test_little_data_is_preliminary(svc):
    _fill(svc, days=5)
    with svc.db.session() as conn:
        assert porovnani.compare(conn, now=NOW)["preliminary"] is True


def test_no_data(svc):
    with svc.db.session() as conn:
        assert porovnani.compare(conn, now=NOW)["verdict"] is None


def test_hours_for():
    assert porovnani.hours_for(100, None) is None
    assert round(porovnani.hours_for(100, 100), 2) == 2.22


def test_page(svc):
    from hlidac.web.app import create_app
    _fill(svc)
    c = TestClient(create_app(svc))
    c.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    r = c.get("/porovnani")
    assert r.status_code == 200 and "LTE, nebo Starlink?" in r.text and "zadej níže" in r.text
    r = c.post("/porovnani", data={"lte_price": "500 Kč", "sl_price": "745"})
    assert "Ceny uloženy" in r.text and "500 Kč" in r.text
    c.post("/porovnani", data={"lte_price": "nesmysl", "sl_price": "-5"})
    assert svc.db.get_setting(porovnani.SET_LTE_PRICE) == "" and svc.db.get_setting(porovnani.SET_SL_PRICE) == ""
    assert c.get("/porovnani").status_code == 200
