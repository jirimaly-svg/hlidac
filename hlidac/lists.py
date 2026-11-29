"""Seznamy reklamních, trackingových a škodlivých domén.

Stahují se POUZE na výslovný pokyn uživatele (tlačítko v Nastavení).
To je jediné odchozí spojení aplikace kromě přeposílání DNS dotazů.
"""
from __future__ import annotations

import json
import logging
import re
import urllib.request
from pathlib import Path

from .db import Database, now

log = logging.getLogger(__name__)

DATA_DIR = Path(__file__).parent / "data"
_DOMAIN_RE = re.compile(r"^(?=.{1,253}$)([a-z0-9_]([a-z0-9_-]{0,61}[a-z0-9_])?\.)+[a-z][a-z0-9-]{1,62}$")
_SKIP = {"localhost", "localhost.localdomain", "local", "broadcasthost", "ip6-localhost",
         "ip6-loopback", "0.0.0.0"}


def parse_list(text: str) -> set[str]:
    """Podporuje formát hosts, prostý seznam domén i Adblock (||domena^)."""
    out: set[str] = set()
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line[0] in "#!;[":
            continue
        line = line.split("#", 1)[0].strip()
        if line.startswith("||"):
            line = line[2:].split("^", 1)[0]
        else:
            parts = line.split()
            if not parts:
                continue
            # hosts formát: "0.0.0.0 doména" / "127.0.0.1 doména"
            line = parts[1] if len(parts) >= 2 and re.match(r"^[\d.:]+$", parts[0]) else parts[0]
        dom = line.strip().strip(".").lower()
        if dom in _SKIP or not _DOMAIN_RE.match(dom):
            continue
        out.add(dom)
    return out


def seed_sources(db: Database) -> None:
    sources = json.loads((DATA_DIR / "lists.json").read_text(encoding="utf-8"))
    with db.session() as conn:
        for s in sources:
            # Při nové verzi aplikace se aktualizuje i URL/kategorie existujícího seznamu
            # (zapnutí/vypnutí uživatelem zůstává zachováno).
            conn.execute(
                "INSERT INTO list_sources(name, url, category) VALUES(?, ?, ?) "
                "ON CONFLICT(name) DO UPDATE SET url=excluded.url, category=excluded.category, "
                "last_error=CASE WHEN list_sources.url != excluded.url THEN NULL ELSE list_sources.last_error END",
                (s["name"], s["url"], s["category"]),
            )


def fetch(url: str, timeout: float = 60) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "hlidac-list-update"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 (uživatelem zvolené URL)
        return resp.read().decode("utf-8", errors="replace")


def update_source(db: Database, source_id: int, fetcher=fetch) -> tuple[int, str | None]:
    with db.session() as conn:
        src = conn.execute("SELECT * FROM list_sources WHERE id=?", (source_id,)).fetchone()
    if src is None:
        return 0, "Seznam neexistuje"
    try:
        domains = parse_list(fetcher(src["url"]))
    except Exception as exc:  # síť, HTTP chyba…
        err = f"{type(exc).__name__}: {exc}"
        log.warning("Aktualizace seznamu %s selhala: %s", src["name"], err)
        with db.session() as conn:
            conn.execute("UPDATE list_sources SET last_error=? WHERE id=?", (err, source_id))
        return 0, err
    with db.session() as conn:
        conn.execute("DELETE FROM list_entries WHERE source_id=?", (source_id,))
        conn.executemany(
            "INSERT OR IGNORE INTO list_entries(domain, source_id) VALUES(?, ?)",
            ((d, source_id) for d in domains),
        )
        conn.execute(
            "UPDATE list_sources SET last_updated=?, entries=?, last_error=NULL WHERE id=?",
            (now(), len(domains), source_id),
        )
    log.info("Seznam %s: %d domén", src["name"], len(domains))
    return len(domains), None


RECATEGORIZE_BATCH = 500


def recategorize_all(db: Database, categorizer) -> int:
    """Po aktualizaci seznamů přepočítá kategorie (kromě ručně nastavených).

    Kategorie se počítají MIMO transakci a zapisují se jen změněné řádky, po dávkách v krátkých
    transakcích (posudek N6). Dřív jedna dlouhá transakce přes všechny domény držela zámek
    zápisu; zapisovač DNS dotazů (Recorder) po 30 s čekání zahodil celou dávku dotazů.
    Ručně nastavenou kategorii dávka nepřepíše, ani když ji uživatel změní během přepočtu."""
    with db.session() as conn:
        rows = conn.execute(
            "SELECT id, name, category, category_source, vendor FROM domains "
            "WHERE category_source IS NULL OR category_source != 'manual'"
        ).fetchall()
    updates = []
    changed = 0
    for row in rows:
        m = categorizer.categorize(row["name"])
        vendor = m.vendor or row["vendor"]
        if (m.category, m.source, vendor) == (row["category"], row["category_source"], row["vendor"]):
            continue
        if m.category != row["category"]:
            changed += 1
        updates.append((m.category, m.source, m.vendor, row["id"]))
    for i in range(0, len(updates), RECATEGORIZE_BATCH):
        with db.session() as conn:
            conn.executemany(
                "UPDATE domains SET category=?, category_source=?, vendor=COALESCE(?, vendor) "
                "WHERE id=? AND (category_source IS NULL OR category_source != 'manual')",
                updates[i:i + RECATEGORIZE_BATCH])
    return changed
