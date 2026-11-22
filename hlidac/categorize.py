"""Kategorizace domén.

Priorita (první shoda vyhrává):
  1. ruční úprava v GUI (uložena přímo v tabulce domains, category_source='manual')
  2. nejspecifičtější shoda přípony domény; na stejné úrovni mají vlastní
     pravidla (data/rules.txt) přednost před staženými seznamy
  3. 'unknown'
"""
from __future__ import annotations

import threading
from dataclasses import dataclass
from pathlib import Path

import tldextract

DATA_DIR = Path(__file__).parent / "data"

CATEGORIES: dict[str, str] = {
    "ads": "Reklama",
    "tracking": "Sledování",
    "telemetry": "Telemetrie",
    "malware": "Škodlivé",
    "social": "Sociální sítě",
    "streaming": "Streaming",
    "cloud": "Cloud",
    "cdn": "CDN",
    "update": "Aktualizace",
    "os": "Systémové služby",
    "local": "Místní síť",
    "unknown": "Neznámé",
}

# Kategorie, které považujeme za "nežádoucí" (sledování soukromí)
PRIVACY_CATEGORIES = ("ads", "tracking", "telemetry", "malware")

# Při shodě ve více seznamech vyhrává kategorie s nižším číslem
LIST_PRIORITY = {"malware": 0, "telemetry": 1, "tracking": 2, "ads": 3}

# Offline public suffix list přibalený v knihovně tldextract - žádné stahování
_extract = tldextract.TLDExtract(suffix_list_urls=(), cache_dir=None)


def normalize(name: str) -> str:
    return name.strip().rstrip(".").lower()


def etld1(name: str) -> str:
    """Registrovatelná doména: a.b.samsungacr.com -> samsungacr.com."""
    ext = _extract(name)
    top = ext.top_domain_under_public_suffix
    return top or name


def suffixes(name: str):
    """a.b.c.com -> a.b.c.com, b.c.com, c.com, com"""
    parts = name.split(".")
    for i in range(len(parts)):
        yield ".".join(parts[i:])


@dataclass(frozen=True)
class Match:
    category: str
    source: str
    vendor: str | None = None


def load_rules(path: Path = DATA_DIR / "rules.txt") -> dict[str, Match]:
    rules: dict[str, Match] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        parts = line.split(None, 2)
        if len(parts) < 2 or parts[0] not in CATEGORIES:
            continue
        vendor = parts[2].strip() if len(parts) > 2 else None
        rules[normalize(parts[1])] = Match(parts[0], "rule", vendor)
    return rules


class Categorizer:
    """Drží pravidla a seznamy v paměti; vlákna-bezpečné přenačtení."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._rules: dict[str, Match] = load_rules()
        self._lists: dict[str, Match] = {}

    def load_lists(self, conn) -> int:
        lists: dict[str, Match] = {}
        rows = conn.execute(
            "SELECT e.domain, s.category, s.name FROM list_entries e "
            "JOIN list_sources s ON s.id = e.source_id WHERE s.enabled = 1"
        )
        for domain, category, src in rows:
            prev = lists.get(domain)
            if prev is None or LIST_PRIORITY.get(category, 9) < LIST_PRIORITY.get(prev.category, 9):
                lists[domain] = Match(category, f"list:{src}")
        with self._lock:
            self._lists = lists
        return len(lists)

    def categorize(self, name: str) -> Match:
        name = normalize(name)
        with self._lock:
            rules, lists = self._rules, self._lists
        # Od nejspecifičtější přípony; na stejné úrovni má pravidlo přednost
        # před seznamem. Konkrétní záznam v seznamu (ads.x.google.com) tak
        # přebije obecné pravidlo (google.com = os).
        for suf in suffixes(name):
            m = rules.get(suf) or lists.get(suf)
            if m:
                return m
        return Match("unknown", "none")
