"""Sdílené údaje pro více stránek webu s jednou mezipamětí.

Počty přes tabulku ``dns_queries`` jsou na Raspberry Pi drahé (desítky tisíc řádků denně).
Každý údaj se proto počítá na jednom místě a drží se 5 minut; všechny stránky (Stav,
Nastavení, později Přehled) ukazují stejné číslo ze stejné funkce.
"""
from __future__ import annotations

import threading
import time
from pathlib import Path

CACHE_S = 300          # jak dlouho platí spočítané počty (s)


class Kontext:
    """Mezipaměť údajů jedné běžící instance Hlídače (patří k ``svc``)."""

    def __init__(self, svc):
        self.svc = svc
        self.db = svc.db
        self._cache: dict[str, tuple[float, object]] = {}
        self._locks: dict[str, threading.Lock] = {}
        self._guard = threading.Lock()

    def _lock(self, key: str) -> threading.Lock:
        with self._guard:
            return self._locks.setdefault(key, threading.Lock())

    def cached(self, key: str, fn, max_age: float = CACHE_S):
        """Hodnota z mezipaměti, nebo nově spočítaná. Dva souběžné požadavky nepočítají
        totéž dvakrát: druhý počká na výsledek prvního."""
        with self._lock(key):
            hit = self._cache.get(key)
            now = time.time()
            if hit and now - hit[0] < max_age:
                return hit[1]
            val = fn()
            self._cache[key] = (time.time(), val)
            return val

    def forget(self, key: str | None = None) -> None:
        with self._guard:
            if key is None:
                self._cache.clear()
            else:
                self._cache.pop(key, None)

    # ------------------------------------------------------------ databáze
    def db_stats(self) -> dict:
        """Velikost souboru databáze (vždy čerstvá), počet uložených dotazů a domén (mezipaměť
        5 min) a kolik dní se dotazy uchovávají."""
        def count() -> dict:
            with self.db.session() as conn:
                return {"queries": conn.execute("SELECT COUNT(*) FROM dns_queries").fetchone()[0],
                        "domains": conn.execute("SELECT COUNT(*) FROM domains").fetchone()[0],
                        "ts": int(time.time())}
        counts = self.cached("db_stats", count)
        path = Path(self.db.path)
        size_mb = round(path.stat().st_size / 1e6, 1) if path.exists() else 0
        cfg = getattr(self.svc, "cfg", None)
        return dict(counts, size_mb=size_mb, retention_days=getattr(cfg, "retention_days", None))

    # ------------------------------------------------------------ blokování
    TOP_BLOCKED = 20

    def blokovani_pocty(self) -> dict:
        """Zablokované dotazy za 24 h a nejčastěji blokované domény (mezipaměť 5 min).
        Jediný zdroj čísla „zablokováno za 24 h“ pro Stav, Nastavení i Přehled."""
        def count() -> dict:
            now = int(time.time())
            with self.db.session() as conn:
                n = conn.execute("SELECT COUNT(*) FROM dns_queries WHERE rcode='BLOCKED' AND ts>=?",
                                 (now - 86400,)).fetchone()[0]
                # nejčastěji blokované domény za 24 h (kolik dotazů, z kolika zařízení) - kvůli výjimkám
                top = [{"name": name, "count": c, "clients": k} for name, c, k in conn.execute(
                    "SELECT d.name, COUNT(*) AS c, COUNT(DISTINCT q.client_ip) FROM dns_queries q "
                    "JOIN domains d ON d.id = q.domain_id WHERE q.rcode='BLOCKED' AND q.ts>=? "
                    "GROUP BY q.domain_id ORDER BY c DESC, d.name LIMIT ?", (now - 86400, self.TOP_BLOCKED))]
            return {"n": n, "top": top, "ts": now}
        return self.cached("blokovani", count)

    def blokovano_24h(self) -> int:
        return self.blokovani_pocty()["n"]

    def bez_blokovane(self, name: str) -> None:
        """Doména právě přidaná do výjimek zmizí ze seznamu nejčastěji blokovaných hned,
        ne až po přepočtu."""
        with self._lock("blokovani"):
            hit = self._cache.get("blokovani")
            if hit:
                val = dict(hit[1], top=[t for t in hit[1]["top"] if t["name"] != name])
                self._cache["blokovani"] = (hit[0], val)

    def blokovani(self) -> dict:
        """Údaje pro oddíl Blokování (dřív ``_blocking_ctx`` v settings_routes)."""
        from .. import blocking
        from ..categorize import CATEGORIES
        b = getattr(self.svc, "blocker", None)
        pocty = self.blokovani_pocty()
        return {"categories": set(b.categories) if b else set(), "paused": bool(b and b.paused),
                "pause_until": b.pause_until if b else 0, "allow": self.db.get_setting(blocking.SET_ALLOW) or "",
                "blocked_24h": pocty["n"], "top": pocty["top"],
                "list_domains": len(getattr(self.svc.categorizer, "_lists", {}) or {}),
                "choices": [(c, CATEGORIES[c]) for c in blocking.BLOCKABLE]}

    # ------------------------------------------------------------ aktualizace a zálohy (bez mezipaměti, jen čtou)
    def aktualizace(self) -> dict:
        """Údaje pro oddíl Aktualizace (dřív ``_update_ctx`` v settings_routes). Každé pole je odolné
        samo o sobě: poškozená hodnota v nastavení nebo stavový soubor nesmí shodit stránku s tlačítkem
        „Vrátit předchozí verzi“ (posudek poradce, 1.24.0)."""
        import json
        from .. import update
        db, home = self.db, self.svc.cfg.home
        try:
            latest = json.loads(db.get_setting("update_latest") or "null")
        except (TypeError, ValueError):
            latest = None
        if not (isinstance(latest, dict) and isinstance(latest.get("date"), str)):
            latest = None
        try:
            latest_date = update.fmt_date(latest["date"]) if latest else ""
        except Exception:          # noqa: BLE001
            latest_date = ""
        try:
            newer = update.is_newer(latest) if latest else None
        except Exception:          # noqa: BLE001
            newer = None
        try:
            checked = int(float(db.get_setting("update_checked") or 0)) or None
        except (TypeError, ValueError, OverflowError):
            checked = None
        try:
            state = update.last_state()
        except Exception:          # noqa: BLE001
            state = None
        if not isinstance(state, dict):
            state = None
        try:
            commit = update.current_commit()
        except Exception:          # noqa: BLE001
            commit = ""
        branch = latest.get("branch") if latest and isinstance(latest.get("branch"), str) else update.BRANCH
        return {
            "has_token": bool(db.get_setting("update_github_token")),
            "latest": latest, "latest_date": latest_date, "newer": newer,
            "error": db.get_setting("update_error") or "",
            "checked": checked,
            "can_update": update.can_update(home), "pending": update.pending(home),
            "state": state, "commit": commit,
            "previous": (prev := update.previous_release()), "previous_version": update.release_version(prev),
            "branch": branch,
        }

    def zalohy(self) -> dict:
        """Údaje pro stránku Zálohy (seznam, poslední záloha, kopie do adresáře) a jejich souhrn
        (``bak_souhrn``: stejná funkce jako upozornění na /stav) pro hlavičku Záloh a řádek na /stav."""
        from .. import backup, sysinfo
        db, home = self.db, self.svc.cfg.home
        return {"backups": backup.list_backups(home),
                "bak_souhrn": sysinfo.backups(home, db),
                "bak_last": int(db.get_setting("backup_last") or 0),
                "bak_error": db.get_setting("backup_error") or "",
                "restore_pending": backup.has_pending(home),
                "bak_copy": {"dir": db.get_setting(backup.S_COPY_DIR) or "",
                             "last": int(db.get_setting(backup.S_COPY_LAST) or 0),
                             "error": db.get_setting(backup.S_COPY_ERROR) or ""}}


def pro(svc) -> Kontext:
    """Kontext dané instance Hlídače (vytvoří se při prvním použití)."""
    k = getattr(svc, "_web_kontext", None)
    if k is None or k.svc is not svc:
        k = Kontext(svc)
        try:
            svc._web_kontext = k
        except AttributeError:        # objekt bez možnosti přidat atribut: bez sdílení
            pass
    return k
