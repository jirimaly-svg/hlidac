"""Aktualizace z webu (jen Linux, instalace přes scripts/linux/install.sh).

Repozitář je od 13. 12. 2026 veřejný, ale tlačítko zatím vyžaduje přístupový token GitHubu (fine-grained,
jen čtení obsahu tohoto repozitáře). Hlídač s ním:
  - jednou denně zjistí, jestli je ve větvi stabilni (ověřené CI) novější verze, a pošle upozornění,
  - na tlačítko vytvoří soubor-žádost; samotnou aktualizaci provede systemd jako root
    (hlidac-update.path -> hlidac-update.service -> /opt/hlidac/update.sh), protože služba
    Hlídače nemá práva zapisovat do /opt. Výsledek čte z /var/lib/hlidac-update/stav.json.
"""
from __future__ import annotations

import json
import logging
import re
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

from . import BUILD_COMMIT

log = logging.getLogger(__name__)

REPO = "jirimaly-svg/hlidac"
# Aktualizace sledují větev „stabilni“: posouvá ji workflow stabilni.yml až když pro commit
# v main prošly všechny kontroly v CI (posudek 6. 12. 2026). Záměrně bez náhrady za main.
BRANCH = "stabilni"
API_BASE = f"https://api.github.com/repos/{REPO}/commits/"
API = API_BASE + BRANCH
UPDATE_PATH_UNIT = Path("/etc/systemd/system/hlidac-update.path")
STATE_FILE = Path("/var/lib/hlidac-update/stav.json")
LOG_FILE = Path("/var/lib/hlidac-update/posledni.log")
TOKEN_RE = re.compile(r"^[A-Za-z0-9_]{20,255}$")
CHECK_EVERY = 86400


def valid_token(token: str) -> bool:
    return bool(TOKEN_RE.match(token or ""))


def current_commit() -> str:
    return (BUILD_COMMIT or "").rstrip("+")


def check_latest(token: str, timeout: float = 15) -> dict:
    """Poslední ověřený commit (větev stabilni). Vyhodí RuntimeError s českou zprávou."""
    return _latest(API, token, timeout) | {"branch": BRANCH}


def _latest(url: str, token: str, timeout: float) -> dict:
    req = urllib.request.Request(url, headers={
        "Accept": "application/vnd.github+json", "User-Agent": "Hlidac",
        **({"Authorization": f"Bearer {token}"} if token else {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 (pevná adresa GitHubu)
            data = json.loads(r.read().decode())
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            raise RuntimeError("GitHub token odmítl – je neplatný nebo vypršel") from exc
        if exc.code == 422:
            raise RuntimeError("Na GitHubu zatím není ověřená verze (větev stabilni vznikne po prvním "
                               "úspěšném průchodu testů) – zkus to později") from exc
        if exc.code == 404:
            raise RuntimeError("GitHub repozitář nenašel – token nemá přístup k jirimaly-svg/hlidac "
                               "(oprávnění Contents: Read-only)" if token else
                               "GitHub repozitář anonymně nenašel – vlož přístupový token") from exc
        raise RuntimeError(f"GitHub vrátil chybu {exc.code}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise RuntimeError("GitHub není dostupný – je počítač připojený k internetu?") from exc
    c = data.get("commit", {})
    date = (c.get("committer") or c.get("author") or {}).get("date", "")
    sha = data.get("sha", "")
    return {"sha": sha[:7], "full_sha": sha, "date": date,
            "message": (c.get("message") or "").split("\n")[0][:200]}


def is_newer(latest: dict, current: str | None = None) -> bool | None:
    """True = na GitHubu je jiná (novější) verze, None = nevíme (vývojová kopie bez commitu)."""
    cur = current if current is not None else current_commit()
    if not cur or not latest.get("full_sha"):
        return None
    return not latest["full_sha"].startswith(cur)


def fmt_date(iso: str) -> str:
    try:
        return datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone().strftime("%d.%m.%Y %H:%M")
    except ValueError:
        return iso


def can_update(home: Path) -> bool:
    """Aktualizace z webu jde jen v linuxové instalaci se službou hlidac-update.path."""
    return UPDATE_PATH_UNIT.exists() and (Path(home) / "aktualizace").is_dir()


def request_update(home: Path) -> None:
    (Path(home) / "aktualizace" / "pozadavek").write_text(str(int(time.time())), encoding="utf-8")


def pending(home: Path) -> bool:
    d = Path(home) / "aktualizace"
    return (d / "pozadavek").exists() or (d / "vratit").exists()


# ------------------------------------------------------------------ návrat na předchozí verzi
APP_DIR = Path("/opt/hlidac")


def _release_key(name: str) -> str:
    return ("0-" if name.startswith("puvodni-") else "1-") + name     # puvodni-* = nejstarší


def previous_release(app_dir: Path | None = None) -> str | None:
    """Jméno předchozí nainstalované verze (stejná logika jako previous_release v releases.sh),
    nebo None. Jen čte /opt/hlidac (Hlídač ho smí číst, ne zapisovat)."""
    app = app_dir or APP_DIR
    try:
        cur = (app / "venv").resolve().parent.name
        names = [d.name for d in (app / "releases").iterdir()
                 if d.is_dir() and (d / "venv" / "bin" / "python").exists() and d.name != cur
                 and not (d / "odmitnuta").exists()]
    except OSError:
        return None
    older = [n for n in names if _release_key(n) < _release_key(cur)]
    return max(older, key=_release_key) if older else None


def release_version(name: str | None, app_dir: Path | None = None) -> str | None:
    """Číslo verze nainstalované ve složce releases/<name> (jen pro zobrazení). Čte __init__.py
    nainstalovaného balíčku regexem, nic nespouští; když to nejde (starší verze bez čísla), None."""
    import re
    from . import VERSION_RE
    if not name or "/" in name or name.startswith("."):
        return None
    app = app_dir or APP_DIR
    try:
        for init in (app / "releases" / name / "venv" / "lib").glob("python3*/site-packages/hlidac/__init__.py"):
            if not init.is_file():
                continue
            with open(init, "rb") as f:     # omezené čtení: žádné „nekonečné“ soubory ani okno stat/čtení
                raw = f.read(64 * 1024 + 1)
            if len(raw) > 64 * 1024:
                continue
            m = re.search(VERSION_RE, raw.decode("utf-8", errors="replace"), re.M)
            if m:
                return m.group(1)
    except OSError:
        pass
    return None


def request_rollback(home: Path) -> None:
    """Žádost o návrat na předchozí verzi (provede ji update.sh jako root přes hlidac-update.path)."""
    (Path(home) / "aktualizace" / "vratit").write_text(str(int(time.time())), encoding="utf-8")


def last_state() -> dict | None:
    try:
        st = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    try:
        st["log"] = LOG_FILE.read_text(encoding="utf-8", errors="replace")[-4000:]
    except OSError:
        st["log"] = ""
    return st


def daily_check(db, ts: float | None = None) -> dict | None:
    """Jednou denně: je nová verze? Upozornění jen jednou na každou novou verzi."""
    ts = ts or time.time()
    token = db.get_setting("update_github_token") or ""
    if not token or ts - float(db.get_setting("update_checked") or 0) < CHECK_EVERY:
        return None
    db.set_setting("update_checked", str(int(ts)))
    try:
        latest = check_latest(token)
    except RuntimeError as exc:
        db.set_setting("update_error", str(exc))
        return None
    db.set_setting("update_error", "")
    db.set_setting("update_latest", json.dumps(latest))
    if is_newer(latest) and db.get_setting("update_notified") != latest["full_sha"]:
        db.set_setting("update_notified", latest["full_sha"])
        from .store import add_alert
        with db.session() as conn:
            add_alert(conn, "health", "info", "Je k dispozici nová verze Hlídače",
                      detail={"verze": f"{fmt_date(latest['date'])} · {latest['sha']}",
                              "změna": latest["message"], "jak": "Nastavení → Aktualizace"})
    return latest
