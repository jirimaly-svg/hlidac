"""K1 + V1: DNS běží, i když selže web, konfigurace nebo databáze."""
import socket
import threading
import time

import pytest
from dnslib.server import DNSServer

from tests.test_e2e import FakeUpstream, ask, free_port


def tcp_free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture()
def upstream():
    port = free_port()
    srv = DNSServer(FakeUpstream(), address="127.0.0.1", port=port)
    srv.start_thread()
    yield port
    srv.stop()


def write_toml(tmp_path, dns_port, up_port, web_port=None, extra=""):
    web = f'[web]\nhost="127.0.0.1"\nport={web_port}\n' if web_port else ""
    (tmp_path / "hlidac.toml").write_text(
        f'[dns]\nlisten="127.0.0.1"\nport={dns_port}\nupstream=["127.0.0.1:{up_port}"]\ntimeout=2\n'
        + web + extra, encoding="utf-8")


def answers(port) -> bool:
    return str(ask(port, "www.seznam.cz").a.rdata) == "203.0.113.7"


def test_bad_toml_runs_with_defaults_and_alerts(tmp_path, upstream, monkeypatch):
    dns_port = free_port()
    # vadný TOML: DNS se nastaví přes proměnné prostředí (výchozí hodnoty z kódu by chtěly port 53)
    (tmp_path / "hlidac.toml").write_text("[dns\nlisten = ", encoding="utf-8")
    monkeypatch.setenv("HLIDAC_DNS_LISTEN", "127.0.0.1")
    monkeypatch.setenv("HLIDAC_DNS_PORT", str(dns_port))
    from hlidac.__main__ import Services
    s = Services(str(tmp_path))
    try:
        assert s.cfg.config_error and not s.degraded
        s.dns.start()
        assert s.dns.running, s.dns.error
        with s.db.session() as conn:
            assert conn.execute("SELECT COUNT(*) FROM alerts WHERE type='config_error'").fetchone()[0] == 1
    finally:
        s.dns.stop()


def test_broken_database_keeps_dns(tmp_path, upstream):
    dns_port = free_port()
    write_toml(tmp_path, dns_port, upstream)
    (tmp_path / "hlidac.db").write_bytes(b"tohle neni databaze SQLite" * 100)
    from hlidac.__main__ import Services
    s = Services(str(tmp_path))
    try:
        assert s.degraded and "DatabaseError" in s.startup_error
        s.start()                                     # nesmí spadnout
        assert s.dns.running, s.dns.error
        assert answers(dns_port)                      # domácnost má internet
        assert s.recorder.dropped >= 1 and s.recorder.queue.empty()   # bez DB se dotazy jen přeposílají
    finally:
        s.stop()


def test_dns_starts_before_slow_recategorize(tmp_path, upstream, monkeypatch):
    dns_port = free_port()
    write_toml(tmp_path, dns_port, upstream)
    from hlidac import __main__ as m
    release = threading.Event()
    monkeypatch.setattr(m, "recategorize_all", lambda db, cat: release.wait(10) and 0)
    s = m.Services(str(tmp_path))
    s.db.set_setting("categorizer_version", "stara")
    s._recategorize = True
    t0 = time.time()
    s.start()
    try:
        assert time.time() - t0 < 5                   # start nečeká na překategorizování
        assert s.dns.running and answers(dns_port)
    finally:
        release.set()
        s.stop()


def test_web_port_in_use_keeps_dns_and_retries(tmp_path, upstream, monkeypatch):
    dns_port, web_port = free_port(), tcp_free_port()
    write_toml(tmp_path, dns_port, upstream, web_port)
    blocker = socket.socket()
    blocker.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 0)
    blocker.bind(("127.0.0.1", web_port))
    blocker.listen()
    from hlidac import __main__ as m
    from hlidac.web.app import create_app
    monkeypatch.setattr(m.WebRunner, "RETRY", (0.3,))
    s = m.Services(str(tmp_path))
    s.start()
    web = m.WebRunner(s, create_app(s))
    web.start()
    try:
        end = time.time() + 10
        while not s.web_error and time.time() < end:
            time.sleep(0.1)
        assert s.web_error and "obsazený" in s.web_error
        assert s.dns.running and answers(dns_port)    # obsazený web port DNS neshodí
        blocker.close()                               # port se uvolní -> web naběhne sám
        end = time.time() + 15
        while not web.started and time.time() < end:
            time.sleep(0.1)
        assert web.started
        end = time.time() + 5
        while s.web_error and time.time() < end:
            time.sleep(0.1)
        assert s.web_error is None                    # po naběhnutí webu chyba zmizí
    finally:
        blocker.close()
        web.stop()
        s.stop()


# ------------------------------------------------------------- konfigurace

def test_config_bad_values_fallback_per_key(tmp_path, monkeypatch):
    from hlidac.config import load_config
    monkeypatch.delenv("HLIDAC_DNS_PORT", raising=False)
    cases = {'listen = 53': ("dns_listen", None), 'upstream = "192.168.1.1"': ("dns_upstream", ["192.168.1.1"]),
             'upstream = []': ("dns_upstream", ["192.168.1.1"]),
             'upstream = ["1.2.3.4:abc"]': ("dns_upstream", ["192.168.1.1"]),
             'port = 70000': ("dns_port", 53), 'timeout = 0': ("dns_timeout", 3.0)}
    for line, (attr, expected) in cases.items():
        (tmp_path / "hlidac.toml").write_text(f'[dns]\n{line}\n[web]\nport = 9999\n', encoding="utf-8")
        cfg = load_config(tmp_path)
        assert cfg.config_error, line
        if expected is not None:
            assert getattr(cfg, attr) == expected, line
        else:
            assert isinstance(cfg.dns_listen, str)
        assert cfg.web_port == 9999, line                       # ostatní klíče platí dál


def test_config_invalid_env_and_last_good(tmp_path, monkeypatch):
    from hlidac.config import LAST_GOOD, load_config
    monkeypatch.setenv("HLIDAC_DNS_PORT", "abc")
    (tmp_path / "hlidac.toml").write_text('[dns]\nlisten = "auto"\nupstream = ["10.0.0.1"]\n', encoding="utf-8")
    cfg = load_config(tmp_path)
    assert cfg.dns_port == 53 and "HLIDAC_DNS_PORT" in cfg.config_error
    assert (tmp_path / LAST_GOOD).exists()
    monkeypatch.delenv("HLIDAC_DNS_PORT")
    (tmp_path / "hlidac.toml").write_text("[dns\n", encoding="utf-8")   # překlep
    cfg = load_config(tmp_path)
    assert cfg.dns_upstream == ["10.0.0.1"] and cfg.dns_listen == "auto"
    assert "poslední platná" in cfg.config_error


def test_config_linux_default_listen_auto(tmp_path, monkeypatch):
    from hlidac import config
    monkeypatch.setattr(config.sys, "platform", "linux")
    monkeypatch.delenv("HLIDAC_DNS_LISTEN", raising=False)
    (tmp_path / "hlidac.toml").write_text("[dns\n", encoding="utf-8")   # vadný soubor, žádná platná kopie
    cfg = config.load_config(tmp_path)
    assert cfg.dns_listen == "auto"                              # ne 0.0.0.0 (systemd-resolved drží :53)


# ------------------------------------------------------------- web a data

def test_create_app_failure_serves_degraded_page(tmp_path, upstream):
    from fastapi.testclient import TestClient
    from hlidac.__main__ import Services, degraded_app
    dns_port = free_port()
    write_toml(tmp_path, dns_port, upstream)
    s = Services(str(tmp_path))
    s.web_error = "Webové rozhraní nejde vytvořit: test"
    s.start()
    try:
        r = TestClient(degraded_app(s)).get("/cokoli")
        assert r.status_code == 503 and "omezeném režimu" in r.text
        assert answers(dns_port)
    finally:
        s.stop()


def test_recategorize_in_batches_and_recorder_retries_locked(tmp_path, upstream, monkeypatch):
    import sqlite3
    from hlidac import lists
    from hlidac.__main__ import Services
    write_toml(tmp_path, free_port(), upstream)
    s = Services(str(tmp_path))
    with s.db.session() as conn:
        conn.executemany("INSERT INTO domains(name, etld1, category, first_seen, last_seen) VALUES(?,?,?,?,?)",
                         [(f"d{i}.example", "example", "zastarale", 1, 1) for i in range(1200)])
    monkeypatch.setattr(lists, "RECATEGORIZE_BATCH", 500)
    sessions = []
    real = s.db.session
    monkeypatch.setattr(s.db, "session", lambda: sessions.append(1) or real())
    changed = lists.recategorize_all(s.db, s.categorizer)
    assert changed == 1200 and len(sessions) == 1 + 3           # čtení + 3 dávky zápisu
    assert lists.recategorize_all(s.db, s.categorizer) == 0     # nezměněné řádky se nepřepisují

    calls = []

    def flaky(batch):
        calls.append(len(batch))
        if len(calls) == 1:
            raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(s.recorder, "process", flaky)
    from hlidac.store import QueryEvent
    s.recorder.start()
    s.recorder.submit(QueryEvent(ts=1, client_ip="127.0.0.1", qname="a.example", qtype="A",
                                 rcode="NOERROR", latency_ms=1))
    end = time.time() + 5
    while len(calls) < 2 and time.time() < end:
        time.sleep(0.05)
    s.recorder.stop()
    assert calls == [1, 1]                                      # zamčená DB = jeden opakovaný pokus
