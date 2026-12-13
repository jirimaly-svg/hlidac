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
