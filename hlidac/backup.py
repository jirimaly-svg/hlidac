"""Zálohy databáze: denní automatická kopie, stažení přes web a obnova ze zálohy.

Záloha je konzistentní kopie SQLite (sqlite3 backup API, funguje i za běhu se zápisem)
zabalená gzipem: `zalohy/hlidac-RRRR-MM-DD-HHMM.db.gz` v datovém adresáři.
Drží se posledních `keep` záloh (výchozí 7).

Obnova za běhu databázi vyměnit nejde (drží ji otevřenou několik vláken). Nahraná záloha
se proto jen zkontroluje a uloží jako `obnova-cekajici.db`; skutečná výměna proběhne
při dalším startu, ještě než se databáze otevře (apply_pending_restore). Původní databáze
se předtím uloží do `zalohy/pred-obnovou-….db.gz`, takže obnova jde vrátit.

Pozor: záloha obsahuje i heslo k routeru a token Telegramu (stejně jako databáze sama).
Zálohy ve složce zalohy/ jsou proto nešifrované jen na disku Hlídače; stažená záloha se
šifruje heslem do Hlídače (sifra.py, `.db.gz.sifr`). Obnova při startu (apply_pending_restore)
pracuje už jen s dešifrovanou, zkontrolovanou databází.
"""
from __future__ import annotations

import gzip
import logging
import os
import re
import secrets
import shutil
import sqlite3
import time
import zlib
from datetime import datetime
from pathlib import Path

from . import sifra
from .db import SCHEMA_VERSION

log = logging.getLogger(__name__)

DIR_NAME = "zalohy"
PENDING_NAME = "obnova-cekajici.db"
NAME_RE = re.compile(r"^(hlidac|pred-obnovou|pred-aktualizaci)-\d{4}-\d{2}-\d{2}-\d{4}(-\d+)?\.db\.gz$")
# kolik záloh daného druhu nechat (pravidelné podle nastavení `keep`)
KEEP_BEFORE_RESTORE = 2
KEEP_BEFORE_UPDATE = 3      # install.sh před každou aktualizací (dřív se nemazaly vůbec - posudek 6. 12. 2026)
REQUIRED_TABLES = {"devices", "domains", "settings"}
DAY = 86400


def backup_dir(home: Path) -> Path:
    d = Path(home) / DIR_NAME
    d.mkdir(parents=True, exist_ok=True)
    if os.name == "posix":
        try:
            d.chmod(0o700)   # obsahuje heslo k routeru
        except OSError:
            pass
    return d


def _unique(d: Path, prefix: str) -> Path:
    stamp = datetime.now().strftime("%Y-%m-%d-%H%M")
    p = d / f"{prefix}-{stamp}.db.gz"
    i = 2
    while p.exists():
        p = d / f"{prefix}-{stamp}-{i}.db.gz"
        i += 1
    return p


def _gzip_file(src: Path, dest: Path) -> None:
    tmp = dest.with_name(dest.name + ".tmp")
    with open(src, "rb") as f, gzip.open(tmp, "wb", compresslevel=6) as g:
        shutil.copyfileobj(f, g, 1 << 20)
    if os.name == "posix":
        tmp.chmod(0o600)
    os.replace(tmp, dest)


def make_backup(db_path: Path, home: Path, keep: int = 7, prefix: str = "hlidac") -> Path:
    """Konzistentní kopie databáze -> zalohy/<prefix>-<čas>.db.gz. Vrací cestu k záloze."""
    d = backup_dir(home)
    dest = _unique(d, prefix)
    raw = d / (dest.name[:-3] + ".tmp")          # nezabalená kopie, po zabalení se smaže
    try:
        src = sqlite3.connect(str(db_path), timeout=30)
        dst = sqlite3.connect(str(raw))
        try:
            with dst:
                src.backup(dst, pages=4096, sleep=0.01)   # po kouscích, ať nebrzdí zápis
        finally:
            dst.close()
            src.close()
        _gzip_file(raw, dest)
    finally:
        raw.unlink(missing_ok=True)
    log.info("Záloha databáze: %s (%.1f MB)", dest.name, dest.stat().st_size / 1e6)
    prune(home, keep, protect=dest.name)
    return dest


def list_backups(home: Path) -> list[dict]:
    d = Path(home) / DIR_NAME
    if not d.is_dir():
        return []
    out = []
    for p in d.iterdir():
        if p.is_file() and NAME_RE.match(p.name):
            st = p.stat()
            kind = p.name.split("-")[0] + ("-" + p.name.split("-")[1] if p.name.startswith("pred-") else "")
            out.append({"name": p.name, "size": st.st_size, "ts": int(st.st_mtime), "_ns": st.st_mtime_ns,
                        "kind": kind,                                   # hlidac | pred-obnovou | pred-aktualizaci
                        "before_restore": kind == "pred-obnovou", "before_update": kind == "pred-aktualizaci"})
    return sorted(out, key=lambda b: b["_ns"], reverse=True)


def prune(home: Path, keep: int, protect: str | None = None) -> int:
    """Nechá `keep` nejnovějších pravidelných záloh, dvě zálohy před obnovou a tři před aktualizací.
    Zálohu `protect` (právě vytvořenou) nesmaže nikdy."""
    removed = 0
    backups = [b for b in list_backups(home) if b["name"] != protect]
    for kind, limit in (("hlidac", max(1, keep)), ("pred-obnovou", KEEP_BEFORE_RESTORE),
                        ("pred-aktualizaci", KEEP_BEFORE_UPDATE)):
        if protect and protect.startswith(kind + "-"):
            limit -= 1
        for b in [b for b in backups if b["kind"] == kind][max(0, limit):]:
            (Path(home) / DIR_NAME / b["name"]).unlink(missing_ok=True)
            removed += 1
    return removed


def backup_path(home: Path, name: str) -> Path | None:
    """Cesta k záloze podle jména (jen jména ve správném tvaru, žádné ../)."""
    if not NAME_RE.match(name or ""):
        return None
    p = Path(home) / DIR_NAME / name
    return p if p.is_file() else None


def due(last_ts: int | None, now: float | None = None) -> bool:
    return not last_ts or (now or time.time()) - last_ts >= DAY - 300


# ---------------------------------------------------------------- obnova

def check_db(path: Path) -> str | None:
    """Zkontroluje, že soubor je databáze Hlídače. Vrací popis chyby, nebo None."""
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            if conn.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                return "databáze v záloze je poškozená"
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            version = conn.execute("PRAGMA user_version").fetchone()[0]
        finally:
            conn.close()
    except sqlite3.DatabaseError:
        return "soubor není databáze Hlídače (ani záloha .db.gz)"
    if not REQUIRED_TABLES <= tables:
        return "soubor je databáze, ale ne Hlídače"
    if version > SCHEMA_VERSION:
        return "záloha je z novější verze Hlídače – nejdřív Hlídač aktualizuj"
    return None


def _fresh_sessions(path: Path) -> None:
    """Obnovená databáze dostane nový klíč přihlašovacích cookies a žádná platná přihlášení.
    Jinak by kdo zná session_secret / cookie z doby zálohy mohl po obnově podvrhnout přihlášení.
    Po obnově se uživatel prostě znovu přihlásí (heslem z doby zálohy)."""
    conn = sqlite3.connect(str(path))
    try:
        conn.execute("PRAGMA journal_mode=DELETE")   # bez -wal/-shm vedle dočasného souboru; WAL zapne db.py
        with conn:
            conn.execute("INSERT INTO settings(key, value) VALUES('session_secret', ?) "
                         "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (secrets.token_hex(32),))
            conn.execute("DELETE FROM settings WHERE key='web_sessions'")
    finally:
        conn.close()


def stage_restore(fileobj, home: Path, password: str | None = None) -> str | None:
    """Uloží nahranou zálohu jako čekající obnovu. Vrací chybu, nebo None.

    Bere šifrovanou zálohu (.db.gz.sifr, rozpozná se podle prvních bajtů – pak je potřeba
    `password`), .db.gz i holé .db. Dočasné soubory leží vedle cíle a v každém případě se uklidí."""
    home = Path(home)
    upload = home / (PENDING_NAME + ".upload")
    dec = home / (PENDING_NAME + ".dec")
    tmp = home / (PENDING_NAME + ".tmp")
    pending = home / PENDING_NAME
    try:
        with open(upload, "wb") as out:
            shutil.copyfileobj(fileobj, out, 1 << 20)
        with open(upload, "rb") as f:
            head = f.read(len(sifra.MAGIC))
        if sifra.is_encrypted(head):
            if not password:
                return "záloha je šifrovaná – zadej heslo do Hlídače platné v době jejího stažení"
            with open(upload, "rb") as f:
                err = sifra.decrypt_to(f, dec, password)
            if err:
                return err
            os.replace(dec, upload)
            with open(upload, "rb") as f:
                head = f.read(2)
        if head[:2] == b"\x1f\x8b":
            try:
                with gzip.open(upload, "rb") as g, open(tmp, "wb") as out:
                    shutil.copyfileobj(g, out, 1 << 20)
            except (OSError, EOFError, zlib.error):
                return "soubor zálohy je poškozený nebo neúplný"
            os.replace(tmp, upload)
        err = check_db(upload)
        if err:
            return err
        try:
            _fresh_sessions(upload)
        except sqlite3.Error:
            return "zálohu nešlo připravit k obnově (databázi v ní nejde zapsat)"
        if os.name == "posix":
            upload.chmod(0o600)
        os.replace(upload, pending)
        return None
    finally:
        for p in (upload, dec, tmp, Path(str(upload) + "-journal"), Path(str(upload) + "-wal"),
                  Path(str(upload) + "-shm")):
            p.unlink(missing_ok=True)


def has_pending(home: Path) -> bool:
    return (Path(home) / PENDING_NAME).is_file()


def cancel_pending(home: Path) -> None:
    (Path(home) / PENDING_NAME).unlink(missing_ok=True)


def apply_pending_restore(db_path: Path, home: Path) -> bool:
    """Volá se při startu, než se databáze otevře. Vrací True, když proběhla obnova."""
    home = Path(home)
    pending = home / PENDING_NAME
    if not pending.is_file():
        return False
    err = check_db(pending)
    if err:
        log.error("Čekající obnova zrušena: %s", err)
        os.replace(pending, pending.with_suffix(".vadna"))
        return False
    db_path = Path(db_path)
    if db_path.exists():
        try:
            make_backup(db_path, home, keep=10**6, prefix="pred-obnovou")  # pravidelné zálohy nemazat
        except Exception:
            # Poškozená databáze nejde zálohovat přes sqlite - právě pak je obnova potřeba nejvíc.
            # Původní soubor zkopírujeme tak, jak je, a obnovu dokončíme.
            raw = _unique(backup_dir(home), "pred-obnovou-poskozena")
            raw = raw.with_name(raw.name[:-3])            # bez .gz: surová kopie
            shutil.copy2(db_path, raw)
            log.exception("Zálohu před obnovou nešlo udělat, původní soubor zkopírován do %s", raw.name)
    for suffix in ("-wal", "-shm"):
        Path(str(db_path) + suffix).unlink(missing_ok=True)
    os.replace(pending, db_path)
    log.warning("Databáze obnovena ze zálohy (původní je v %s/pred-obnovou-…)", DIR_NAME)
    return True
