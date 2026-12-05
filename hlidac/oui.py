"""Databáze výrobců síťových kart (podle začátku MAC adresy).

Knihovna netaddr má přibalený seznam IEEE ze své poslední verze (1.3.0, 2024), takže nezná
výrobce registrované později - např. Hisense ``74:D0:82`` (listopad 2025) se ukazoval jako
„neznámý výrobce“. Aktuální seznam se proto dá stáhnout tlačítkem v Nastavení (jen na pokyn
uživatele, stejně jako seznamy domén) a uloží se do datového adresáře jako ``oui.txt``.

Zdroje: registr IEEE (MA-L, MA-M, MA-S); když IEEE nejde stáhnout, soubor ``manuf`` z Wiresharku
(generuje se z téhož registru). Vyhledání: nejdelší shoda (36, 28, pak 24 bitů), potom netaddr.
Formát ``oui.txt``: řádek ``<hex prefix>\t<výrobce>``, délka prefixu = počet hex znaků × 4.
"""
from __future__ import annotations

import csv
import io
import logging
import re
import threading
import urllib.request
from pathlib import Path

log = logging.getLogger(__name__)

FILE_NAME = "oui.txt"
IEEE_URLS = (
    "https://standards-oui.ieee.org/oui/oui.csv",       # MA-L, 24 bitů (povinný)
    "https://standards-oui.ieee.org/oui28/mam.csv",     # MA-M, 28 bitů
    "https://standards-oui.ieee.org/oui36/oui36.csv",   # MA-S, 36 bitů
)
WIRESHARK_URL = "https://www.wireshark.org/download/automated/data/manuf"
MIN_ENTRIES = 10000      # menší výsledek = rozbitá stránka, ne seznam; starý soubor zůstane
_HEX = re.compile(r"^[0-9A-F]+$")

_lock = threading.Lock()
_home: Path | None = None
_table: dict[str, str] | None = None     # prefix (hex, velká písmena) -> výrobce


def set_home(home) -> None:
    """Kde leží ``oui.txt`` (datový adresář Hlídače). Tabulka se načte až při prvním dotazu."""
    global _home, _table
    with _lock:
        _home = Path(home)
        _table = None


def _path() -> Path | None:
    return _home / FILE_NAME if _home else None


def _load() -> dict[str, str]:
    global _table
    with _lock:
        if _table is None:
            table: dict[str, str] = {}
            p = _path()
            try:
                if p and p.exists():
                    for line in p.read_text(encoding="utf-8").splitlines():
                        prefix, _, org = line.partition("\t")
                        if prefix and org:
                            table[prefix] = org
            except (OSError, UnicodeDecodeError):
                log.warning("Databázi výrobců %s nejde přečíst, používám přibalenou", p, exc_info=True)
                table = {}
            _table = table
        return _table


def lookup(mac: str) -> str | None:
    """Výrobce z aktualizované databáze (nejdelší shoda), jinak None."""
    table = _load()
    if not table:
        return None
    digits = re.sub(r"[^0-9A-Fa-f]", "", mac or "").upper()
    if len(digits) < 6:
        return None
    for n in (9, 7, 6):
        org = table.get(digits[:n])
        if org:
            return org
    return None


def info() -> dict:
    """Pro Nastavení: počet záznamů a čas poslední aktualizace (mtime souboru)."""
    p = _path()
    if not p or not p.exists():
        return {"entries": 0, "updated": 0}
    try:
        return {"entries": len(_load()), "updated": int(p.stat().st_mtime)}
    except OSError:
        return {"entries": 0, "updated": 0}


# ---------------------------------------------------------------- parsování

def _clean(org: str) -> str:
    return " ".join((org or "").split())


def parse_ieee_csv(text: str) -> dict[str, str]:
    """CSV z IEEE: Registry,Assignment,Organization Name,Organization Address."""
    out: dict[str, str] = {}
    reader = csv.reader(io.StringIO(text.lstrip("﻿")))
    for row in reader:
        if len(row) < 3:
            continue
        prefix, org = row[1].strip().upper(), _clean(row[2])
        if org and _HEX.match(prefix) and len(prefix) in (6, 7, 9):
            out[prefix] = org
    return out


def parse_wireshark_manuf(text: str) -> dict[str, str]:
    """``manuf`` z Wiresharku: ``74:D0:82<TAB>Krátké<TAB>Celé jméno``, u menších bloků ``…/28``."""
    out: dict[str, str] = {}
    for line in text.splitlines():
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) < 2:
            continue
        addr, _, bits = parts[0].strip().partition("/")
        org = _clean(parts[2] if len(parts) > 2 and parts[2].strip() else parts[1])
        digits = addr.replace(":", "").replace("-", "").replace(".", "").upper()
        try:
            nbits = int(bits) if bits else 24
        except ValueError:
            continue
        if nbits not in (24, 28, 36) or not org:
            continue
        prefix = digits[: nbits // 4]
        if len(prefix) == nbits // 4 and _HEX.match(prefix):
            out[prefix] = org
    return out


# ---------------------------------------------------------------- stažení

def _fetch(url: str, timeout: float = 120) -> str:
    # IEEE odmítá požadavky bez běžné hlavičky User-Agent
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (hlidac-oui-update)"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 (pevné URL)
        return resp.read().decode("utf-8", errors="replace")


def download(fetcher=None) -> tuple[dict[str, str], str]:
    """Stáhne databázi. Vrací (tabulka, zdroj). Při selhání obou zdrojů vyhodí RuntimeError."""
    fetcher = fetcher or _fetch
    errors = []
    try:
        table = parse_ieee_csv(fetcher(IEEE_URLS[0]))
        if len(table) >= MIN_ENTRIES:
            for url in IEEE_URLS[1:]:          # menší bloky jsou bonus, chyba nevadí
                try:
                    table.update(parse_ieee_csv(fetcher(url)))
                except Exception as exc:
                    log.info("Doplňkový seznam %s nešel stáhnout: %s", url, exc)
            return table, "IEEE"
        errors.append(f"IEEE: jen {len(table)} záznamů")
    except Exception as exc:
        errors.append(f"IEEE: {type(exc).__name__}: {exc}")
    try:
        table = parse_wireshark_manuf(fetcher(WIRESHARK_URL))
        if len(table) >= MIN_ENTRIES:
            return table, "Wireshark"
        errors.append(f"Wireshark: jen {len(table)} záznamů")
    except Exception as exc:
        errors.append(f"Wireshark: {type(exc).__name__}: {exc}")
    raise RuntimeError("; ".join(errors))


def save(table: dict[str, str]) -> None:
    """Zapíše ``oui.txt`` atomicky (přes dočasný soubor) a obnoví tabulku v paměti."""
    global _table
    p = _path()
    if p is None:
        raise RuntimeError("Datový adresář pro databázi výrobců není nastavený")
    tmp = p.with_suffix(".tmp")
    tmp.write_text("".join(f"{k}\t{v}\n" for k, v in sorted(table.items())), encoding="utf-8")
    tmp.replace(p)
    with _lock:
        _table = dict(table)


def fill_missing_vendors(db) -> int:
    """Doplní výrobce u zařízení, která ho zatím nemají (např. „neznámý výrobce“ z dřívějška)."""
    from .netutil import vendor_for_mac
    changed = 0
    with db.session() as conn:
        rows = conn.execute("SELECT id, mac FROM devices WHERE mac IS NOT NULL AND "
                            "(vendor IS NULL OR vendor = '')").fetchall()
        for r in rows:
            v = vendor_for_mac(r["mac"])
            if v:
                conn.execute("UPDATE devices SET vendor=? WHERE id=?", (v, r["id"]))
                changed += 1
    return changed


def update(db, fetcher=None) -> str:
    """Celá aktualizace pro tlačítko v Nastavení. Vrací zprávu pro uživatele."""
    table, source = download(fetcher)
    save(table)
    n = fill_missing_vendors(db)
    log.info("Databáze výrobců aktualizována (%s, %d záznamů), doplněno u %d zařízení", source, len(table), n)
    return f"Databáze výrobců aktualizována ({len(table)} záznamů, zdroj {source}); výrobce doplněn u {n} zařízení."
