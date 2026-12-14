"""Hlídání vlastních webů (např. Správa SSZ, StockWatcher): každých 5 minut jeden požadavek na adresu,
při výpadku upozornění do mobilu, po obnovení zpráva s délkou výpadku.

Posílá jen obyčejný GET bez cookies a bez dat (jako návštěvník), tělo odpovědi nečte. Když nejde ani
internet doma (ping), kolo se přeskočí – výpadek LTE není výpadek webu."""
from __future__ import annotations

import json
import logging
import threading
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit

from .db import Database
from .store import add_alert

log = logging.getLogger("hlidac")

SETTING = "web_monitor"            # JSON [{"url", "name"}]
STATE = "web_monitor_state"        # JSON {url: {...}}
INTERVAL = 300
TIMEOUT = 15
FAILS_TO_ALERT = 2                 # 2 neúspěchy v řadě (≈ 10 min), ať jedna pomalá odpověď nebudí
MAX_SITES = 10


def parse_sites(text: str) -> tuple[list[dict], list[str]]:
    """Řádek = adresa a volitelně jméno („https://ssz.example.cz Správa SSZ“). Vrací (weby, chyby)."""
    sites, errors = [], []
    for line in (text or "").splitlines():
        line = line.strip()
        if not line:
            continue
        url, _, name = line.partition(" ")
        if "://" not in url:
            url = "https://" + url
        p = urlsplit(url)
        if p.scheme not in ("http", "https") or not p.hostname or p.username or p.password:
            errors.append(line[:80])
            continue
        if any(s["url"] == url for s in sites):
            continue
        sites.append({"url": url, "name": (name.strip() or p.hostname)[:60]})
    if len(sites) > MAX_SITES:
        errors.append(f"nejvýš {MAX_SITES} adres")
        sites = sites[:MAX_SITES]
    return sites, errors


def load_sites(db: Database) -> list[dict]:
    try:
        v = json.loads(db.get_setting(SETTING) or "[]")
        return [s for s in v if isinstance(s, dict) and s.get("url")] if isinstance(v, list) else []
    except ValueError:
        return []


def load_state(db: Database) -> dict:
    try:
        v = json.loads(db.get_setting(STATE) or "{}")
        return v if isinstance(v, dict) else {}
    except ValueError:
        return {}


def save_sites(db: Database, sites: list[dict]) -> None:
    db.set_setting(SETTING, json.dumps(sites, ensure_ascii=False))
    st = load_state(db)
    db.set_setting(STATE, json.dumps({u: v for u, v in st.items() if any(s["url"] == u for s in sites)}))


def check(url: str, timeout: float = TIMEOUT) -> tuple[bool, str, int | None]:
    """(běží, popis, ms). Web běží, když odpoví stavem pod 500 (kromě 404) – i přihlašovací stránka je „běží“."""
    req = urllib.request.Request(url, headers={"User-Agent": "Hlidac (hlidani webu)", "Accept": "*/*"})
    t0 = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:   # noqa: S310 (adresu zadal uživatel)
            code = r.status
    except urllib.error.HTTPError as exc:
        code = exc.code
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        reason = getattr(exc, "reason", exc)
        text = "neodpověděl včas" if isinstance(reason, TimeoutError) or "timed out" in str(reason) else \
            "nejde se připojit"
        return False, text, None
    ms = int((time.monotonic() - t0) * 1000)
    if code >= 500 or code == 404:
        return False, f"chyba {code}", ms
    return True, f"OK ({code})", ms


def _fmt(sec: int) -> str:
    m = max(1, sec // 60)
    return f"{m} min" if m < 120 else f"{m // 60} h {m % 60} min"


class WebMonitor:
    def __init__(self, db: Database, internet_ok=None):
        self.db = db
        self._stop = threading.Event()
        self._internet_ok = internet_ok or (lambda: _internet_ok(db))

    def start(self) -> None:
        threading.Thread(target=self._run, name="weby", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        self._stop.wait(60)          # po startu nejdřív DNS a zbytek Hlídače
        while not self._stop.is_set():
            try:
                self.round()
            except Exception:
                log.exception("Hlídání webů selhalo")
            self._stop.wait(INTERVAL)

    def round(self, now: int | None = None) -> None:
        sites = load_sites(self.db)
        if not sites:
            return
        now = now or int(time.time())
        results = {s["url"]: check(s["url"]) for s in sites}
        if not any(ok for ok, _, _ in results.values()) and not self._internet_ok():
            log.info("Hlídání webů: doma nejde internet, kolo přeskočeno")
            return
        state = load_state(self.db)
        alerts = []
        for s in sites:
            ok, text, ms = results[s["url"]]
            st = state.get(s["url"]) or {}
            st.update(checked=now, result=text, ms=ms)
            if ok:
                if st.get("alerted"):
                    alerts.append(("web_up", "info", f"Web {s['name']} zase běží (výpadek {_fmt(now - st['down_since'])})",
                                   s))
                st.update(ok=True, fails=0, down_since=None, alerted=False, last_ok=now)
            else:
                st["fails"] = int(st.get("fails") or 0) + 1
                st["ok"] = False
                st["down_since"] = st.get("down_since") or now
                if st["fails"] >= FAILS_TO_ALERT and not st.get("alerted"):
                    st["alerted"] = True
                    alerts.append(("web_down", "warn", f"Web {s['name']} neběží: {text}", s))
            state[s["url"]] = st
        self.db.set_setting(STATE, json.dumps(state))
        if alerts:
            from .health import power_related
            navazuje = False
            with self.db.session() as conn:
                for typ, sev, msg, s in alerts:
                    if typ == "web_down" and power_related(conn, "Web neběží", msg, now):
                        state[s["url"]]["alerted"] = False   # bez „zase běží“; po okně se ohlásí, když dál neběží
                        navazuje = True
                        continue
                    add_alert(conn, typ, sev, msg, detail={"web": s["url"]})
            if navazuje:
                self.db.set_setting(STATE, json.dumps(state))


def _internet_ok(db: Database | None = None) -> bool:
    from .lte import DEFAULTS, ping
    host = (db.get_setting("lte_ping_host") if db else None) or DEFAULTS["lte_ping_host"]
    return ping(host, 3)[0] is not None
