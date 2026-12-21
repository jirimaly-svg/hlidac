"""Zápis do databáze: zařízení, domény, DNS dotazy a upozornění.

Volá se z jednoho zapisovacího vlákna (Recorder) a z discovery vlákna;
všechny funkce dostávají otevřené spojení a běží v jeho transakci.
"""
from __future__ import annotations

import json
import logging
import queue
import sqlite3
import threading
import time
from dataclasses import dataclass

from . import netutil
from .categorize import Categorizer, etld1, normalize
from .config import Config
from .db import Database, now

log = logging.getLogger(__name__)

SELF_IPS = {"127.0.0.1", "::1"}
SELF_NAME = "Tento počítač (Hlídač)"
PREVIOUS_SELF_NAME = "Předchozí počítač s Hlídačem"
MAX_DOMAIN_ALERTS_PER_HOUR = 20


# ---------------------------------------------------------------- upozornění

def add_alert(conn, type_: str, severity: str, title: str, device_id: int | None = None,
              detail: dict | None = None, ts: int | None = None) -> int:
    cur = conn.execute(
        "INSERT INTO alerts(ts, device_id, type, severity, title, detail) VALUES(?,?,?,?,?,?)",
        (ts or now(), device_id, type_, severity, title,
         json.dumps(detail, ensure_ascii=False) if detail else None),
    )
    return cur.lastrowid


# ---------------------------------------------------------------- zařízení

def device_label(row) -> str:
    return row["name"] or row["hostname"] or row["vendor"] or row["ip"] or row["key"]


def upsert_device(conn, ip: str, mac: str | None, ts: int, is_self: bool = False,
                  alert_new: bool = True) -> int:
    """Najde nebo založí zařízení podle MAC (případně podle IP, když MAC neznáme)."""
    key = mac or f"ip-{ip}"
    row = conn.execute("SELECT * FROM devices WHERE key=?", (key,)).fetchone()
    if row:
        conn.execute("UPDATE devices SET ip=?, last_seen=MAX(last_seen, ?) WHERE id=?", (ip, ts, row["id"]))
        dev_id = row["id"]
    else:
        vendor = netutil.vendor_for_mac(mac) if mac else None
        # alert_new=False: první sken / první načtení routeru - co je v síti od začátku, je známé.
        # Jinak je zařízení neznámé; upozornění vytvoří check_unknown_devices() až po chvíli,
        # kdy už router řekne, jestli je v hlavní Wi-Fi, na kabelu nebo v síti pro hosty.
        known = int(is_self or not alert_new or _in_baseline(conn, ts))
        cur = conn.execute(
            "INSERT INTO devices(key, mac, vendor, ip, is_self, random_mac, first_seen, last_seen, name, "
            "known, unknown_alerted) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (key, mac, vendor, ip, int(is_self), int(bool(mac and netutil.is_random_mac(mac))),
             ts, ts, SELF_NAME if is_self else None, known, ts if known else None),
        )
        dev_id = cur.lastrowid
    conn.execute(
        "INSERT INTO device_ips(device_id, ip, first_seen, last_seen) VALUES(?,?,?,?) "
        "ON CONFLICT(device_id, ip) DO UPDATE SET last_seen=excluded.last_seen",
        (dev_id, ip, ts, ts),
    )
    if mac:
        _merge_ip_placeholder(conn, ip, dev_id)
    return dev_id


def _self_host() -> str:
    import platform
    import socket
    return f"{socket.gethostname()}|{platform.system()}"


def fix_self_device(conn, mac: str, ip: str, host: str | None = None) -> None:
    """Srovná záznam 'Tento počítač' s počítačem, na kterém Hlídač právě běží.

    - Starší verze mohla uložit MAC jiné síťové karty téhož počítače: záznam se přepíše na správnou MAC.
    - Přenos zálohy na jiný počítač (např. Windows notebook → Raspberry Pi 3B+, 10. 12. 2026): v DB je jako 'Tento počítač' starý počítač.
      Ten se stane běžným známým zařízením („Předchozí počítač s Hlídačem“, historie zůstane jeho)
      a 'Tento počítač' je nový. Jiný počítač pozná podle toho, že jeho MAC už v DB je jako jiné
      zařízení, nebo že se změnilo jméno počítače či systém (``settings.self_host``).
    """
    host = host or _self_host()
    prev = conn.execute("SELECT value FROM settings WHERE key='self_host'").fetchone()
    prev_host = prev[0] if prev else None
    conn.execute("INSERT INTO settings(key, value) VALUES('self_host', ?) "
                 "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (host,))
    if not mac:
        return
    row = conn.execute("SELECT id, key, name FROM devices WHERE is_self=1 ORDER BY id LIMIT 1").fetchone()
    if not row or row["key"] == mac:
        return
    other = conn.execute("SELECT id, name FROM devices WHERE key=?", (mac,)).fetchone()
    if prev_host == host or (prev_host is None and other is None):
        # stejný počítač, jen dřív uložená MAC jiné síťové karty
        if other is not None:
            return  # záznam se správnou MAC už existuje, nic nepřepisujeme
        conn.execute("UPDATE devices SET key=?, mac=?, vendor=?, ip=?, random_mac=? WHERE id=?",
                     (mac, mac, netutil.vendor_for_mac(mac), ip, int(netutil.is_random_mac(mac)), row["id"]))
        return
    # Hlídač teď běží na jiném počítači
    old_name = PREVIOUS_SELF_NAME if row["name"] in (None, SELF_NAME) else row["name"]
    conn.execute("UPDATE devices SET is_self=0, known=1, name=? WHERE is_self=1", (old_name,))
    if other is None:
        upsert_device(conn, ip, mac, now(), is_self=True)
    else:
        conn.execute("UPDATE devices SET is_self=1, known=1, name=COALESCE(name, ?) WHERE id=?",
                     (SELF_NAME, other["id"]))
    log.info("Hlídač běží na jiném počítači než dřív: %s je nově 'Tento počítač', původní je %r",
             mac, old_name)


def _merge_ip_placeholder(conn, ip: str, real_id: int) -> None:
    """Pokud jsme dřív zařízení znali jen podle IP, převedeme jeho data na MAC záznam."""
    ph = conn.execute("SELECT id, first_seen FROM devices WHERE key=?", (f"ip-{ip}",)).fetchone()
    if not ph or ph["id"] == real_id:
        return
    pid = ph["id"]
    conn.execute("UPDATE dns_queries SET device_id=? WHERE device_id=?", (real_id, pid))
    conn.execute("UPDATE alerts SET device_id=? WHERE device_id=?", (real_id, pid))
    conn.execute(
        "INSERT INTO device_domains(device_id, domain_id, first_seen, last_seen, queries) "
        "SELECT ?, domain_id, first_seen, last_seen, queries FROM device_domains WHERE device_id=? "
        "ON CONFLICT(device_id, domain_id) DO UPDATE SET "
        "first_seen=MIN(first_seen, excluded.first_seen), last_seen=MAX(last_seen, excluded.last_seen), "
        "queries=queries+excluded.queries",
        (real_id, pid),
    )
    # stav „známé / už ohlášené“ se přenese - jinak by jedno zařízení přišlo dvakrát (posudek N2)
    conn.execute("UPDATE devices SET first_seen=MIN(first_seen, ?), "
                 "known=MAX(known, (SELECT known FROM devices WHERE id=?)), "
                 "unknown_alerted=COALESCE(unknown_alerted, (SELECT unknown_alerted FROM devices WHERE id=?)) "
                 "WHERE id=?", (ph["first_seen"], pid, pid, real_id))
    conn.execute("DELETE FROM devices WHERE id=?", (pid,))


CHECK_DOMAIN = "hlidac-kontrola.invalid"
UNKNOWN_GRACE = 120         # s; router se čte jednou za minutu - počkáme, až řekne, kde zařízení je
UNKNOWN_GRACE_NO_MAC = 600  # s; zařízení známé jen podle IP: počkat, než ho sken nebo router spáruje s MAC


def _in_baseline(conn, ts: int) -> bool:
    row = conn.execute("SELECT value FROM settings WHERE key='devices_baseline_until'").fetchone()
    return bool(row and row[0] and ts < int(row[0]))


def device_for_mac(conn, mac: str, ts: int, alert_new: bool = True) -> int:
    """Zařízení, které router hlásí bez IP (pevná IP, není v tabulce DHCP): založit podle MAC,
    jinak by na něj upozornění nikdy nepřišlo - a to je přesně případ cizího zařízení."""
    row = conn.execute("SELECT id FROM devices WHERE key=?", (mac,)).fetchone()
    if row:
        return row[0]
    known = int(not alert_new or _in_baseline(conn, ts))
    cur = conn.execute(
        "INSERT INTO devices(key, mac, vendor, ip, random_mac, first_seen, last_seen, known, unknown_alerted) "
        "VALUES(?,?,?,NULL,?,?,?,?,?)",
        (mac, mac, netutil.vendor_for_mac(mac), int(netutil.is_random_mac(mac)), ts, ts, known, ts if known else None))
    return cur.lastrowid


def check_unknown_devices(conn, ts: int | None = None, grace: int = UNKNOWN_GRACE) -> int:
    """Vytvoří upozornění na neznámá zařízení (jednou na zařízení). Neznámé zařízení v hlavní
    Wi-Fi nebo na kabelu = 'warn' (jde hned do mobilu), v síti pro hosty = 'info' (jen v seznamu
    upozornění - tam se cizí zařízení čekají). Vrací počet nových upozornění."""
    from .wifi import CONN_LABELS
    ts = ts or now()
    rows = conn.execute(
        "SELECT d.*, COALESCE("
        "  (SELECT rc.conn FROM router_clients rc WHERE rc.device_id=d.id ORDER BY rc.last_seen DESC LIMIT 1),"
        "  (SELECT rc.conn FROM router_clients rc WHERE d.ip IS NOT NULL AND rc.ip=d.ip "
        "   ORDER BY rc.last_seen DESC LIMIT 1)) AS rconn "
        "FROM devices d WHERE d.known=0 AND d.is_self=0 AND d.unknown_alerted IS NULL "
        "AND d.first_seen <= ? - CASE WHEN d.mac IS NULL THEN ? ELSE ? END",
        (ts, max(grace, UNKNOWN_GRACE_NO_MAC) if grace else 0, grace)).fetchall()
    for r in rows:
        where = r["rconn"]
        guest = bool(where and where.startswith("guest"))
        label = CONN_LABELS.get(where, where) if where else None
        what = r["hostname"] or r["vendor"] or r["mac"] or r["ip"]
        title = (f"Nové zařízení v síti pro hosty ({r['ip']})" if guest else
                 f"Neznámé zařízení v síti ({r['ip']})" + (f" – {label}" if label else ""))
        add_alert(conn, "new_device", "info" if guest else "warn", title, r["id"],
                  {"ip": r["ip"], "mac": r["mac"], "vendor": r["vendor"], "hostname": r["hostname"],
                   "conn": where, "co_dal": "Je-li tvoje, označ ho na stránce zařízení jako známé."
                   if not guest else None, "zarizeni": what}, ts)
        conn.execute("UPDATE devices SET unknown_alerted=? WHERE id=?", (ts, r["id"]))
    return len(rows)


def mark_known(conn, device_id: int) -> None:
    conn.execute("UPDATE devices SET known=1, unknown_alerted=COALESCE(unknown_alerted, ?) WHERE id=?",
                 (now(), device_id))


# ---------------------------------------------------------------- DNS dotazy

@dataclass
class QueryEvent:
    ts: int
    client_ip: str
    qname: str
    qtype: str
    rcode: str | None
    latency_ms: int | None


def _is_busy(exc: BaseException) -> bool:
    """Zámek (SQLITE_BUSY/LOCKED) - chvilková překážka, má smysl zkusit znovu. Plný disk, I/O
    chyba nebo chybějící sloupec ne."""
    code = getattr(exc, "sqlite_errorcode", None)          # Python 3.11+
    if code is not None:
        return code & 0xFF in (5, 6)
    m = str(exc).lower()
    return "locked" in m or "busy" in m


class Recorder:
    """Fronta DNS událostí + zapisovací vlákno (dávkový zápis do SQLite)."""

    def __init__(self, db: Database, cfg: Config, categorizer: Categorizer):
        self.db = db
        self.cfg = cfg
        self.categorizer = categorizer
        self.queue: queue.Queue[QueryEvent] = queue.Queue(maxsize=100_000)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._arp: dict[str, str] = {}
        self._arp_ts = 0.0
        self._own_ip = netutil.local_ip()
        self._own_mac = netutil.own_mac()
        self._alert_budget: dict[tuple[int, int], int] = {}  # (device, hodina) -> počet
        self.processed = 0
        self.failed = 0
        self._fail_logged = -1e9
        self.dropped = 0
        self.discard = False   # nouzový režim (databáze nejde otevřít): nic nehromadit v paměti

    # -- veřejné API pro DNS senzor
    def submit(self, ev: QueryEvent) -> None:
        if ev.qname.rstrip(".").lower() == CHECK_DOMAIN:
            return              # kontrolní dotaz aktualizace (scripts/linux/releases.sh), ne provoz
        if self.discard:
            self.dropped += 1
            return
        try:
            self.queue.put_nowait(ev)
        except queue.Full:
            self.dropped += 1

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="recorder", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)

    def update_arp(self, table: dict[str, str]) -> None:
        self._arp = dict(table)
        self._arp_ts = time.monotonic()

    # -- vnitřek
    # Události se sbírají FLUSH_SECONDS a zapíšou najednou. Dřív se zapisovalo každou sekundu, a každý
    # zápis do SQLite přepíše celé stránky na SD kartu (3,2 GB za den). DNS odpovědi to nezdrží.
    FLUSH_SECONDS = 15.0
    MAX_BATCH = 5000

    def _next_batch(self) -> list[QueryEvent]:
        """Čeká na první událost a pak sbírá další až FLUSH_SECONDS nebo MAX_BATCH. Prázdný seznam = nic."""
        try:
            first = self.queue.get(timeout=1.0)
        except queue.Empty:
            return []
        batch = [first]
        deadline = time.monotonic() + self.FLUSH_SECONDS
        while len(batch) < self.MAX_BATCH:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or self._stop.is_set():
                break       # při vypínání dávku hned zapsat, ne čekat do konce intervalu
            try:
                batch.append(self.queue.get(timeout=min(remaining, 0.5)))
            except queue.Empty:
                continue
        return batch

    def _run(self) -> None:
        while not self._stop.is_set():
            batch = self._next_batch()
            if batch:
                self._write(batch)
        # vypnutí (restart, aktualizace): zapsat, co zbylo ve frontě
        rest: list[QueryEvent] = []
        while True:
            try:
                rest.append(self.queue.get_nowait())
            except queue.Empty:
                break
        if rest:
            self._write(rest)

    # Zamčená databáze (záloha, údržba, jiný proces) bývá jen chvilková: dávku zkusit znovu,
    # než se zahodí. Čeká jen zapisovací vlákno - DNS odpovídá dál, nové dotazy čekají ve frontě.
    RETRY_DELAYS = (1.0, 3.0, 10.0)

    def _write(self, batch: list[QueryEvent]) -> None:
        for attempt in range(len(self.RETRY_DELAYS) + 1):
            try:
                self.process(batch)
                return
            except sqlite3.OperationalError as exc:
                if (not _is_busy(exc) or attempt == len(self.RETRY_DELAYS)
                        or self.discard or self._stop.is_set()):
                    break
                self._stop.wait(self.RETRY_DELAYS[attempt])
            except Exception:
                break
        self.failed += len(batch)
        self._log_failure("Zápis dávky DNS dotazů selhal (databáze?)")

    def _mac_for(self, ip: str) -> str | None:
        mac = self._arp.get(ip)
        if mac is None and time.monotonic() - self._arp_ts > 30:
            self.update_arp(netutil.read_arp_table())
            mac = self._arp.get(ip)
        return mac

    def process(self, batch: list[QueryEvent]) -> None:
        """Zápis dávky. Každá událost má vlastní savepoint: vadná událost (chyba kategorizace,
        zápisu upozornění…) se přeskočí a zbytek dávky se uloží - dřív jedna chyba zahodila
        až 5000 dotazů."""
        ok = bad = 0
        # MAC nových klientů zjistit před zámkem (čtení ARP může spustit `arp -a` / `ip neigh`)
        macs = {ip: self._mac_for(ip) for ip in {ev.client_ip for ev in batch}
                if not (ip in SELF_IPS or ip == self._own_ip)}
        with self.db.session() as conn:
            # jedna transakce na dávku, savepointy jsou vnořené. IMMEDIATE: zápisový zámek hned
            # (s čekáním busy timeout); odložené BEGIN po čtení při povýšení na zápis v souběhu
            # s jiným zapisovatelem končí okamžitým „database is locked“.
            conn.execute("BEGIN IMMEDIATE")
            dev_cache: dict[str, int] = {}
            for ev in batch:
                conn.execute("SAVEPOINT ev")
                try:
                    is_self = ev.client_ip in SELF_IPS or ev.client_ip == self._own_ip
                    new_dev = ev.client_ip not in dev_cache
                    if new_dev:
                        mac = self._own_mac if is_self else macs.get(ev.client_ip)
                        ip = self._own_ip if is_self else ev.client_ip
                        dev_cache[ev.client_ip] = upsert_device(conn, ip, mac, ev.ts, is_self=is_self)
                    self._record(conn, dev_cache[ev.client_ip], ev)
                except Exception as exc:
                    conn.execute("ROLLBACK TO ev")
                    if isinstance(exc, sqlite3.OperationalError) and _is_busy(exc):
                        raise            # zámek: ukončit dávku (_write ji zopakuje), ne čekat u každé události
                    if new_dev:
                        dev_cache.pop(ev.client_ip, None)   # zařízení se se savepointem vrátilo
                    bad += 1
                    self._log_failure("Zápis DNS dotazu %s selhal, přeskakuji ho" % ev.qname[:80])
                else:
                    ok += 1
                finally:
                    conn.execute("RELEASE ev")
        self.processed += ok              # až po commitu: opakovaná dávka se nepočítá dvakrát
        self.failed += bad

    def _log_failure(self, msg: str) -> None:
        """Traceback nejvýš jednou za 5 minut - při trvalé chybě by jinak zaplavil log."""
        now = time.monotonic()
        if now - self._fail_logged >= 300:
            self._fail_logged = now
            log.exception("%s (další stejné chyby 5 minut jen počítám: celkem %d)", msg, self.failed)

    def _record(self, conn, device_id: int, ev: QueryEvent) -> None:
        name = normalize(ev.qname)
        if not name:
            return
        row = conn.execute("SELECT id, etld1, category FROM domains WHERE name=?", (name,)).fetchone()
        if row:
            dom_id, dom_etld1, category = row["id"], row["etld1"], row["category"]
            conn.execute("UPDATE domains SET last_seen=? WHERE id=?", (ev.ts, dom_id))
        else:
            m = self.categorizer.categorize(name)
            dom_etld1, category = etld1(name), m.category
            cur = conn.execute(
                "INSERT INTO domains(name, etld1, category, category_source, vendor, first_seen, last_seen) "
                "VALUES(?,?,?,?,?,?,?)",
                (name, dom_etld1, category, m.source, m.vendor, ev.ts, ev.ts),
            )
            dom_id = cur.lastrowid

        dd = conn.execute(
            "SELECT 1 FROM device_domains WHERE device_id=? AND domain_id=?", (device_id, dom_id)
        ).fetchone()
        if dd:
            conn.execute(
                "UPDATE device_domains SET last_seen=?, queries=queries+1 WHERE device_id=? AND domain_id=?",
                (ev.ts, device_id, dom_id),
            )
        else:
            # Je to pro zařízení nová *registrovatelná* doména (samsungacr.com)?
            known_etld1 = conn.execute(
                "SELECT 1 FROM device_domains dd JOIN domains d ON d.id = dd.domain_id "
                "WHERE dd.device_id=? AND d.etld1=? LIMIT 1",
                (device_id, dom_etld1),
            ).fetchone()
            conn.execute(
                "INSERT INTO device_domains(device_id, domain_id, first_seen, last_seen, queries) "
                "VALUES(?,?,?,?,1)",
                (device_id, dom_id, ev.ts, ev.ts),
            )
            if not known_etld1:
                self._maybe_alert_new_domain(conn, device_id, name, dom_etld1, category, ev.ts)

        conn.execute(
            "INSERT INTO dns_queries(ts, device_id, client_ip, domain_id, qtype, rcode, latency_ms) "
            "VALUES(?,?,?,?,?,?,?)",
            (ev.ts, device_id, ev.client_ip, dom_id, ev.qtype, ev.rcode, ev.latency_ms),
        )

    def _maybe_alert_new_domain(self, conn, device_id, name, dom_etld1, category, ts) -> None:
        if category == "local":
            return
        dev = conn.execute("SELECT * FROM devices WHERE id=?", (device_id,)).fetchone()
        learning = ts - dev["first_seen"] < self.cfg.learning_days * 86400
        if category == "malware":
            severity = "high"            # škodlivé hlásíme vždy, i v době učení
        elif learning:
            return
        elif category in ("ads", "tracking", "telemetry"):
            if not self.cfg.notify_ads_tracking:
                return
            severity = "info"
        elif category == "unknown":
            severity = "warn"
        else:
            severity = "info"

        hour = ts // 3600
        budget_key = (device_id, hour)
        used = self._alert_budget.get(budget_key, 0)
        if used >= MAX_DOMAIN_ALERTS_PER_HOUR and severity != "high":
            return
        self._alert_budget[budget_key] = used + 1
        if len(self._alert_budget) > 1000:
            self._alert_budget = {k: v for k, v in self._alert_budget.items() if k[1] >= hour - 1}

        add_alert(
            conn, "new_domain", severity,
            f"Nová doména {dom_etld1}",
            device_id, {"domain": name, "etld1": dom_etld1, "category": category}, ts,
        )


# ---------------------------------------------------------------- údržba

LONG_DAYS = 730


STATS_DONE_KEY = "stats_aggregated_until"
STATS_DELAY = 300        # s; hodina se sečte až 5 min po skončení (dotazy z fronty už jsou zapsané)
DOMAINS_DAILY_DAYS = 365


def aggregate_stats(db: Database, ts: int | None = None) -> int:
    """Sečte DNS dotazy dokončených hodin do dlouhodobých souhrnů (posudek S6):
      - stats_hourly: dotazy za hodinu podle zařízení a kategorie (drží se 2 roky),
      - stats_domains_daily: dotazy za den podle zařízení a domény eTLD+1 (drží se rok).
    Každá hodina se sečte právě jednou: značka „hotovo do“ se posouvá ve stejné transakci.
    Volá se před mazáním starých dotazů, takže nic nezmizí bez souhrnu. Vrací počet hodin."""
    ts = ts or now()
    until = ((ts - STATS_DELAY) // 3600) * 3600
    with db.session() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key=?", (STATS_DONE_KEY,)).fetchone()
        if row and row[0]:
            start = int(row[0])
        else:   # první běh: dopočítat vše, co v databázi ještě je
            first = conn.execute("SELECT MIN(ts) FROM dns_queries").fetchone()[0]
            start = (first // 3600) * 3600 if first is not None else until
    hours = 0
    while start < until:
        # po kouscích: krátké transakce, ať zápis nových dotazů (Recorder) nečeká na zámek
        end = min(start + STATS_CHUNK, until)
        with db.session() as conn:
            _aggregate_range(conn, start, end)
        hours += (end - start) // 3600
        start = end
    return hours


STATS_CHUNK = 6 * 3600


def _aggregate_range(conn, start: int, end: int) -> None:
    conn.execute(
        "INSERT INTO stats_hourly(bucket, device_id, category, queries) "
        "SELECT (q.ts/3600)*3600, COALESCE(q.device_id, 0), d.category, COUNT(*) "
        "FROM dns_queries q JOIN domains d ON d.id = q.domain_id WHERE q.ts >= ? AND q.ts < ? "
        "GROUP BY 1, 2, 3 "
        "ON CONFLICT(bucket, device_id, category) DO UPDATE SET queries = excluded.queries",
        (start, end))
    conn.execute(
        "INSERT INTO stats_domains_daily(day, device_id, etld1, category, queries) "
        "SELECT date(q.ts, 'unixepoch', 'localtime'), COALESCE(q.device_id, 0), d.etld1, "
        "       MAX(d.category), COUNT(*) "
        "FROM dns_queries q JOIN domains d ON d.id = q.domain_id WHERE q.ts >= ? AND q.ts < ? "
        "GROUP BY 1, 2, 3 "
        "ON CONFLICT(day, device_id, etld1) DO UPDATE SET queries = queries + excluded.queries, "
        "category = excluded.category",
        (start, end))
    # značka ve stejné transakci jako součty: každá hodina se přičte právě jednou
    conn.execute("INSERT INTO settings(key, value) VALUES(?, ?) "
                 "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (STATS_DONE_KEY, str(end)))


PRUNE_DAYS = 90         # domény bez provozu, nepotvrzená upozornění, neznámá zařízení
PRUNE_BATCH = 5000


def prune_old(db: Database, ts: int | None = None) -> dict:
    """Úklid věcí, které jinak rostou navždy (posudek S7): náhodné subdomény (CDN, telemetrie),
    rotující MAC adresy telefonů, nepotvrzená upozornění. Po dávkách v krátkých transakcích.
    Ručně kategorizované domény a pojmenovaná nebo známá zařízení zůstávají."""
    ts = ts or now()
    cut = ts - PRUNE_DAYS * 86400
    out = {"domains": 0, "alerts": 0, "devices": 0}
    while True:
        with db.session() as conn:
            n = conn.execute(
                # poslední doména dané eTLD+1 zůstává (jinak by se po návratu znovu hlásila
                # jako nová) - mažou se hlavně náhodné subdomény CDN a telemetrie
                "DELETE FROM domains WHERE id IN (SELECT d.id FROM domains d WHERE d.last_seen < ? "
                "AND (d.category_source IS NULL OR d.category_source != 'manual') "
                "AND EXISTS (SELECT 1 FROM domains n WHERE n.etld1 = d.etld1 AND n.id != d.id "
                "            AND n.last_seen > d.last_seen) "
                "AND NOT EXISTS (SELECT 1 FROM dns_queries q WHERE q.domain_id = d.id) LIMIT ?)",
                (cut, PRUNE_BATCH)).rowcount
        out["domains"] += n
        if n < PRUNE_BATCH:
            break
    with db.session() as conn:
        # nepotvrzená: informativní po 90 dnech, důležitá (warn, high) až po roce
        out["alerts"] = conn.execute(
            "DELETE FROM alerts WHERE acknowledged = 0 AND ((severity = 'info' AND ts < ?) OR ts < ?)",
            (cut, ts - 365 * 86400)).rowcount
        # jen „jednorázová“ zařízení (náhodná MAC nebo jen IP) - pevná MAC by se po návratu
        # hlásila znovu jako neznámá; nejvyšší id ne (SQLite by ho přidělilo novému zařízení
        # a to by zdědilo historii v souhrnech)
        out["devices"] = conn.execute(
            "DELETE FROM devices WHERE known = 0 AND is_self = 0 AND name IS NULL AND last_seen < ? "
            "AND (random_mac = 1 OR mac IS NULL) AND id < (SELECT MAX(id) FROM devices) "
            "AND NOT EXISTS (SELECT 1 FROM router_clients rc WHERE rc.device_id = devices.id AND rc.online = 1)",
            (cut,)).rowcount
    # executescript: dokrokuje příkaz do konce na všech verzích Pythonu. execute(...).fetchall()
    # na Pythonu 3.11 udělal jen jeden krok = uvolnil jednu stránku (odhalil test na CI).
    with db.session() as conn:
        if conn.execute("PRAGMA auto_vacuum").fetchone()[0] == 2:
            conn.executescript("PRAGMA incremental_vacuum(2000);")
    return out


def apply_retention(db: Database, days: int) -> int:
    from . import vytizeni     # vytížení počítače: vlastní lhůta (30 dní), nezávislá na retenci DNS
    cutoff = now() - days * 86400
    try:
        aggregate_stats(db)
    except Exception:
        log.exception("Hodinové souhrny DNS selhaly")
    with db.session() as conn:
        # Mažou se jen dotazy, které už jsou sečtené v souhrnech - jinak by zmizely beze stopy.
        done = conn.execute("SELECT value FROM settings WHERE key=?", (STATS_DONE_KEY,)).fetchone()
        q_cutoff = min(cutoff, int(done[0])) if done and done[0] else 0
        cur = conn.execute("DELETE FROM dns_queries WHERE ts < ?", (q_cutoff,))
        conn.execute("DELETE FROM alerts WHERE ts < ? AND acknowledged = 1", (cutoff,))
        conn.execute("DELETE FROM wifi_events WHERE ts < ?", (cutoff - 335 * 86400,))  # historie Wi-Fi: rok
        # provoz zařízení: starší než retence se sloučí po hodinách (span 3600), drží se rok
        conn.execute(
            "INSERT INTO device_traffic(ts, mac, device_id, rx_bytes, tx_bytes, span) "
            "SELECT (ts/3600)*3600, mac, MAX(device_id), SUM(rx_bytes), SUM(tx_bytes), 3600 FROM device_traffic "
            "WHERE ts < ? AND span < 3600 GROUP BY mac, ts/3600", (cutoff,))
        conn.execute("DELETE FROM device_traffic WHERE ts < ? AND span < 3600", (cutoff,))
        conn.execute("DELETE FROM device_traffic WHERE ts < ?", (cutoff - 335 * 86400,))
        conn.execute("DELETE FROM lte_traffic WHERE ts < ?", (cutoff - 335 * 86400,))
        conn.execute("DELETE FROM system_load WHERE ts < ?", (now() - vytizeni.KEEP_DAYS * 86400,))
        # dlouhodobé údaje (měření LTE, hodinové souhrny DNS) se drží 2 roky – kvůli srovnání v čase.
        # SMS se nemažou: slouží i jako evidence už přeposlaných zpráv a je jich málo.
        long_cut = now() - LONG_DAYS * 86400
        conn.execute("DELETE FROM lte_measurements WHERE ts < ?", (long_cut,))
        conn.execute("DELETE FROM stats_hourly WHERE bucket < ?", (long_cut,))
        conn.execute("DELETE FROM stats_domains_daily WHERE day < date(?, 'unixepoch', 'localtime')",
                     (now() - DOMAINS_DAILY_DAYS * 86400,))
        deleted = cur.rowcount
    try:
        pruned = prune_old(db)
        if any(pruned.values()):
            log.info("Úklid: smazáno %(domains)d starých domén, %(alerts)d upozornění, %(devices)d zařízení", pruned)
    except Exception:
        log.exception("Úklid starých záznamů selhal")
    return deleted
