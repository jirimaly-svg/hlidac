"""Opakované odeslání UDP dotazu uvnitř timeoutu (posudek 13. 12. 2026): ztracený paket nečeká celé 3 s,
celkový čas se neprodlouží, TCP se neopakuje, jde vypnout v konfiguraci."""
import socket
import threading
import time

import pytest
from dnslib import DNSRecord

from hlidac import config, dns_sensor
from hlidac.dns_sensor import query_upstream


class FakeUdp:
    """Falešný upstream: zahodí prvních ``drop`` paketů, na další odpoví (volitelně se zpožděním)."""

    def __init__(self, drop=0, never=False, delay_first=None, wrong_id=False):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("127.0.0.1", 0))
        self.port = self.sock.getsockname()[1]
        self.drop, self.never, self.delay_first, self.wrong_id = drop, never, delay_first, wrong_id
        self.packets: list[bytes] = []
        self.stop = False
        threading.Thread(target=self.run, daemon=True).start()

    def answer(self, data):
        rep = DNSRecord.parse(data).reply().pack()
        return (b"\x00\x00" + rep[2:]) if self.wrong_id else rep

    def run(self):
        self.sock.settimeout(0.05)
        while not self.stop:
            try:
                data, addr = self.sock.recvfrom(4096)
            except socket.timeout:
                continue
            self.packets.append(data)
            n = len(self.packets)
            if self.delay_first is not None and n == 1:
                threading.Timer(self.delay_first, lambda d=data, a=addr: self.sock.sendto(self.answer(d), a)).start()
                continue
            if self.never or n <= self.drop:
                continue
            self.sock.sendto(self.answer(data), addr)

    def close(self):
        self.stop = True
        time.sleep(0.1)
        self.sock.close()


Q = DNSRecord.question("google.com", "HTTPS").pack()
FAST = (0.2, 0.4)          # zkrácené časy opakování, aby testy běžely rychle


@pytest.fixture(autouse=True)
def _stats():
    dns_sensor.RESEND_STATS.update(resent=0, saved=0)


def test_ztraceny_prvni_paket_odpoved_po_opakovani():
    up = FakeUdp(drop=1)
    try:
        t0 = time.monotonic()
        raw = query_upstream(Q, "127.0.0.1", up.port, tcp=False, timeout=0.6, resend=FAST)
        took = time.monotonic() - t0
    finally:
        up.close()
    assert raw[:2] == Q[:2]
    assert 0.15 < took < 0.55
    assert len(up.packets) == 2 and up.packets[0] == up.packets[1] == Q      # bajtově stejný dotaz
    assert dns_sensor.RESEND_STATS == {"resent": 1, "saved": 1}


def test_bez_odpovedi_timeout_se_neprodlouzi_a_odeslani_jsou_tri():
    up = FakeUdp(never=True)
    try:
        t0 = time.monotonic()
        with pytest.raises(socket.timeout):
            query_upstream(Q, "127.0.0.1", up.port, tcp=False, timeout=0.6, resend=FAST)
        took = time.monotonic() - t0
    finally:
        up.close()
    assert 0.55 < took < 0.8
    assert len(up.packets) == 3
    assert dns_sensor.RESEND_STATS == {"resent": 1, "saved": 0}


def test_pozdni_odpoved_na_prvni_odeslani_se_prijme():
    up = FakeUdp(never=False, delay_first=0.3)
    try:
        raw = query_upstream(Q, "127.0.0.1", up.port, tcp=False, timeout=0.6, resend=FAST)
    finally:
        up.close()
    assert raw[:2] == Q[:2]


def test_odpoved_s_cizim_id_se_ignoruje_i_pri_opakovani():
    up = FakeUdp(wrong_id=True)
    try:
        with pytest.raises(socket.timeout):
            query_upstream(Q, "127.0.0.1", up.port, tcp=False, timeout=0.5, resend=FAST)
    finally:
        up.close()


def test_kratky_timeout_neopakuje_a_vypnute_opakovani_posle_jednou():
    up = FakeUdp(never=True)
    try:
        with pytest.raises(socket.timeout):
            query_upstream(Q, "127.0.0.1", up.port, tcp=False, timeout=0.3, resend=(0.5, 1.0))
        assert len(up.packets) == 1
        with pytest.raises(socket.timeout):
            query_upstream(Q, "127.0.0.1", up.port, tcp=False, timeout=0.5, resend=())
        assert len(up.packets) == 2
    finally:
        up.close()


def test_zavreny_port_vyhodi_chybu_hned_a_nezacykli_se():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()                      # nikdo neposlouchá -> ICMP port unreachable -> ConnectionRefusedError
    t0 = time.monotonic()
    with pytest.raises(OSError):
        query_upstream(Q, "127.0.0.1", port, tcp=False, timeout=0.6, resend=FAST)
    assert time.monotonic() - t0 < 0.2


def test_tcp_se_neopakuje():
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(5)
    conns = []
    stop = threading.Event()

    def accept():
        srv.settimeout(0.05)
        while not stop.is_set():
            try:
                c, _ = srv.accept()
                conns.append(c)
            except socket.timeout:
                pass
    threading.Thread(target=accept, daemon=True).start()
    try:
        with pytest.raises((socket.timeout, OSError)):
            query_upstream(Q, "127.0.0.1", srv.getsockname()[1], tcp=True, timeout=0.6, resend=FAST)
    finally:
        stop.set()
        time.sleep(0.1)
        srv.close()
    assert len(conns) == 1


def test_resolver_predava_volbu_a_vychozi_casy():
    assert dns_sensor.RESEND_AFTER == (1.0, 2.0)
    r_on = dns_sensor.ForwardingResolver(["127.0.0.1:1"], 3.0, recorder=None)
    r_off = dns_sensor.ForwardingResolver(["127.0.0.1:1"], 3.0, recorder=None, resend=False)
    assert r_on.resend == (1.0, 2.0) and r_off.resend == ()


def test_konfigurace_opakovat(tmp_path):
    def load(name, text):
        d = tmp_path / name
        d.mkdir()
        (d / "hlidac.toml").write_text(text, encoding="utf-8")
        return config.load_config(d).dns_resend
    assert load("vyp", "[dns]\nopakovat = false\n") is False
    assert load("vadne", '[dns]\nopakovat = "ano"\n') is True      # vadná hodnota = výchozí (zapnuto)
    assert load("chybi", "[dns]\n") is True
