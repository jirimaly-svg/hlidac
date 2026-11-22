"""DNS senzor: malý přeposílací DNS server, který si zapíše každý dotaz.

Zařízení v síti se ptají Hlídače (router jim ho přidělí v DHCP jako DNS),
Hlídač dotaz zaznamená a beze změny přepošle na upstream (výchozí router).
Odpověď se vrací tak, jak přišla - monitoring nic neblokuje ani nemění.
"""
from __future__ import annotations

import logging
import time

from dnslib import DNSRecord, QTYPE, RCODE
from dnslib.server import BaseResolver, DNSHandler, DNSLogger, DNSServer

from .config import Config
from .store import QueryEvent, Recorder

log = logging.getLogger(__name__)


class ForwardingResolver(BaseResolver):
    def __init__(self, upstreams: list[str], timeout: float, recorder: Recorder):
        self.upstreams = [self._split(u) for u in upstreams]
        self.timeout = timeout
        self.recorder = recorder
        self.errors = 0

    @staticmethod
    def _split(addr: str) -> tuple[str, int]:
        if ":" in addr and addr.count(":") == 1:
            host, port = addr.split(":")
            return host, int(port)
        return addr, 53

    def resolve(self, request: DNSRecord, handler: DNSHandler) -> DNSRecord:
        client_ip = handler.client_address[0]
        if client_ip.startswith("::ffff:"):
            client_ip = client_ip[7:]
        tcp = handler.protocol == "tcp"
        t0 = time.perf_counter()
        reply = None
        for host, port in self.upstreams:
            try:
                raw = request.send(host, port, tcp=tcp, timeout=self.timeout)
                reply = DNSRecord.parse(raw)
                break
            except Exception as exc:  # timeout, síť
                log.debug("Upstream %s:%s selhal: %s", host, port, exc)
        if reply is None:
            self.errors += 1
            reply = request.reply()
            reply.header.rcode = RCODE.SERVFAIL
        latency = int((time.perf_counter() - t0) * 1000)

        for q in request.questions:
            self.recorder.submit(QueryEvent(
                ts=int(time.time()),
                client_ip=client_ip,
                qname=str(q.qname),
                qtype=QTYPE.get(q.qtype, str(q.qtype)),
                rcode=RCODE.get(reply.header.rcode, str(reply.header.rcode)),
                latency_ms=latency,
            ))
        return reply


class _QuietLogger(DNSLogger):
    def __init__(self):
        super().__init__(log="-request,-reply,-truncated,-data,-recv,-send", prefix=False)

    def log_error(self, handler, e):
        log.warning("DNS chyba od %s: %s", handler.client_address[0], e)


class DNSSensor:
    def __init__(self, cfg: Config, recorder: Recorder):
        self.cfg = cfg
        self.resolver = ForwardingResolver(cfg.dns_upstream, cfg.dns_timeout, recorder)
        self.servers: list[DNSServer] = []
        self.error: str | None = None

    def start(self) -> None:
        logger = _QuietLogger()
        try:
            for tcp in (False, True):
                srv = DNSServer(self.resolver, address=self.cfg.dns_listen, port=self.cfg.dns_port,
                                tcp=tcp, logger=logger)
                srv.start_thread()
                self.servers.append(srv)
            log.info("DNS senzor poslouchá na %s:%s (upstream %s)",
                     self.cfg.dns_listen, self.cfg.dns_port, ", ".join(self.cfg.dns_upstream))
        except OSError as exc:
            self.error = (f"Nelze otevřít port {self.cfg.dns_port}: {exc}. "
                          "Běží aplikace jako správce? Neobsazuje port jiný program?")
            log.error(self.error)

    def stop(self) -> None:
        for srv in self.servers:
            try:
                srv.stop()
            except Exception:
                pass

    @property
    def running(self) -> bool:
        return bool(self.servers) and all(s.isAlive() for s in self.servers)
