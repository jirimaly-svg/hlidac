"""Stránka /stav: stav počítače s Hlídačem (audit 7. 12. 2026, návrh H od poradce)."""
import time

import pytest
from fastapi.testclient import TestClient

from hlidac import sysinfo


@pytest.fixture()
def svc(tmp_path):
    (tmp_path / "hlidac.toml").write_text('[dns]\nport=53531\n', encoding="utf-8")
    from hlidac.__main__ import Services
    sysinfo.clear_cache()
    return Services(str(tmp_path))


def client(svc):
    from hlidac.web.app import create_app
    c = TestClient(create_app(svc))
    c.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    return c


def test_parse_throttled_bits():
    assert sysinfo.parse_throttled("throttled=0x0")["undervoltage_now"] is False
    p = sysinfo.parse_throttled("throttled=0x50005")
    assert p["undervoltage_now"] and p["throttled_now"] and p["undervoltage_past"] and p["throttled_past"]
    assert not p["temp_limit_now"]
    assert sysinfo.parse_throttled("0x10000\n")["undervoltage_past"]
    assert sysinfo.parse_throttled("nesmysl") is None


def test_cteni_bez_raspberry_pi_nespadne(tmp_path, monkeypatch):
    assert sysinfo.temperature(tmp_path / "chybi") is None
    (tmp_path / "temp").write_text("48312\n")
    assert sysinfo.temperature(tmp_path / "temp") == 48.3
    monkeypatch.setattr(sysinfo.shutil, "which", lambda _: None)
    assert sysinfo.throttled(tmp_path / "chybi") is None
    (tmp_path / "thr").write_text("50000")
    assert sysinfo.throttled(tmp_path / "thr")["undervoltage_past"]


def test_odezva_dns_percentily(svc):
    now = int(time.time())
    with svc.db.session() as conn:
        conn.execute("INSERT INTO domains(name, etld1, first_seen, last_seen) VALUES('a.cz','a.cz',?,?)", (now, now))
        dom = conn.execute("SELECT id FROM domains").fetchone()[0]
        for i in range(1, 101):
            conn.execute("INSERT INTO dns_queries(ts, client_ip, domain_id, qtype, rcode, latency_ms) "
                         "VALUES(?,?,?,?,?,?)", (now - 60, "192.168.1.5", dom, "A", "NOERROR", i))
        conn.execute("INSERT INTO dns_queries(ts, client_ip, domain_id, qtype, rcode, latency_ms) "
                     "VALUES(?,?,?,?,?,?)", (now - 3 * 86400, "192.168.1.5", dom, "A", "NOERROR", 9999))
        lat = sysinfo.dns_latency(conn, now - 86400)
        assert lat["count"] == 100 and lat["p50"] == 51 and lat["p95"] == 96
        assert sysinfo.dns_latency(conn, now + 10) == {"count": 0, "p50": None, "p95": None}


def test_upozorneni_podpeti_a_zaloha():
    now = time.time()
    base = {"power": {"undervoltage_now": False, "undervoltage_past": True}, "temp_c": 85.0,
            "disk": {"free": 10 << 30, "free_pct": 50.0}, "dns_latency": {"p95": 20},
            "recorder": {"dropped": 0, "failed": 0}, "backups": {"downloaded": int(now - 2 * 86400)}}
    out = sysinfo.issues(base, now)
    assert any("podpětí" in i for i in out) and any("85.0 °C" in i for i in out)
    assert not any("Záloha" in i for i in out)
    base["backups"]["downloaded"] = int(now - 8 * 86400)
    assert any("Záloha" in i for i in sysinfo.issues(base, now))


def test_stranka_jen_po_prihlaseni_a_bez_tajemstvi(svc):
    from hlidac.web.app import create_app
    anon = TestClient(create_app(svc))
    assert anon.get("/stav", follow_redirects=False).status_code in (303, 307, 401)
    svc.db.set_setting("lte_router_password", "routerheslo-XYZ")
    svc.db.set_setting("telegram_token", "123456:tajny-token")
    c = client(svc)
    r = c.get("/stav")
    assert r.status_code == 200 and "Stav systému" in r.text
    for secret in ("routerheslo-XYZ", "tajny-token", svc.db.get_setting("password_hash") or "x" * 40):
        assert secret not in r.text
    assert 'href="/stav"' in r.text
    assert "nikdy" in r.text      # záloha ještě nebyla stažena


def test_stazeni_zalohy_se_zapise(svc):
    c = client(svc)
    c.post("/settings/backup/now")
    from hlidac import backup
    name = backup.list_backups(svc.cfg.home)[0]["name"]
    assert c.post("/settings/backup/download", data={"name": name, "password": "tajneheslo"}).status_code == 200
    assert int(svc.db.get_setting("backup_downloaded")) >= int(time.time()) - 5
    sysinfo.clear_cache()
    assert sysinfo.collect(svc)["backups"]["downloaded"]
