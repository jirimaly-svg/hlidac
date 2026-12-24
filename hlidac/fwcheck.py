"""Nový firmware pro router: jednou denně se podívá na stránku podpory TP-Link.

Hlídač firmware NIKDY sám neinstaluje - jen upozorní, že je k dispozici novější verze, než má
router, a dá odkaz ke stažení. Důvody: knihovna tplinkrouterc6u u řady MR nahrávání firmwaru
neumí, TP-Link ho pro LTE routery vydává jako soubor ke stažení a nepovedené flashování
= mrtvý router a žádný internet doma (včetně Hlídače samotného).

Je to nové odchozí spojení (na www.tp-link.com), proto je kontrola ve výchozím stavu vypnutá
a zapíná se v Nastavení → Zabezpečení routeru. Nainstalovanou verzi bere z kontroly routeru
(routercheck, settings.router_config), k routeru se kvůli tomu znovu nepřihlašuje.

Stránka (ověřeno 30. 11. 2026, Archer MR600 v5): položky typu
„Archer MR600(EU)_V5_1.9.0 Build 260805“ a odkazy „Archer_MR600v5_1.9.0 Build 260805.zip“.
"""
from __future__ import annotations

import json
import logging
import re
import time
import urllib.error
import urllib.request

log = logging.getLogger(__name__)

CHECK_EVERY = 86400
DEFAULT_MODEL = ("archer-mr600", "v5")   # router uživatele, dokud kontrola routeru neproběhne
PAGE_LIMIT = 4_000_000                   # stránka má ~stovky kB; víc nečíst
SLUG_RE = re.compile(r"^[a-z0-9-]{2,40}$")
_SEP = r"(?:\s|_|%20|&nbsp;|\+)+"
VERSION_RE = re.compile(r"(\d{1,2}\.\d{1,2}\.\d{1,3})" + _SEP + r"Build" + _SEP + r"(\d{6})", re.I)


def support_url(slug: str, hw: str) -> str:
    return f"https://www.tp-link.com/cz/support/download/{slug}/{hw}/"


def model_slug(firmware: dict | None) -> tuple[str, str]:
    """('archer-mr600', 'v5') z údajů, které vrací router (model, hardware_version)."""
    fw = firmware or {}
    slug = re.sub(r"\s+", "-", (fw.get("model") or "").strip().lower())
    m = re.search(r"\bv(\d{1,2})(?:\.\d+)?\b", fw.get("hardware") or "", re.I)
    if SLUG_RE.match(slug) and m:
        return slug, f"v{int(m[1])}"
    return DEFAULT_MODEL


def parse_installed(version: str | None) -> dict | None:
    """'1.7.0 0.9.1 v0001.0 Build 260518 Rel.67803n' -> {'version': '1.7.0', 'build': '260518'}."""
    v = re.match(r"\s*(\d{1,2}\.\d{1,2}\.\d{1,3})", version or "")
    b = re.search(r"Build\s+(\d{6})", version or "")
    if not b:
        return None
    return {"version": v[1] if v else "", "build": b[1]}


def parse_versions(html: str, slug: str) -> list[dict]:
    """Všechny verze firmwaru pro daný model na stránce, nejnovější první (podle data buildu).

    Bere se jen shoda, před kterou (do 80 znaků) stojí označení modelu, např. „MR600“ -
    aby se nezapočítalo nic jiného ze stránky (související produkty, jiné stažení).
    """
    token = slug.split("-")[-1].lower()
    found: dict[str, dict] = {}
    for m in VERSION_RE.finditer(html or ""):
        before = html[max(0, m.start() - 80):m.start()].lower()
        if token not in before:
            continue
        found.setdefault(m[2], {"version": m[1], "build": m[2]})
    return sorted(found.values(), key=lambda x: (x["build"], _vt(x["version"])), reverse=True)


def _vt(v: str) -> tuple:
    return tuple(int(p) for p in v.split(".") if p.isdigit())


def is_newer(latest: dict, installed: dict) -> bool:
    if latest["build"] != installed["build"]:
        return latest["build"] > installed["build"]   # YYMMDD - řetězce se porovnají správně
    return _vt(latest["version"]) > _vt(installed.get("version") or "0")


def fetch_page(url: str, timeout: float = 20) -> str:
    """Stáhne stránku podpory. Vyhodí RuntimeError s českou zprávou."""
    if not url.startswith("https://www.tp-link.com/"):
        raise RuntimeError("Neplatná adresa stránky TP-Link")
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (Hlidac; kontrola firmwaru)",
                                               "Accept": "text/html"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 (pevná adresa TP-Link)
            return r.read(PAGE_LIMIT).decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"Stránka TP-Link vrátila chybu {exc.code}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise RuntimeError("Stránka TP-Link není dostupná – je počítač připojený k internetu?") from exc


def enabled(db) -> bool:
    return db.get_setting("fwcheck_enabled") == "1"


def check(db, ts: float | None = None) -> dict:
    """Jedna kontrola (bez ohledu na interval). Výsledek uloží do settings.fwcheck_state."""
    from . import routercheck
    ts = int(ts or time.time())
    rc = routercheck.load(db) or {}
    slug, hw = model_slug(rc.get("firmware"))
    url = support_url(slug, hw)
    installed = parse_installed((rc.get("firmware") or {}).get("version"))
    state = {"ts": ts, "url": url, "installed": installed, "latest": None, "newer": None, "error": ""}
    try:
        versions = parse_versions(fetch_page(url), slug)
        if not versions:
            raise RuntimeError("Na stránce TP-Link jsem nenašel žádnou verzi firmwaru (změnila se stránka?)")
    except RuntimeError as exc:
        state["error"] = str(exc)
        db.set_setting("fwcheck_state", json.dumps(state, ensure_ascii=False))
        return state
    latest = versions[0]
    state["latest"] = latest
    if installed:
        state["newer"] = is_newer(latest, installed)
    db.set_setting("fwcheck_state", json.dumps(state, ensure_ascii=False))
    if state["newer"] and db.get_setting("fwcheck_notified") != latest["build"]:
        db.set_setting("fwcheck_notified", latest["build"])
        from .store import add_alert
        with db.session() as conn:
            add_alert(conn, "router_firmware", "info",
                      f"Pro router je nový firmware {latest['version']} (Build {latest['build']})",
                      detail={"nainstalováno": f"{installed['version']} (Build {installed['build']})",
                              "stažení": url,
                              "jak": "Router → Advanced → System Tools → Firmware Upgrade; "
                                     "aktualizuj z počítače připojeného kabelem a nevypínej router"},
                      ts=ts)
    return state


def daily_check(db, ts: float | None = None) -> dict | None:
    """Jednou denně, jen když je kontrola zapnutá. Upozornění jen jednou na každou novou verzi."""
    ts = ts or time.time()
    if not enabled(db):
        return None
    if ts - float(db.get_setting("fwcheck_checked") or 0) < CHECK_EVERY:
        # router se mezitím aktualizoval: zkontrolovat hned, ne až za den
        old = (json.loads(db.get_setting("fwcheck_state") or "null") or {}).get("installed")
        now = _installed_now(db)
        if not (now and old and now != old):
            return None
    db.set_setting("fwcheck_checked", str(int(ts)))
    return check(db, ts)


def _installed_now(db) -> dict | None:
    from . import routercheck
    return parse_installed(((routercheck.load(db) or {}).get("firmware") or {}).get("version"))


def load_state(db) -> dict | None:
    """Poslední kontrola; nainstalovaná verze se bere z posledního čtení routeru (hodinově),
    takže po aktualizaci routeru nezůstane na stránce stará verze až do další denní kontroly."""
    try:
        state = json.loads(db.get_setting("fwcheck_state") or "null")
    except ValueError:
        return None
    if not state:
        return state
    now = _installed_now(db)
    if now and now != state.get("installed"):
        state["installed"] = now
        if state.get("latest"):
            state["newer"] = is_newer(state["latest"], now)
    return state
