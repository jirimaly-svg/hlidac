"""Hlídač hlídá sám sebe.

1. Zevnitř (bez dalších služeb): každou minutu zapíše "jsem naživu" (settings.alive_ts).
   Při startu se podívá, jak dlouho neběžel; delší mezera = upozornění (pád, vypnutý počítač,
   výpadek proudu). Totéž, když DNS senzor delší dobu neběží - pak zařízení v síti nemají internet.
2. Zvenku (volitelně): každých 5 minut zavolá adresu externí hlídací služby (healthchecks.io,
   Uptime Kuma…). Když volání přestanou chodit, služba pošle upozornění sama - to jediné
   funguje, i když Hlídač nebo celé PC úplně stojí.
   Volá se jen tehdy, když je Hlídač v pořádku (DNS senzor běží), takže výpadek DNS se
   ohlásí také. Na healthchecks.io se navíc při problému volá adresa s /fail (okamžité upozornění).
"""
from __future__ import annotations

import logging
import threading
import time
import urllib.request
from datetime import datetime
from urllib.parse import urlsplit

from .db import Database, now
from .store import add_alert

log = logging.getLogger(__name__)

TICK = 60
GAP_ALERT = 10 * 60          # mezera v běhu delší než tohle = upozornění při startu
DNS_DOWN_ALERT = 5 * 60      # DNS senzor neběží déle než tohle = upozornění
PING_EVERY = 5 * 60


def fmt_duration(sec: int) -> str:
    m = max(1, round(sec / 60))
    if m < 60:
        return f"{m} min"
    h, m = divmod(m, 60)
    if h < 48:
        return f"{h} h {m} min" if m else f"{h} h"
    return f"{h // 24} dní {h % 24} h"


def valid_ping_url(url: str) -> bool:
    p = urlsplit(url.strip())
    return p.scheme in ("https", "http") and bool(p.netloc)


def check_startup_gap(db: Database, ts: int | None = None) -> int | None:
    """Volá se při startu. Vrací délku mezery (s), pokud se kvůli ní vytvořilo upozornění."""
    ts = ts or now()
    alive = int(db.get_setting("alive_ts") or 0)
    clean = db.get_setting("clean_stop") == "1"
    db.set_setting("clean_stop", "0")
    db.set_setting("alive_ts", str(ts))
    if not alive or ts - alive < GAP_ALERT:
        return None
    gap = ts - alive
    why = ("Hlídač byl ukončen nebo počítač vypnut" if clean else
           "Hlídač spadl nebo počítač přišel o proud / zamrzl")
    with db.session() as conn:
        add_alert(conn, "health", "info" if clean else "warn",
                  f"Hlídač neběžel {fmt_duration(gap)}",
                  detail={"od": datetime.fromtimestamp(alive).strftime("%d.%m. %H:%M"),
                          "do": datetime.fromtimestamp(ts).strftime("%d.%m. %H:%M"),
                          "příčina": why}, ts=ts)
    log.warning("Hlídač neběžel %s (%s)", fmt_duration(gap), why)
    return gap


class HealthMonitor:
    def __init__(self, db: Database, dns, trial: bool = False):
        self.db = db
        self.dns = dns
        self.trial = trial
        self._stop = threading.Event()
        self._dns_down_since: float | None = None
        self._dns_alerted = False
        self._last_ping = 0.0
        self.last_ping_ok: int | None = None
        self.last_ping_error: str | None = None

    def start(self) -> None:
        threading.Thread(target=self._run, name="health", daemon=True).start()

    def stop(self, clean: bool = True) -> None:
        self._stop.set()
        if clean:
            self.db.set_setting("alive_ts", str(now()))
            self.db.set_setting("clean_stop", "1")

    def _run(self) -> None:
        while not self._stop.wait(TICK):
            try:
                self.tick()
            except Exception:
                log.exception("Kontrola stavu selhala")

    def tick(self, t: float | None = None) -> None:
        t = t or time.time()
        self.db.set_setting("alive_ts", str(int(t)))
        healthy = self._check_dns(t)
        url = (self.db.get_setting("health_ping_url") or "").strip()
        if url and not self.trial and (t - self._last_ping >= PING_EVERY or not healthy):
            self._ping(url, healthy, t)

    def _check_dns(self, t: float) -> bool:
        if self.dns.running:
            if self._dns_alerted:
                with self.db.session() as conn:
                    add_alert(conn, "health", "info", "DNS senzor znovu běží",
                              detail={"neběžel": fmt_duration(int(t - (self._dns_down_since or t)))})
            self._dns_down_since, self._dns_alerted = None, False
            return True
        if self._dns_down_since is None:
            self._dns_down_since = t
        if not self._dns_alerted and not self.trial and t - self._dns_down_since >= DNS_DOWN_ALERT:
            self._dns_alerted = True
            with self.db.session() as conn:
                add_alert(conn, "health", "high", "DNS senzor neběží – zařízení v síti možná nemají internet",
                          detail={"chyba": self.dns.error or "neznámá"})
        return False

    def _ping(self, url: str, healthy: bool, t: float) -> None:
        if not healthy:
            if "hc-ping.com" not in url:
                return            # jiné služby /fail neznají - stačí, že volání přestanou chodit
            if t - self._last_ping < PING_EVERY:
                return            # /fail stačí jednou za 5 minut
            url = url.rstrip("/") + "/fail"
        self._last_ping = t
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Hlidac"})
            with urllib.request.urlopen(req, timeout=15) as r:  # noqa: S310 (adresu zadal uživatel)
                r.read(64)
            self.last_ping_ok, self.last_ping_error = int(t), None
        except Exception as exc:
            from .notify import describe_error
            self.last_ping_error = f"{datetime.now():%d.%m. %H:%M}: {describe_error(exc, '')}"
            log.warning("Volání hlídací služby selhalo: %s", exc)
