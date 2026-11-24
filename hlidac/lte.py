"""Měření LTE připojení: signál z TP-Link routeru, odezva a rychlost stahování.

Funguje jen když ho uživatel zapne na stránce LTE signál. Každých N sekund:
  * přihlásí se do administrace routeru (knihovna tplinkrouterc6u), přečte RSRP,
    RSRQ a SNR a hned se odhlásí, aby se do routeru mohl přihlásit i člověk,
  * změří odezvu systémovým pingem (bez okna konzole),
  * jednou za M minut stáhne malý testovací soubor a spočítá rychlost.

Po špatném hesle měření přestane zkoušet přihlášení, dokud se heslo nezmění:
TP-Link po několika neúspěšných pokusech administraci dočasně zamkne.
"""
from __future__ import annotations

import base64
import csv
import io
import logging
import re
import statistics
import subprocess
import sys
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
    "lte_interval": "60",        # s
    "lte_speed_every": "30",     # min, 0 = vypnuto
    "lte_speed_mb": "10",
    "lte_ping_host": "1.1.1.1",
    "lte_place": "",
}
SPEEDTEST_URL = "https://speed.cloudflare.com/__down?bytes={bytes}"
ROUTER_CLIENTS = ["TPLinkMRClient", "TPLinkMRClientGCM", "TPLinkMR200Client",
                  "TPLinkMR6400v7Client", "TPLinkMR600Client"]


# ---------------------------------------------------------------- heslo k routeru

def protect(secret: str) -> str:
    """Heslo k routeru se musí dát přečíst zpět. Na Windows ho šifruje DPAPI
    (rozšifrovat ho jde jen pod stejným uživatelem Windows), jinde jen zakóduje."""
    data = secret.encode("utf-8")
    if sys.platform == "win32":
        try:
            return "dpapi:" + base64.b64encode(_dpapi(data, encrypt=True)).decode()
        except OSError:
            log.warning("DPAPI není k dispozici, heslo k routeru se uloží jen zakódované")
    return "b64:" + base64.b64encode(data).decode()


def unprotect(stored: str | None) -> str:
    if not stored:
        return ""
    kind, _, payload = stored.partition(":")
    raw = base64.b64decode(payload)
    if kind == "dpapi":
        return _dpapi(raw, encrypt=False).decode("utf-8")
    return raw.decode("utf-8")


def _dpapi(data: bytes, encrypt: bool) -> bytes:
    import ctypes
    from ctypes import wintypes

    class BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    buf = ctypes.create_string_buffer(data, len(data))
    blob_in = BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    blob_out = BLOB()
    crypt32 = ctypes.windll.crypt32
    fn = crypt32.CryptProtectData if encrypt else crypt32.CryptUnprotectData
    ok = fn(ctypes.byref(blob_in), None, None, None, None, 0x1, ctypes.byref(blob_out))  # UI_FORBIDDEN
    if not ok:
        raise OSError("DPAPI selhalo")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(blob_out.pbData)


# ---------------------------------------------------------------- nastavení

@dataclass
class LteSettings:
    enabled: bool
    router_url: str
    password: str
    interval: int
    speed_every: int
    speed_mb: int
    ping_host: str
    place: str

    @classmethod
    def load(cls, db: Database) -> "LteSettings":
        g = lambda k: db.get_setting(k, DEFAULTS.get(k))  # noqa: E731
        try:
            password = unprotect(db.get_setting("lte_password"))
        except Exception:
            password = ""
        return cls(
            enabled=g("lte_enabled") == "1",
            router_url=g("lte_router_url") or DEFAULTS["lte_router_url"],
            password=password,
            interval=_clamp(g("lte_interval"), 60, 15, 3600),
            speed_every=_clamp(g("lte_speed_every"), 30, 0, 1440),
            speed_mb=_clamp(g("lte_speed_mb"), 10, 1, 100),
            ping_host=g("lte_ping_host") or DEFAULTS["lte_ping_host"],
            place=(g("lte_place") or "").strip(),
        )


def _clamp(value, default: int, lo: int, hi: int) -> int:
    try:
        return max(lo, min(hi, int(value)))
    except (TypeError, ValueError):
        return default


def normalize_url(url: str) -> str:
    url = (url or "").strip().rstrip("/")
    if url and not url.startswith(("http://", "https://")):
        url = "http://" + url
    return url or DEFAULTS["lte_router_url"]


# ---------------------------------------------------------------- měření

def parse_ping(output: str, count: int) -> float | None:
    """Medián časů z výstupu pingu (Windows česky i anglicky, Linux, macOS)."""
    vals = [float(v.replace(",", ".")) for v in
            re.findall(r"(?:time|čas|cas)\s?[=<]\s?(\d+(?:[.,]\d+)?)\s?ms", output, re.IGNORECASE)]
    vals = vals[:count]
    return round(statistics.median(vals), 1) if vals else None


def ping(host: str, count: int = 5) -> float | None:
    win = sys.platform == "win32"
    cmd = ["ping", "-n" if win else "-c", str(count), "-w" if win else "-W", "2000" if win else "2", host]
    kwargs = {}
    if win:
        kwargs["creationflags"] = 0x08000000  # CREATE_NO_WINDOW: Hlídač běží bez konzole
    try:
        res = subprocess.run(cmd, capture_output=True, timeout=count * 3 + 5, **kwargs)
    except (OSError, subprocess.SubprocessError):
        return None
    out = res.stdout.decode("utf-8", errors="ignore")
    if win and not parse_ping(out, count):
        out = res.stdout.decode("cp852", errors="ignore")  # česká konzole Windows
    return parse_ping(out, count)


def measure_download(mb: int) -> float:
    req = urllib.request.Request(SPEEDTEST_URL.format(bytes=mb * 1_000_000),
                                 headers={"User-Agent": "hlidac-lte"})
    start = time.perf_counter()
    total = 0
    with urllib.request.urlopen(req, timeout=120) as r:
        while chunk := r.read(256 * 1024):
            total += len(chunk)
    secs = time.perf_counter() - start
    return round(total * 8 / secs / 1_000_000, 2)


class AuthFailed(Exception):
    pass


def is_auth_error(exc: Exception) -> bool:
    """Odmítnuté přihlášení. Routery řady MR hlásí špatné heslo obecnou ClientException
    („Login failed, wrong password. Auth times: 1/5“), proto se rozhoduje i podle textu."""
    if type(exc).__name__ == "AuthorizeError":
        return True
    msg = str(exc).lower()
    return "login failed" in msg or "wrong password" in msg or "auth times" in msg


class RouterReader:
    """Čtení hodnot z TP-Link LTE routeru. Model se rozpozná jednou a zapamatuje."""

    def __init__(self, db: Database):
        self.db = db

    def _client(self, url: str, password: str):
        import tplinkrouterc6u as t

        cached = self.db.get_setting("lte_client")
        if cached and hasattr(t, cached):
            return getattr(t, cached)(url, password)
        client = t.TplinkRouterProvider.get_client(url, password)  # jen pasivní supports()
        self.db.set_setting("lte_client", type(client).__name__)
        return client

    def read(self, url: str, password: str) -> dict:
        client = self._client(url, password)
        try:
            client.authorize()
        except Exception as e:
            if is_auth_error(e):
                raise AuthFailed(str(e)) from e
            raise
        try:
            s = client.get_lte_status()
        finally:
            try:
                client.logout()
            except Exception:
                pass
        return {
            "rsrp": s.rsrp, "rsrq": s.rsrq,
            "snr": s.snr / 10 if s.snr is not None else None,  # router hlásí desetiny dB
            "network": getattr(s, "network_type_info", None),
        }


# ---------------------------------------------------------------- vlákno

class LteMonitor:
    def __init__(self, db: Database, reader=None, pinger=ping, downloader=measure_download):
        self.db = db
        self.reader = reader or RouterReader(db)
        self.pinger = pinger
        self.downloader = downloader
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self.error: str | None = None
        self.auth_blocked_for: str | None = None   # heslo, se kterým přihlášení selhalo
        self.last_ts: int | None = None
        self._last_speed = 0.0

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="lte", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def wake(self, speedtest: bool = False) -> None:
        """Změněné nastavení nebo „Změřit teď“: probudí vlákno hned."""
        if speedtest:
            self._last_speed = 0.0
        self.auth_blocked_for = None
        self._wake.set()

    def _run(self) -> None:
        while not self._stop.is_set():
            st = LteSettings.load(self.db)
            if st.enabled:
                try:
                    self.measure_once(st)
                except Exception as e:  # nikdy nespadnout celé vlákno
                    log.exception("Měření LTE selhalo")
                    self.error = str(e)
            self._wake.wait(st.interval if st.enabled else 3600)
            self._wake.clear()

    def measure_once(self, st: LteSettings) -> dict:
        row = {"ts": now(), "place": st.place or None, "rsrp": None, "rsrq": None, "snr": None,
               "network": None, "latency_ms": None, "download_mbps": None}
        errors = []
        if not st.password:
            errors.append("není zadané heslo k routeru")
        elif self.auth_blocked_for == st.password:
            errors.append("přihlášení k routeru selhalo – zkontroluj heslo (další pokusy jsou pozastavené)")
        else:
            try:
                row.update(self.reader.read(st.router_url, st.password))
            except AuthFailed:
                self.auth_blocked_for = st.password
                errors.append("router odmítl heslo – další pokusy jsou pozastavené, aby se administrace nezamkla")
            except Exception as e:
                errors.append(f"router: {e}")
        row["latency_ms"] = self.pinger(st.ping_host)
        if row["latency_ms"] is None:
            errors.append("ping bez odpovědi")
        if st.speed_every and time.time() - self._last_speed >= st.speed_every * 60:
            self._last_speed = time.time()
            try:
                row["download_mbps"] = self.downloader(st.speed_mb)
            except Exception as e:
                errors.append(f"test rychlosti: {e}")
        row["error"] = "; ".join(errors) or None
        insert_sample(self.db, row)
        self.error = row["error"]
        self.last_ts = row["ts"]
        return row


# ---------------------------------------------------------------- data

COLUMNS = ("ts", "place", "rsrp", "rsrq", "snr", "network", "latency_ms", "download_mbps", "error")


def insert_sample(db: Database, row: dict) -> None:
    with db.session() as conn:
        conn.execute(
            f"INSERT INTO lte_samples({','.join(COLUMNS)}) VALUES({','.join('?' * len(COLUMNS))})",
            tuple(row.get(c) for c in COLUMNS),
        )


def _num(v):
    try:
        return float(v) if v not in (None, "") else None
    except ValueError:
        return None


def import_csv(db: Database, text: str) -> int:
    """Načte lte_log.csv ze samostatného skriptu lte_monitor.py. Vrací počet nových řádků.

    Starší verze skriptu ukládala SNR v desetinách dB (např. 48 místo 4,8):
    hodnoty nad 30 dB se proto dělí deseti (reálné SNR v LTE tak vysoko nebývá).
    """
    reader = csv.DictReader(io.StringIO(text.lstrip("﻿")))
    if not reader.fieldnames or "time" not in reader.fieldnames:
        raise ValueError("Soubor nevypadá jako lte_log.csv (chybí sloupec time).")
    added = 0
    with db.session() as conn:
        for r in reader:
            try:
                ts = int(datetime.fromisoformat(r["time"]).timestamp())
            except (TypeError, ValueError):
                continue
            snr = _num(r.get("snr"))
            if snr is not None and snr > 30:
                snr = snr / 10
            exists = conn.execute("SELECT 1 FROM lte_samples WHERE ts=?", (ts,)).fetchone()
            if exists:
                continue
            conn.execute(
                f"INSERT INTO lte_samples({','.join(COLUMNS)}) VALUES({','.join('?' * len(COLUMNS))})",
                (ts, (r.get("place") or "").strip() or None, _num(r.get("rsrp")), _num(r.get("rsrq")),
                 snr, None, _num(r.get("latency_ms")), _num(r.get("download_mbps")),
                 (r.get("error") or "").strip() or None),
            )
            added += 1
    return added
