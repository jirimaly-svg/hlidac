"""Blokování reklam v DNS: blokuje jen kategorie ze seznamů/pravidel, výjimky, ruční kategorie,
pozastavení – a hlavně: jakákoli chyba = dotaz se přepošle beze změny (internet doma jede)."""
import socket
import time

import pytest
from dnslib import A, QTYPE, RR, DNSRecord
from dnslib.server import BaseResolver, DNSServer
from fastapi.testclient import TestClient

from hlidac import blocking
from hlidac.categorize import Match


def free_port() -> int:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class FakeUpstream(BaseResolver):
    def resolve(self, request, handler):
        reply = request.reply()
        if request.q.qtype == QTYPE.A:
            reply.add_answer(RR(request.q.qname, QTYPE.A, rdata=A("203.0.113.7"), ttl=60))
        return reply


@pytest.fixture()
def svc(tmp_path):
    up = free_port()
    srv = DNSServer(FakeUpstream(), address="127.0.0.1", port=up)
    srv.start_thread()
    dns = free_port()
    (tmp_path / "hlidac.toml").write_text(
        f'[dns]\nlisten="127.0.0.1"\nport={dns}\nupstream=["127.0.0.1:{up}"]\ntimeout=2\n[discovery]\nenabled=false\n',
        encoding="utf-8")
    from hlidac.__main__ import Services
    s = Services(str(tmp_path))
    s.categorizer._lists = {"ads.example.com": Match("ads", "list:test"),
                            "telemetry.example.com": Match("telemetry", "list:test"),
                            "evil.example.org": Match("malware", "list:test")}
    s.dns.start()
    s.port = dns
    yield s
    s.dns.stop()
    srv.stop()


def ask(svc, name, qtype="A"):
    for _ in range(20):
        try:
            return DNSRecord.parse(DNSRecord.question(name, qtype).send("127.0.0.1", svc.port, timeout=1))
        except Exception:
            time.sleep(0.2)
    raise AssertionError("DNS neodpovídá")


def enable(svc, cats="ads,tracking,malware", allow=""):
    svc.db.set_setting(blocking.SET_CATEGORIES, cats)
    svc.db.set_setting(blocking.SET_ALLOW, allow)
    svc.blocker.reload(svc.db)


def test_off_by_default_forwards_everything(svc):
    assert not svc.blocker.enabled
    assert str(ask(svc, "ads.example.com").a.rdata) == "203.0.113.7"


def test_blocks_listed_category(svc):
    enable(svc)
    assert str(ask(svc, "ads.example.com").a.rdata) == "0.0.0.0"
    assert str(ask(svc, "ads.example.com", "AAAA").a.rdata) == "::"
    assert ask(svc, "ads.example.com", "TXT").rr == []           # ostatní typy: prázdná odpověď
    assert str(ask(svc, "www.seznam.cz").a.rdata) == "203.0.113.7"
    assert str(ask(svc, "telemetry.example.com").a.rdata) == "203.0.113.7"   # telemetrie nezapnutá


def test_heuristic_never_blocks(svc):
    enable(svc, "ads,tracking,telemetry")
    # „analytics“/„metrics“ v názvu = jen odhad -> neblokovat
    assert str(ask(svc, "analytics.mojefirma.cz").a.rdata) == "203.0.113.7"
    assert str(ask(svc, "metrics.mojefirma.cz").a.rdata) == "203.0.113.7"


def test_allowlist_and_manual_category(svc):
    enable(svc, allow="example.com\n# komentář\n*.evil.example.org")
    assert str(ask(svc, "ads.example.com").a.rdata) == "203.0.113.7"
    assert str(ask(svc, "evil.example.org").a.rdata) == "203.0.113.7"
    enable(svc)
    with svc.db.session() as conn:
        conn.execute("INSERT INTO domains(name, etld1, category, category_source, first_seen, last_seen) "
                     "VALUES('ads.example.com', 'example.com', 'cdn', 'manual', 1, 1)")
        conn.execute("INSERT INTO domains(name, etld1, category, category_source, first_seen, last_seen) "
                     "VALUES('banner.mojefirma.cz', 'mojefirma.cz', 'ads', 'manual', 1, 1)")
    svc.blocker.reload(svc.db)
    assert str(ask(svc, "ads.example.com").a.rdata) == "203.0.113.7"   # ručně „není reklama“
    assert str(ask(svc, "banner.mojefirma.cz").a.rdata) == "0.0.0.0"     # ručně „reklama“


def test_pause(svc):
    enable(svc)
    svc.db.set_setting(blocking.SET_PAUSE, str(time.time() + 600))
    svc.blocker.reload(svc.db)
    assert str(ask(svc, "ads.example.com").a.rdata) == "203.0.113.7"


def test_local_names_never_blocked(svc):
    svc.categorizer._lists["printer.local"] = Match("ads", "list:test")
    enable(svc)
    assert svc.blocker.decide("printer.local") is None


def test_error_in_decision_forwards_unchanged(svc, monkeypatch):
    enable(svc)

    def boom(name):
        raise RuntimeError("rozbité")
    monkeypatch.setattr(svc.blocker, "decide", boom)
    assert str(ask(svc, "ads.example.com").a.rdata) == "203.0.113.7"


def test_broken_settings_mean_off(svc, monkeypatch):
    enable(svc)

    def bad(key):
        raise RuntimeError("databáze zamčená")
    monkeypatch.setattr(svc.db, "get_setting", bad)
    svc.blocker.reload(svc.db)
    assert not svc.blocker.enabled
    assert str(ask(svc, "ads.example.com").a.rdata) == "203.0.113.7"


def test_blocked_query_recorded(svc):
    enable(svc)
    svc.recorder.start()
    try:
        ask(svc, "ads.example.com")
        for _ in range(50):
            with svc.db.session() as conn:
                r = conn.execute("SELECT rcode, latency_ms FROM dns_queries ORDER BY id DESC LIMIT 1").fetchone()
            if r:
                break
            time.sleep(0.1)
        assert r["rcode"] == "BLOCKED" and r["latency_ms"] is None   # do odezvy DNS se nepočítá
    finally:
        svc.recorder.stop()


def test_parse_allow():
    assert blocking.parse_allow("A.cz\n*.b.cz\nbez\nx y.cz\n# c.cz\nd.cz # pozn.\nA.cz") == ["a.cz", "b.cz", "d.cz"]


def test_settings_ui(svc):
    from hlidac.web.app import create_app
    c = TestClient(create_app(svc))
    c.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    assert "Blokování reklam a sledování" in c.get("/blokovani").text     # do 1.20.0 v Nastavení
    r = c.post("/settings/blocking", data={"categories": ["ads", "malware", "nesmysl"], "allow": "a.cz\n"})
    assert "Blokování zapnuto" in r.text and svc.blocker.categories == {"ads", "malware"}
    assert str(ask(svc, "ads.example.com").a.rdata) == "0.0.0.0"
    r = c.post("/settings/blocking/pause", data={"minutes": "30"})
    assert "pozastaveno na 30 min" in r.text.lower() and svc.blocker.paused
    c.post("/settings/blocking/pause", data={"minutes": "0"})
    assert not svc.blocker.paused
    r = c.post("/settings/blocking", data={"allow": ""})
    assert "Blokování vypnuto" in r.text and not svc.blocker.enabled


# ---------------------------------------------------------------- posudek poradce

def test_exact_match_only(svc):
    """Seznamy hosts jsou na přesný název (jako Pi-hole): poddoména se neblokuje."""
    enable(svc)
    assert str(ask(svc, "x.ads.example.com").a.rdata) == "203.0.113.7"


def test_rules_txt_never_blocks(svc):
    """Vestavěná pravidla třídí celé domény výrobců - blokování podle nich by rozbilo aplikace."""
    enable(svc, "ads,tracking,telemetry,malware")
    for name in ("graph.facebook.com", "www.xiaomi.com", "play.googleapis.com", "samsungotn.net"):
        assert svc.blocker.decide(name) is None, name


def test_list_beats_privacy_rule(svc):
    svc.categorizer._lists["doubleclick.net"] = Match("ads", "list:test")
    enable(svc)
    assert svc.blocker.decide("doubleclick.net") == "ads"


def test_builtin_allow(svc):
    for n in ("raw.githubusercontent.com", "api.github.com", "api.telegram.org", "x.ntfy.sh"):
        svc.categorizer._lists[n] = Match("malware", "list:test")
    enable(svc)
    for n in ("raw.githubusercontent.com", "api.github.com", "api.telegram.org", "x.ntfy.sh"):
        assert svc.blocker.decide(n) is None, n


def test_manual_category_always_wins(svc):
    with svc.db.session() as conn:
        conn.execute("INSERT INTO domains(name, etld1, category, category_source, first_seen, last_seen) "
                     "VALUES('ads.example.com', 'example.com', 'telemetry', 'manual', 1, 1)")
    enable(svc, "ads")                     # seznam říká reklama, ručně telemetrie (vypnutá) -> neblokovat
    assert svc.blocker.decide("ads.example.com") is None


def test_expired_pause_blocks_again(svc):
    enable(svc)
    svc.db.set_setting(blocking.SET_PAUSE, str(time.time() - 1))
    svc.blocker.reload(svc.db)
    assert svc.blocker.decide("ads.example.com") == "ads"


def test_https_type_empty_noerror_and_tcp(svc):
    enable(svc)
    r = ask(svc, "ads.example.com", "HTTPS")
    assert r.header.rcode == 0 and r.rr == []
    q = DNSRecord.question("ads.example.com")
    r = DNSRecord.parse(q.send("127.0.0.1", svc.port, tcp=True, timeout=2))
    assert str(r.a.rdata) == "0.0.0.0"


def test_chaos_class_and_two_questions_forwarded(svc):
    enable(svc)
    from dnslib import CLASS, DNSQuestion
    q = DNSRecord.question("ads.example.com")
    q.q.qclass = CLASS.CH
    assert svc.dns.resolver._blocked(q) is None
    q2 = DNSRecord.question("ads.example.com")
    q2.add_question(DNSQuestion("evil.example.org"))
    assert svc.dns.resolver._blocked(q2) is None


def test_blocker_crash_at_start_keeps_hlidac(tmp_path, monkeypatch):
    (tmp_path / "hlidac.toml").write_text('[dns]\nport=53536\n', encoding="utf-8")
    import hlidac.blocking as b

    def boom(*a, **k):
        raise RuntimeError("rozbité blokování")
    monkeypatch.setattr(b.Blocker, "__init__", boom)
    from hlidac.__main__ import Services
    s = Services(str(tmp_path))
    assert s.storage_ok and s.blocker is None and s.dns.resolver.blocker is None


# ---------------------------------------------------------------- nejčastěji blokované domény (1.18.0)

def _blocked(svc, name, n, ips=("192.168.1.5",)):
    with svc.db.session() as conn:
        conn.execute("INSERT OR IGNORE INTO domains(name, etld1, first_seen, last_seen) VALUES(?,?,?,?)",
                     (name, name, int(time.time()), int(time.time())))
        d = conn.execute("SELECT id FROM domains WHERE name=?", (name,)).fetchone()[0]
        for i in range(n):
            conn.execute("INSERT INTO dns_queries(ts, client_ip, domain_id, qtype, rcode, latency_ms) "
                         "VALUES(?,?,?,?,?,NULL)", (int(time.time()) - 60, ips[i % len(ips)], d, "A", "BLOCKED"))


def test_nejcasteji_blokovane_domeny_a_vyjimka_jednim_tlacitkem(svc):
    from hlidac.web.app import create_app
    enable(svc, allow="jiny.cz")
    _blocked(svc, "ads.example.com", 7, ips=("192.168.1.5", "192.168.1.6"))
    _blocked(svc, "evil.example.org", 3)
    c = TestClient(create_app(svc))
    c.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    html = c.get("/blokovani").text                                            # do 1.20.0 v Nastavení
    assert "Nejčastěji blokované domény za 24 h" in html
    assert html.index("ads.example.com") < html.index("evil.example.org")      # seřazeno podle počtu
    r = c.post("/settings/blocking/allow", data={"domain": "ads.example.com"})
    assert "ads.example.com se už nebude blokovat" in r.text
    assert blocking.parse_allow(svc.db.get_setting(blocking.SET_ALLOW)) == ["jiny.cz", "ads.example.com"]
    assert str(ask(svc, "ads.example.com").a.rdata) == "203.0.113.7"             # už se neblokuje
    c.post("/settings/blocking/allow", data={"domain": "ads.example.com"})       # podruhé se nezdvojí
    assert blocking.parse_allow(svc.db.get_setting(blocking.SET_ALLOW)) == ["jiny.cz", "ads.example.com"]
    r = c.post("/settings/blocking/allow", data={"domain": "nesmysl"})
    assert "Neplatný název domény" in r.text
