"""Šifrování stažené zálohy heslem do Hlídače (posudek poradce, fáze 1, P2).

Žádná vlastní kryptografie: klíč z hesla odvozuje scrypt (hashlib), data šifruje
ChaCha20-Poly1305 z pycryptodome (Raspberry Pi 3B+ nemá instrukce pro AES).

Formát souboru (všechna čísla big-endian):
    hlavička:  MAGIC (14 B) | verze (1 B = 1) | scrypt n (4 B) | r (2 B) | p (2 B)
               | sůl (16 B) | prefix nonce (4 B)
    bloky:     délka šifrového textu (4 B) | šifrový text | tag (16 B)
Verze 2 (jen automatická kopie záloh do adresáře, Hlídač 1.14.0+) má v hlavičce navíc za solí
file_salt (32 B, náhodná pro každý soubor) a prefix nonce samé nuly; klíč souboru =
HKDF-SHA256(scrypt(heslo, sůl), salt=file_salt, info=MAGIC + b"v2"). Každá kopie tak má vlastní klíč,
i když se scrypt počítal jen jednou (heslo služba nezná, ukládá se jen výsledek scryptu).
Nonce bloku = prefix (4 B) + pořadí bloku (8 B). AAD = celá hlavička + pořadí bloku (8 B)
+ příznak posledního bloku (1 B) -> zkrácení, prohození i změna bloku se pozná jako chyba.
Poslední blok existuje vždy (u prázdného souboru prázdný), po něm už nesmí nic být.

Data se zpracovávají po blocích 1 MiB, celý soubor nikdy není v paměti (RPi má 1 GB RAM).
pycryptodome se importuje až uvnitř funkcí: když by balík chyběl, Hlídač (a DNS) běží dál,
selže jen stažení / obnova šifrované zálohy. DNS cesta tenhle modul nepoužívá.
"""
from __future__ import annotations

import hashlib
import os
import secrets
import struct
import unicodedata
from pathlib import Path
from collections.abc import Iterator
from typing import BinaryIO

MAGIC = b"HLIDAC-ZALOHA\x00"
VERSION = 1
SCRYPT_N = 2 ** 15
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_MAXMEM = 64 * 1024 * 1024
CHUNK = 1 << 20
TAG_LEN = 16
SUFFIX = ".sifr"

_PARAMS = struct.Struct(">BIHH16s4s")          # verze, n, r, p, sůl, prefix nonce
HEADER_LEN = len(MAGIC) + _PARAMS.size
VERSION_KEY = 2                                # kopie s klíčem odvozeným pro každý soubor
_PARAMS2 = struct.Struct(">BIHH16s32s4s")      # verze, n, r, p, sůl, file_salt, prefix nonce (nuly)
HEADER_LEN2 = len(MAGIC) + _PARAMS2.size
_ZERO_PREFIX = b"\x00" * 4
_LEN = struct.Struct(">I")
_AAD = struct.Struct(">QB")

ERROR = "špatné heslo zálohy, nebo je soubor poškozený"


class _Bad(Exception):
    """Interní: soubor nejde dešifrovat (bez podrobností – ty ven nesmí)."""


def is_encrypted(head: bytes) -> bool:
    """Začíná soubor magickými bajty šifrované zálohy?"""
    return bytes(head[:len(MAGIC)]) == MAGIC


def _key(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    # NFC: stejné heslo napsané na jiném systému (macOS posílá „ž“ rozložené) dá stejný klíč
    return hashlib.scrypt(unicodedata.normalize("NFC", password).encode("utf-8"), salt=salt, n=n, r=r, p=p,
                          maxmem=SCRYPT_MAXMEM, dklen=32)


def _cipher(key: bytes, prefix: bytes, index: int):
    from Crypto.Cipher import ChaCha20_Poly1305      # líně: bez balíku Hlídač nespadne při startu
    return ChaCha20_Poly1305.new(key=key, nonce=prefix + index.to_bytes(8, "big"))


def encrypt_stream(src_path, password: str) -> Iterator[bytes]:
    """Zašifruje soubor po blocích. Klíč se odvodí a soubor otevře hned (chyba, třeba chybějící
    pycryptodome, se ukáže před začátkem odpovědi); samotná data vrací vrácený generátor."""
    if not password:
        raise ValueError("prázdné heslo")
    from Crypto.Cipher import ChaCha20_Poly1305  # noqa: F401  (ověří, že knihovna je k dispozici)
    salt = secrets.token_bytes(16)
    return _encrypt(src_path, salt, _key(password, salt, SCRYPT_N, SCRYPT_R, SCRYPT_P), secrets.token_bytes(4))


# ------------------------------------------------- automatická kopie (bez hesla v paměti služby)
# Kopie záloh do adresáře (flashka) vzniká bez uživatele, kdy heslo do Hlídače není k dispozici
# (v DB je jen jeho hash). Při zapnutí kopie se proto z hesla jednou spočítá scrypt (vlastní sůl)
# a uloží se sůl + výsledek („master“) - ne heslo. Každý soubor pak má vlastní náhodnou file_salt
# a vlastní klíč z HKDF (formát verze 2), takže opakování nonce nehrozí. decrypt_to soubor otevře heslem.

KEY_BLOB_LEN = 16 + 32
_HKDF_INFO = MAGIC + b"v2"


def derive_key_blob(password: str) -> bytes:
    """Sůl (16 B) + master klíč (32 B) pro encrypt_stream_key. Heslo se nikam neukládá."""
    if not password:
        raise ValueError("prázdné heslo")
    salt = secrets.token_bytes(16)
    return salt + _key(password, salt, SCRYPT_N, SCRYPT_R, SCRYPT_P)


def _file_key(master: bytes, file_salt: bytes) -> bytes:
    from Crypto.Hash import SHA256
    from Crypto.Protocol.KDF import HKDF
    return HKDF(master, 32, file_salt, SHA256, context=_HKDF_INFO)


def encrypt_stream_key(src_path, blob: bytes) -> Iterator[bytes]:
    """Jako encrypt_stream, ale s uloženým master klíčem: formát verze 2, klíč pro každý soubor zvlášť."""
    if len(blob) != KEY_BLOB_LEN:
        raise ValueError("neplatný klíč")
    from Crypto.Cipher import ChaCha20_Poly1305  # noqa: F401
    salt, master = blob[:16], blob[16:]
    file_salt = secrets.token_bytes(32)
    header = MAGIC + _PARAMS2.pack(VERSION_KEY, SCRYPT_N, SCRYPT_R, SCRYPT_P, salt, file_salt, _ZERO_PREFIX)
    return _encrypt_header(src_path, header, _file_key(master, file_salt), _ZERO_PREFIX)


def encrypted_len_key(size: int) -> int:
    """Délka výstupu encrypt_stream_key pro soubor o `size` bajtech (délka bloku 4 B + značka 16 B)."""
    return HEADER_LEN2 + size + (_LEN.size + TAG_LEN) * max(1, -(-size // CHUNK))


def _encrypt(src_path, salt: bytes, key: bytes, prefix: bytes) -> Iterator[bytes]:
    header = MAGIC + _PARAMS.pack(VERSION, SCRYPT_N, SCRYPT_R, SCRYPT_P, salt, prefix)
    return _encrypt_header(src_path, header, key, prefix)


def _encrypt_header(src_path, header: bytes, key: bytes, prefix: bytes) -> Iterator[bytes]:
    f = open(src_path, "rb")

    def gen() -> Iterator[bytes]:
        try:
            yield header
            index = 0
            cur = f.read(CHUNK)
            while True:
                nxt = f.read(CHUNK) if len(cur) == CHUNK else b""
                last = not nxt
                c = _cipher(key, prefix, index)
                c.update(header + _AAD.pack(index, 1 if last else 0))
                ct, tag = c.encrypt_and_digest(cur)
                yield _LEN.pack(len(ct)) + ct + tag
                if last:
                    return
                cur, index = nxt, index + 1
        finally:
            f.close()
    return gen()


def _read_exact(f: BinaryIO, n: int) -> bytes:
    buf = b""
    while len(buf) < n:
        part = f.read(n - len(buf))
        if not part:
            raise _Bad()
        buf += part
    return buf


def decrypt_to(src_fileobj: BinaryIO, dst_path, password: str) -> str | None:
    """Dešifruje zálohu do dst_path. None = v pořádku, jinak česká chyba (bez podrobností).
    Při chybě se dst_path smaže."""
    dst = Path(dst_path)
    try:
        if not password:
            raise _Bad()
        header = _read_exact(src_fileobj, HEADER_LEN)
        if not is_encrypted(header):
            raise _Bad()
        ver = header[len(MAGIC)]
        if ver == VERSION:
            ver, n, r, p, salt, prefix = _PARAMS.unpack(header[len(MAGIC):])
            file_salt = None
        elif ver == VERSION_KEY:
            header += _read_exact(src_fileobj, HEADER_LEN2 - HEADER_LEN)
            ver, n, r, p, salt, file_salt, prefix = _PARAMS2.unpack(header[len(MAGIC):])
            if prefix != _ZERO_PREFIX:
                raise _Bad()
        else:
            raise _Bad()
        # parametry scryptu jsou pevné (i ve verzi 2): podvržený soubor tak nemůže vynutit slabý ani
        # paměťově drahý scrypt
        if (n, r, p) != (SCRYPT_N, SCRYPT_R, SCRYPT_P):
            raise _Bad()
        key = _key(password, salt, n, r, p)
        if file_salt is not None:
            key = _file_key(key, file_salt)
        fd = os.open(dst, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as out:
            index = 0
            while True:
                size = _LEN.unpack(_read_exact(src_fileobj, 4))[0]
                if size > CHUNK:
                    raise _Bad()
                ct = _read_exact(src_fileobj, size)
                tag = _read_exact(src_fileobj, TAG_LEN)
                # příznak posledního bloku je v AAD: zkusí se obě varianty, projde jen ta pravá
                pt, last = None, False
                for flag in (0, 1):
                    c = _cipher(key, prefix, index)
                    c.update(header + _AAD.pack(index, flag))
                    try:
                        pt, last = c.decrypt_and_verify(ct, tag), bool(flag)
                        break
                    except ValueError:
                        continue
                if pt is None:
                    raise _Bad()
                out.write(pt)
                if last:
                    break
                index += 1
            if src_fileobj.read(1):          # za posledním blokem nesmí nic být
                raise _Bad()
        return None
    except ImportError:
        dst.unlink(missing_ok=True)
        return "šifrovanou zálohu nejde otevřít – chybí knihovna pycryptodome"
    except Exception:                        # _Bad, struct.error, OSError, ValueError ze scryptu …
        dst.unlink(missing_ok=True)
        return ERROR
