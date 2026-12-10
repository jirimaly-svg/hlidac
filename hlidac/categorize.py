"""Kategorizace domén.

Priorita (první shoda vyhrává):
  1. ruční úprava v GUI (uložena přímo v tabulce domains, category_source='manual')
  2. nejspecifičtější shoda přípony domény; na stejné úrovni mají vlastní
     pravidla (data/rules.txt) přednost před staženými seznamy
  3. 'unknown'
"""
from __future__ import annotations

import re
import logging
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

# Zvýšit při změně logiky kategorizace -> při startu se domény překategorizují
CATEGORIZER_VERSION = "2"

# Heuristika podle částí názvu domény (celé části, ne podřetězce: "ads" ne "uploads")
TELEMETRY_WORDS = {"telemetry", "metrics", "metric", "diagnostics", "crashreport", "crashlytics"}
TRACKING_WORDS = {"analytics", "tracking", "tracker", "pixel", "beacon"}
ADS_WORDS = {"ads", "adserver", "adservice", "advertising", "adsystem"}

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
        try:
            self._rules: dict[str, Match] = load_rules()
        except Exception:   # vadná aktualizace bez data/rules.txt: kategorizace horší, DNS běží
            logging.getLogger(__name__).exception("Vlastní pravidla kategorizace nejde načíst")
            self._rules = {}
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
        """Pořadí rozhodování:
          1. seznam říká malware -> malware (bezpečnost má přednost)
          2. vlastní pravidlo s kategorií soukromí (reklama/sledování/telemetrie)
             -> pravidlo (je přesnější než obecné seznamy)
          3. přesnější shoda vyhrává: konkrétní záznam ze seznamu
             (ads.x.google.com) přebije obecné pravidlo (google.com = os)
          4. heuristika podle názvu (telemetry, metrics…) zpřesní seznamy,
             které nerozlišují druh (StevenBlack = vše 'reklama')
        """
        name = normalize(name)
        with self._lock:
            rules, lists = self._rules, self._lists
        rule = rule_depth = lst = lst_depth = None
        for depth, suf in enumerate(suffixes(name)):  # depth 0 = nejpřesnější
            if rule is None and suf in rules:
                rule, rule_depth = rules[suf], depth
            if lst is None and suf in lists:
                lst, lst_depth = lists[suf], depth
        if lst and lst.category == "malware":
            return lst
        if rule and rule.category in PRIVACY_CATEGORIES:
            return rule
        if lst and (rule is None or lst_depth < rule_depth):
            return self._refine(name, lst)
        if rule:
            return rule
        return self._refine(name, Match("unknown", "none"))

    def list_match(self, name: str) -> Match | None:
        """Jen stažené seznamy a jen PŘESNÁ shoda názvu (jako Pi-hole) – pro blokování. Vlastní pravidla
        (data/rules.txt) jsou na třídění a platí pro celé domény výrobců, blokovat podle nich nejde."""
        name = normalize(name)
        with self._lock:
            m = self._lists.get(name)
        return self._refine(name, m) if m else None

    @staticmethod
    def _refine(name: str, m: Match) -> Match:
        """Zpřesnění podle názvu domény - jen pro záznamy ze seznamů a neznámé."""
        if m.category not in ("ads", "tracking", "unknown"):
            return m
        labels = set(re.split(r"[.\-]", name))
        if labels & TELEMETRY_WORDS:
            return Match("telemetry", m.source if m.category != "unknown" else "heuristic", m.vendor)
        if m.category == "unknown" and labels & TRACKING_WORDS:
            return Match("tracking", "heuristic", m.vendor)
        if m.category == "unknown" and labels & ADS_WORDS:
            return Match("ads", "heuristic", m.vendor)
        return m
