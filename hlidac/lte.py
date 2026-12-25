"""Měření kvality LTE připojení.

Každou minutu (nastavitelné):
  - signál z routeru TP-Link (RSRP, RSRQ, SNR) přes knihovnu tplinkrouterc6u,
  - odezva, ztráta paketů a kolísání (jitter) na internet (ping 1.1.1.1),
  - odezva routeru (odliší problém Wi-Fi od problému LTE),
  - rychlost DNS přes router (dotaz na náhodnou subdoménu, aby nebyl v cache),
  - jednou za čas rychlost stahování (speed.cloudflare.com).

Ve výchozím stavu je VYPNUTO: měření posílá pakety na internet, a Hlídač
bez pokynu uživatele nic navenek nedělá. Zapíná se v GUI (stránka Připojení),
kde se ukládá i adresa a heslo routeru (tabulka settings v lokální DB).

Vychází ze skriptu lte_monitor.py; jeho lte_log.csv jde naimportovat.
"""
from __future__ import annotations

import csv
import json
import io
import logging
import math
import os
import random
import re
import socket
import statistics
import subprocess
import threading
import time
import urllib.request
from dataclasses import dataclass
from datetime import datetime

from .db import Database, now

log = logging.getLogger(__name__)

DEFAULTS = {
    "lte_enabled": "0",
    "lte_router_url": "http://192.168.1.1",
    "lte_router_password": "",
    "lte_interval": "60",
    "lte_ping_host": "1.1.1.1",
    "lte_speedtest_minutes": "180",  # 10 MB á 3 h ≈ 2,4 GB/měsíc (dřív 30 min ≈ 14 GB)
    "lte_speedtest_mb": "10",
}

# BEZ SÍTĚ = neodpovídá ani router: problém počítače/Wi-Fi, ne výpadek LTE
CONFIG_INTERVAL = 3600  # nastavení routeru se kontroluje jednou za hodinu

VERDICTS = ("OK", "ZHORŠENÉ", "POMALÉ", "VÝPADEK", "BEZ SÍTĚ")

# (vyšší = lépe?, [(hranice, název)...], název pod poslední hranicí)
GRADES = {
    "rsrp": (True, [(-80, "výborný"), (-90, "dobrý"), (-100, "průměrný")], "slabý"),
    "rsrq": (True, [(-10, "výborná"), (-15, "průměrná")], "slabá"),
    "snr": (True, [(20, "výborný"), (13, "dobrý"), (0, "slabší")], "špatný"),
    "latency_ms": (False, [(50, "výborná"), (100, "dobrá"), (300, "znatelná")], "špatná"),
    "loss_pct": (False, [(1, "výborná"), (10.5, "drobná"), (30.5, "znatelná")], "špatná"),
    "jitter_ms": (False, [(10, "výborný"), (30, "dobrý"), (100, "znatelný")], "špatný"),
    "dns_ms": (False, [(50, "výborné"), (150, "dobré")], "pomalé"),
    "download_mbps": (True, [(8, "plná"), (5, "snížená")], "nízká"),
}

COLUMNS = ("rsrp", "rsrq", "snr", "latency_ms", "loss_pct", "jitter_ms", "router_ms", "dns_ms",
           "download_mbps")


def _missing(x) -> bool:
    """Chybějící hodnota: None, prázdný text, nan i nekonečno (z importu CSV)."""
    return x is None or x == "" or (isinstance(x, float) and not math.isfinite(x))


def grade(kind: str, value) -> str:
    if _missing(value) or kind not in GRADES:
        return ""
    v = float(value)
    higher_better, limits, last = GRADES[kind]
    for h, name in limits:
        if (v > h) if higher_better else (v < h):
            return name
    return last


JITTER_DEGRADED_MS = 50  # kolísání odezvy, od kterého je měření ZHORŠENÉ (hovory, hry)


def verdict(snr, latency, download, loss=None, jitter=None) -> str:
    """Celkové hodnocení jednoho měření (stejné jako v lte_monitor.py)."""
    if _missing(latency):
        return "VÝPADEK"
    z = None if _missing(loss) else float(loss)
    j = None if _missing(jitter) else float(jitter)
    if float(latency) > 300 or (not _missing(download) and float(download) < 5) or (z is not None and z > 30):
        return "POMALÉ"
    if float(latency) > 100 or (not _missing(snr) and float(snr) < 0) or (z is not None and z > 10) \
            or (j is not None and j > JITTER_DEGRADED_MS):
        return "ZHORŠENÉ"
    return "OK"


# ---------------------------------------------------------------- měření

def parse_ping(out: str) -> list[float]:
    """Časy odpovědí (ms) z výstupu systémového pingu, česky i anglicky.
    Bere jen řádky odpovědí (obsahují TTL), souhrn min/max/průměr se nezapočítá."""
    vals = []
    for line in out.splitlines():
        if "ttl=" not in line.lower():
            continue
        m = re.search(r"[=<]\s?(\d+(?:[.,]\d+)?)\s?ms", line)
        if m:
            vals.append(float(m.group(1).replace(",", ".")))
    return vals


def ping(host: str, count: int = 10) -> tuple[float | None, int | None, float | None]:
    """(medián ms, ztráta %, jitter ms). Bez odpovědi -> (None, 100, None)."""
    cmd = ["ping", "-n", "-c", str(count), "-i", "0.2", "-W", "1", host]
    # anglický výstup s desetinnou tečkou bez ohledu na jazyk systému
    kw = {"env": {**os.environ, "LC_ALL": "C"}}
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=count * 3 + 10,
                             errors="ignore", **kw).stdout
    except FileNotFoundError:
        log.error("Chybí program ping (na Linuxu: sudo apt install iputils-ping)")
        return None, None, None
    except (OSError, subprocess.SubprocessError):
        return None, None, None
    vals = parse_ping(out)
    loss = round(100 * (count - min(len(vals), count)) / count)
    if not vals:
        return None, loss, None
    jitter = round(statistics.mean(abs(a - b) for a, b in zip(vals, vals[1:])), 1) if len(vals) > 1 else None
    return round(statistics.median(vals), 1), loss, jitter


def dns_time(server: str, timeout: float = 3.0) -> int | None:
    """Doba odpovědi DNS (ms) na dotaz přes router. Dotaz jde přímo routeru,
    ne přes Hlídačův DNS senzor, takže se neobjeví mezi dotazy zařízení."""
    label = "".join(random.choice("abcdefghijklmnopqrstuvwxyz0123456789") for _ in range(12))
    q = random.randint(0, 0xFFFF).to_bytes(2, "big") + b"\x01\x00\x00\x01\x00\x00\x00\x00\x00\x00"
    for part in (label, "seznam", "cz"):
        q += bytes([len(part)]) + part.encode()
    q += b"\x00\x00\x01\x00\x01"
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.settimeout(timeout)
    try:
        t0 = time.perf_counter()
        s.sendto(q, (server, 53))
        while True:
            data, _ = s.recvfrom(4096)
            if data[:2] == q[:2]:
                return round((time.perf_counter() - t0) * 1000)
    except OSError:
        return None
    finally:
        s.close()


def download_mbps(mb: int) -> float:
    url = f"https://speed.cloudflare.com/__down?bytes={mb * 1_000_000}"
    req = urllib.request.Request(url, headers={"User-Agent": "hlidac-lte"})
    t0 = time.perf_counter()
    total = 0
    with urllib.request.urlopen(req, timeout=120) as r:  # noqa: S310 (pevná URL)
        while chunk := r.read(256 * 1024):
            total += len(chunk)
    return round(total * 8 / (time.perf_counter() - t0) / 1_000_000, 2)


# ---------------------------------------------------------------- buňka LTE

# Logika buňky je v lte_bunka.py; jména se re-exportují, aby fungovali dosavadní volající (lte.read_cell…)
# a aby volání níže (RouterSignal, LteMonitor) šla přes jména v tomto modulu. Testy, které chtějí změnit
# chování read_cell/record_cell zevnitř, patchují lte_bunka.* (funkce tam čtou vlastní konstanty).
from .lte_bunka import (
    CELL_EMPTY, CELL_ERRORS, CELL_EXTRA_NAMES, CELL_GAP, CELL_ID_NAMES, CELL_PREFIX, CELL_RETRY, CELL_STRONG,
    EARFCN_BANDS, RSRP_JUMP_DB, RSRP_JUMP_WINDOW, _cell_name, cell_fields, cell_id_fields, cell_key,
    cell_strong, cell_summary, earfcn_info, read_cell, record_cell, rsrp_jumps,
)


def probe_error_text(exc: BaseException) -> str:
    """Krátká kategorie chyby bez textu odpovědi routeru (ten může obsahovat MAC adresy)."""
    raw = str(exc).lower()
    if "timed out" in raw or "timeout" in raw:
        kind = "router neodpověděl včas"
    elif "500" in raw:
        kind = "router vrátil chybu 500"
    elif "connect" in raw:
        kind = "nepodařilo se spojit s routerem"
    else:
        kind = "router dotaz odmítl"
    return f"{kind} ({type(exc).__name__})"


class RouterLoginError(Exception):
    """Přihlášení k routeru se nepovedlo (ne chyba čtení dat). Opakuje se s odkladem."""


class RouterAuthError(RouterLoginError):
    """Router odmítl heslo. Další pokusy by ho po 5 chybách zablokovaly (i pro ruční přihlášení),
    proto se čtení routeru pozastaví až do uložení nastavení."""


LOGIN_BACKOFF = (15 * 60, 3600, 6 * 3600)  # odklad po 2., 3., 4.+ neúspěšném přihlášení v řadě
ROUTER_BREAK = 5 * 60  # „Pustit mě do routeru“: router pustí do správy jen jedno přihlášení najednou


def auth_pause_key(url: str, password: str) -> str:
    """Otisk adresy a hesla pro uloženou pauzu (heslo samo se do pauzy neukládá)."""
    import hashlib
    return hashlib.sha256(f"{url}\n{password}".encode()).hexdigest()


def is_auth_error(exc: BaseException) -> bool:
    """Chyba špatného hesla (kód 71233 u routerů MR). Obecná hláška rozpoznávání modelu („Login failed!
    Please check…“) sem nepatří – ta přijde i u správného hesla, když model nepozná, a zkouší se pak další modely."""
    text = str(exc).lower()
    # MR600 s novějším firmwarem hlásí špatné heslo jen kódem, bez slov „wrong password“
    return "wrong password" in text or re.search(r"error code:\s*71233\b", text) is not None


def redact(text: str) -> str:
    """Do logu nepatří přihlašovací údaje: knihovna routeru je u některých chyb spojení vloží do adresy
    (`/cgi/login?data=…&sign=…`, jméno a heslo jen šifrované klíčem odvozeným z času)."""
    return re.sub(r"\b(data|sign|tag|iv)=[^&\s'\")]+", r"\1=…", text)


def router_error_text(exc: BaseException) -> str:
    """Krátký srozumitelný popis chyby čtení routeru. Knihovna routeru vrací v textu výjimky
    celý požadavek i HTML odpověď (stovky znaků) – ty patří do logu, ne na stránku a do databáze."""
    raw = " ".join(str(exc).split())
    low = raw.lower()
    if "500 internal server error" in low:
        return "router dočasně nevydal údaje o signálu (chyba 500)"
    if "wrong password" in low or re.search(r"error code:\s*71233\b", low):
        return ("router odmítl heslo, nebo se s novým firmwarem změnil způsob přihlášení "
                "– nejdřív zkus heslo ručně ve správě routeru")
    if "login failed" in low or "71234" in low:
        return "router odmítl přihlášení (je do něj přihlášený někdo jiný, nebo se změnilo heslo)"
    if "timed out" in low or "timeout" in low:
        return "router neodpověděl včas"
    if "connection refused" in low or "max retries" in low or "failed to establish" in low:
        return "k routeru se nejde připojit"
    return raw[:120] + ("…" if len(raw) > 120 else "")


def router_host(url: str) -> str:
    return url.split("://", 1)[-1].split("/", 1)[0].split(":", 1)[0]


class RouterSignal:
    """Čtení RSRP/RSRQ/SNR z routeru TP-Link (řada MR) přes tplinkrouterc6u."""

    # Pořadí rozpoznávání: nejdřív ovladače, jejichž supports() se nepřihlašuje (jen čte klíč),
    # MR6400 v7 před obecným MR. GCM je poslední – jeho supports() se rovnou přihlašuje.
    CLIENTS = ("TPLinkMR6400v7Client", "TPLinkMRClient", "TPLinkMR600Client", "TPLinkMR200Client",
               "TPLinkMRClientGCM")
    MAX_LOGINS = 2  # nejvýš tolik pokusů o přihlášení při jednom rozpoznávání modelu

    want_wifi_probe = False  # jednou denně: vydá router sílu signálu klientů Wi-Fi? (wifi.probe_assoc)
    TIMEOUT = 10  # s; zamrzlé webové rozhraní routeru nesmí měření zablokovat na minuty
    RESET_AFTER = 3  # po tolika chybách v řadě se model routeru rozpoznává znovu

    def __init__(self, url: str, password: str, model: str | None = None):
        self.url, self.password = url, password
        self._cls = None
        self.model: str | None = model  # naposledy rozpoznaný model (zkusí se jako první)
        self.failures = 0

    def _find_client(self):
        """Rozpozná ovladač s nejvýš MAX_LOGINS pokusy o přihlášení. Obecný provider knihovny
        se nepoužívá: zkouší přihlášení u mnoha rodin routerů a router by se mohl zablokovat."""
        import tplinkrouterc6u as t
        from .mr600_ecc import client_class
        if self.model and getattr(t, self.model, None) is not None:
            return client_class(self.model, getattr(t, self.model))  # známý model; přihlášení ověří až read()
        logins, last = 0, None
        for name in self.CLIENTS:
            cls = getattr(t, name, None)
            if cls is None:
                continue
            cls = client_class(name, cls)
            if logins >= self.MAX_LOGINS:
                break
            try:
                c = cls(self.url, self.password, timeout=self.TIMEOUT)
                if name != "TPLinkMRClientGCM" and not c.supports():
                    continue
                logins += 1
                c.authorize()
                c.logout()
                return cls
            except Exception as exc:
                if is_auth_error(exc):  # model sedí, jen heslo ne – další modely by jen přidaly neúspěšné pokusy
                    raise RouterAuthError(str(exc)) from exc
                last = exc
                continue
        raise RouterLoginError("nepodařilo se přihlásit k routeru (adresa nebo heslo?)"
                               + (f": {router_error_text(last)}" if last else ""))

    def failed(self) -> None:
        """Chyba čtení: model zapomeneme až po několika chybách v řadě (výpadek routeru
        nemá spouštět drahé rozpoznávání všech modelů při každém měření)."""
        self.failures += 1
        if self.failures >= self.RESET_AFTER:
            self._cls, self.model, self.failures = None, None, 0

    def read(self, with_clients: bool = False, config_state: dict | None = None,
             with_cell: bool = False) -> dict:
        """Jedno přihlášení: signál, počítadlo dat LTE a s with_clients i připojená zařízení
        a jejich provoz (None, když je router nevydá). Méně přihlášení = méně záznamů v logu routeru."""
        if self._cls is None:
            self._cls = self._find_client()
            self.model = self._cls.__name__
        client = self._cls(self.url, self.password, timeout=self.TIMEOUT)
        try:
            client.authorize()
        except Exception as exc:
            if is_auth_error(exc):
                raise RouterAuthError(str(exc)) from exc
            text = str(exc)
            if "rsa_key" in text and "eccPubKey_X_HEX" in text:
                # router už vydává ECC klíč (nový firmware), uložený model čeká RSA: příště se rozpozná znovu
                self._cls, self.model = None, None
            raise RouterLoginError(text) from exc
        try:
            try:
                lte = client.get_lte_status()
            except Exception as exc:
                if getattr(client, "_p256", False):
                    # přihlášení prošlo, čtení ne (nový firmware, odhadnutý formát): ať platí odklad, ne pokus každou minutu
                    raise RouterLoginError(f"přihlášení prošlo, čtení ne: {exc}") from exc
                raise
            snr = lte.snr / 10 if lte.snr is not None else None  # router hlásí desetiny dB
            out = {"rsrp": lte.rsrp, "rsrq": lte.rsrq, "snr": snr, "lte_total": lte.total_statistics,
                   "rx_speed": lte.cur_rx_speed, "tx_speed": lte.cur_tx_speed, "clients": None, "stats": None}
            if with_clients:
                try:
                    from .wifi import read_clients
                    out["clients"] = read_clients(client)
                except Exception as exc:
                    log.warning("Seznam zařízení z routeru nejde přečíst: %s", exc)
                try:
                    from .traffic import read_stats
                    out["stats"] = read_stats(client)  # prázdné, když jsou statistiky v routeru vypnuté
                except Exception as exc:
                    log.debug("Statistiky provozu z routeru nejdou přečíst: %s", exc)
            if with_clients:
                try:
                    from .sms import read as read_sms
                    out["sms"] = read_sms(client)
                except Exception as exc:
                    log.debug("SMS z routeru nejdou přečíst: %s", exc)
            if with_cell:
                try:
                    out["cell"] = read_cell(client)
                except Exception as exc:  # starší firmware blok bez filtru nevydá – signál to neovlivní
                    log.debug("Údaje o buňce z routeru nejdou přečíst: %s", router_error_text(exc))
                    out["cell"] = {"info": {}, "key": "", "fields": [], "error": router_error_text(exc)}
            if config_state is not None:
                try:
                    from .routercheck import read_config
                    out["config"] = read_config(client, config_state)
                except Exception as exc:
                    log.warning("Nastavení routeru nejde přečíst: %s", exc)
            # až po buňce a kontrole nastavení: chyba dotazu je nesmí ovlivnit (posudek)
            if with_clients and getattr(self, "want_wifi_probe", False):
                try:
                    from .wifi import probe_assoc
                    out["wifi_probe"] = probe_assoc(client)
                except Exception as exc:  # zjištění nesmí ovlivnit signál ani seznam zařízení
                    # jen kategorie chyby: text odpovědi routeru může obsahovat MAC adresy klientů
                    out["wifi_probe"] = {"ts": int(time.time()), "supported": None, "fields": [],
                                         "error": probe_error_text(exc)}
            self.failures = 0
            return out
        finally:
            try:
                client.logout()  # ať se do routeru můžeš přihlásit i ty
            except Exception:
                pass


# ---------------------------------------------------------------- uložení

def save(conn, ts: int, values: dict, error: str = "", source: str = "hlidac", place: str = "",
         local_down: bool = False) -> None:
    row = {c: values.get(c) for c in COLUMNS}
    row = {k: (None if _missing(v) else v) for k, v in row.items()}
    v = "BEZ SÍTĚ" if local_down else verdict(row["snr"], row["latency_ms"], row["download_mbps"],
                                              row["loss_pct"], row["jitter_ms"])
    conn.execute(
        "INSERT OR IGNORE INTO lte_measurements(ts, rsrp, rsrq, snr, latency_ms, loss_pct, jitter_ms, "
        "router_ms, dns_ms, download_mbps, verdict, error, source, place) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (ts, *[row[c] for c in COLUMNS], v, error or None, source, place or None),
    )


def import_csv(db: Database, text: str) -> tuple[int, int]:
    """Import lte_log.csv ze skriptu lte_monitor.py (stará i nová verze). Vrací (přidáno, přeskočeno)."""
    reader = csv.DictReader(io.StringIO(text.lstrip("﻿")))
    if not reader.fieldnames or "time" not in reader.fieldnames:
        raise ValueError("Soubor nevypadá jako lte_log.csv (chybí sloupec 'time').")
    added = skipped = 0
    has_traffic = False
    with db.session() as conn:
        for r in reader:
            try:
                ts = int(datetime.fromisoformat(r["time"].strip()).timestamp())
            except (ValueError, AttributeError, KeyError):
                skipped += 1
                continue
            vals = {}
            for c in COLUMNS:
                raw = (r.get(c) or "").strip().replace(",", ".")
                try:
                    vals[c] = float(raw) if raw else None
                except ValueError:
                    vals[c] = None
            before = conn.total_changes
            save(conn, ts, vals, r.get("error") or "", source="lte_monitor", place=(r.get("place") or "").strip())
            if conn.total_changes > before:
                added += 1
            else:
                skipped += 1
            total = (r.get("lte_total") or "").strip()
            if total:
                from .traffic import IMPORT_SPEEDTEST_MB, _int
                try:
                    conn.execute(
                        "INSERT OR IGNORE INTO lte_traffic(ts, total_bytes, rx_speed, tx_speed, own_bytes) "
                        "VALUES(?,?,?,?,?)",
                        (ts, int(float(total)), _int(r.get("lte_rx_speed")), _int(r.get("lte_tx_speed")),
                         IMPORT_SPEEDTEST_MB * 1_000_000 if vals.get("download_mbps") is not None else 0))
                    has_traffic = True
                except (ValueError, OverflowError):   # vadné číslo, nan, inf
                    pass
        if has_traffic:
            from .traffic import recompute_lte
            recompute_lte(conn)
    return added, skipped


# ---------------------------------------------------------------- vlákno

@dataclass
class LteSettings:
    enabled: bool
    router_url: str
    password: str
    interval: int
    ping_host: str
    speedtest_minutes: int
    speedtest_mb: int


def load_settings(db: Database) -> LteSettings:
    def g(k):
        if k == "lte_router_password":
            return db.get_setting(k) or ""
        return db.get_setting(k) or DEFAULTS[k]

    def num(k, lo, hi):
        try:
            return max(lo, min(hi, int(float(g(k)))))
        except ValueError:
            return int(DEFAULTS[k])
    return LteSettings(
        enabled=g("lte_enabled") == "1",
        router_url=g("lte_router_url").strip(),
        password=g("lte_router_password"),
        interval=num("lte_interval", 30, 3600),
        ping_host=g("lte_ping_host").strip(),
        speedtest_minutes=num("lte_speedtest_minutes", 0, 1440),
        speedtest_mb=num("lte_speedtest_mb", 1, 100),
    )


class LteMonitor:
    def __init__(self, db: Database):
        self.db = db
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._signal: RouterSignal | None = None
        self._last_speedtest = 0.0
        self.last: dict | None = None
        self.last_error: str | None = None
        self.last_router_error: str | None = None  # jen nepřečtený signál, internet v pořádku
        self.clients_count: int | None = None
        self._pending_own = 0
        self._outage_start: int | None = None
        self._config_ts = 0.0
        self._config_now = False
        self.cell: dict | None = None  # údaje o aktuální buňce LTE, když je router vydá
        self._cell_errors = 0
        self.router_auth_paused = False  # router odmítl heslo – čtení stojí do uložení nastavení
        self._login_failures = 0          # neúspěšná přihlášení v řadě (jiná chyba než špatné heslo)
        self._login_next = 0.0            # dřív se o přihlášení nepokoušet
        self.router_break_until = 0.0     # do té doby se k routeru nepřihlašovat (je v něm uživatel)

    def _cell_probe(self) -> dict:
        try:
            return json.loads(self.db.get_setting("lte_cell_probe") or "{}")
        except ValueError:
            return {}

    def _cell_probe_update(self, cell: dict) -> None:
        """Zapamatuje, jestli router údaje o buňce vydává, která pole identity a názvy všech polí.
        Chyba čtení není „nevydává“: na den se čtení odloží až po CELL_ERRORS chybách v řadě."""
        old = self._cell_probe()
        if cell.get("error") or not cell.get("fields"):
            self._cell_errors += 1
            if self._cell_errors < CELL_ERRORS:
                return
            new = old | {"supported": False, "ts": int(time.time()), "error": cell.get("error") or "prázdná odpověď"}
        else:
            self._cell_errors = 0
            ids = cell_id_fields(cell.get("info") or {})
            if ids:
                # pole identity si pamatujeme podle nejúplnějšího čtení
                ids = sorted(set(ids) | set(old.get("id_fields") or [])) if old.get("supported") else ids
            new = {"supported": bool(ids), "ts": int(time.time()), "fields": cell["fields"],
                   "id_fields": ids, "strong": cell_strong(ids), "error": None}
            if {k: old.get(k) for k in ("supported", "fields", "id_fields")} == \
                    {k: new[k] for k in ("supported", "fields", "id_fields")} and new["supported"]:
                return
        self.db.set_setting("lte_cell_probe", json.dumps(new, ensure_ascii=False))

    @property
    def router_model(self) -> str | None:
        return self._signal.model if self._signal else None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="lte", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def check_config_now(self) -> None:
        """Nastavení routeru přečíst při nejbližším měření (a měřit hned)."""
        self._config_now = True
        self._wake.set()

    def router_break(self, seconds: int = ROUTER_BREAK) -> None:
        """Na chvíli se k routeru nepřihlašovat, ať se do jeho správy dostane uživatel.
        Jen v paměti: restart Hlídače přestávku ukončí, nic se neukládá."""
        self.router_break_until = time.time() + max(0, seconds)
        log.info("Přestávka ve čtení routeru na %d min (uživatel jde do správy routeru)", seconds // 60)

    def router_break_end(self) -> None:
        """Přestávku ukončit a router přečíst hned."""
        self._router_break_over()
        self._wake.set()

    def _router_break_over(self) -> None:
        # uživatel v routeru nejspíš něco měnil: nastavení routeru porovnat hned, ne až za CONFIG_INTERVAL
        self.router_break_until = 0.0
        self._config_now = True
        log.info("Přestávka ve čtení routeru skončila")

    @property
    def router_break_active(self) -> bool:
        return time.time() < self.router_break_until

    def reload(self, resume_auth: bool = False) -> None:
        """Nové přihlášení k routeru a měření hned. Pauzu kvůli heslu a odklad přihlášení ruší jen
        uložení nastavení (resume_auth) – „Měřit teď“ ne, jinak by pět kliknutí router zablokovalo."""
        self._signal = None
        if resume_auth:
            self.db.set_setting("lte_auth_paused", "")
            self.router_auth_paused = False
            self._login_failures, self._login_next = 0, 0.0
        self._wake.set()

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                st = load_settings(self.db)
            except Exception:
                # např. "database is locked" - vlákno nesmí spadnout, zkusí to za chvíli znovu
                log.exception("Nastavení LTE nejde načíst, zkusím to znovu")
                self._wake.wait(30)
                self._wake.clear()
                continue
            if st.enabled:
                try:
                    self.measure(st)
                except Exception as exc:
                    self.last_error = str(exc)
                    log.exception("Měření LTE selhalo")
            self._wake.wait(st.interval if st.enabled else 30)
            self._wake.clear()

    def measure(self, st: LteSettings) -> dict:
        ts = now()
        errors: list[str] = []
        router_err = ""
        vals: dict = {}
        clients = None
        router: dict = {}
        paused = bool(st.password) and \
            self.db.get_setting("lte_auth_paused") == auth_pause_key(st.router_url, st.password)
        self.router_auth_paused = paused
        if self.router_break_until and not self.router_break_active:
            self._router_break_over()         # přestávka doběhla sama
        if paused:
            router_err = "router: čtení pozastaveno – router odmítl heslo"
            errors.append(router_err)
        elif st.password and self.router_break_active:
            pass  # uživatel je ve správě routeru: signál se teď nečte, internet se měří dál (není to chyba)
        elif st.password and time.time() < self._login_next:
            router_err = "router: přihlášení se nedaří – další pokus v " + \
                time.strftime("%H:%M", time.localtime(self._login_next))
            errors.append(router_err)
        elif st.password:
            sig = self._signal  # reload() z webového vlákna může self._signal kdykoli vynulovat
            if sig is None or (sig.url, sig.password) != (st.router_url, st.password):
                sig = self._signal = RouterSignal(st.router_url, st.password,
                                                  model=self.db.get_setting("router_model") or None)
            try:
                want_cfg = self._config_now or time.time() - self._config_ts >= CONFIG_INTERVAL
                probe = None
                if want_cfg:
                    try:
                        probe = json.loads(self.db.get_setting("router_probe") or "{}")
                    except ValueError:
                        probe = {}
                cell_probe = self._cell_probe()
                want_cell = cell_probe.get("supported") is not False or \
                    time.time() - cell_probe.get("ts", 0) >= CELL_RETRY
                from .wifi import WIFI_PROBE_EVERY
                try:
                    wprobe_ts = int(json.loads(self.db.get_setting("wifi_signal_probe") or "{}").get("ts") or 0)
                except (ValueError, TypeError, AttributeError):
                    wprobe_ts = 0
                sig.want_wifi_probe = time.time() - wprobe_ts >= WIFI_PROBE_EVERY
                router = sig.read(with_clients=True, config_state=probe, with_cell=want_cell)
                if "cell" in router:
                    self._cell_probe_update(router["cell"])
                wp = router.get("wifi_probe")
                if wp:
                    if not wp.get("error") and not wp.get("clients"):
                        wp["ts"] = int(time.time()) - WIFI_PROBE_EVERY + 3600   # nikdo na Wi-Fi: zkusit za hodinu
                    self.db.set_setting("wifi_signal_probe", json.dumps(wp, ensure_ascii=False))
                if sig.model and sig.model != self.db.get_setting("router_model"):
                    self.db.set_setting("router_model", sig.model)
                if want_cfg:
                    self._config_now, self._config_ts = False, time.time()
                    self.db.set_setting("router_probe", json.dumps(probe))
                vals.update(rsrp=router["rsrp"], rsrq=router["rsrq"], snr=router["snr"])
                self._login_failures, self._login_next = 0, 0.0
                clients = router.get("clients")
            except ImportError:
                errors.append("chybí knihovna tplinkrouterc6u")
            except RouterAuthError as exc:
                # žádné sig.failed(): rozpoznávání modelu by zkoušelo další přihlášení
                log.warning("Router odmítl heslo, čtení routeru pozastaveno: %s", redact(" ".join(str(exc).split()))[:300])
                self.db.set_setting("lte_auth_paused", auth_pause_key(st.router_url, st.password))
                self.router_auth_paused = True
                router_err = f"router: {router_error_text(exc)}"
                errors.append(router_err)
                try:
                    from .store import add_alert
                    with self.db.session() as conn:
                        add_alert(conn, "router_password", "warn",
                                  "Router odmítl heslo (nebo změnil způsob přihlášení) – Hlídač přestal číst router, aby ho nezablokoval",
                                  detail={"router": st.router_url})
                except Exception:
                    log.exception("Upozornění na špatné heslo k routeru nejde uložit")
            except RouterLoginError as exc:
                # přihlášení selhalo z jiného důvodu: model nemazat (žádné sig.failed()) a od druhé
                # chyby v řadě čekat 15 min, 1 h, pak 6 h – opakované pokusy by router mohly zablokovat
                self._login_failures += 1
                if self._login_failures >= 2:
                    delay = LOGIN_BACKOFF[min(self._login_failures - 2, len(LOGIN_BACKOFF) - 1)]
                    self._login_next = time.time() + delay
                log.warning("Přihlášení k routeru selhalo (%d× v řadě): %s", self._login_failures,
                            redact(" ".join(str(exc).split()))[:300])
                router_err = f"router: {router_error_text(exc)}"
                errors.append(router_err)
            except Exception as exc:
                sig.failed()  # po opakovaných chybách se model rozpozná znovu
                log.warning("Čtení routeru selhalo: %s", redact(" ".join(str(exc).split()))[:2000])
                router_err = f"router: {router_error_text(exc)}"
                errors.append(router_err)
        lat, loss, jit = ping(st.ping_host, 10)
        vals.update(latency_ms=lat, loss_pct=loss, jitter_ms=jit)
        if lat is None:
            errors.append("bez internetu")
        host = router_host(st.router_url)
        vals["router_ms"] = ping(host, 3)[0]
        if vals["router_ms"] is None:
            errors.append("router neodpovídá (Wi-Fi?)")
        vals["dns_ms"] = dns_time(host)
        if st.speedtest_minutes and lat is not None and \
                time.time() - self._last_speedtest >= st.speedtest_minutes * 60:
            self._last_speedtest = time.time()
            try:
                vals["download_mbps"] = download_mbps(st.speedtest_mb)
            except Exception as exc:
                errors.append(f"test rychlosti: {exc}")
        local_down = lat is None and vals["router_ms"] is None
        if local_down:
            errors = ["počítač není v síti (neodpovídá ani router) – nepočítá se jako výpadek LTE"]
        err = "; ".join(errors)
        # Počítadlo routeru se čte PŘED testem rychlosti, takže stažená data testu se objeví
        # až v přírůstku příštího měření - tam je také odečteme.
        own, self._pending_own = self._pending_own, (
            st.speedtest_mb * 1_000_000 if vals.get("download_mbps") is not None else 0)
        v = "BEZ SÍTĚ" if local_down else verdict(vals.get("snr"), lat, vals.get("download_mbps"), loss, jit)
        from . import notify
        nst = notify.load_settings(self.db)
        with self.db.session() as conn:
            save(conn, ts, vals, err, local_down=local_down)
            from . import traffic
            traffic.record_lte(conn, ts, router.get("lte_total"), router.get("rx_speed"), router.get("tx_speed"), own)
            if clients is not None:
                from . import netutil, wifi
                try:
                    if not getattr(self, "_own_mac", None):
                        self._own_mac = netutil.own_mac()
                    wifi.sync(conn, clients, ts, own_mac=self._own_mac)
                    self.clients_count = len(clients)
                except Exception:
                    log.exception("Uložení zařízení z routeru selhalo")
            if router.get("stats"):
                traffic.record_devices(conn, ts, router["stats"])
                if own:
                    # vlastní test rychlosti stáhl známé množství dat do tohoto počítače:
                    # z toho se pozná, které počítadlo routeru je stahování
                    try:
                        from . import netutil, outbound
                        if not getattr(self, "_own_mac", None):
                            self._own_mac = netutil.own_mac()
                        outbound.calibrate(conn, ts, self._own_mac, own)
                    except Exception:
                        log.exception("Ověření směru provozu selhalo")
            notify.check_measure(conn, self, ts, v, nst)
            if router.get("sms") is not None:
                from . import sms
                sms.sync(conn, router["sms"], ts)
            if (router.get("cell") or {}).get("key") and router.get("rsrp") is not None:
                self.cell = router["cell"]["info"]
                record_cell(conn, ts, router["cell"], self._cell_probe().get("id_fields"))
            if router.get("config"):
                from . import routercheck
                routercheck.store(self.db, conn, router["config"])
        self.last = vals | {"ts": ts, "error": err, "verdict": v}
        # Samotná chyba čtení routeru (internet funguje) není poplach: jde jen o chybějící hodnoty signálu.
        only_router = bool(router_err) and errors == [router_err]
        self.last_error = None if only_router else (err or None)
        self.last_router_error = router_err if only_router else None
        return self.last
