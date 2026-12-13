"""DNS senzor: malý přeposílací DNS server, který si zapíše každý dotaz.

Zařízení v síti se ptají Hlídače (router jim ho přidělí v DHCP jako DNS),
Hlídač dotaz zaznamená a beze změny přepošle na upstream (výchozí router).
Odpověď se vrací tak, jak přišla. Jedinou výjimkou je volitelné blokování reklam (blocking.py,
výchozí vypnuto): zablokovaný dotaz dostane 0.0.0.0 / ::; chyba v rozhodnutí = přeposlat beze změny.
"""
from __future__ import annotations

import errno
import logging
import socket
import struct
import threading
import time
from collections import defaultdict

from dnslib import AAAA, A, CLASS, DNSError, DNSRecord, QTYPE, RCODE, RR
from dnslib.server import BaseResolver, DNSHandler, DNSLogger, DNSServer

from . import netutil
from .config import Config, split_upstream
from .store import QueryEvent, Recorder

log = logging.getLogger(__name__)

UDP_BUFFER = 65535
# Ztracený UDP paket (LTE, DNS proxy routeru) by jinak čekal celý timeout. Tentýž dotaz (stejné bajty
# i ID) se pošle znovu po tolika sekundách od začátku - jen UDP a jen uvnitř timeoutu, takže klient
# dostane odpověď (nebo SERVFAIL) nejpozději stejně jako bez opakování. Přijme se první odpověď se
# správným ID, i ta na první odeslání (posudek 13. 12. 2026).
RESEND_AFTER = (1.0, 2.0)
RESEND_STATS = {"resent": 0, "saved": 0}      # kolik dotazů se opakovalo / kolik pak dostalo odpověď


def query_upstream(packet: bytes, host: str, port: int, *, tcp: bool, timeout: float,
                   resend: tuple[float, ...] = RESEND_AFTER) -> bytes:
    """Pošle dotaz na upstream a vrátí jeho surovou odpověď.

    Náhrada za ``DNSRecord.send`` z dnslib, která se při TCP zacyklí, když upstream zavře
    spojení uprostřed odpovědi (``recv`` pak vrací ``b""`` navždy a vlákno točí 100 % CPU).
    Tady platí ``timeout`` pro celý dotaz (ne pro jedno čtení) a uzavřené spojení je chyba.
    UDP soket je připojený (``connect``), takže jádro zahodí odpovědi z jiné adresy, a odpověď
    s jiným ID se ignoruje - podvržený paket z LAN tak klientovi nepodstrčí cizí IP.
    """
    start = time.monotonic()
    deadline = start + timeout

    def left() -> float:
        rest = deadline - time.monotonic()
        if rest <= 0:
            raise socket.timeout(f"upstream {host}:{port} neodpověděl včas")
        return rest

    kind = socket.SOCK_STREAM if tcp else socket.SOCK_DGRAM
    # IP adresa (doporučené nastavení) se nepřekládá. U jména dát přednost IPv4 jako dřív
    # dnslib - bez IPv6 cesty by první IPv6 adresa selhala, i když IPv4 funguje.
    infos = socket.getaddrinfo(host, port, type=kind)
    infos.sort(key=lambda info: info[0] != socket.AF_INET)
    family, _, _, _, addr = infos[0]
    with socket.socket(family, kind) as sock:
        sock.settimeout(left())
        sock.connect(addr)
        if tcp:
            sock.sendall(struct.pack("!H", len(packet)) + packet)
            data = b""
            while True:
                if len(data) >= 2:
                    length = struct.unpack("!H", data[:2])[0]
                    if len(data) - 2 >= length:
                        ans = data[2:2 + length]
                        if len(ans) < 12 or ans[:2] != packet[:2]:
                            raise ConnectionError(f"upstream {host}:{port} poslal odpověď s jiným ID")
                        return ans
                sock.settimeout(left())
                chunk = sock.recv(UDP_BUFFER)
                if not chunk:
                    raise ConnectionError(f"upstream {host}:{port} zavřel spojení před koncem odpovědi")
                data += chunk
        sock.send(packet)
        again = [start + r for r in sorted(resend or ()) if 0 < r < timeout]
        resent = False
        while True:
            rest = left()
            if again and again[0] <= time.monotonic():
                again.pop(0)
                sock.send(packet)          # tentýž dotaz znovu (stejné ID) - odpověď na kterékoli platí
                if not resent:
                    resent = True
                    RESEND_STATS["resent"] += 1
                continue
            sock.settimeout(max(0.001, min(rest, again[0] - time.monotonic())) if again else rest)
            try:
                data = sock.recv(UDP_BUFFER)
            except socket.timeout:
                left()                     # vypršel celý timeout -> výjimka; jinak je čas poslat znovu
                continue
            if len(data) >= 12 and data[:2] == packet[:2]:
                if resent:
                    RESEND_STATS["saved"] += 1
                return data
            log.debug("Upstream %s:%s: ignoruji odpověď s jiným ID", host, port)


class ForwardingResolver(BaseResolver):
    def __init__(self, upstreams: list[str], timeout: float, recorder: Recorder, resend: bool = True):
        self.upstreams = [self._split(u) for u in upstreams]
        self.timeout = timeout
        self.resend = RESEND_AFTER if resend else ()
        self.recorder = recorder
        self.errors = 0
        self.blocker = None          # blocking.Blocker, nastaví Services (bez něj se nic neblokuje)

    @staticmethod
    def _split(addr: str) -> tuple[str, int]:
        return split_upstream(addr)

    def resolve(self, request: DNSRecord, handler: DNSHandler) -> DNSRecord:
        try:
            return self._resolve(request, handler)
        except Exception:
            # Cokoli nečekaného: klient musí dostat odpověď hned, ne čekat na timeout.
            log.exception("DNS dotaz se nepodařilo zpracovat")
            self.errors += 1
            reply = request.reply()
            reply.header.rcode = RCODE.SERVFAIL
            return reply

    def _resolve(self, request: DNSRecord, handler: DNSHandler) -> DNSRecord:
        client_ip = handler.client_address[0]
        if client_ip.startswith("::ffff:"):
            client_ip = client_ip[7:]
        tcp = handler.protocol == "tcp"
        blocked = self._blocked(request)
        if blocked is not None:
            try:
                self._record(request, blocked, client_ip, None, rcode="BLOCKED")
            except Exception:
                log.exception("Zápis DNS dotazu selhal (odpověď se posílá i tak)")
            return blocked
        t0 = time.perf_counter()
        reply = None
        # upstream dostane dotaz klienta přesně v původních bajtech (GuardedHandler.get_reply)
        packet = getattr(handler, "query_raw", None) or request.pack()
        handler.upstream_tried = True
        raw = None
        for host, port in self.upstreams:
            try:
                raw = query_upstream(packet, host, port, tcp=tcp, timeout=self.timeout, resend=self.resend)
            except Exception as exc:  # timeout, síť
                log.debug("Upstream %s:%s selhal: %s", host, port, exc)
                continue
            try:
                reply = DNSRecord.parse(raw)
                break
            except Exception:
                if plausible_answer(raw, packet):
                    # platná odpověď, které dnslib nerozumí (např. 8bitový název) - předá se beze změny
                    reply = request.reply()
                    reply.header.rcode = raw[3] & 0x0F
                    break
                log.debug("Upstream %s:%s poslal nesmyslnou odpověď", host, port)
                raw = None
        if reply is not None:
            # Odpověď routeru se klientovi předá přesně tak, jak přišla (GuardedHandler.get_reply);
            # rozparsovaná slouží jen pro záznam dotazu.
            handler.upstream_raw = raw
        if reply is None:
            self.errors += 1
            reply = request.reply()
            reply.header.rcode = RCODE.SERVFAIL
        latency = int((time.perf_counter() - t0) * 1000)

        try:
            self._record(request, reply, client_ip, latency)
        except Exception:
            log.exception("Zápis DNS dotazu selhal (odpověď se posílá i tak)")
        return reply

    def _blocked(self, request: DNSRecord) -> DNSRecord | None:
        """Odpověď pro zablokovaný dotaz, nebo None = přeposlat. Jakákoli chyba = přeposlat beze změny."""
        blocker = self.blocker
        if blocker is None or not blocker.enabled:
            return None
        try:
            if len(request.questions) != 1 or request.header.opcode != 0:
                return None
            q = request.questions[0]
            if q.qclass != CLASS.IN or blocker.decide(str(q.qname)) is None:
                return None
            reply = request.reply()
            if q.qtype == QTYPE.A:
                reply.add_answer(RR(q.qname, QTYPE.A, rdata=A("0.0.0.0"), ttl=60))
            elif q.qtype == QTYPE.AAAA:
                reply.add_answer(RR(q.qname, QTYPE.AAAA, rdata=AAAA("::"), ttl=60))
            reply.pack()                       # ověřit, že jde sbalit - jinak přeposlat
            blocker.blocked_count += 1
            return reply
        except Exception:
            log.exception("Rozhodnutí o blokování selhalo – dotaz se přeposílá beze změny")
            return None

    def _record(self, request, reply, client_ip: str, latency: int | None, rcode: str | None = None) -> None:
        for q in request.questions:
            self.recorder.submit(QueryEvent(
                ts=int(time.time()),
                client_ip=client_ip,
                qname=str(q.qname),
                qtype=QTYPE.get(q.qtype, str(q.qtype)),
                rcode=rcode or RCODE.get(reply.header.rcode, str(reply.header.rcode)),
                latency_ms=latency,
            ))


class _QuietLogger(DNSLogger):
    def __init__(self):
        super().__init__(log="-request,-reply,-truncated,-data,-recv,-send", prefix=False)

    def log_error(self, handler, e):
        log.warning("DNS chyba od %s: %s", handler.client_address[0], e)


class _Limits:
    """Hranice souběhu jednoho DNS senzoru (posudek V2).

    Dřív každé TCP spojení drželo vlákno a soket navždy: jedno zařízení v LAN s ~1000
    nečinnými spojeními vyčerpalo deskriptory a všichni dostávali SERVFAIL. Teď:
      - TCP dotaz musí dorazit celý do TCP_IDLE s (celkový termín, ne na jeden recv -
        jinak by šlo posílat po bajtu a slot držet hodiny),
      - TCP má vlastní strop (celkem i na jednu IP) - zahlcení TCP nesebere místo UDP,
      - UDP má strop souběžných dotazů celkem i na jednu IP (při pomalém upstreamu každý
        drží vlákno pár sekund); dotaz nad strop se zahodí a klient ho za chvíli zopakuje.
    """
    TCP_IDLE = 5.0
    TCP_MAX = 64
    TCP_PER_CLIENT = 16
    TCP_BACKLOG = 128
    UDP_MAX = 256
    UDP_PER_CLIENT = 64
    LOG_EVERY = 60.0

    def __init__(self):
        self._lock = threading.Lock()
        self.max = {"tcp": self.TCP_MAX, "udp": self.UDP_MAX}
        self.per_client = {"tcp": self.TCP_PER_CLIENT, "udp": self.UDP_PER_CLIENT}
        self.active = {"tcp": 0, "udp": 0}
        self.by_client: dict[str, dict[str, int]] = {"tcp": defaultdict(int), "udp": defaultdict(int)}
        self.rejected = 0
        self._last_log = 0.0
        self._since_log = 0

    @property
    def tcp_by_client(self) -> dict[str, int]:
        return self.by_client["tcp"]

    def take(self, kind: str, ip: str) -> bool:
        with self._lock:
            if self.active[kind] < self.max[kind] and self.by_client[kind][ip] < self.per_client[kind]:
                self.active[kind] += 1
                self.by_client[kind][ip] += 1
                return True
            if not self.by_client[kind][ip]:
                del self.by_client[kind][ip]
            self.rejected += 1
            self._since_log += 1
            now = time.monotonic()
            if now - self._last_log >= self.LOG_EVERY:
                log.warning("DNS je přetížené: odmítnuto %d dotazů/spojení (naposledy %s od %s). "
                            "Ostatní zařízení dál dostávají odpovědi.", self._since_log, kind.upper(), ip)
                self._last_log, self._since_log = now, 0
            return False

    def release(self, kind: str, ip: str) -> None:
        with self._lock:
            self.active[kind] -= 1
            self.by_client[kind][ip] -= 1
            if self.by_client[kind][ip] <= 0:
                del self.by_client[kind][ip]


def question_end(packet: bytes) -> int | None:
    """Konec první otázky v DNS zprávě (za QTYPE a QCLASS), nebo None."""
    i = 12
    while i < len(packet):
        n = packet[i]
        if n == 0:
            return i + 5 if i + 5 <= len(packet) else None
        if n & 0xC0:
            return None                      # komprese v dotazu nebývá
        i += n + 1
    return None


def plausible_answer(raw: bytes, packet: bytes) -> bool:
    """Odpověď, které dnslib nerozumí, se předá klientovi jen když vypadá jako odpověď
    právě na tenhle dotaz: příznak odpovědi, stejné ID a stejná otázka."""
    if len(raw) < 12 or len(packet) < 12 or raw[:2] != packet[:2] or not raw[2] & 0x80:
        return False
    end = question_end(packet)
    if end is None:
        return True                          # dotaz bez čitelné otázky: stačí ID a příznak odpovědi
    return len(raw) >= end and raw[4:6] == packet[4:6] and raw[12:end] == packet[12:end]


def is_response(data: bytes) -> bool:
    return len(data) >= 3 and bool(data[2] & 0x80)


def servfail_for(data: bytes) -> bytes | None:
    """Minimální SERVFAIL ke zprávě, které dnslib nerozumí: stejné ID, příznak odpovědi,
    bez otázek. Kratší než hlavička = nedá se odpovědět."""
    if len(data) < 12:
        return None
    flags = (data[2] & 0x79) | 0x80                 # QR=1, opcode a RD zachovat
    return data[:2] + bytes([flags, 0x80 | 2]) + b"\x00" * 8     # RA=1, RCODE=SERVFAIL


class GuardedHandler(DNSHandler):
    """DNSHandler z dnslib s termínem pro TCP a stropem souběhu (viz _Limits).

    ``get_reply``: klient má vždy dostat odpověď routeru beze změny. dnslib se používá jen na
    čtení (záznam dotazu); když dotazu nebo odpovědi nerozumí nebo ji neumí znovu sbalit,
    pošle se odpověď routeru tak, jak přišla, případně se dotaz přepošle jako surová data."""

    upstream_raw: bytes | None = None
    upstream_tried = False
    query_raw: bytes | None = None

    def get_reply(self, data):
        self.upstream_raw = None
        self.upstream_tried = False
        self.query_raw = bytes(data)
        try:
            rdata = super().get_reply(data)
        except Exception as exc:
            if self.upstream_raw is not None:
                return self.upstream_raw
            fail = servfail_for(self.query_raw)
            if self.upstream_tried and fail is not None:
                return fail                  # upstreamy už se zkoušely - neptat se jich podruhé
            log.debug("DNS: dotazu nerozumím (%s), přeposílám beze změny", exc)
            return self._forward_raw(self.query_raw)
        if self.upstream_raw is not None:
            return self.upstream_raw
        return rdata

    def _forward_raw(self, data: bytes) -> bytes:
        res = self.server.resolver
        tcp = self.protocol == "tcp"
        for host, port in getattr(res, "upstreams", []):
            try:
                raw = query_upstream(data, host, port, tcp=tcp, timeout=res.timeout,
                                     resend=getattr(res, "resend", RESEND_AFTER))
            except Exception as exc:
                log.debug("Upstream %s:%s selhal (surový dotaz): %s", host, port, exc)
                continue
            if plausible_answer(raw, data):
                return raw
            log.debug("Upstream %s:%s poslal nesmyslnou odpověď (surový dotaz)", host, port)
        fail = servfail_for(data)
        if fail is None:
            raise DNSError("Dotaz kratší než hlavička DNS")
        return fail

    def handle(self):
        limits: _Limits = self.server.limits
        ip = self.client_address[0]
        kind = "tcp" if self.server.socket_type == socket.SOCK_STREAM else "udp"
        if not limits.take(kind, ip):
            return                                      # UDP: zahodit, TCP: spojení se hned zavře
        try:
            if kind == "tcp":
                self._handle_tcp(limits)
            elif not is_response(self.request[0]):
                super().handle()                        # odpověď místo dotazu se zahodí (žádný ping-pong)
        except (OSError, socket.timeout, DNSError):
            pass                                        # nečinné / přerušené spojení, vadný paket
        finally:
            limits.release(kind, ip)

    def _handle_tcp(self, limits: "_Limits") -> None:
        self.protocol = "tcp"
        deadline = time.monotonic() + limits.TCP_IDLE

        def recv() -> bytes:
            left = deadline - time.monotonic()
            if left <= 0:
                raise socket.timeout("TCP dotaz nedorazil včas")
            self.request.settimeout(left)
            return self.request.recv(8192)

        data = b""
        while len(data) < 2:
            chunk = recv()
            if not chunk:
                return
            data += chunk
        length = struct.unpack("!H", data[:2])[0]
        while len(data) - 2 < length:
            chunk = recv()
            if not chunk:
                return
            data += chunk
        if is_response(data[2:2 + length]):
            return                                      # odpověď místo dotazu - neodpovídat
        # termín platí jen pro čtení dotazu - dotaz na upstream má vlastní timeout
        rdata = self.get_reply(data[2:2 + length])
        self.request.settimeout(limits.TCP_IDLE)
        self.request.sendall(struct.pack("!H", len(rdata)) + rdata)


def address_present(ip: str | None) -> bool:
    """Je adresa pořád přiřazená některému rozhraní tohoto počítače? Když to nejde zjistit,
    raději ano (běžící DNS se kvůli chybě zjišťování nevypne)."""
    if not ip:
        return False
    try:
        import psutil
        return any(a.address.split("%")[0] == ip for addrs in psutil.net_if_addrs().values() for a in addrs)
    except Exception:
        return True


class DNSSensor:
    """Spouští UDP+TCP server. ``listen = "auto"`` znamená IP adresu tohoto počítače v místní
    síti (rozhraní s výchozí cestou). Na Linuxu tak Hlídač nekoliduje se systemd-resolved,
    který drží 127.0.0.53:53. Hlídací vlákno server spustí, až síť naběhne (po startu PC),
    a přesune ho, když počítač dostane jinou IP."""

    WATCH_SECONDS = 30

    def __init__(self, cfg: Config, recorder: Recorder):
        self.cfg = cfg
        self.resolver = ForwardingResolver(cfg.dns_upstream, cfg.dns_timeout, recorder,
                                           resend=getattr(cfg, "dns_resend", True))
        self.limits = _Limits()
        self._vpn_logged: str | None = None
        self.servers: list[DNSServer] = []
        self.error: str | None = None
        self.address: str | None = None
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._watch: threading.Thread | None = None

    @property
    def auto(self) -> bool:
        return self.cfg.dns_listen.strip().lower() == "auto"

    def wanted_address(self) -> str | None:
        if not self.auto:
            return self.cfg.dns_listen
        hint = self.resolver.upstreams[0][0] if self.resolver.upstreams else None
        ip = netutil.local_ip(hint)
        if netutil.vpn_active and ip != self._vpn_logged:
            self._vpn_logged = ip
            log.warning("Výchozí cesta vede přes VPN – DNS pro domácnost zůstává na %s. Pokud VPN blokuje "
                        "místní síť, zapni v ní povolení místní sítě (LAN).", ip)
        elif not netutil.vpn_active:
            self._vpn_logged = None
        return None if ip == "127.0.0.1" else ip  # local_ip() bez sítě vrací 127.0.0.1

    def start(self) -> None:
        self._stop.clear()
        try:
            self.check()
        except Exception as exc:   # hlídací vlákno to za chvíli zkusí znovu
            self.error = f"DNS senzor nejde spustit: {' '.join(str(exc).split())[:200]}"
            log.exception("Spuštění DNS senzoru selhalo")
        if self._watch is None:
            self._watch = threading.Thread(target=self._watchdog, name="dns-watch", daemon=True)
            self._watch.start()

    def _watchdog(self) -> None:
        while not self._stop.wait(self.WATCH_SECONDS):
            try:
                self.check()
            except Exception:
                log.exception("Kontrola DNS senzoru selhala")

    def check(self) -> None:
        """Spustí server, pokud neběží, nebo ho přesune na novou IP (listen = "auto")."""
        with self._lock:
            if self._stop.is_set():
                return
            addr = self.wanted_address()
            if addr is None:
                if self.servers and self.running and address_present(self.address):
                    # zjištění IP krátce selhalo, ale adresa na počítači pořád je - běžící DNS nerušit
                    return
                self._close()
                self.error = "Čekám na připojení k síti (počítač zatím nemá IP adresu v místní síti)."
                return
            if self.servers and addr == self.address and self.running:
                return
            if self.servers:
                log.info("DNS senzor: adresa se změnila %s -> %s, přesouvám", self.address, addr)
            self._close()
            self._open(addr)

    def _open(self, addr: str) -> None:
        logger = _QuietLogger()
        try:
            for tcp in (False, True):
                srv = DNSServer(self.resolver, address=addr, port=self.cfg.dns_port, tcp=tcp,
                                logger=logger, handler=GuardedHandler)
                srv.server.limits = self.limits
                srv.server.daemon_threads = True
                if tcp:   # výchozí fronta 5 spojení: při zahlcení by čekali i ostatní
                    srv.server.socket.listen(_Limits.TCP_BACKLOG)
                srv.start_thread()
                self.servers.append(srv)
            self.address = addr
            self.error = None
            log.info("DNS senzor poslouchá na %s:%s (upstream %s)",
                     addr, self.cfg.dns_port, ", ".join(self.cfg.dns_upstream))
        except OSError as exc:
            self._close()
            self.error = f"Nelze otevřít port {self.cfg.dns_port} na {addr}: {exc}. " + _bind_hint(exc)
            log.error(self.error)
        except Exception as exc:
            self._close()
            self.error = f"DNS senzor nejde spustit na {addr}: {' '.join(str(exc).split())[:200]}"
            log.exception(self.error)

    def _close(self) -> None:
        for srv in self.servers:
            try:
                srv.stop()
                srv.server.server_close()
            except Exception:
                pass
        self.servers = []
        self.address = None

    def stop(self) -> None:
        self._stop.set()
        with self._lock:
            self._close()

    @property
    def running(self) -> bool:
        return bool(self.servers) and all(s.isAlive() for s in self.servers)


def _bind_hint(exc: OSError) -> str:
    if exc.errno == errno.EACCES:
        return ("Na Linuxu smí port pod 1024 otevřít jen služba s oprávněním CAP_NET_BIND_SERVICE - "
                "spouštěj Hlídač jako službu (sudo systemctl start hlidac), ne ručně.")
    if exc.errno == errno.EADDRINUSE:
        return ("Port drží jiný program (zjistíš: sudo ss -lunp 'sport = :53'). Na Linuxu je to často "
                "systemd-resolved, pokud je v hlidac.toml listen = \"0.0.0.0\" - nastav listen = \"auto\".")
    if exc.errno == errno.EADDRNOTAVAIL:
        return "Tento počítač takovou IP adresu nemá - v hlidac.toml nastav listen = \"auto\"."
    return ""
