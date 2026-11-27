"""Import lte_log.csv (ze skriptu lte_monitor.py) z příkazové řádky.

    hlidac-import [--home ADRESÁŘ] SOUBOR.csv   (SOUBOR "-" = standardní vstup)

Na Linuxu ho instalační skript obaluje příkazem ``sudo hlidac-import /cesta/lte_log.csv``,
který soubor přečte jako root a databázi zapisuje jako uživatel ``hlidac``.
Stejný import jde udělat i v GUI (stránka Připojení). Duplicity se přeskočí, takže
opakovaný import nevadí; běžící Hlídač není potřeba zastavovat.
"""
from __future__ import annotations

import argparse
import sys

from .config import load_config
from .db import Database
from .lte import import_csv


def decode(raw: bytes) -> str:
    """CSV z Windows bývá v UTF-8 (s BOM) nebo ve Windows-1250."""
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp1250", errors="replace")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="hlidac-import", description="Import lte_log.csv do Hlídače")
    parser.add_argument("soubor", help="cesta k lte_log.csv, nebo - pro standardní vstup")
    parser.add_argument("--home", help="datový adresář (výchozí HLIDAC_HOME)")
    args = parser.parse_args(argv)
    try:
        if args.soubor == "-":
            raw = sys.stdin.buffer.read()
        else:
            with open(args.soubor, "rb") as f:
                raw = f.read()
    except OSError as exc:
        print(f"Soubor nejde přečíst: {exc}", file=sys.stderr)
        return 1
    cfg = load_config(args.home)
    db = Database(cfg.db_path)
    db.init()
    try:
        added, skipped = import_csv(db, decode(raw))
    except ValueError as exc:
        print(f"Import selhal: {exc}", file=sys.stderr)
        return 1
    print(f"Importováno {added} měření" + (f", přeskočeno {skipped} (duplicitní nebo vadné)" if skipped else "") + ".")
    return 0


if __name__ == "__main__":
    sys.exit(main())
