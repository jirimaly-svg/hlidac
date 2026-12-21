"""End-to-end: falešný upstream DNS -> DNS senzor -> SQLite -> webové GUI/API."""
import socket
import time

import pytest
from dnslib import A, QTYPE, RR, DNSRecord
from dnslib.server import BaseResolver, DNSServer
from fastapi.testclient import TestClient


def free_port() -> int:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class FakeUpstream(BaseResolver):
    def resolve(self, request, handler):
        reply = request.reply()
        reply.add_answer(RR(request.q.qname, QTYPE.A, rdata=A("203.0.113.7"), ttl=60))
        return reply


@pytest.fixture()
def svc(tmp_path, monkeypatch):
    up_port = free_port()
    dns_port = free_port()
    upstream = DNSServer(FakeUpstream(), address="127.0.0.1", port=up_port)
    upstream.start_thread()
    (tmp_path / "hlidac.toml").write_text(
        f'[dns]\nlisten="127.0.0.1"\nport={dns_port}\nupstream=["127.0.0.1:{up_port}"]\ntimeout=2\n'
        '[alerts]\nlearning_days=0\n', encoding="utf-8")
    from hlidac.__main__ import Services
    s = Services(str(tmp_path))
    s.recorder.start()
    s.dns.start()
    for _ in range(5):          # volný port mohl mezitím obsadit jiný proces (UDP i TCP) - zkusit jiný
        if s.dns.servers:
            break
        s.dns.cfg.dns_port = free_port()
        s.dns.check()
    assert s.dns.servers, s.dns.error
    s.dns_port = s.dns.cfg.dns_port
    yield s
    s.dns.stop()
    s.recorder.stop()
    upstream.stop()


def ask(port, name, qtype="A"):
    q = DNSRecord.question(name, qtype)
    return DNSRecord.parse(q.send("127.0.0.1", port, timeout=3))


def wait_for(svc, n, timeout=5):
    end = time.time() + timeout
    while time.time() < end:
        if svc.recorder.processed >= n and svc.recorder.queue.empty():
            time.sleep(0.2)
            return
        time.sleep(0.1)
    raise AssertionError(f"zpracováno jen {svc.recorder.processed} z {n}")


def test_full_flow(svc):
    assert svc.dns.running, svc.dns.error
    names = ["www.seznam.cz", "log-config.samsungacr.com", "adservice.google.com",
             "www.seznam.cz", "brand-new-domain.example"]
    for n in names:
        r = ask(svc.dns_port, n)
        assert str(r.a.rdata) == "203.0.113.7"   # odpověď prošla beze změny
    wait_for(svc, len(names))

    with svc.db.session() as conn:
        assert conn.execute("SELECT COUNT(*) FROM dns_queries").fetchone()[0] == 5
        dev = conn.execute("SELECT * FROM devices").fetchall()
        assert len(dev) == 1 and dev[0]["is_self"] == 1
        cats = dict(conn.execute("SELECT name, category FROM domains").fetchall())
        assert cats["log-config.samsungacr.com"] == "telemetry"
        assert cats["adservice.google.com"] == "ads"
        # nové domény se už nehlásí jednotlivě (jen škodlivé), ale v denním souhrnu
        assert conn.execute("SELECT COUNT(*) FROM alerts WHERE type='new_domain'").fetchone()[0] == 0
    import time as _t
    from hlidac import domain_digest
    assert domain_digest.digest(svc.db, svc.cfg, _t.time() + 1) == 1
    with svc.db.session() as conn:
        det = conn.execute("SELECT detail FROM alerts WHERE type='new_domain_digest'").fetchone()[0]
        # learning_days=0 -> souhrn obsahuje nové domény; reklama/telemetrie ve výchozím stavu ne
        assert "seznam.cz" in det and "brand-new-domain.example" in det
        assert "samsungacr.com" not in det
        assert det.count("seznam.cz") == 1   # opakovaný dotaz se nepočítá znovu

    from hlidac.web.app import create_app
    client = TestClient(create_app(svc))
    assert client.get("/", follow_redirects=False).headers["location"] == "/setup"
    r = client.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    assert r.status_code == 200 and "Poslední události" in r.text   # nová hlavní stránka
    assert "Provoz sítě" in client.get("/sit").text                 # původní přehled je pod Síť
    for path in ["/", "/sit", "/sit?hours=168", "/connection", "/devices", "/devices/1", "/domains", "/domains?category=privacy",
                 "/alerts", "/alerts?all=1", "/settings"]:
        assert client.get(path).status_code == 200, path
    s = client.get("/api/summary").json()
    assert s["queries"] == 5 and s["privacy_queries"] == 2
    act = client.get("/api/devices/1/activity").json()
    assert act["top_domains"][0]["etld1"] == "seznam.cz"
    tl = client.get("/api/timeline?hours=24").json()
    assert sum(sum(v) for v in tl["series"].values()) == 5
    assert client.get("/api/status").json()["dns"]["running"] is True

    client.post("/logout")
    assert client.get("/api/summary").status_code == 401
    assert client.post("/login", data={"password": "spatne"}).status_code == 401


def test_list_update_and_recategorize(svc):
    from hlidac import lists
    ask(svc.dns_port, "pixel.weird-tracker.example")
    wait_for(svc, 1)
    with svc.db.session() as conn:
        sid = conn.execute("SELECT id FROM list_sources ORDER BY id LIMIT 1").fetchone()[0]
    n, err = lists.update_source(svc.db, sid, fetcher=lambda url: "0.0.0.0 weird-tracker.example\n")
    assert (n, err) == (1, None)
    with svc.db.session() as conn:
        svc.categorizer.load_lists(conn)
    assert lists.recategorize_all(svc.db, svc.categorizer) == 1
    with svc.db.session() as conn:
        cat = conn.execute("SELECT category FROM domains WHERE name='pixel.weird-tracker.example'").fetchone()[0]
    assert cat == "ads"
