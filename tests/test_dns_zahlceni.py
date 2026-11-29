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


def free_port(kind=socket.SOCK_DGRAM) -> int:
    s = socket.socket(socket.AF_INET, kind)
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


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
    monkeypatch.setattr(sensor.limits, "udp", threading.BoundedSemaphore(3))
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
