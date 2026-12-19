"""Hlídač hlídá sám sebe.

1. Zevnitř (bez dalších služeb): každou minutu zapíše "jsem naživu" (settings.alive_ts).
   Při startu se podívá, jak dlouho neběžel; delší mezera = upozornění (pád, vypnutý počítač,
   výpadek proudu). Totéž, když DNS senzor delší dobu neběží - pak zařízení v síti nemají internet.
2. Zvenku (volitelně): každých 5 minut zavolá adresu externí hlídací služby (healthchecks.io,
   Uptime Kuma…). Když volání přestanou chodit, služba pošle upozornění sama - to jediné
   funguje, i když Hlídač nebo celé PC úplně stojí.
   Volá se jen tehdy, když je Hlídač v pořádku (DNS senzor běží), takže výpadek DNS se
   ohlásí také. Na healthchecks.io se navíc při problému volá adresa s /fail (okamžité upozornění).
3. Zdraví samotného Hlídače (A6): paměť procesu (RSS, každých 5 minut, upozornění nad prahem) a v hodinové
   údržbě (``hourly``) rozbor, proč je DNS pomalé (``dns_rozbor``), a vzorek zápisů na SD kartu - obojí
   jen pro stránku Stav.
"""
from __future__ import annotations

import json
import logging
import threading
import time
import urllib.request
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

from . import sysinfo, vytizeni
from .db import Database, now
from .store import add_alert

log = logging.getLogger(__name__)

TICK = 60
GAP_ALERT = 10 * 60          # mezera v běhu delší než tohle = upozornění při startu
DNS_DOWN_ALERT = 5 * 60      # DNS senzor neběží déle než tohle = upozornění
PING_EVERY = 5 * 60
PROBE_NAME = "hlidac-kontrola.invalid"   # Recorder ho nezaznamenává (stejně jako releases.sh probe)
PROBE_FAILS = 3              # tolik neodpovězených kontrol po sobě = DNS je zaseknuté
WATCHDOG_STALE = 5 * 60      # bez úspěšné kontroly déle než tohle -> systemd Hlídač restartuje
STUCK_ALERT_EVERY = 3600     # upozornění na zaseknuté DNS nejvýš jednou za hodinu (i přes restarty)
POWER_EVERY = 5 * 60         # napájení a teplotu Raspberry Pi kontrolovat každých 5 minut
TEMP_ALERT_EVERY = 6 * 3600  # upozornění na přehřátí nejvýš jednou za 6 hodin (i přes restarty)
OS_EVERY = 3600              # výsledek noční kontroly aktualizací systému číst jednou za hodinu
OS_ALERT_EVERY = 7 * 86400   # bezpečnostní aktualizace připomenout nejvýš jednou týdně
IPV6_EVERY = 3600            # IPv6 v domácí síti kontrolovat jednou za hodinu (upozornění nejvýš 1× za 24 h)
BOOT_ID = Path("/proc/sys/kernel/random/boot_id")
MEM_EVERY = 5 * 60           # paměť procesu Hlídače kontrolovat každých 5 minut
ZDRAVI_ALERT_EVERY = 6 * 3600  # upozornění na velkou paměť nejvýš jednou za 6 hodin (i přes restarty)
PROBE_COUNT = 3              # kolikrát se v údržbě zeptat přímo routeru, když měření LTE neběží
POWER_GRACE = 15 * 60        # po obnovení proudu tak dlouho navazující výpadky jen připsat k výpadku proudu


def boot_id(path: Path = BOOT_ID) -> str:
    """Identifikátor běhu systému: příznak „podpětí od startu“ se maže až restartem Raspberry Pi."""
    try:
        return path.read_text().strip() or "?"
    except OSError:
        return "?"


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


def boot_time(path: Path = Path("/proc/stat")) -> int | None:
    """Čas startu systému (řádek ``btime`` v /proc/stat, unixové sekundy). Jinde než v Linuxu None."""
    try:
        for line in path.read_text().splitlines():
            if line.startswith("btime "):
                return int(line.split()[1])
    except (OSError, ValueError, IndexError):
        return None
    return None


def _od_do(start: int, end: int) -> tuple[str, str]:
    """Hodiny „HH:MM“; přes půlnoc nebo delší než den i datum („d. m. HH:MM“)."""
    a, b = datetime.fromtimestamp(start), datetime.fromtimestamp(end)
    if a.date() == b.date() and end - start < 86400:
        return f"{a:%H:%M}", f"{b:%H:%M}"
    return f"{a.day}. {a.month}. {a:%H:%M}", f"{b.day}. {b.month}. {b:%H:%M}"


SYNCED = Path("/run/systemd/timesync/synchronized")


def clock_synced(path: Path = SYNCED) -> bool:
    """Jsou hodiny seřízené z internetu? Raspberry Pi nemá hodiny s baterií: po výpadku proudu
    startuje s uloženým (starším) časem, dokud se nespojí s NTP. Bez systemd-timesyncd True."""
    return path.exists() or not path.parent.is_dir()


def _power_outage(db: Database, start: int, end: int, ts: int, related: list | None = None) -> None:
    """Zapíše výpadek proudu (od–do) a jedno upozornění. Běží i pro krátké výpadky pod GAP_ALERT."""
    end = max(end, start)
    dur = end - start
    od, do = _od_do(start, end)
    with db.session() as conn:
        conn.execute("INSERT INTO power_outages(start_ts, end_ts, related) VALUES(?,?,?)",
                     (start, end, json.dumps(related, ensure_ascii=False) if related else None))
        detail = {"od": od, "do": do, "délka": fmt_duration(dur)}
        if related:
            detail["navazuje"] = ", ".join(x["text"] for x in related)
        add_alert(conn, "power_outage", "warn", f"Výpadek proudu {od}–{do} ({fmt_duration(dur)})",
                  detail=detail, ts=ts)
    db.set_setting("power_restored_ts", str(ts))
    log.warning("Výpadek proudu %s–%s (%s)", od, do, fmt_duration(dur))


def finish_power_outage(db: Database, ts: int | None = None, btime: int | None = None,
                        synced: bool | None = None) -> bool:
    """Dokončí čekající výpadek proudu (settings.power_pending), jakmile jsou hodiny seřízené.
    Konec výpadku = start systému (btime se po seřízení hodin přepočítá na správný čas).
    Volá se při startu a pak každou minutu z HealthMonitor.tick. Vrací True, když zapsal."""
    pending = int(db.get_setting("power_pending") or 0)
    if not pending:
        return False
    if not (clock_synced() if synced is None else synced):
        return False
    ts = int(ts or now())
    end = btime or boot_time() or ts
    raw = db.get_setting("power_pending_related")
    related = json.loads(raw) if raw else None
    _power_outage(db, pending, end, ts, related)
    db.set_setting("power_pending", "")
    db.set_setting("power_pending_related", "")
    return True


def power_related(conn, kind: str, text: str, ts: int, since: int | None = None) -> bool:
    """Navazující výpadek (čidlo nehlásí, výpadek LTE, web neběží) má stejnou příčinu jako výpadek proudu?
    True, když výpadek proudu čeká na seřízení hodin (power_pending), když je `ts` do POWER_GRACE
    po jeho zápisu (power_restored_ts), nebo když `since` spadá do výpadku či jeho okna.
    Pak připíše {"druh", "text"} k výpadku proudu a volající upozornění nevytvoří."""
    def setting(key):
        row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row[0] if row and row[0] else ""
    item = {"druh": kind, "text": text}
    if setting("power_pending"):
        raw = setting("power_pending_related")
        seznam = json.loads(raw) if raw else []
        if item not in seznam:                   # kontroly se opakují: stejný výpadek zapsat jednou
            seznam.append(item)
        conn.execute("INSERT INTO settings(key, value) VALUES('power_pending_related', ?) "
                     "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (json.dumps(seznam, ensure_ascii=False),))
        return True
    restored = int(setting("power_restored_ts") or 0)
    if not restored:
        return False
    last = conn.execute("SELECT id, start_ts, end_ts, related FROM power_outages ORDER BY id DESC LIMIT 1").fetchone()
    if last is None:
        return False
    v_okne = restored <= ts <= restored + POWER_GRACE
    navazuje = since is not None and last[1] <= since <= last[2] + POWER_GRACE
    if not (v_okne or navazuje):
        return False
    seznam = json.loads(last[3]) if last[3] else []
    if item not in seznam:
        seznam.append(item)
    conn.execute("UPDATE power_outages SET related=? WHERE id=?",
                 (json.dumps(seznam, ensure_ascii=False), last[0]))
    return True


def power_outages(db: Database, limit: int = 10) -> list[dict]:
    """Posledních `limit` výpadků proudu pro stránku Stav systému (nejnovější první)."""
    with db.session() as conn:
        rows = conn.execute("SELECT start_ts, end_ts, related FROM power_outages ORDER BY id DESC LIMIT ?",
                            (limit,)).fetchall()
    out = []
    for start, end, related in rows:
        od, do = _od_do(start, end)
        out.append({"od": od, "do": do, "delka": fmt_duration(end - start),
                    "navazuje": [x.get("text", "") for x in json.loads(related)] if related else []})
    return out


def outage_spans(db: Database, hours: int = 24 * 7, now: float | None = None) -> list[list[int]]:
    """Výpadky proudu za posledních `hours` hodin jako [[od, do], …] (unixový čas) pro popisek v grafech čidel.
    Chyba čtení = prázdný seznam: graf se jen nakreslí bez pruhů."""
    since = int(now or time.time()) - hours * 3600
    try:
        with db.session() as conn:
            rows = conn.execute("SELECT start_ts, end_ts FROM power_outages WHERE end_ts>=? ORDER BY start_ts",
                                (since,)).fetchall()
        return [[int(a), int(b)] for a, b in rows]
    except Exception:       # graf nesmí spadnout kvůli pomocnému údaji
        log.exception("výpadky proudu pro graf se nepodařilo načíst")
        return []


def check_startup_gap(db: Database, ts: int | None = None, btime: int | None = None,
                      boot: str | None = None, synced: bool | None = None) -> int | None:
    """Volá se při startu. Vrací délku mezery (s), pokud se kvůli ní vytvořilo upozornění
    (u výpadku proudu délku od posledního „žiju“).
    Výpadek proudu = systém se mezitím restartoval (jiné boot_id) bez řádného ukončení Hlídače.
    Porovnání podle boot_id, ne podle času: Raspberry Pi bez hodin s baterií startuje se starým časem.
    Zapíše se do power_outages místo upozornění „Hlídač neběžel“, až budou hodiny seřízené."""
    ts = ts or now()
    alive = int(db.get_setting("alive_ts") or 0)
    clean = db.get_setting("clean_stop") == "1"
    boot = boot or boot_id()
    prev_boot = db.get_setting("boot_id") or ""
    db.set_setting("clean_stop", "0")
    db.set_setting("alive_ts", str(ts))
    if boot != "?":
        db.set_setting("boot_id", boot)
    if not alive:
        return None
    if prev_boot and boot != "?":
        restarted = boot != prev_boot
    else:                       # první start s touto verzí (boot_id ještě neuložené): podle času
        btime = btime if btime is not None else boot_time()
        restarted = bool(btime and btime > alive)
    if not clean and restarted:
        db.set_setting("power_pending", str(alive))
        db.set_setting("power_pending_related", "")
        finish_power_outage(db, ts, btime, synced)
        return max(0, ts - alive)
    if ts - alive < GAP_ALERT:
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
        self._last_power = 0.0
        self._last_os = 0.0
        self._last_ipv6 = 0.0
        self._last_mem = 0.0
        self._rss_saved_hour = 0
        self._rss_saved_peak = 0
        self._last_load = 0.0
        self.load_sampler = vytizeni.Sampler()
        self.last_ping_ok: int | None = None
        self.last_ping_error: str | None = None
        self._probe_fails = 0
        self.last_good = time.time()       # poslední kontrola, po které je DNS v pořádku (nebo nejde restartem pomoci)
        self._good_mono = time.monotonic() # totéž v monotónním čase (uspání PC, skok hodin nevadí)

    def _good(self, t: float) -> None:
        self.last_good, self._good_mono = t, time.monotonic()

    def watchdog_ok(self) -> bool:
        """Pro hlídacího psa systemd: False = DNS je zaseknuté (nebo se zasekla tahle kontrola)."""
        return time.monotonic() - self._good_mono < WATCHDOG_STALE

    def probe_dns(self) -> bool:
        """Skutečný dotaz na vlastní DNS. Jakákoli odpověď (i SERVFAIL při výpadku LTE) = DNS žije."""
        from dnslib import DNSRecord
        addr = getattr(self.dns, "address", None)
        if not addr:
            return True
        addr = {"0.0.0.0": "127.0.0.1", "::": "::1"}.get(addr, addr)   # na „všech adresách“ se ptát loopbacku
        upstreams = max(1, len(getattr(self.dns.resolver, "upstreams", []) or [1]))
        timeout = float(self.dns.cfg.dns_timeout) * upstreams + 2
        try:
            DNSRecord.parse(DNSRecord.question(PROBE_NAME).send(addr, self.dns.cfg.dns_port, timeout=timeout))
            return True
        except Exception:
            return False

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
        # DNS nejdřív: chyba databáze (plný disk) nesmí vypadat jako zaseknuté DNS a vést k restartům
        healthy = self._check_dns(t)
        self.db.set_setting("alive_ts", str(int(t)))
        if not self.trial:
            try:
                finish_power_outage(self.db, int(t))   # čekající výpadek proudu: zapsat po seřízení hodin
            except Exception:
                log.exception("Zápis výpadku proudu selhal")
        url = (self.db.get_setting("health_ping_url") or "").strip()
        if url and not self.trial and (t - self._last_ping >= PING_EVERY or not healthy):
            self._ping(url, healthy, t)
        if not self.trial and t - self._last_power >= POWER_EVERY:
            self._last_power = t
            try:
                self.check_power(t)
            except Exception:
                log.exception("Kontrola napájení selhala")
        if t - self._last_mem >= MEM_EVERY:
            self._last_mem = t
            try:
                self.check_memory(t)
            except Exception:
                log.exception("Kontrola paměti Hlídače selhala")
        if not self.trial and t - self._last_load >= vytizeni.SAMPLE_EVERY:
            self._last_load = t
            try:
                self.load_sampler.record(self.db, t)      # dlouhodobé vytížení (jen měření, žádné upozornění)
            except Exception:
                log.exception("Záznam vytížení selhal")
        if not self.trial and t - self._last_os >= OS_EVERY:
            self._last_os = t
            try:
                self.check_os(t)
            except Exception:
                log.exception("Kontrola aktualizací systému selhala")
        if not self.trial and t - self._last_ipv6 >= IPV6_EVERY:
            self._last_ipv6 = t
            try:
                from . import ipv6
                ipv6.check(self.db, t)     # IPv6 v domácí síti = zařízení můžou obcházet Hlídač
            except Exception:
                log.exception("Kontrola IPv6 v síti selhala")

    def check_memory(self, t: float, rss: int | None = None) -> None:
        """RSS Hlídače: hodinové špičky za 24 h do settings (stránka Stav) a upozornění nad prahem."""
        rss = sysinfo.process_rss() if rss is None else rss
        if not rss:
            return
        buckets = sysinfo.rss_record(sysinfo.load_json(self.db, sysinfo.RSS_KEY, {}), rss, t)
        hour = int(t) // 3600
        # zapisovat jen při nové hodině nebo nové špičce (o 5 MB) - zbytečně nešetřit SD kartu
        if hour != self._rss_saved_hour:
            self._rss_saved_hour, self._rss_saved_peak = hour, 0
            self.db.set_setting(sysinfo.RSS_KEY, json.dumps(buckets))
        elif rss > self._rss_saved_peak + 5_000_000:
            self.db.set_setting(sysinfo.RSS_KEY, json.dumps(buckets))
        self._rss_saved_peak = max(self._rss_saved_peak, rss)
        limit = sysinfo.setting_int(self.db, sysinfo.RSS_WARN_MB_KEY, sysinfo.RSS_WARN_MB_DEFAULT)
        if self.trial or rss <= limit * 1_000_000:
            return
        last = int(self.db.get_setting("rss_alert_ts") or 0)
        if last and t - last < ZDRAVI_ALERT_EVERY:
            return
        self.db.set_setting("rss_alert_ts", str(int(t)))
        mem = sysinfo.memory() or {}
        detail = {"práh": f"{limit} MB",
                  "špička za 24 h": f"{(sysinfo.rss_peak(buckets, t) or rss) // 1_000_000} MB",
                  "co dělat": "když paměť dál roste, restartuj Hlídač (sudo systemctl restart hlidac) a pošli log"}
        if mem.get("available") is not None:
            detail["volná paměť systému"] = f"{mem['available'] // 1_000_000} MB"
        with self.db.session() as conn:
            add_alert(conn, "health", "warn", f"Hlídač zabírá hodně paměti ({rss // 1_000_000} MB)",
                      detail=detail, ts=int(t))

    def check_os(self, t: float, state: dict | None = None) -> None:
        """Čekající aktualizace systému do mobilu (os.json zapisuje noční hlidac-os-check, jen čteme).

        Bezpečnostní aktualizace nejvýš jednou týdně, restart po novém jádru jednou na běžící jádro.
        Běžné aktualizace jen na stránce Stav systému - do mobilu by chodily pořád."""
        from . import oscheck
        st = oscheck.read_state(now=t) if state is None else state
        if not st or st.get("stale") or not st.get("ok"):
            return
        if st.get("reboot"):
            kernel = str(st.get("running_kernel") or "?")
            if self.db.get_setting("os_reboot_alert") != kernel:
                self.db.set_setting("os_reboot_alert", kernel)
                with self.db.session() as conn:
                    add_alert(conn, "health", "warn", "Raspberry Pi čeká na restart (nové jádro systému)",
                              detail={"co dělat": "sudo reboot, až nevadí pár minut bez internetu doma",
                                      "pozor": "nerestartovat na dálku – když nenaběhne, doma nepojede internet"},
                              ts=int(t))
        n = int(st.get("security") or 0)
        if n:
            last = int(self.db.get_setting("os_security_alert_ts") or 0)
            if not last or t - last >= OS_ALERT_EVERY:
                self.db.set_setting("os_security_alert_ts", str(int(t)))
                with self.db.session() as conn:
                    add_alert(conn, "health", "warn", f"Čekají bezpečnostní aktualizace systému ({n})",
                              detail={"celkem aktualizací": str(st.get("total") or n),
                                      "postup": "Hlídač → Stav systému → Aktualizace systému"},
                              ts=int(t))
        elif self.db.get_setting("os_security_alert_ts") not in (None, "", "0"):
            self.db.set_setting("os_security_alert_ts", "0")   # po instalaci příště ohlásit hned

    def check_power(self, t: float, power: dict | None = None, temp: float | None = None,
                    boot: str | None = None) -> None:
        """Podpětí a přehřátí Raspberry Pi do mobilu. Jen čte; mimo Raspberry Pi nedělá nic."""
        p = sysinfo.throttled() if power is None else power
        if not p:
            return      # není Raspberry Pi (PC): teplota PC pod zátěží by dělala planá upozornění
        if p.get("undervoltage_now") or p.get("undervoltage_past"):
            boot = boot or boot_id()
            if self.db.get_setting("power_alert_boot") != boot:     # jednou za běh systému
                self.db.set_setting("power_alert_boot", boot)
                now_ = bool(p.get("undervoltage_now"))
                with self.db.session() as conn:
                    add_alert(conn, "health", "high" if now_ else "warn",
                              "Raspberry Pi má málo proudu (podpětí)" if now_ else
                              "Raspberry Pi mělo od startu podpětí",
                              detail={"příčina": "slabý zdroj nebo kabel",
                                      "co dělat": "oficiální zdroj 5 V / 2,5 A, krátký kvalitní kabel",
                                      "hrozí": "restarty, poškození karty, výpadek DNS celé domácnosti"},
                              ts=int(t))
        temp = sysinfo.temperature() if temp is None else temp
        if temp is not None and temp >= sysinfo.TEMP_WARN:
            last = self.db.get_setting("temp_alert_ts")
            if not last or t - int(last) >= TEMP_ALERT_EVERY:
                self.db.set_setting("temp_alert_ts", str(int(t)))
                with self.db.session() as conn:
                    add_alert(conn, "health", "warn", f"Raspberry Pi je přehřáté ({temp} °C)",
                              detail={"co dělat": "zkontroluj větrání krabičky, nedávej ho k topení"},
                              ts=int(t))

    def _check_dns(self, t: float) -> bool:
        if self.dns.running:
            if not self.probe_dns():
                self._probe_fails += 1
                log.warning("DNS server běží, ale neodpověděl na kontrolní dotaz (%d×)", self._probe_fails)
                if self._probe_fails >= PROBE_FAILS:
                    self._stuck_alert(t)
                    return False
                return True                      # jedna dvě chybějící odpovědi = ještě nic
            self._probe_fails = 0
            self._good(t)
            if self.db.get_setting("dns_stuck_open") == "1" and not self.trial:
                self.db.set_setting("dns_stuck_open", "0")
                with self.db.session() as conn:
                    add_alert(conn, "health", "info", "DNS zase odpovídá", ts=int(t))
            if self._dns_alerted:
                with self.db.session() as conn:
                    add_alert(conn, "health", "info", "DNS senzor znovu běží",
                              detail={"neběžel": fmt_duration(int(t - (self._dns_down_since or t)))})
            self._dns_down_since, self._dns_alerted = None, False
            return True
        # DNS server neběží (čeká na síť, obsazený port): restart by nepomohl, hlídací pes ho nedělá
        self._good(t)
        self._probe_fails = 0
        if self._dns_down_since is None:
            self._dns_down_since = t
        if not self._dns_alerted and not self.trial and t - self._dns_down_since >= DNS_DOWN_ALERT:
            self._dns_alerted = True
            with self.db.session() as conn:
                add_alert(conn, "health", "high", "DNS senzor neběží – zařízení v síti možná nemají internet",
                          detail={"chyba": self.dns.error or "neznámá"})
        return False

    def _stuck_alert(self, t: float) -> None:
        """Zaseknuté DNS: upozornění nejvýš jednou za hodinu, i když restarty běží dokola."""
        if self.trial:
            return
        last = int(self.db.get_setting("dns_stuck_alert_ts") or 0)
        if last and t - last < STUCK_ALERT_EVERY:
            return
        from .systemd import watchdog
        title = ("DNS neodpovídá – pokud se to do pár minut nespraví, Hlídač se restartuje" if watchdog.started
                 else "DNS neodpovídá – restartuj Hlídač") + " (zařízení v síti možná nemají internet)"
        self.db.set_setting("dns_stuck_alert_ts", str(int(t)))
        self.db.set_setting("dns_stuck_open", "1")
        with self.db.session() as conn:
            add_alert(conn, "health", "high", title, detail={"kontrol bez odpovědi": str(self._probe_fails)}, ts=int(t))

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


# ------------------------------------------------------------------ hodinová údržba (A6)

def _median(vals: list) -> int | None:
    vals = sorted(v for v in vals if v is not None)
    return int(round(vals[len(vals) // 2])) if vals else None


def probe_upstream(upstreams: list[str], count: int = PROBE_COUNT) -> tuple[int | None, bool]:
    """Odezva samotného routeru (prvního upstreamu): pár přímých dotazů mimo DNS senzor.
    Vrací (medián ms, zkoušelo se). Upstream na jiném portu než 53 neumíme - (None, False)."""
    from .lte import dns_time
    from .config import split_upstream
    if not upstreams:
        return None, False
    try:
        host, port = split_upstream(upstreams[0])
    except Exception:          # noqa: BLE001
        return None, False
    if port != 53:
        return None, False
    return _median([dns_time(host, timeout=2.0) for _ in range(count)]), True


def upstream_reference(conn, since: int, upstreams: list[str], probe=None) -> dict:
    """Jak rychle odpovídá router/LTE sám, bez Hlídače: medián ``lte_measurements.dns_ms`` za období
    (dotaz s náhodným jménem přímo routeru, tedy vždy přes LTE); když měření LTE neběží, pár vlastních dotazů."""
    rows = conn.execute("SELECT dns_ms FROM lte_measurements WHERE ts >= ?", (since,)).fetchall()
    if rows:
        return {"ms": _median([r[0] for r in rows]), "src": "měření LTE"}
    ms, tried = (probe or probe_upstream)(upstreams)
    return {"ms": ms, "src": "přímý dotaz na router" if tried else None}


def hourly(db: Database, upstreams: list[str], timeout_s: float = 3.0, t: float | None = None,
           probe=None, sd_path: Path | None = None) -> dict:
    """Volá hodinová údržba: rozbor odezvy DNS za 24 h (``dns_rozbor``, uloží do settings) a vzorek zápisů
    na SD kartu. Nic neposílá - upozornění na pomalé DNS ukazuje stránka Stav (sysinfo.issues)."""
    from . import dns_rozbor
    t = time.time() if t is None else t
    ts = int(t)
    with db.session() as conn:
        ref = upstream_reference(conn, ts - 86400, upstreams, probe)
        r = dns_rozbor.analyze(conn, ts - 86400, timeout_s, ref["ms"], ref["src"])
    r["ts"] = ts
    from .dns_sensor import RESEND_STATS
    r["resend"] = dict(RESEND_STATS)          # od startu Hlídače: kolikrát se dotaz poslal routeru znovu
    db.set_setting(sysinfo.DNS_KEY, json.dumps(r))
    sd_sample(db, ts, sd_path)
    return r


def sd_sample(db: Database, ts: int, path: Path | None = None) -> None:
    """Hodinový vzorek zapsaných sektorů SD karty (jen Raspberry Pi; jinde nic). Drží se ~26 h."""
    cur = sysinfo.sd_sectors_written(path or sysinfo.SD_STAT)
    if cur is None:
        return
    samples = [s for s in sysinfo.load_json(db, sysinfo.SD_SAMPLES_KEY, [])
               if isinstance(s, list) and len(s) == 2 and s[0] >= ts - 26 * 3600]
    samples.append([ts, cur])
    db.set_setting(sysinfo.SD_SAMPLES_KEY, json.dumps(samples))
