"""Stahování zálohy na herní PC (od 1.46.0).

PC si samo stáhne nejnovější denní zálohu přes GET /api/zaloha/posledni s vlastním tokenem
(ne tokenem Hubu). Ven jde jen šifrovaná kopie (sifra.py, klíč odvozený z hesla do Hlídače),
takže PC soubor bez hesla neotevře. Hlídač na PC nezávisí a nikdy se k němu nepřipojuje.

Ke klíči se ukládá otisk tehdejšího password_hash: kdyby heslo změnila starší verze Hlídače
(po návratu zpět), klíč nesedí a raději se nevydá nic, než záloha se starým heslem."""
from __future__ import annotations

import hmac
import secrets

from . import backup, sifra
from .sensors import token_hash

PATH = "/api/zaloha/posledni"
PREFIX = "hlz_"
KEY_TOKEN = "pcbackup_token_hash"
KEY_BLOB = "pcbackup_key"                    # hex: sůl + klíč odvozený z hesla (ne heslo)
KEY_PWFP = "pcbackup_password_fp"            # otisk password_hash, ke kterému klíč patří
KEY_CONFIRMED = "pcbackup_confirmed"         # čas vzniku nejnovější zálohy, kterou má PC uloženou


def active(db) -> bool:
    return bool(db.get_setting(KEY_TOKEN))


def rekey(db, password: str) -> None:
    """Nový klíč z hesla (po vydání tokenu a po změně hesla)."""
    db.set_setting(KEY_BLOB, sifra.derive_key_blob(password).hex())
    db.set_setting(KEY_PWFP, token_hash(db.get_setting("password_hash") or ""))


def generate(db, password: str) -> str:
    """Nový token (starý přestane platit). Vrací ho jen jednou, uložený je jen otisk."""
    rekey(db, password)
    token = PREFIX + secrets.token_urlsafe(32)
    db.set_setting(KEY_TOKEN, token_hash(token))
    return token


def revoke(db) -> None:
    for key in (KEY_TOKEN, KEY_BLOB, KEY_PWFP, KEY_CONFIRMED):
        db.set_setting(key, "")


def verify(db, presented: str) -> bool:
    stored = db.get_setting(KEY_TOKEN) or ""
    return bool(stored and presented) and hmac.compare_digest(token_hash(presented), stored)


def key_blob(db) -> bytes | None:
    """Klíč pro šifrování, jen když patří k současnému heslu."""
    if not hmac.compare_digest(db.get_setting(KEY_PWFP) or "",
                               token_hash(db.get_setting("password_hash") or "")):
        return None
    try:
        blob = bytes.fromhex(db.get_setting(KEY_BLOB) or "")
    except ValueError:
        return None
    return blob if len(blob) == sifra.KEY_BLOB_LEN else None


def regular_backups(home) -> list[dict]:
    """Denní zálohy, nejnovější první (zálohy před obnovou a aktualizací se nestahují)."""
    return [b for b in backup.list_backups(home) if b["kind"] == "hlidac"]


def confirm(db, ts: int) -> None:
    """PC potvrdilo, že zálohu má uloženou. Počítá se čas vzniku zálohy, ne čas dotazu."""
    try:
        last = int(db.get_setting(KEY_CONFIRMED) or 0)
    except ValueError:
        last = 0
    if ts > last:
        db.set_setting(KEY_CONFIRMED, str(int(ts)))
    try:
        downloaded = int(db.get_setting(backup.S_DOWNLOADED) or 0)
    except ValueError:
        downloaded = 0
    if ts > downloaded:                      # stejný údaj jako stažení přes web: záloha je mimo kartu
        db.set_setting(backup.S_DOWNLOADED, str(int(ts)))


def status(db) -> dict:
    try:
        confirmed = int(db.get_setting(KEY_CONFIRMED) or 0)
    except ValueError:
        confirmed = 0
    on = active(db)
    return {"active": on, "confirmed": confirmed or None, "key_ok": not on or key_blob(db) is not None}
