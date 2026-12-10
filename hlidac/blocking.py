"""Blokování reklam a sledování v DNS (volitelné, výchozí vypnuto).

Doména se blokuje jen tehdy, když ji jako reklamu/sledování/telemetrii/škodlivou vede STAŽENÝ
SEZNAM (přesná shoda názvu, jako Pi-hole), nebo ji tak uživatel ručně označil v GUI. Vlastní pravidla
(data/rules.txt) ani heuristika podle názvu neblokují nikdy – jsou na třídění a pokrývají celé domény
výrobců (facebook, xiaomi, play.googleapis…), blokování podle nich by rozbilo aplikace.
Ruční kategorie má vždy přednost. Nikdy se neblokují výjimky uživatele a služby, které potřebuje
Hlídač sám (aktualizace, seznamy, upozornění, počasí) – i s poddoménami. Blokovaný dotaz dostane A 0.0.0.0 / AAAA :: (ostatní typy prázdnou odpověď),
jinak to, co odpověděl router.

Bezpečnost DNS: rozhodnutí volá resolver v try/except – jakákoli chyba = dotaz se přepošle
beze změny. Nastavení se čte do paměti (reload), při dotazu se nesahá do databáze."""
from __future__ import annotations

import logging
import threading
import time

from .categorize import Categorizer, normalize, suffixes

log = logging.getLogger("hlidac")

BLOCKABLE = ("ads", "tracking", "telemetry", "malware")
SET_CATEGORIES = "dns_block_categories"     # "ads,tracking"; prázdné = blokování vypnuté
SET_ALLOW = "dns_block_allow"               # domény po řádcích
SET_PAUSE = "dns_block_pause_until"         # unix čas
BLOCK_TTL = 60
# Hlídač se na RPi ptá DNS sám sebe: stažený seznam nesmí zablokovat jeho aktualizace, návrat verze,
# stažení opraveného seznamu ani upozornění.
BUILTIN_ALLOW = frozenset({
    "github.com", "api.github.com", "codeload.github.com", "objects.githubusercontent.com",
    "raw.githubusercontent.com", "v.firebog.net", "s3.amazonaws.com", "malware-filter.gitlab.io",
    "api.telegram.org", "ntfy.sh", "hc-ping.com", "healthchecks.io", "speed.cloudflare.com",
    "api.open-meteo.com", "geocoding-api.open-meteo.com", "standards-oui.ieee.org", "www.wireshark.org",
    "www.tp-link.com", "api.rainviewer.com", "tilecache.rainviewer.com",
    "pypi.org", "files.pythonhosted.org", "deb.debian.org", "archive.raspberrypi.com",
})


def parse_allow(text: str) -> list[str]:
    out = []
    for line in (text or "").splitlines():
        d = normalize(line.split("#")[0])
        if d.startswith("*."):
            d = d[2:]
        if d and "." in d and " " not in d and d not in out:
            out.append(d)
    return out[:2000]


class Blocker:
    def __init__(self, categorizer: Categorizer):
        self.categorizer = categorizer
        self._lock = threading.Lock()
        self.categories: frozenset[str] = frozenset()
        self.allow: frozenset[str] = frozenset()
        self.manual: dict[str, str] = {}      # doména -> kategorie, kterou jí ručně dal uživatel (blokovatelná)
        self.pause_until = 0.0
        self.blocked_count = 0

    @property
    def enabled(self) -> bool:
        return bool(self.categories)

    @property
    def paused(self) -> bool:
        return time.time() < self.pause_until

    def reload(self, db) -> None:
        """Načte nastavení a ruční výjimky z GUI do paměti. Chyba = blokování vypnuté (bezpečný stav)."""
        try:
            cats = frozenset(c for c in (db.get_setting(SET_CATEGORIES) or "").split(",") if c in BLOCKABLE)
            allow = set(parse_allow(db.get_setting(SET_ALLOW) or ""))
            manual: dict[str, str] = {}
            with db.session() as conn:
                for name, cat in conn.execute(
                        "SELECT name, category FROM domains WHERE category_source='manual'"):
                    manual[normalize(name)] = cat           # ručně: reklama -> blokovat, jiná kategorie -> ne
            try:
                pause = float(db.get_setting(SET_PAUSE) or 0)
            except ValueError:
                pause = 0.0
        except Exception:
            log.exception("Nastavení blokování nejde načíst – blokování vypnuto")
            cats, allow, manual, pause = frozenset(), set(), {}, 0.0
        with self._lock:
            self.categories, self.allow, self.manual, self.pause_until = cats, frozenset(allow), manual, pause
        if cats:
            log.info("Blokování zapnuto: %s, výjimek %d", ",".join(sorted(cats)), len(allow))

    def decide(self, qname: str) -> str | None:
        """Kategorie, kvůli které se dotaz blokuje, nebo None (přeposlat)."""
        with self._lock:
            cats, allow, manual, pause = self.categories, self.allow, self.manual, self.pause_until
        if not cats or time.time() < pause:
            return None
        name = normalize(qname)
        if not name or "." not in name or name.endswith((".local", ".lan", ".arpa", ".home.arpa")):
            return None
        if any(s in allow or s in BUILTIN_ALLOW for s in suffixes(name)):
            return None
        if name in manual:                           # ruční kategorie má vždy přednost
            return manual[name] if manual[name] in cats else None
        m = self.categorizer.list_match(name)
        if m and m.category in cats:
            return m.category
        return None
