"""DNS jako nezávislé jádro: chyba čehokoli jiného (konfigurace, databáze, web) nesmí
zastavit přeposílání DNS - jinak je celá domácnost bez internetu (posudek K1, V1)."""
import os
import signal
import socket
import subprocess
import sys
import time

import pytest
from dnslib import A, QTYPE, RR, DNSRecord
from dnslib.server import BaseResolver, DNSServer
from fastapi.testclient import TestClient

from hlidac.config import LAST_GOOD, load_config


def free_port(kind=socket.SOCK_DGRAM) -> int:
    s = socket.socket(socket.AF_INET, kind)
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
def upstream():
    port = free_port()
    srv = DNSServer(FakeUpstream(), address="127.0.0.1", port=port)
    srv.start_thread()
    yield port
    srv.stop()


def write_toml(home, dns_port, up_port, web_port=None, extra=""):
    web = f"[web]\nhost=\"127.0.0.1\"\nport={web_port}\n" if web_port else ""
    (home / "hlidac.toml").write_text(
        f'[dns]\nlisten="127.0.0.1"\nport={dns_port}\nupstream=["127.0.0.1:{up_port}"]\ntimeout=2\n'
        f'{web}[discovery]\nenabled=false\n{extra}', encoding="utf-8")


def answers(port, name="www.seznam.cz", tries=20) -> bool:
    for _ in range(tries):
        try:
            r = DNSRecord.parse(DNSRecord.question(name).send("127.0.0.1", port, timeout=1))
            return str(r.a.rdata) == "203.0.113.7"
        except Exception:
            time.sleep(0.25)
    return False


# ------------------------------------------------------------------ konfigurace

def test_broken_toml_uses_last_good(tmp_path):
    (tmp_path / "hlidac.toml").write_text('[dns]\nport = 5353\nupstream = ["10.0.0.1"]\n', encoding="utf-8")
    assert load_config(tmp_path).dns_port == 5353
    assert (tmp_path / LAST_GOOD).exists()
    (tmp_path / "hlidac.toml").write_text('[dns]\nport = 53x\n', encoding="utf-8")   # překlep
    cfg = load_config(tmp_path)
    assert cfg.dns_port == 5353 and cfg.dns_upstream == ["10.0.0.1"]
    assert cfg.errors and "poslední funkční" in " ".join(cfg.errors)
    # poslední funkční verze se vadným souborem nepřepíše
    assert "5353" in (tmp_path / LAST_GOOD).read_text(encoding="utf-8")


def test_broken_toml_without_backup_uses_defaults(tmp_path):
    (tmp_path / "hlidac.toml").write_text("[dns\nport = 53\n", encoding="utf-8")
    cfg = load_config(tmp_path)
    assert cfg.dns_port == 53 and cfg.errors
    if sys.platform.startswith("linux"):
        assert cfg.dns_listen == "auto"   # 0.0.0.0 by narazilo na systemd-resolved


def test_bad_values_fall_back_one_by_one(tmp_path):
    (tmp_path / "hlidac.toml").write_text(
        '[dns]\nport = "abc"\ntimeout = -1\nupstream = []\nlisten = "127.0.0.1"\n'
        '[web]\nport = 99999\n[retention]\nraw_days = "x"\n', encoding="utf-8")
    cfg = load_config(tmp_path)
    assert (cfg.dns_port, cfg.dns_timeout, cfg.dns_upstream) == (53, 3.0, ["192.168.1.1"])
    assert cfg.web_port == 8080 and cfg.retention_days == 30
    assert cfg.dns_listen == "127.0.0.1"          # dobré hodnoty zůstanou
    assert len(cfg.errors) == 5


def test_config_error_shown_in_gui(tmp_path):
    (tmp_path / "hlidac.toml").write_text('[dns]\nport = "abc"\n', encoding="utf-8")
    from hlidac.__main__ import Services
    from hlidac.web import app as webapp
    c = TestClient(webapp.create_app(Services(str(tmp_path))))
    c.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    page = c.get("/").text
    assert "Chyba v konfiguraci" in page and "dns.port" in page


# ------------------------------------------------------------------ databáze

def test_broken_database_dns_keeps_forwarding(tmp_path, upstream):
    dns_port = free_port()
    write_toml(tmp_path, dns_port, upstream)
    (tmp_path / "hlidac.db").write_bytes(b"tohle neni sqlite databaze" * 100)
    from hlidac.__main__ import Services
    svc = Services(str(tmp_path), early_dns=True)
    try:
        assert svc.storage_error and not svc.storage_ok
        svc.start()                                   # nouzový režim nesmí spadnout
        assert svc.dns.running, svc.dns.error
        assert answers(dns_port)
        from hlidac.webserver import emergency_app
        r = TestClient(emergency_app(svc)).get("/")
        assert r.status_code == 503 and "nouzovém režimu" in r.text
        assert "sqlite" not in r.text.lower()         # podrobnosti chyby jen do logu
    finally:
        svc.stop()


def test_early_dns_answers_before_storage_is_ready(tmp_path, upstream, monkeypatch):
    """DNS odpovídá už během pomalé inicializace (velké seznamy, překategorizace)."""
    dns_port = free_port()
    write_toml(tmp_path, dns_port, upstream)
    from hlidac import __main__ as main_mod
    seen = {}

    def slow_seed(db):
        seen["answered"] = answers(dns_port, tries=8)
    monkeypatch.setattr(main_mod, "seed_sources", slow_seed)
    svc = main_mod.Services(str(tmp_path), early_dns=True)
    try:
        assert seen["answered"]
        assert svc.storage_ok
    finally:
        svc.stop()


# ------------------------------------------------------------------ web

def test_busy_web_port_does_not_stop_dns(tmp_path, upstream):
    dns_port = free_port()
    blocker = socket.socket()
    blocker.bind(("127.0.0.1", 0))
    blocker.listen()
    web_port = blocker.getsockname()[1]
    write_toml(tmp_path, dns_port, upstream, web_port)
    from hlidac.__main__ import Services
    from hlidac.webserver import WebServer
    svc = Services(str(tmp_path), early_dns=True)
    web = WebServer(svc)
    web.FIRST_RETRY = 0.3
    svc.start()
    web.start()
    try:
        end = time.time() + 10
        while time.time() < end and not web.restarts:
            time.sleep(0.1)
        assert web.restarts >= 1 and web.error and "DNS běží dál" in web.error
        assert svc.dns.running and answers(dns_port)
        blocker.close()                               # port se uvolní -> web naběhne sám
        end = time.time() + 15
        while time.time() < end and not web.started:
            time.sleep(0.1)
        assert web.started and web.error is None
    finally:
        blocker.close()
        web.stop()
        svc.stop()


@pytest.mark.skipif(os.name != "posix", reason="SIGTERM a proces služby jako na Linuxu")
def test_service_process_survives_busy_web_port(tmp_path, upstream):
    """Přesně scénář z posudku: obsazený web port dřív ukončil celý proces i s DNS."""
    dns_port = free_port()
    blocker = socket.socket()
    blocker.bind(("127.0.0.1", 0))
    blocker.listen()
    web_port = blocker.getsockname()[1]
    write_toml(tmp_path, dns_port, upstream, web_port)
    env = dict(os.environ, HLIDAC_DISCOVERY="0")
    p = subprocess.Popen([sys.executable, "-m", "hlidac", "--home", str(tmp_path)], env=env,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        assert answers(dns_port, tries=40)
        time.sleep(3)                                  # dřív tu proces skončil s kódem 3
        assert p.poll() is None
        assert answers(dns_port)
        p.send_signal(signal.SIGTERM)
        assert p.wait(timeout=15) == 0
    finally:
        blocker.close()
        if p.poll() is None:
            p.kill()
