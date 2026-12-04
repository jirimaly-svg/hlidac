"""Přeposílání na upstream: celkový termín, uzavřené TCP spojení, podvržené UDP odpovědi."""
import socket
import struct
import threading
import time

from dnslib import RR, DNSRecord, RCODE
from dnslib.server import DNSServer

from hlidac.dns_sensor import ForwardingResolver, GuardedHandler, _Limits, query_upstream


class _Rec:
    def __init__(self):
        self.events = []

    def submit(self, event):
        self.events.append(event)


def _start_sensor(upstreams, timeout=1.0):
    resolver = ForwardingResolver(upstreams, timeout, _Rec())
    limits = _Limits()
    servers = []
    for tcp in (False, True):
        srv = DNSServer(resolver, address="127.0.0.1", port=0, tcp=tcp, handler=GuardedHandler)
        srv.server.limits = limits
        srv.server.daemon_threads = True
        srv.start_thread()
        servers.append(srv)
    ports = [s.server.server_address[1] for s in servers]
    return limits, ports[0], ports[1], servers


def _stop(servers):
    for srv in servers:
        srv.stop()
        srv.server.server_close()


def _udp_upstream(make_replies):
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("127.0.0.1", 0))

    def run():
        while True:
            try:
                data, addr = sock.recvfrom(4096)
            except OSError:
                return
            for pkt, sender in make_replies(data):
                (sender or sock).sendto(pkt, addr)

    threading.Thread(target=run, daemon=True).start()
    return sock


def _answer(data, ip, flip_id=False):
    reply = DNSRecord.parse(data).reply()
    if flip_id:
        reply.header.id ^= 0xFFFF
    reply.add_answer(*RR.fromZone(f"example.com. 60 A {ip}"))
    return reply.pack()


def test_tcp_upstream_closing_mid_reply_does_not_hang():
    """Upstream pošle délku odpovědi a zavře spojení: dřív se vlákno zacyklilo na 100 % CPU
    a navždy drželo TCP slot. Teď klient dostane SERVFAIL a slot se uvolní."""
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen()

    def run():
        while True:
            try:
                conn, _ = listener.accept()
            except OSError:
                return
            conn.recv(4096)
            conn.sendall(struct.pack("!H", 100) + b"abc")
            conn.close()

    threading.Thread(target=run, daemon=True).start()
    limits, _, tcp_port, servers = _start_sensor([f"127.0.0.1:{listener.getsockname()[1]}"])
    try:
        t0 = time.monotonic()
        raw = DNSRecord.question("example.com").send("127.0.0.1", tcp_port, tcp=True, timeout=5)
        assert DNSRecord.parse(raw).header.rcode == RCODE.SERVFAIL
        assert time.monotonic() - t0 < 3
        for _ in range(50):
            if limits.active["tcp"] == 0:
                break
            time.sleep(0.05)
        assert limits.active["tcp"] == 0
    finally:
        _stop(servers)
        listener.close()


def test_tcp_timeout_is_total_not_per_read():
    """Upstream posílá odpověď po bajtu: celkový termín musí platit i tak."""
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen()

    def run():
        conn, _ = listener.accept()
        conn.recv(4096)
        try:
            conn.sendall(struct.pack("!H", 500))
            for _ in range(500):
                conn.sendall(b"x")
                time.sleep(0.1)
        except OSError:
            pass
        conn.close()

    threading.Thread(target=run, daemon=True).start()
    packet = DNSRecord.question("example.com").pack()
    t0 = time.monotonic()
    try:
        query_upstream(packet, "127.0.0.1", listener.getsockname()[1], tcp=True, timeout=1.0)
    except (socket.timeout, OSError):
        pass
    else:
        raise AssertionError("neúplná odpověď nesmí projít")
    assert time.monotonic() - t0 < 2
    listener.close()


def test_udp_reply_with_wrong_id_is_ignored():
    """Podvržená odpověď s jiným ID se zahodí, projde jen ta pravá."""
    upstream = _udp_upstream(lambda d: [(_answer(d, "6.6.6.6", flip_id=True), None),
                                        (_answer(d, "1.2.3.4"), None)])
    limits, udp_port, _, servers = _start_sensor([f"127.0.0.1:{upstream.getsockname()[1]}"])
    try:
        raw = DNSRecord.question("example.com").send("127.0.0.1", udp_port, timeout=3)
        assert str(DNSRecord.parse(raw).a.rdata) == "1.2.3.4"
    finally:
        _stop(servers)
        upstream.close()


def test_udp_reply_from_other_address_is_ignored():
    """Odpověď z jiné adresy, než je upstream, jádro u připojeného soketu zahodí."""
    spoof = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    spoof.bind(("127.0.0.2", 0))
    upstream = _udp_upstream(lambda d: [(_answer(d, "6.6.6.6"), spoof), (_answer(d, "1.2.3.4"), None)])
    limits, udp_port, _, servers = _start_sensor([f"127.0.0.1:{upstream.getsockname()[1]}"])
    try:
        raw = DNSRecord.question("example.com").send("127.0.0.1", udp_port, timeout=3)
        assert str(DNSRecord.parse(raw).a.rdata) == "1.2.3.4"
    finally:
        _stop(servers)
        upstream.close()
        spoof.close()


def test_normal_udp_and_tcp_forwarding_still_works():
    upstream = _udp_upstream(lambda d: [(_answer(d, "1.2.3.4"), None)])
    packet = DNSRecord.question("example.com").pack()
    raw = query_upstream(packet, "127.0.0.1", upstream.getsockname()[1], tcp=False, timeout=2)
    assert str(DNSRecord.parse(raw).a.rdata) == "1.2.3.4"
    upstream.close()

    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen()

    def run():
        conn, _ = listener.accept()
        data = conn.recv(4096)
        reply = _answer(data[2:], "5.6.7.8")
        conn.sendall(struct.pack("!H", len(reply)) + reply[:5])   # odpověď ve dvou kusech
        time.sleep(0.1)
        conn.sendall(reply[5:])
        conn.close()

    threading.Thread(target=run, daemon=True).start()
    raw = query_upstream(packet, "127.0.0.1", listener.getsockname()[1], tcp=True, timeout=2)
    assert str(DNSRecord.parse(raw).a.rdata) == "5.6.7.8"
    listener.close()


def test_dead_first_upstream_falls_back_to_second_quickly():
    """První upstream má zavřený port: chyba přijde hned (ICMP) a odpoví druhý."""
    dead = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    dead.bind(("127.0.0.1", 0))
    dead_port = dead.getsockname()[1]
    dead.close()
    good = _udp_upstream(lambda d: [(_answer(d, "1.2.3.4"), None)])
    limits, udp_port, _, servers = _start_sensor([f"127.0.0.1:{dead_port}",
                                                  f"127.0.0.1:{good.getsockname()[1]}"], timeout=2.0)
    try:
        t0 = time.monotonic()
        raw = DNSRecord.question("example.com").send("127.0.0.1", udp_port, timeout=5)
        assert str(DNSRecord.parse(raw).a.rdata) == "1.2.3.4"
        assert time.monotonic() - t0 < 1.5
    finally:
        _stop(servers)
        good.close()


def test_all_upstreams_down_gives_servfail_in_time():
    silent = [socket.socket(socket.AF_INET, socket.SOCK_DGRAM) for _ in range(2)]
    for s in silent:
        s.bind(("127.0.0.1", 0))           # port otevřený, ale nikdo neodpovídá
    limits, udp_port, _, servers = _start_sensor([f"127.0.0.1:{s.getsockname()[1]}" for s in silent],
                                                 timeout=0.5)
    try:
        t0 = time.monotonic()
        raw = DNSRecord.question("example.com").send("127.0.0.1", udp_port, timeout=5)
        assert DNSRecord.parse(raw).header.rcode == RCODE.SERVFAIL
        assert time.monotonic() - t0 < 2.5
    finally:
        _stop(servers)
        for s in silent:
            s.close()


def test_zero_length_tcp_reply_is_an_error():
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen()

    def run():
        conn, _ = listener.accept()
        conn.recv(4096)
        conn.sendall(struct.pack("!H", 0))
        conn.close()

    threading.Thread(target=run, daemon=True).start()
    limits, _, tcp_port, servers = _start_sensor([f"127.0.0.1:{listener.getsockname()[1]}"])
    try:
        raw = DNSRecord.question("example.com").send("127.0.0.1", tcp_port, tcp=True, timeout=5)
        assert DNSRecord.parse(raw).header.rcode == RCODE.SERVFAIL
    finally:
        _stop(servers)
        listener.close()


def test_udp_reply_larger_than_8k_passes():
    """Dřív dnslib četla jen 8192 bajtů a větší odpověď skončila SERVFAIL."""
    def big(d):
        reply = DNSRecord.parse(d).reply()
        for i in range(600):
            reply.add_answer(*RR.fromZone(f"example.com. 60 A 10.0.{i // 250}.{i % 250}"))
        return [(reply.pack(), None)]

    upstream = _udp_upstream(big)
    packet = DNSRecord.question("example.com").pack()
    raw = query_upstream(packet, "127.0.0.1", upstream.getsockname()[1], tcp=False, timeout=2)
    assert len(raw) > 8192
    assert len(DNSRecord.parse(raw).rr) == 600
    upstream.close()
