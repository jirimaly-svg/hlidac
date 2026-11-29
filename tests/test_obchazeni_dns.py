"""Zařízení, která obcházejí DNS Hlídače (vlastní DNS / DoH)."""
import time

import pytest
from fastapi.testclient import TestClient

from hlidac import queries

MB = 1_000_000


@pytest.fixture()
def svc(tmp_path):
    (tmp_path / "hlidac.toml").write_text('[dns]\nport=53530\n', encoding="utf-8")
    from hlidac.__main__ import Services
    return Services(str(tmp_path))


def dev(c, mac, name, is_self=0):
    now = int(time.time())
    return c.execute("INSERT INTO devices(key, mac, ip, name, first_seen, last_seen, known, is_self) "
                     "VALUES(?,?,?,?,?,?,1,?)", (mac, mac, "192.168.1.9", name, now - 86400, now, is_self)).lastrowid


def dns(c, did, n, ts):
    dom = c.execute("INSERT OR IGNORE INTO domains(name, etld1, category, first_seen, last_seen) "
                    "VALUES('a.cz','a.cz','other',?,?)", (ts, ts))
    dom_id = c.execute("SELECT id FROM domains WHERE name='a.cz'").fetchone()[0]
    for i in range(n):
        c.execute("INSERT INTO dns_queries(ts, device_id, client_ip, domain_id, qtype) VALUES(?,?,?,?,'A')",
                  (ts - i, did, "192.168.1.9", dom_id))


def traffic(c, did, mac, b, ts):
    c.execute("INSERT INTO device_traffic(ts, mac, device_id, rx_bytes, tx_bytes, span) VALUES(?,?,?,?,?,300)",
              (ts, mac, did, b // 2, b // 2))


def setup(c, now):
    a = dev(c, "aa:00:00:00:00:01", "notebook")
    b = dev(c, "aa:00:00:00:00:02", "telefon")
    tv = dev(c, "aa:00:00:00:00:03", "televize")
    me = dev(c, "aa:00:00:00:00:04", "hlidac", is_self=1)
    dns(c, a, 80, now - 60)
    dns(c, b, 40, now - 60)
    for d, mac, by in ((a, "aa:00:00:00:00:01", 500 * MB), (tv, "aa:00:00:00:00:03", 900 * MB),
                       (me, "aa:00:00:00:00:04", 900 * MB)):
        traffic(c, d, mac, by, now - 120)
    return a, b, tv


def test_bypass_detected(svc):
    now = int(time.time())
    with svc.db.session() as c:
        a, b, tv = setup(c, now)
        assert queries.dns_bypass(c, now) == {tv: 900 * MB}


def test_no_bypass_when_hlidac_is_not_the_dns(svc):
    now = int(time.time())
    with svc.db.session() as c:
        a = dev(c, "aa:00:00:00:00:01", "notebook")
        tv = dev(c, "aa:00:00:00:00:03", "televize")
        dns(c, a, 300, now - 60)                 # jen jedno zařízení: DNS v routeru ještě není Hlídač
        traffic(c, tv, "aa:00:00:00:00:03", 900 * MB, now - 120)
        assert queries.dns_bypass(c, now) == {}


def test_little_traffic_or_old_queries(svc):
    now = int(time.time())
    with svc.db.session() as c:
        a, b, tv = setup(c, now)
        c.execute("DELETE FROM device_traffic WHERE device_id=?", (tv,))
        traffic(c, tv, "aa:00:00:00:00:03", 5 * MB, now - 120)          # skoro nic nepřeneslo
        assert queries.dns_bypass(c, now) == {}
        traffic(c, tv, "aa:00:00:00:00:03", 900 * MB, now - 3 * 86400)  # staré přenosy se nepočítají
        assert queries.dns_bypass(c, now) == {}


def test_pages_show_bypass(svc):
    now = int(time.time())
    with svc.db.session() as c:
        a, b, tv = setup(c, now)
    cl = TestClient(__import__("hlidac.web.app", fromlist=["create_app"]).create_app(svc))
    cl.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    assert "obchází DNS" in cl.get("/devices").text
    assert "Zařízení obchází DNS Hlídače" in cl.get(f"/devices/{tv}").text
    assert "Zařízení obchází DNS Hlídače" not in cl.get(f"/devices/{a}").text
    assert "1 obchází DNS" in cl.get("/").text
