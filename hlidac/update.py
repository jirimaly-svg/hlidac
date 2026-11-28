"""Aktualizace z webu (jen Linux, instalace přes scripts/linux/install.sh).

Repozitář je soukromý, takže GitHub potřebuje přístupový token (fine-grained, jen čtení obsahu
tohoto repozitáře). Hlídač s ním:
  - jednou denně zjistí, jestli je ve větvi main novější verze, a pošle upozornění,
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
API = f"https://api.github.com/repos/{REPO}/commits/main"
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
    """Poslední commit ve větvi main. Vyhodí RuntimeError s českou zprávou."""
    req = urllib.request.Request(API, headers={
        "Accept": "application/vnd.github+json", "User-Agent": "Hlidac",
        **({"Authorization": f"Bearer {token}"} if token else {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 (pevná adresa GitHubu)
            data = json.loads(r.read().decode())
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            raise RuntimeError("GitHub token odmítl – je neplatný nebo vypršel") from exc
        if exc.code == 404:
            raise RuntimeError("GitHub repozitář nenašel – token nemá přístup k jirimaly-svg/hlidac "
                               "(oprávnění Contents: Read-only)" if token else
                               "Repozitář je soukromý – vlož přístupový token") from exc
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
    return (Path(home) / "aktualizace" / "pozadavek").exists()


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
