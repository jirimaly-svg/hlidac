"""Odolnost DNS senzoru: klient VŽDY dostane odpověď (nebo rychlé SERVFAIL), ať selže cokoli
kolem - zápis, kategorizace, databáze, upozornění, vadný paket nebo upstream. Hlídač je DNS celé
domácnosti, takže chyba ve sběru dat nesmí znamenat chybějící internet.

Vše běží na 127.0.0.1 na náhodných portech (falešný upstream), žádná skutečná síť."""
import queue
import random
import socket
import sqlite3
import struct
import threading
import time
from types import SimpleNamespace

import pytest
from dnslib import A, QTYPE, RCODE, RR, DNSRecord
from dnslib.server import BaseResolver, DNSServer

from hlidac import netutil, store
from hlidac.categorize import Categorizer
from hlidac.config import Config
from hlidac.db import Database
from hlidac.dns_sensor import DNSSensor
from hlidac.store import QueryEvent, Recorder

ANSWER_IP = "203.0.113.7"
PROTOS = pytest.mark.parametrize("tcp", [False, True], ids=["udp", "tcp"])


# ------------------------------------------------------------------ pomocné

def free_port() -> int:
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
    def resolve(self, request, handler):
        reply = request.reply()
        reply.add_answer(RR(request.q.qname, QTYPE.A, rdata=A(ANSWER_IP), ttl=60))
        return reply


@pytest.fixture()
def upstream_port():
    port = free_port()
    servers = [DNSServer(FakeUpstream(), address="127.0.0.1", port=port, tcp=tcp) for tcp in (False, True)]
    for s in servers:
        s.start_thread()
    yield port
    for s in servers:
        s.stop()
        s.server.server_close()


@pytest.fixture(autouse=True)
def _no_real_network(monkeypatch):
    """Recorder si při vzniku zjišťuje IP a MAC počítače - v testech pevně, bez sítě."""
    monkeypatch.setattr(netutil, "local_ip", lambda hint=None: "127.0.0.1")
    monkeypatch.setattr(netutil, "own_mac", lambda: "02:00:00:00:00:01")
    monkeypatch.setattr(netutil, "read_arp_table", lambda: {})


def make_sensor(tmp_path, recorder, upstreams, timeout=2.0) -> DNSSensor:
    cfg = Config(home=tmp_path)
    cfg.dns_listen, cfg.dns_port = "127.0.0.1", free_port()
    cfg.dns_upstream, cfg.dns_timeout = list(upstreams), timeout
    s = DNSSensor(cfg, recorder)
    s.start()
    assert s.running, s.error
    return s


@pytest.fixture()
def sensors(tmp_path):
    made = []

    def factory(recorder, upstreams, timeout=2.0):
        s = make_sensor(tmp_path, recorder, upstreams, timeout)
        made.append(s)
        return s

    yield factory
    for s in made:
        s.stop()


def ask(sensor: DNSSensor, tcp: bool, name="www.seznam.cz", timeout=5.0) -> DNSRecord:
    q = DNSRecord.question(name)
    raw = q.send("127.0.0.1", sensor.cfg.dns_port, tcp=tcp, timeout=timeout)
    reply = DNSRecord.parse(raw)
    assert reply.header.id == q.header.id
    return reply


def assert_forwarded(reply: DNSRecord) -> None:
    assert reply.header.rcode == RCODE.NOERROR
    assert [str(r.rdata) for r in reply.rr] == [ANSWER_IP]


def assert_still_works(sensor: DNSSensor) -> None:
    for tcp in (False, True):
        assert_forwarded(ask(sensor, tcp, "po-chybe.example"))
    assert wait_for(lambda: sensor.limits.active == {"tcp": 0, "udp": 0})   # sloty se uvolnily


def ev(name="www.seznam.cz", ip="192.168.1.50") -> QueryEvent:
    return QueryEvent(ts=int(time.time()), client_ip=ip, qname=name, qtype="A", rcode="NOERROR", latency_ms=1)


def wait_for(cond, seconds=5.0) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.05)
    return cond()


@pytest.fixture()
def real_recorder(tmp_path):
    """Skutečný Recorder se skutečnou SQLite databází v tmp_path."""
    db = Database(tmp_path / "hlidac.db")
    db.init()
    rec = Recorder(db, Config(home=tmp_path), Categorizer())
    rec.FLUSH_SECONDS = 0.1   # v testech zapisovat hned; produkce sbírá dávky FLUSH_SECONDS (15 s)
    rec.start()
    yield rec
    rec.stop()


# ------------------------------------------------------------------ zápis (Recorder)

class RaisingRecorder:
    def submit(self, event):
        raise RuntimeError("Recorder je rozbitý")


@PROTOS
def test_recorder_raising_still_forwards(sensors, upstream_port, tcp):
    s = sensors(RaisingRecorder(), [f"127.0.0.1:{upstream_port}"])
    assert_forwarded(ask(s, tcp))
    assert s.resolver.errors == 0          # nešlo o chybu přeposílání, odpověď je skutečná
    assert_still_works(s)


@PROTOS
def test_full_queue_still_forwards(sensors, upstream_port, tcp, real_recorder):
    real_recorder.stop()                    # nic nevybírá z fronty
    real_recorder.queue = queue.Queue(maxsize=1)
    real_recorder.queue.put_nowait(ev())
    s = sensors(real_recorder, [f"127.0.0.1:{upstream_port}"])
    for _ in range(3):
        assert_forwarded(ask(s, tcp))
    assert real_recorder.dropped >= 3       # přetečení se jen započítá
    assert_still_works(s)


@PROTOS
def test_discard_mode_still_forwards(sensors, upstream_port, tcp, real_recorder):
    real_recorder.discard = True            # nouzový režim: databáze nejde otevřít
    s = sensors(real_recorder, [f"127.0.0.1:{upstream_port}"])
    assert_forwarded(ask(s, tcp))
    assert real_recorder.dropped == 1 and real_recorder.queue.qsize() == 0


# ------------------------------------------------------------------ kategorizace

@PROTOS
def test_categorizer_raising_still_forwards(sensors, upstream_port, tcp, real_recorder, monkeypatch):
    calls = []

    def boom(name):
        calls.append(name)
        raise ValueError("kategorizace spadla")

    monkeypatch.setattr(real_recorder.categorizer, "categorize", boom)
    s = sensors(real_recorder, [f"127.0.0.1:{upstream_port}"])
    assert_forwarded(ask(s, tcp, "nova-domena.example"))
    assert wait_for(lambda: calls), "Recorder se kategorizaci nepokusil zavolat"
    assert_forwarded(ask(s, tcp, "dalsi-domena.example"))
    assert real_recorder._thread.is_alive()   # zapisovací vlákno přežilo výjimku z dávky
    assert_still_works(s)


# ------------------------------------------------------------------ databáze

@PROTOS
def test_locked_database_still_forwards(sensors, upstream_port, tcp, real_recorder, tmp_path):
    """Jiný proces drží zápisový zámek: odpovědi chodí dál a zápis doběhne po uvolnění."""
    blocker = sqlite3.connect(str(tmp_path / "hlidac.db"), timeout=1, isolation_level=None)
    blocker.execute("BEGIN IMMEDIATE")
    try:
        s = sensors(real_recorder, [f"127.0.0.1:{upstream_port}"])
        t0 = time.monotonic()
        for i in range(5):
            assert_forwarded(ask(s, tcp, f"zamek{i}.example"))
        assert time.monotonic() - t0 < 3.0    # DNS nečeká na databázi
    finally:
        blocker.rollback()
        blocker.close()
    # event(y) čekaly ve frontě nebo v blokovaném zápisu; po uvolnění se zapíšou
    def written():
        with real_recorder.db.session() as c:
            return c.execute("SELECT COUNT(*) FROM dns_queries").fetchone()[0] > 0
    assert wait_for(written, 35.0)
    assert_still_works(s)


@PROTOS
def test_unopenable_database_still_forwards(sensors, upstream_port, tcp, tmp_path):
    rec = Recorder(Database(tmp_path / "neexistuje" / "dir" / "hlidac.db"), Config(home=tmp_path), Categorizer())
    rec.start()
    try:
        s = sensors(rec, [f"127.0.0.1:{upstream_port}"])
        assert_forwarded(ask(s, tcp))
        assert wait_for(lambda: rec.queue.qsize() == 0)    # vlákno událost vzalo a zahodilo
        assert_forwarded(ask(s, tcp))
        assert rec._thread.is_alive()
        assert_still_works(s)
    finally:
        rec.stop()


# ------------------------------------------------------------------ upozornění

@PROTOS
def test_alert_write_failure_still_forwards(sensors, upstream_port, tcp, real_recorder, monkeypatch):
    """Zápis upozornění vyhodí výjimku (malware doména vždy upozorňuje, i v době učení)."""
    attempts = []

    def boom(*a, **k):
        attempts.append(1)
        raise sqlite3.OperationalError("database or disk is full")

    monkeypatch.setattr(store, "add_alert", boom)
    monkeypatch.setattr(real_recorder.categorizer, "categorize",
                        lambda name: SimpleNamespace(category="malware", source="list", vendor=None))
    s = sensors(real_recorder, [f"127.0.0.1:{upstream_port}"])
    assert_forwarded(ask(s, tcp, "skodlive.example"))
    assert wait_for(lambda: attempts), "upozornění se nezkusilo zapsat"
    assert real_recorder._thread.is_alive()
    assert_still_works(s)


# ------------------------------------------------------------------ poškozené pakety

def _valid_query() -> bytes:
    return DNSRecord.question("www.seznam.cz").pack()


def _garbage_packets() -> list[bytes]:
    valid = _valid_query()
    rnd = random.Random(1234)
    pkts = [
        b"\x00",
        b"\x00" * 3,
        b"\x00" * 12,                                   # hlavička bez otázky
        b"\xff" * 12,                                   # samé jedničky: obří počty záznamů
        valid[:7],                                      # uříznutá hlavička
        valid[:-3],                                     # uříznutá otázka
        valid[:12] + b"\xc0\x0c" + valid[14:],          # kompresní ukazatel sám na sebe
        valid[:12] + b"\x3f" + b"a" * 5,                # délka štítku větší než zbytek paketu
        valid + b"\x00" * 50,                           # smetí za koncem
        bytes(rnd.getrandbits(8) for _ in range(512)),
        bytes(rnd.getrandbits(8) for _ in range(4000)),
    ]
    pkts += [bytes(rnd.getrandbits(8) for _ in range(rnd.randint(1, 80))) for _ in range(40)]
    return pkts


def test_malformed_udp_packets_do_not_kill_sensor(sensors, upstream_port):
    s = sensors(RaisingRecorder.__new__(RaisingRecorder), [f"127.0.0.1:{upstream_port}"])
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(0.05)
    try:
        for pkt in _garbage_packets():
            sock.sendto(pkt, ("127.0.0.1", s.cfg.dns_port))
            try:
                sock.recv(65535)                        # odpověď není povinná
            except (socket.timeout, ConnectionRefusedError):
                pass
    finally:
        sock.close()
    assert s.running
    assert wait_for(lambda: s.limits.active == {"tcp": 0, "udp": 0})
    assert_still_works(s)


def test_malformed_tcp_packets_do_not_kill_sensor(sensors, upstream_port):
    s = sensors(RaisingRecorder.__new__(RaisingRecorder), [f"127.0.0.1:{upstream_port}"])
    framed = [struct.pack("!H", len(p)) + p for p in _garbage_packets()]
    framed += [
        struct.pack("!H", 100) + b"\x00" * 10,           # slíbená délka větší než poslaná, pak zavře
        struct.pack("!H", 0),                            # nulová délka
        struct.pack("!H", 65535) + b"\xab" * 300,        # obří délka
        b"\x01",                                         # jen půl délky
        b"",                                             # spojení bez dat
    ]
    for data in framed:
        c = socket.create_connection(("127.0.0.1", s.cfg.dns_port), timeout=2)
        try:
            c.sendall(data)
            c.shutdown(socket.SHUT_WR)
            try:
                c.recv(65535)
            except (socket.timeout, ConnectionResetError):
                pass
        except OSError:
            pass
        finally:
            c.close()
    assert s.running
    assert wait_for(lambda: s.limits.active == {"tcp": 0, "udp": 0})
    assert_still_works(s)


# ------------------------------------------------------------------ upstream nedostupný

def _dead_port() -> int:
    """Port, na kterém nikdo neposlouchá (UDP: ICMP odmítnutí, TCP: RST)."""
    return free_port()


def _silent_udp_tcp():
    """Upstream, který příjme dotaz a nikdy neodpoví (UDP i TCP). Vrací (port, zavřít)."""
    port = free_port()
    udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    udp.bind(("127.0.0.1", port))
    tcp = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    tcp.bind(("127.0.0.1", port))
    tcp.listen(16)                                      # spojení se přijme jádrem, aplikace mlčí

    def close():
        udp.close()
        tcp.close()

    return port, close


@PROTOS
def test_dead_upstream_gives_fast_servfail(sensors, tcp):
    s = sensors(RaisingRecorder.__new__(RaisingRecorder), [f"127.0.0.1:{_dead_port()}"], timeout=2.0)
    t0 = time.monotonic()
    r = ask(s, tcp)
    assert r.header.rcode == RCODE.SERVFAIL
    assert time.monotonic() - t0 < 1.5                  # odmítnuté spojení se pozná hned
    assert s.resolver.errors == 1


@PROTOS
def test_silent_upstream_gives_servfail_after_timeout(sensors, tcp):
    port, close = _silent_udp_tcp()
    try:
        s = sensors(RaisingRecorder.__new__(RaisingRecorder), [f"127.0.0.1:{port}"], timeout=0.5)
        t0 = time.monotonic()
        r = ask(s, tcp)
        took = time.monotonic() - t0
        assert r.header.rcode == RCODE.SERVFAIL
        assert 0.4 <= took < 2.0                        # čeká nejvýš timeout, ne donekonečna
        assert wait_for(lambda: s.limits.active == {"tcp": 0, "udp": 0})
    finally:
        close()


@PROTOS
def test_second_upstream_is_used_when_first_is_down(sensors, upstream_port, tcp):
    s = sensors(RaisingRecorder.__new__(RaisingRecorder),
                [f"127.0.0.1:{_dead_port()}", f"127.0.0.1:{upstream_port}"], timeout=1.0)
    assert_forwarded(ask(s, tcp))


@PROTOS
def test_all_upstreams_silent_total_time_is_bounded(sensors, tcp):
    p1, c1 = _silent_udp_tcp()
    p2, c2 = _silent_udp_tcp()
    try:
        s = sensors(RaisingRecorder.__new__(RaisingRecorder), [f"127.0.0.1:{p1}", f"127.0.0.1:{p2}"], timeout=0.4)
        t0 = time.monotonic()
        assert ask(s, tcp).header.rcode == RCODE.SERVFAIL
        assert time.monotonic() - t0 < 2.0              # nejvýš počet upstreamů × timeout
    finally:
        c1()
        c2()


def test_upstream_sending_garbage_gives_servfail_udp(sensors):
    """Upstream odpoví se správným ID, ale nesmyslným obsahem: klient dostane SERVFAIL hned."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("127.0.0.1", 0))

    def run():
        while True:
            try:
                data, addr = sock.recvfrom(4096)
            except OSError:
                return
            sock.sendto(data[:2] + b"\x81\x80" + b"\xff" * 30, addr)

    threading.Thread(target=run, daemon=True).start()
    try:
        s = sensors(RaisingRecorder.__new__(RaisingRecorder), [f"127.0.0.1:{sock.getsockname()[1]}"], timeout=1.0)
        t0 = time.monotonic()
        assert ask(s, False).header.rcode == RCODE.SERVFAIL
        assert time.monotonic() - t0 < 1.0
    finally:
        sock.close()


# ------------------------------------------------------------------ pakety, kterým dnslib nerozumí
#
# Zásada Hlídače: při jakékoli chybě přeposlat beze změny. Senzor ale pakety nejdřív rozparsuje
# přes dnslib a znovu sbalí; co dnslib neumí, se zahodí nebo skončí SERVFAILem, i když by router
# odpověděl normálně. Testy níže hlídají, že se takové pakety předají beze změny (oprava
# v GuardedHandler.get_reply a ForwardingResolver._resolve).

class RawUpstream:
    """Upstream na úrovni bajtů (UDP i TCP na jednom portu): `make_reply(dotaz) -> odpověď`
    bez dnslib. ID odpovědi se doplní z dotazu."""

    def __init__(self, make_reply):
        self.make_reply = make_reply
        self.port = free_port()
        self.udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.udp.bind(("127.0.0.1", self.port))
        self.tcp = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.tcp.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.tcp.bind(("127.0.0.1", self.port))
        self.tcp.listen(8)
        threading.Thread(target=self._udp, daemon=True).start()
        threading.Thread(target=self._tcp, daemon=True).start()

    last: bytes | None = None
    keep_id = True

    def _reply(self, data: bytes) -> bytes:
        self.last = data
        out = self.make_reply(data)
        return data[:2] + out[2:] if self.keep_id else out

    def _udp(self):
        while True:
            try:
                data, addr = self.udp.recvfrom(65535)
                self.udp.sendto(self._reply(data), addr)
            except OSError:
                return

    def _tcp(self):
        while True:
            try:
                conn, _ = self.tcp.accept()
            except OSError:
                return
            with conn:
                conn.settimeout(2)
                try:
                    head = conn.recv(2)
                    data = conn.recv(struct.unpack("!H", head)[0])
                    out = self._reply(data)
                    conn.sendall(struct.pack("!H", len(out)) + out)
                except OSError:
                    pass

    def close(self):
        self.udp.close()
        self.tcp.close()


def raw_ask(port: int, packet: bytes, tcp: bool, timeout=1.5) -> bytes | None:
    """Pošle surový paket a vrátí surovou odpověď (nebo None, když žádná nepřišla)."""
    try:
        if tcp:
            with socket.create_connection(("127.0.0.1", port), timeout=timeout) as c:
                c.sendall(struct.pack("!H", len(packet)) + packet)
                head = c.recv(2)
                if len(head) < 2:
                    return None
                n = struct.unpack("!H", head)[0]
                data = b""
                while len(data) < n:
                    chunk = c.recv(n - len(data))
                    if not chunk:
                        break
                    data += chunk
                return data
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as u:
            u.settimeout(timeout)
            u.sendto(packet, ("127.0.0.1", port))
            return u.recv(65535)
    except (socket.timeout, OSError):
        return None


def _header(data: bytes) -> tuple[int, int, int]:
    """(rcode, počet otázek, počet odpovědí) z hlavičky surové odpovědi."""
    return data[3] & 0x0F, *struct.unpack("!HH", data[4:8])


def _query_with_label(label: bytes) -> bytes:
    return DNSRecord.question("a.com").pack()[:12] + bytes([len(label)]) + label + b"\x03com\x00\x00\x01\x00\x01"


def _plain_answer(data: bytes) -> bytes:
    """Odpověď NOERROR bez záznamů: kopie hlavičky a otázky s příznakem odpovědi."""
    return data[:2] + b"\x81\x80" + data[4:]


@PROTOS
def test_query_dnslib_cannot_parse_is_still_forwarded(sensors, tcp):
    up = RawUpstream(_plain_answer)
    try:
        s = sensors(RaisingRecorder.__new__(RaisingRecorder), [f"127.0.0.1:{up.port}"], timeout=1.0)
        q = _query_with_label(b"\xe9")                                   # např. Latin-1 název zařízení
        raw = raw_ask(s.cfg.dns_port, q, tcp)
        assert raw == _plain_answer(q) and up.last == q
    finally:
        up.close()


@PROTOS
def test_valid_upstream_answer_dnslib_cannot_parse_is_forwarded(sensors, tcp):
    def answer(data: bytes) -> bytes:
        rdata = b"\xe9\x03com\x00"
        rr = b"\xc0\x0c" + struct.pack("!HHIH", 5, 1, 60, len(rdata)) + rdata   # CNAME na „\xe9.com“
        return data[:2] + b"\x81\x80" + struct.pack("!HHHH", 1, 1, 0, 0) + data[12:] + rr

    up = RawUpstream(answer)
    try:
        s = sensors(RaisingRecorder.__new__(RaisingRecorder), [f"127.0.0.1:{up.port}"], timeout=1.0)
        raw = raw_ask(s.cfg.dns_port, DNSRecord.question("www.example.com").pack(), tcp)
        assert raw is not None
        rcode, _, an = _header(raw)
        assert (rcode, an) == (RCODE.NOERROR, 1)
    finally:
        up.close()


# Odpověď, kterou dnslib rozparsuje, ale nedokáže znovu sbalit (IndexError v reply.pack()).
# Zachycená při náhodném poškozování odpovědi; ve skutečné síti vzácné, ale ukazuje cestu bez ochrany.
_UNPACKABLE_REPLY = bytes.fromhex(
    "579b8580000100040000000103777777076578616d706c6503636f6d0000010001c00c000500010000003c000f0161"
    "0765787a6d706c65036e657400c02d000100010000003c000401020304c02d002f00010000003c00060568656c6c6f"
    "c02d009d00010000003c0009000a046d61d66cc02f00002904d0000000000000")


def test_unpackable_reply_fixture_really_breaks_dnslib():
    """Kontrola samotného testu: dnslib odpověď přijme, ale sbalit ji nejde."""
    parsed = DNSRecord.parse(_UNPACKABLE_REPLY)
    with pytest.raises(IndexError):
        parsed.pack()


@PROTOS
def test_reply_that_cannot_be_repacked_still_gets_an_answer(sensors, tcp):
    up = RawUpstream(lambda data: _UNPACKABLE_REPLY)
    try:
        s = sensors(RaisingRecorder.__new__(RaisingRecorder), [f"127.0.0.1:{up.port}"], timeout=1.0)
        q = DNSRecord.question("www.example.com").pack()
        raw = raw_ask(s.cfg.dns_port, q, tcp)
        assert raw == q[:2] + _UNPACKABLE_REPLY[2:]     # odpověď routeru beze změny
        assert wait_for(lambda: s.limits.active == {"tcp": 0, "udp": 0})
    finally:
        up.close()


# ------------------------------------------------------------------ odpověď beze změny
def test_plausible_answer_checks_id_flag_and_question():
    from hlidac.dns_sensor import plausible_answer, question_end
    q = DNSRecord.question("www.example.com").pack()
    assert question_end(q) == len(q)
    ok = q[:2] + b"\x81\x80" + q[4:]
    assert plausible_answer(ok, q)
    assert not plausible_answer(b"\x00\x00" + ok[2:], q)                 # jiné ID
    assert not plausible_answer(q, q)                                     # není odpověď (QR=0)
    assert not plausible_answer(q[:2] + b"\x81\x80" + b"\xff" * 30, q)    # jiná otázka


def test_servfail_for_unparsable_query_keeps_id():
    from hlidac.dns_sensor import servfail_for
    q = _query_with_label(b"\xe9")
    r = servfail_for(q)
    assert r[:2] == q[:2] and r[2] & 0x80 and (r[3] & 0x0F) == RCODE.SERVFAIL and r[2] & 0x01
    assert servfail_for(b"\x01\x02") is None


@PROTOS
def test_answer_is_forwarded_byte_for_byte(sensors, tcp):
    """Odpověď routeru dojde klientovi přesně v té podobě, v jaké ji router poslal."""
    def answer(data: bytes) -> bytes:
        rr = b"\xc0\x0c" + struct.pack("!HHIH", 1, 1, 77, 4) + bytes([10, 1, 2, 3])
        return data[:2] + b"\x85\x80" + struct.pack("!HHHH", 1, 1, 0, 0) + data[12:] + rr
    up = RawUpstream(answer)
    try:
        s = sensors(RaisingRecorder.__new__(RaisingRecorder), [f"127.0.0.1:{up.port}"], timeout=1.0)
        q = DNSRecord.question("www.example.com").pack()
        raw = raw_ask(s.cfg.dns_port, q, tcp)
        assert raw == answer(q)
    finally:
        up.close()


@PROTOS
def test_unparsable_query_with_dead_upstream_gets_servfail(sensors, tcp):
    s = sensors(RaisingRecorder.__new__(RaisingRecorder), ["127.0.0.1:9"], timeout=0.5)
    q = _query_with_label(b"\xe9")
    raw = raw_ask(s.cfg.dns_port, q, tcp)
    assert raw is not None and raw[:2] == q[:2] and (raw[3] & 0x0F) == RCODE.SERVFAIL



def _edns_query() -> bytes:
    """Dotaz s příznaky AD+CD a volbou EDNS cookie (10) - po přebalení dnslib by se mohl změnit."""
    q = DNSRecord.question("www.example.com").pack()
    head = q[:2] + bytes([0x01, 0x30]) + struct.pack("!HHHH", 1, 0, 0, 1)
    opt = b"\x00" + struct.pack("!HHIH", 41, 1232, 0, 12) + struct.pack("!HH", 10, 8) + b"\x11" * 8
    return head + q[12:] + opt


@PROTOS
def test_query_goes_upstream_in_original_bytes(sensors, tcp):
    up = RawUpstream(_plain_answer)
    try:
        s = sensors(RaisingRecorder.__new__(RaisingRecorder), [f"127.0.0.1:{up.port}"], timeout=1.0)
        q = _edns_query()
        raw = raw_ask(s.cfg.dns_port, q, tcp)
        assert up.last == q and raw == _plain_answer(q)
    finally:
        up.close()


@PROTOS
def test_query_that_cannot_be_repacked_still_forwarded(sensors, tcp, monkeypatch):
    up = RawUpstream(_plain_answer)
    try:
        s = sensors(RaisingRecorder.__new__(RaisingRecorder), [f"127.0.0.1:{up.port}"], timeout=1.0)

        def boom(self, *a, **k):
            raise IndexError("pack")
        monkeypatch.setattr(DNSRecord, "pack", boom)
        q = DNSRecord.question("www.example.com")
        monkeypatch.undo()
        packet = q.pack()
        monkeypatch.setattr(DNSRecord, "pack", boom)
        raw = raw_ask(s.cfg.dns_port, packet, tcp)
        assert raw == _plain_answer(packet)
    finally:
        monkeypatch.undo()
        up.close()


def test_tcp_answer_with_wrong_id_is_rejected():
    from hlidac.dns_sensor import query_upstream
    up = RawUpstream(lambda d: b"\xbe\xef" + _plain_answer(d)[2:])
    up.keep_id = False
    try:
        q = DNSRecord.question("www.example.com").pack()
        with pytest.raises(ConnectionError):
            query_upstream(q, "127.0.0.1", up.port, tcp=True, timeout=1.0)
    finally:
        up.close()


@PROTOS
def test_unparsable_query_with_implausible_upstream_gets_servfail(sensors, tcp):
    up = RawUpstream(lambda d: d[:2] + b"\x81\x80" + b"\x00\x01\x00\x00\x00\x00\x00\x00" + b"\x03xyz\x00\x00\x01\x00\x01")
    try:
        s = sensors(RaisingRecorder.__new__(RaisingRecorder), [f"127.0.0.1:{up.port}"], timeout=1.0)
        q = _query_with_label(b"\xe9")
        raw = raw_ask(s.cfg.dns_port, q, tcp)
        assert raw is not None and raw[:2] == q[:2] and (raw[3] & 0x0F) == RCODE.SERVFAIL
    finally:
        up.close()


def test_truncated_udp_answer_passes_unchanged(sensors):
    up = RawUpstream(lambda d: d[:2] + b"\x83\x80" + d[4:])        # TC=1
    try:
        s = sensors(RaisingRecorder.__new__(RaisingRecorder), [f"127.0.0.1:{up.port}"], timeout=1.0)
        q = DNSRecord.question("www.example.com").pack()
        raw = raw_ask(s.cfg.dns_port, q, False)
        assert raw == q[:2] + b"\x83\x80" + q[4:]
    finally:
        up.close()


@PROTOS
def test_incoming_response_gets_no_answer(sensors, tcp):
    up = RawUpstream(_plain_answer)
    try:
        s = sensors(RaisingRecorder.__new__(RaisingRecorder), [f"127.0.0.1:{up.port}"], timeout=1.0)
        q = DNSRecord.question("www.example.com").pack()
        assert raw_ask(s.cfg.dns_port, _plain_answer(q), tcp, timeout=0.7) is None
        assert up.last is None
        assert wait_for(lambda: s.limits.active == {"tcp": 0, "udp": 0})
    finally:
        up.close()


def test_dead_upstreams_and_failing_pack_do_not_wait_twice(sensors, monkeypatch):
    s = sensors(RaisingRecorder.__new__(RaisingRecorder), ["127.0.0.1:9", "127.0.0.1:7"], timeout=0.5)
    q = DNSRecord.question("www.example.com").pack()
    orig = DNSRecord.pack

    def pack(self, *a, **k):
        if self.header.rcode == RCODE.SERVFAIL:
            raise IndexError("pack")
        return orig(self, *a, **k)
    monkeypatch.setattr(DNSRecord, "pack", pack)
    t0 = time.monotonic()
    raw = raw_ask(s.cfg.dns_port, q, False, timeout=3)
    assert raw is not None and (raw[3] & 0x0F) == RCODE.SERVFAIL
    assert time.monotonic() - t0 < 2 * 0.5 + 0.6
