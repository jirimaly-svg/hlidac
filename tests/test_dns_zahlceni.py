"""Ochrana DNS před zahlcením (posudek V2): jedno zařízení v LAN s mnoha nečinnými TCP
spojeními dřív vyčerpalo deskriptory a celá domácnost dostávala SERVFAIL."""
import os
import socket
import struct
import subprocess
import sys
import textwrap
import threading
import time

import pytest
from dnslib import A, QTYPE, RR, DNSRecord
from dnslib.server import BaseResolver, DNSServer

from hlidac.config import Config
from hlidac.dns_sensor import DNSSensor, _Limits


def free_port(kind=None) -> int:
    """Port volný pro UDP i TCP (DNS senzor otevírá oba)."""
    for _ in range(50):
        u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        u.bind(("127.0.0.1", 0))
        p = u.getsockname()[1]
        t = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            t.bind(("127.0.0.1", p))
            return p
        except OSError:
            continue
        finally:
            u.close()
            t.close()
    raise RuntimeError("žádný volný port")


class FakeUpstream(BaseResolver):
    delay = 0.0

    def resolve(self, request, handler):
        time.sleep(self.delay)
        reply = request.reply()
        reply.add_answer(RR(request.q.qname, QTYPE.A, rdata=A("203.0.113.7"), ttl=60))
        return reply


@pytest.fixture()
def upstream():
    res = FakeUpstream()
    port = free_port()
    udp = DNSServer(res, address="127.0.0.1", port=port)
    tcp = DNSServer(res, address="127.0.0.1", port=port, tcp=True)
    udp.start_thread()
    tcp.start_thread()
    yield port, res
    udp.stop()
    tcp.stop()


class NullRecorder:
    def submit(self, ev):
        pass


@pytest.fixture()
def sensor(upstream, tmp_path):
    cfg = Config(home=tmp_path)
    cfg.dns_listen, cfg.dns_port = "127.0.0.1", free_port()
    cfg.dns_upstream, cfg.dns_timeout = [f"127.0.0.1:{upstream[0]}"], 2.0
    s = DNSSensor(cfg, NullRecorder())
    s.start()
    yield s
    s.stop()


def udp_ok(port, name="www.seznam.cz", timeout=2) -> bool:
    try:
        r = DNSRecord.parse(DNSRecord.question(name).send("127.0.0.1", port, timeout=timeout))
        return str(r.a.rdata) == "203.0.113.7"
    except Exception:
        return False


def tcp_ok(port, name="www.seznam.cz") -> bool:
    try:
        r = DNSRecord.parse(DNSRecord.question(name).send("127.0.0.1", port, tcp=True, timeout=3))
        return str(r.a.rdata) == "203.0.113.7"
    except Exception:
        return False


def idle_tcp(port, n):
    socks = []
    for _ in range(n):
        s = socket.create_connection(("127.0.0.1", port), timeout=2)
        socks.append(s)
    return socks


def test_idle_tcp_connection_is_closed(sensor, monkeypatch):
    s = socket.create_connection(("127.0.0.1", sensor.cfg.dns_port), timeout=_Limits.TCP_IDLE + 5)
    t0 = time.time()
    assert s.recv(10) == b""                         # server spojení sám zavřel
    assert time.time() - t0 < _Limits.TCP_IDLE + 3
    s.close()


def test_many_idle_tcp_do_not_block_udp_or_others(sensor):
    socks = idle_tcp(sensor.cfg.dns_port, 300)       # mnohem víc než strop
    try:
        assert udp_ok(sensor.cfg.dns_port)
        assert sensor.limits.rejected > 0
        assert len(sensor.limits.tcp_by_client) <= 1 and sum(sensor.limits.tcp_by_client.values()) <= _Limits.TCP_PER_CLIENT
    finally:
        for s in socks:
            s.close()
    end = time.time() + _Limits.TCP_IDLE + 5
    while time.time() < end and not tcp_ok(sensor.cfg.dns_port):
        time.sleep(0.5)
    assert tcp_ok(sensor.cfg.dns_port)               # po uvolnění TCP zase funguje


def test_tcp_query_still_works(sensor):
    assert tcp_ok(sensor.cfg.dns_port)
    # spojení s neúplnou zprávou (jen délka) nezasekne server
    s = socket.create_connection(("127.0.0.1", sensor.cfg.dns_port), timeout=10)
    s.sendall(struct.pack("!H", 100) + b"\x00" * 10)
    assert s.recv(10) == b""
    s.close()
    assert tcp_ok(sensor.cfg.dns_port)


def test_udp_overload_is_bounded(sensor, upstream, monkeypatch):
    """Upstream visí: souběžných UDP dotazů je nejvýš UDP_MAX, zbytek se zahodí (klient zopakuje)."""
    upstream[1].delay = 1.0
    sensor.limits.max["udp"] = 3
    results = []
    th = [threading.Thread(target=lambda i=i: results.append(udp_ok(sensor.cfg.dns_port, f"d{i}.cz", 3)))
          for i in range(10)]
    for t in th:
        t.start()
    for t in th:
        t.join()
    assert sum(results) >= 3 and sensor.limits.rejected >= 1
    upstream[1].delay = 0.0
    assert udp_ok(sensor.cfg.dns_port)


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="RLIMIT_NOFILE jako u služby systemd")
def test_fd_exhaustion_attack_from_review(upstream, tmp_path):
    """Přesně pokus z posudku: služba s limitem 256 souborů + 400 nečinných TCP spojení.
    Dřív: SERVFAIL pro všechny. Teď: UDP dál odpovídá."""
    port = free_port()
    script = textwrap.dedent(f"""
        import resource, time
        resource.setrlimit(resource.RLIMIT_NOFILE, (256, 256))
        from pathlib import Path
        from hlidac.config import Config
        from hlidac.dns_sensor import DNSSensor
        class R:
            def submit(self, ev): pass
        cfg = Config(home=Path({str(tmp_path)!r}))
        cfg.dns_listen, cfg.dns_port = "127.0.0.1", {port}
        cfg.dns_upstream, cfg.dns_timeout = ["127.0.0.1:{upstream[0]}"], 2.0
        DNSSensor(cfg, R()).start()
        time.sleep(60)
    """)
    p = subprocess.Popen([sys.executable, "-c", script], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    socks = []
    try:
        end = time.time() + 10
        while time.time() < end and not udp_ok(port, timeout=0.5):
            time.sleep(0.2)
        assert udp_ok(port)
        for _ in range(400):
            try:
                socks.append(socket.create_connection(("127.0.0.1", port), timeout=1))
            except OSError:
                pass
        time.sleep(0.5)
        assert all(udp_ok(port, f"x{i}.cz") for i in range(5))
    finally:
        for s in socks:
            s.close()
        p.kill()


def test_slow_drip_connection_is_closed(sensor):
    """Délka 65535 a pak bajt každé 2 s: dřív platil timeout na jeden recv a slot se držel hodiny."""
    s = socket.create_connection(("127.0.0.1", sensor.cfg.dns_port), timeout=20)
    s.sendall(b"\xff\xff")
    t0 = time.time()
    closed = False
    while time.time() - t0 < _Limits.TCP_IDLE + 6:
        try:
            s.sendall(b"\x00")
        except OSError:
            closed = True
            break
        s.settimeout(2)
        try:
            if s.recv(10) == b"":
                closed = True
                break
        except socket.timeout:
            pass
    s.close()
    assert closed and time.time() - t0 < _Limits.TCP_IDLE + 4


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="adresy 127.0.0.x jen na Linuxu")
def test_slow_clients_from_several_ips_leave_tcp_for_others(sensor):
    socks = []
    for i in range(2, 6):
        for _ in range(_Limits.TCP_PER_CLIENT):
            c = socket.socket()
            c.bind((f"127.0.0.{i}", 0))
            c.settimeout(2)
            try:
                c.connect(("127.0.0.1", sensor.cfg.dns_port))
                c.sendall(b"\xff\xff")
                socks.append(c)
            except OSError:
                c.close()
    try:
        end = time.time() + _Limits.TCP_IDLE + 5
        while time.time() < end and not tcp_ok(sensor.cfg.dns_port):
            time.sleep(0.5)
        assert tcp_ok(sensor.cfg.dns_port)
    finally:
        for c in socks:
            c.close()


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="adresy 127.0.0.x jen na Linuxu")
def test_one_device_cannot_take_all_udp(sensor, upstream):
    upstream[1].delay = 1.0
    sensor.limits.per_client["udp"] = 4
    port = sensor.cfg.dns_port
    flood = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    flood.bind(("127.0.0.2", 0))
    for i in range(50):
        flood.sendto(DNSRecord.question(f"f{i}.cz").pack(), ("127.0.0.1", port))
    time.sleep(0.2)
    other = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    other.bind(("127.0.0.3", 0))
    other.settimeout(4)
    other.sendto(DNSRecord.question("www.seznam.cz").pack(), ("127.0.0.1", port))
    r = DNSRecord.parse(other.recv(4096))
    assert str(r.a.rdata) == "203.0.113.7"
    assert sensor.limits.rejected >= 40
    flood.close()
    other.close()


def test_resolver_exception_still_answers(sensor, monkeypatch):
    """Chyba mimo přeposílání (zápis dotazu): klient dostane odpověď hned, ne timeout."""
    def boom(ev):
        raise RuntimeError("fronta rozbitá")
    monkeypatch.setattr(sensor.resolver.recorder, "submit", boom)
    assert udp_ok(sensor.cfg.dns_port, timeout=1)        # dotaz se přeposlal, zápis selhal
    monkeypatch.setattr(sensor.resolver, "_resolve", lambda req, h: (_ for _ in ()).throw(ValueError("x")))
    r = DNSRecord.parse(DNSRecord.question("a.cz").send("127.0.0.1", sensor.cfg.dns_port, timeout=1))
    assert r.header.rcode == 2                           # SERVFAIL, ale hned


def test_counters_return_to_zero(sensor):
    socks = idle_tcp(sensor.cfg.dns_port, 40)
    assert udp_ok(sensor.cfg.dns_port)
    for s in socks:
        s.close()
    end = time.time() + _Limits.TCP_IDLE + 3
    while time.time() < end and sensor.limits.active["tcp"]:
        time.sleep(0.2)
    assert sensor.limits.active == {"tcp": 0, "udp": 0}
    assert not sensor.limits.by_client["tcp"] and not sensor.limits.by_client["udp"]


def test_systemd_unit_restart_settings():
    from pathlib import Path
    text = Path(__file__).resolve().parents[1].joinpath("scripts/linux/install.sh").read_text(encoding="utf-8")
    unit = text[text.index("[Unit]"):text.index("[Install]")]
    assert "StartLimitIntervalSec=0" in unit[:unit.index("[Service]")]
    service = unit[unit.index("[Service]"):]
    assert "Restart=always" in service and "LimitNOFILE=8192" in service
