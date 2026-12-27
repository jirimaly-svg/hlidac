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

import errno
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
                # Najednou (pages=-1), ne po kouscích: každý zápis jiného spojení (DNS dotazy
                # ~1× za s) vrací zálohu po kouscích na začátek, takže na pomalém úložišti
                # (SD karta) by nedoběhla nikdy. Ve WAL záloha jen čte - zápis nebrzdí.
                src.backup(dst, pages=-1)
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
                return "záloha je šifrovaná – zadej heslo do Hlídače platné v době jejího vzniku (stažení nebo kopie)"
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


# ---------------------------------------------------------------- záloha mimo kartu
# Zálohy v zalohy/ leží na stejné SD kartě jako databáze - když karta odejde, odejdou s ní.
# Mimo kartu se záloha dostane stažením (Systém → Zálohy, /zalohy) nebo automatickou kopií do adresáře
# na jiném zařízení (flashka). Do toho adresáře se zapisuje VÝHRADNĚ šifrovaná kopie (.sifr).

OFFCARD_DAYS = 7
COPY_RE = re.compile(r"^hlidac-\d{4}-\d{2}-\d{2}-\d{4}(-\d+)?\.db\.gz\.sifr$")
# klíče v tabulce settings
S_COPY_DIR = "backup_copy_dir"            # cílový adresář (prázdné = kopie vypnutá)
S_COPY_KEY = "backup_copy_key"            # hex: sůl + klíč odvozený z hesla do Hlídače (ne heslo)
S_COPY_LAST = "backup_copy_last"          # čas poslední úspěšné kopie
S_COPY_ERROR = "backup_copy_error"        # proč poslední kopie neproběhla (prázdné = v pořádku)
S_COPY_OFFCARD = "backup_copy_offcard"    # čas poslední kopie na jiném zařízení než DB
S_DOWNLOADED = "backup_downloaded"        # čas posledního stažení zálohy přes web
S_REMINDED = "backup_reminder_sent"       # čas posledního upozornění „záloha mimo kartu je stará“


def copy_dir_problem(dest: str | Path) -> str | None:
    """Proč do adresáře nejde kopírovat (None = jde). Adresář se nikdy nezakládá: chybějící
    adresář obvykle znamená vytaženou flashku a zakládat ho by znamenalo psát na kartu."""
    dest = Path(dest)
    if not dest.is_absolute():
        return "cesta musí být úplná (začínat /)"
    if not dest.is_dir():
        return "adresář neexistuje (flashka není připojená?)"
    if not os.access(dest, os.W_OK | os.X_OK):
        return "do adresáře nejde zapisovat (práva, nebo ochrana služby Hlídače)"
    return None


def other_device(dest: str | Path, db_path: str | Path) -> bool:
    """Leží adresář na jiném zařízení (disku, flashce) než databáze?"""
    try:
        return os.stat(dest).st_dev != os.stat(Path(db_path).resolve().parent).st_dev
    except OSError:
        return False


def _unlink(p: Path) -> None:
    try:
        p.unlink(missing_ok=True)
    except OSError:                 # flashka vytažená, jen pro čtení …: úklid nesmí shodit zálohu
        pass


def _clean_tmp(dest: Path) -> None:
    """Zbytky vlastních nedokončených kopií (.sifr.tmp po vytažení flashky / výpadku). Cizí soubory zůstanou."""
    try:
        for p in Path(dest).iterdir():
            if p.name.endswith(".tmp") and COPY_RE.match(p.name[:-4]):
                _unlink(p)
    except OSError:
        pass


def _write_copy(src: Path, out: Path, key_blob: bytes) -> None:
    tmp = out.with_name(out.name + ".tmp")
    chunks = sifra.encrypt_stream_key(src, key_blob)    # chyba (klíč, knihovna) ještě před zápisem
    try:
        with open(tmp, "wb") as f:
            for chunk in chunks:
                f.write(chunk)
            f.flush()
            os.fsync(f.fileno())                   # flashka se může vytáhnout kdykoli
        os.replace(tmp, out)
    finally:
        _unlink(tmp)


def copy_encrypted(src: Path, dest: Path, key_blob: bytes, keep: int) -> Path:
    """Zašifrovaná kopie zálohy `src` (.db.gz) do `dest` jako <jméno>.sifr; nechá `keep` nejnovějších.
    Zapisuje se jen šifrový text (formát verze 2, nejdřív do .tmp, pak přejmenování). Před zápisem
    se staré kopie promažou na keep-1 (místo pro novou); plná flashka -> smazat nejstarší a 1× znovu."""
    dest = Path(dest)
    out = dest / (Path(src).name + sifra.SUFFIX)
    _clean_tmp(dest)
    prune_copies(dest, keep, protect=out.name)
    try:
        _write_copy(src, out, key_blob)
    except OSError as e:
        if e.errno != errno.ENOSPC or not _drop_oldest(dest, protect=out.name):
            raise
        _write_copy(src, out, key_blob)
    return out


def _drop_oldest(dest: Path, protect: str) -> bool:
    files = _copies(dest, protect)
    if not files:
        return False
    _unlink(files[-1])
    return True


def _copies(dest: Path, protect: str | None = None) -> list[Path]:
    """Vlastní kopie v adresáři (jen hlidac-….db.gz.sifr), nejnovější první."""
    try:
        files = [p for p in Path(dest).iterdir() if p.is_file() and COPY_RE.match(p.name) and p.name != protect]
        files.sort(key=lambda p: p.stat().st_mtime_ns, reverse=True)
    except OSError:
        return []
    return files


def prune_copies(dest: Path, keep: int, protect: str | None = None) -> int:
    """V cílovém adresáři nechá `keep` kopií včetně `protect` (právě vznikající); cizí soubory nechá."""
    limit = max(1, keep) - (1 if protect else 0)
    removed = 0
    for p in _copies(dest, protect)[max(0, limit):]:
        _unlink(p)
        removed += 1
    return removed


def has_copy(db, src: Path) -> bool:
    """Je už šifrovaná kopie zálohy `src` v nastaveném adresáři? Nedostupný adresář = není."""
    dest = (db.get_setting(S_COPY_DIR) or "").strip()
    try:
        return bool(dest) and (Path(dest) / (Path(src).name + sifra.SUFFIX)).is_file()
    except OSError:
        return False


def copy_after_backup(db, src: Path, db_path: Path, keep: int) -> str | None:
    """Po denní záloze: kopie do nastaveného adresáře, je-li zapnutá. Výsledek zapíše do settings,
    vrací chybu (None = kopie proběhla, nebo je vypnutá). Nikdy nevyhodí výjimku."""
    dest = (db.get_setting(S_COPY_DIR) or "").strip()
    if not dest:
        return None
    err = copy_dir_problem(dest)
    try:
        blob = bytes.fromhex(db.get_setting(S_COPY_KEY) or "")
    except ValueError:
        blob = b""
    if not err and not other_device(dest, db_path):
        # flashka nepřipojená: prázdný přípojný bod leží na SD kartě - tam se nikdy nepíše
        err = "adresář je na stejné kartě jako databáze (flashka není připojená?) – nic se nezapsalo"
    if not err and len(blob) != sifra.KEY_BLOB_LEN:
        err = "chybí klíč pro šifrování – nastav kopii znovu s heslem"
    if not err:
        try:
            copy_encrypted(src, Path(dest), blob, keep)
        except Exception as e:          # noqa: BLE001 - plná flashka, vytažená uprostřed, chybí knihovna …
            log.warning("Kopie zálohy do adresáře selhala: %s", type(e).__name__)   # bez podrobností
            err = f"kopie selhala ({type(e).__name__})"
    if err:
        db.set_setting(S_COPY_ERROR, err)
        return err
    now = str(int(time.time()))
    db.set_setting(S_COPY_ERROR, "")
    db.set_setting(S_COPY_LAST, now)
    db.set_setting(S_COPY_OFFCARD, now)
    return None


def _int_setting(db, key: str) -> int | None:
    try:
        return int(db.get_setting(key) or 0) or None
    except (TypeError, ValueError):
        return None


def offcard_last(db) -> int | None:
    """Kdy byla záloha naposledy mimo kartu: stažení přes web, nebo kopie na jiné zařízení."""
    ts = [t for t in (_int_setting(db, S_DOWNLOADED), _int_setting(db, S_COPY_OFFCARD)) if t]
    return max(ts) if ts else None


def offcard_stale(last: int | None, now: float | None = None) -> bool:
    return not last or (now or time.time()) - last > OFFCARD_DAYS * DAY


def remind_offcard(db, home: Path, now: float | None = None) -> bool:
    """Upozornění (typ health) na starou zálohu mimo kartu, nejvýš jednou za OFFCARD_DAYS dní.
    Jen když nějaká záloha existuje (jinak není co stáhnout). Vrací True, když upozornění vzniklo."""
    now = time.time() if now is None else now
    if not offcard_stale(offcard_last(db), now):
        return False
    if not any(b["kind"] == "hlidac" for b in list_backups(home)):
        return False
    sent = _int_setting(db, S_REMINDED)
    if sent and now - sent < OFFCARD_DAYS * DAY:
        return False
    from .store import add_alert
    with db.session() as conn:
        add_alert(conn, "health", "warn", "Záloha není mimo kartu – stáhni ji (Systém → Zálohy)",
                  detail={"proč": "zálohy leží na stejné SD kartě jako databáze; když karta odejde, "
                                  "odejdou s ní"}, ts=int(now))
    db.set_setting(S_REMINDED, str(int(now)))
    return True


# ---------------------------------------------------------------- ověření zálohy

def verify_latest(home: Path) -> tuple[str | None, str | None]:
    """Rozbalí nejnovější pravidelnou zálohu do dočasného souboru, zkontroluje ji (check_db) a soubor smaže.
    Nic neobnovuje. Vrací (jméno zálohy, chyba); (None, chyba) když žádná záloha není."""
    regular = [b for b in list_backups(home) if b["kind"] == "hlidac"]
    if not regular:
        return None, "zatím žádná záloha"
    name = regular[0]["name"]
    src = Path(home) / DIR_NAME / name
    tmp = backup_dir(home) / f"overeni-{secrets.token_hex(4)}.tmp"
    try:
        try:
            with gzip.open(src, "rb") as g:
                fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)   # obsahuje heslo k routeru
                with os.fdopen(fd, "wb") as out:
                    shutil.copyfileobj(g, out, 1 << 20)
        except (OSError, EOFError, zlib.error):
            return name, "soubor zálohy je poškozený nebo neúplný"
        return name, check_db(tmp)
    finally:
        for p in (tmp, Path(str(tmp) + "-journal"), Path(str(tmp) + "-wal"), Path(str(tmp) + "-shm")):
            p.unlink(missing_ok=True)
