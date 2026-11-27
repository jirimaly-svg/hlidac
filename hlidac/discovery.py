"""Discovery: pravidelně hledá zařízení v síti (ARP) a doplňuje jejich jména."""
from __future__ import annotations

import logging
import threading

from . import netutil
from .config import Config
from .db import Database, now
from .store import Recorder, upsert_device

log = logging.getLogger(__name__)


class Discovery:
    def __init__(self, db: Database, cfg: Config, recorder: Recorder):
        self.db = db
        self.cfg = cfg
        self.recorder = recorder
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self.last_scan: int | None = None
        self.last_count = 0
        self.subnet = cfg.discovery_subnet or None
        self.error: str | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="discovery", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def scan_now(self) -> None:
        self._wake.set()

    @property
    def enabled(self) -> bool:
        return self.cfg.discovery_enabled

    def _run(self) -> None:
        if not self.enabled:
            log.info("Vyhledávání zařízení v síti je vypnuté (discovery.enabled / HLIDAC_DISCOVERY)")
            return
        while not self._stop.is_set():
            try:
                self.scan()
            except Exception as exc:
                self.error = str(exc)
                log.exception("Sken sítě selhal")
            self._wake.wait(self.cfg.discovery_interval)
            self._wake.clear()

    def scan(self) -> int:
        subnet = self.cfg.discovery_subnet or netutil.default_subnet()
        self.subnet = subnet
        netutil.poke_subnet(subnet)
        table = netutil.read_arp_table()
        self.recorder.update_arp(table)
        own_ip = netutil.local_ip()
        ts = now()
        found = 0
        with self.db.session() as conn:
            # Při úplně prvním skenu nehlásíme "nové zařízení" - všechno je nové.
            first_run = conn.execute("SELECT COUNT(*) FROM devices WHERE is_self=0").fetchone()[0] == 0
            for ip, mac in table.items():
                if not self._in_subnet(ip, subnet):
                    continue
                upsert_device(conn, ip, mac, ts, is_self=(ip == own_ip), alert_new=not first_run)
                found += 1
            upsert_device(conn, own_ip, netutil.own_mac(), ts, is_self=True)
            # Router (upstream DNS / brána) pojmenujeme, pokud ho uživatel nepřejmenoval
            gw = self.cfg.dns_upstream[0].split(":")[0] if self.cfg.dns_upstream else None
            if gw:
                conn.execute("UPDATE devices SET name='Router', type='router' "
                             "WHERE ip=? AND name IS NULL AND is_self=0", (gw,))
            missing = conn.execute(
                "SELECT id, ip FROM devices WHERE hostname IS NULL AND ip IS NOT NULL AND last_seen >= ?",
                (ts - 3600,),
            ).fetchall()
        upstream = self.cfg.dns_upstream[0].split(":")[0] if self.cfg.dns_upstream else None
        if upstream:
            for row in missing:
                name = netutil.reverse_dns(row["ip"], upstream)
                if name:
                    with self.db.session() as conn:
                        conn.execute("UPDATE devices SET hostname=? WHERE id=?", (name, row["id"]))
        self.last_scan = ts
        self.last_count = found
        self.error = None
        log.info("Sken %s: %d zařízení", subnet, found)
        return found

    @staticmethod
    def _in_subnet(ip: str, subnet: str) -> bool:
        import ipaddress
        try:
            return ipaddress.ip_address(ip) in ipaddress.ip_network(subnet, strict=False)
        except ValueError:
            return False
