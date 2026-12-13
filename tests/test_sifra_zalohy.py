"""Šifrování stažené zálohy heslem do Hlídače (sifra.py) a obnova šifrované zálohy přes web."""
import gzip
import hashlib
import io
import logging
import os
import struct

import pytest
from fastapi.testclient import TestClient

from hlidac import backup, sifra
from hlidac.__main__ import Services
from hlidac.web import app as webapp

PW = {"password": "tajneheslo", "password2": "tajneheslo"}
ROUTER_PW = "RouterHeslo-7f3a9c"
TG_TOKEN = "123456789:AAH-tokentelegramu-xyz987"


@pytest.fixture
def svc(tmp_path, monkeypatch):
    monkeypatch.delenv("INVOCATION_ID", raising=False)
    return Services(str(tmp_path))


def logged_in(svc):
    c = TestClient(webapp.create_app(svc))
    c.post("/setup", data=PW)
    return c


def enc(path, password="heslo") -> bytes:
    return b"".join(sifra.encrypt_stream(path, password))


def leftovers(home):
    return sorted(p.name for p in home.iterdir() if p.name.startswith(backup.PENDING_NAME))


# ------------------------------------------------------------ sifra.py

@pytest.mark.parametrize("size", [0, 10, sifra.CHUNK, 3 * sifra.CHUNK + 12345])
def test_round_trip(tmp_path, size):
    src = tmp_path / "data.bin"
    src.write_bytes(os.urandom(size))
    data = enc(src)
    assert sifra.is_encrypted(data) and not sifra.is_encrypted(b"\x1f\x8b")
    out = tmp_path / "out.bin"
    assert sifra.decrypt_to(io.BytesIO(data), out, "heslo") is None
    assert out.read_bytes() == src.read_bytes()


def test_encrypt_is_streamed(tmp_path):
    src = tmp_path / "data.bin"
    src.write_bytes(b"a" * (2 * sifra.CHUNK + 5))
    parts = list(sifra.encrypt_stream(src, "heslo"))
    assert len(parts) == 4                                  # hlavička + 3 bloky (poslední neúplný)
    assert max(len(p) for p in parts) <= sifra.CHUNK + 4 + sifra.TAG_LEN


def _blocks(data):
    """Rozdělí šifrovaný soubor na hlavičku a bloky (pro testy manipulace)."""
    head, rest, blocks = data[:sifra.HEADER_LEN], data[sifra.HEADER_LEN:], []
    while rest:
        n = struct.unpack(">I", rest[:4])[0]
        blocks.append(rest[:4 + n + sifra.TAG_LEN])
        rest = rest[4 + n + sifra.TAG_LEN:]
    return head, blocks


@pytest.fixture
def three_blocks(tmp_path):
    src = tmp_path / "data.bin"
    src.write_bytes(os.urandom(2 * sifra.CHUNK + 100))
    return enc(src)


def _bad(tmp_path, data, password="heslo"):
    out = tmp_path / "out.bin"
    err = sifra.decrypt_to(io.BytesIO(data), out, password)
    assert err == sifra.ERROR
    assert not out.exists()                                 # při chybě se výstup smaže


def test_wrong_password(tmp_path, three_blocks):
    _bad(tmp_path, three_blocks, "jine-heslo")
    _bad(tmp_path, three_blocks, "")


def test_truncation_detected(tmp_path, three_blocks):
    head, blocks = _blocks(three_blocks)
    _bad(tmp_path, head + blocks[0] + blocks[1])            # chybí poslední blok
    _bad(tmp_path, head + blocks[0])
    _bad(tmp_path, head)
    _bad(tmp_path, three_blocks[:-1])                       # useknutý tag
    _bad(tmp_path, three_blocks + b"x")                     # data za posledním blokem


def test_reorder_and_change_detected(tmp_path, three_blocks):
    head, blocks = _blocks(three_blocks)
    _bad(tmp_path, head + blocks[1] + blocks[0] + blocks[2])
    _bad(tmp_path, head + blocks[0] + blocks[0] + blocks[2])
    for pos in (len(sifra.MAGIC) + 1, sifra.HEADER_LEN - 1, sifra.HEADER_LEN + 10, len(three_blocks) - 1):
        bad = bytearray(three_blocks)
        bad[pos] ^= 1
        _bad(tmp_path, bytes(bad))


def test_last_block_flag_cannot_be_faked(tmp_path):
    """Soubor přesně na hranici bloku: zahození posledního (prázdného/plného) bloku se pozná."""
    src = tmp_path / "data.bin"
    src.write_bytes(os.urandom(2 * sifra.CHUNK))
    head, blocks = _blocks(enc(src))
    assert len(blocks) == 2
    _bad(tmp_path, head + blocks[0])


def test_scrypt_params_fit_maxmem():
    """n=2**15, r=8 potřebuje ~32 MiB – s maxmem 64 MiB nesmí scrypt spadnout (ani na RPi)."""
    key = hashlib.scrypt(b"x", salt=b"s" * 16, n=sifra.SCRYPT_N, r=sifra.SCRYPT_R, p=sifra.SCRYPT_P,
                         maxmem=sifra.SCRYPT_MAXMEM, dklen=32)
    assert len(key) == 32


def test_absurd_scrypt_params_rejected(tmp_path, three_blocks):
    bad = bytearray(three_blocks)
    struct.pack_into(">I", bad, len(sifra.MAGIC) + 1, 2 ** 30)    # n z podvrženého souboru
    _bad(tmp_path, bytes(bad))


def test_import_is_lazy():
    import subprocess
    import sys
    code = ("import sys; import hlidac.sifra, hlidac.backup; "
            "assert not any(m == 'Crypto' or m.startswith('Crypto.') for m in sys.modules)")
    subprocess.run([sys.executable, "-c", code], check=True,
                   cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


# ------------------------------------------------------------ obsah zálohy

def test_encrypted_backup_hides_secrets(svc):
    svc.db.set_setting("lte_router_password", ROUTER_PW)
    svc.db.set_setting("notify_tg_token", TG_TOKEN)
    path = svc.backup_if_due(force=True)
    raw = gzip.decompress(path.read_bytes())
    assert ROUTER_PW.encode() in raw                        # v nešifrované DB jsou (kontrola testu)
    data = enc(path, PW["password"])
    for secret in (ROUTER_PW, TG_TOKEN, PW["password"]):
        assert secret.encode() not in data
    assert b"\x1f\x8b" != data[:2]


# ------------------------------------------------------------ stage_restore

def test_stage_restore_wrong_password_leaves_nothing(svc):
    path = svc.backup_if_due(force=True)
    data = enc(path, "spravne")
    for pw in ("spatne", None, ""):
        err = backup.stage_restore(io.BytesIO(data), svc.cfg.home, password=pw)
        assert err
        assert not backup.has_pending(svc.cfg.home)
        assert leftovers(svc.cfg.home) == []
    assert "šifrovaná" in backup.stage_restore(io.BytesIO(data), svc.cfg.home)
    damaged = data[:-5]
    assert backup.stage_restore(io.BytesIO(damaged), svc.cfg.home, password="spravne") == sifra.ERROR
    assert leftovers(svc.cfg.home) == []


def test_stage_restore_encrypted_and_plain(tmp_path, monkeypatch):
    monkeypatch.delenv("INVOCATION_ID", raising=False)
    s = Services(str(tmp_path))
    s.db.set_setting("znacka", "ze-zalohy")
    s.db.set_setting("session_secret", "stary-klic")
    s.db.set_setting("web_sessions", '{"stara-relace": 9999999999}')
    path = s.backup_if_due(force=True)
    plain = path.read_bytes()
    s.db.set_setting("znacka", "novejsi")

    assert backup.stage_restore(io.BytesIO(enc(path, "heslo")), s.cfg.home, password="heslo") is None
    assert leftovers(s.cfg.home) == [backup.PENDING_NAME]
    s2 = Services(str(tmp_path))
    assert s2.restored and s2.db.get_setting("znacka") == "ze-zalohy"
    secret = s2.db.get_setting("session_secret")
    assert secret and secret != "stary-klic" and len(secret) == 64
    assert not s2.db.get_setting("web_sessions")            # stará přihlášení neplatí

    # nešifrovaná .db.gz (starší stažené zálohy) se obnoví dál i bez hesla
    s2.db.set_setting("znacka", "jeste-novejsi")
    assert backup.stage_restore(io.BytesIO(plain), s2.cfg.home) is None
    s3 = Services(str(tmp_path))
    assert s3.db.get_setting("znacka") == "ze-zalohy"
    assert s3.db.get_setting("session_secret") not in ("stary-klic", secret)


# ------------------------------------------------------------ web

def test_web_download_encrypted_and_restore(svc, caplog):
    caplog.set_level(logging.DEBUG)
    svc.db.set_setting("lte_router_password", ROUTER_PW)
    svc.db.set_setting("znacka", "ze-zalohy")
    c = logged_in(svc)
    c.post("/settings/backup/now")
    name = backup.list_backups(svc.cfg.home)[0]["name"]
    old_secret = svc.db.get_setting("session_secret")

    nc = TestClient(webapp.create_app(svc), follow_redirects=False)
    nc.cookies = c.cookies
    for pw in ("", "spatne-heslo"):
        r = nc.post("/settings/backup/download", data={"name": name, "password": pw})
        assert r.status_code == 303 and not r.content.startswith(sifra.MAGIC)
        assert pw == "" or pw not in r.headers["location"]

    dl = c.post("/settings/backup/download", data={"name": name, "password": PW["password"]})
    assert dl.status_code == 200 and dl.content.startswith(sifra.MAGIC)
    assert f'filename="{name}.sifr"' in dl.headers["content-disposition"]
    assert ROUTER_PW.encode() not in dl.content

    svc.db.set_setting("znacka", "novejsi")
    # špatné heslo zálohy: nic se nepřipraví, heslo není v přesměrování
    r = nc.post("/settings/backup/restore", files={"file": (name + ".sifr", dl.content, "application/octet-stream")},
                data={"gui_password": PW["password"], "backup_password": "zlehesloxyz"})
    assert r.status_code == 303 and "zlehesloxyz" not in r.headers["location"]
    assert "%C5%A1patn%C3%A9%20heslo%20z%C3%A1lohy" in r.headers["location"]       # „špatné heslo zálohy“
    assert not backup.has_pending(svc.cfg.home)

    r = nc.post("/settings/backup/restore", files={"file": (name + ".sifr", dl.content, "application/octet-stream")},
                data={"gui_password": PW["password"], "backup_password": PW["password"]})
    assert r.status_code == 303 and PW["password"] not in r.headers["location"]
    assert backup.has_pending(svc.cfg.home)

    for rec in caplog.records:
        msg = rec.getMessage()
        assert PW["password"] not in msg and "zlehesloxyz" not in msg and ROUTER_PW not in msg

    s2 = Services(str(svc.cfg.home))
    assert s2.restored and s2.db.get_setting("znacka") == "ze-zalohy"
    assert s2.db.get_setting("lte_router_password") == ROUTER_PW
    assert s2.db.get_setting("session_secret") != old_secret


def test_web_restore_empty_backup_password_uses_current(svc):
    c = logged_in(svc)
    c.post("/settings/backup/now")
    name = backup.list_backups(svc.cfg.home)[0]["name"]
    dl = c.post("/settings/backup/download", data={"name": name, "password": PW["password"]})
    r = c.post("/settings/backup/restore", files={"file": ("z.sifr", dl.content, "application/octet-stream")},
               data={"gui_password": PW["password"]})
    assert "příštím spuštění" in r.text
    assert backup.has_pending(svc.cfg.home)


def test_web_download_plain_option(svc):
    c = logged_in(svc)
    c.post("/settings/backup/now")
    name = backup.list_backups(svc.cfg.home)[0]["name"]
    dl = c.post("/settings/backup/download", data={"name": name, "password": PW["password"], "plain": "1"})
    assert dl.status_code == 200 and dl.content[:2] == b"\x1f\x8b"
    r = c.post("/settings/backup/restore", files={"file": (name, dl.content, "application/gzip")},
               data={"gui_password": PW["password"]})
    assert "příštím spuštění" in r.text


def test_settings_page_has_backup_password_field(svc):
    c = logged_in(svc)
    c.post("/settings/backup/now")
    html = c.get("/zalohy").text                                # od 1.24.0 stránka Zálohy
    assert 'name="backup_password"' in html and ".sifr" in html and 'name="plain"' in html


# ------------------------------------------------------------ doplňky po posudku poradce

@pytest.mark.parametrize("offset, fmt, value", [
    (1, ">I", 2 ** 14),                 # slabší n
    (7, ">H", 16),                      # p=16 (paměťově/časově drahé)
    (5, ">H", 4),                       # jiné r
])
def test_v1_accepts_only_exact_scrypt_params(tmp_path, three_blocks, offset, fmt, value):
    bad = bytearray(three_blocks)
    struct.pack_into(fmt, bad, len(sifra.MAGIC) + offset, value)
    _bad(tmp_path, bytes(bad))


def test_password_unicode_normalized(tmp_path):
    import unicodedata
    src = tmp_path / "data.bin"
    src.write_bytes(b"obsah zalohy")
    nfc = unicodedata.normalize("NFC", "žluťoučký")
    nfd = unicodedata.normalize("NFD", "žluťoučký")
    assert nfc != nfd
    out = tmp_path / "out.bin"
    assert sifra.decrypt_to(io.BytesIO(enc(src, nfc)), out, nfd) is None
    assert out.read_bytes() == b"obsah zalohy"


def test_without_pycryptodome(svc, monkeypatch):
    import sys
    c = logged_in(svc)
    c.post("/settings/backup/now")
    name = backup.list_backups(svc.cfg.home)[0]["name"]
    path = backup.backup_path(svc.cfg.home, name)
    encrypted = enc(path, PW["password"])
    monkeypatch.setitem(sys.modules, "Crypto", None)
    monkeypatch.setitem(sys.modules, "Crypto.Cipher", None)
    nc = TestClient(webapp.create_app(svc), follow_redirects=False)
    nc.cookies = c.cookies
    r = nc.post("/settings/backup/download", data={"name": name, "password": PW["password"]})
    assert r.status_code == 303 and "pycryptodome" in r.headers["location"]
    assert PW["password"] not in r.headers["location"]
    r = c.post("/settings/backup/restore", files={"file": ("z.sifr", encrypted, "application/octet-stream")},
               data={"gui_password": PW["password"]})
    assert "pycryptodome" in r.text and not backup.has_pending(svc.cfg.home)
    assert leftovers(svc.cfg.home) == []
    r = c.post("/settings/backup/restore", files={"file": (name, path.read_bytes(), "application/gzip")},
               data={"gui_password": PW["password"]})
    assert "příštím spuštění" in r.text and backup.has_pending(svc.cfg.home)


def test_corrupt_deflate_is_czech_error(svc):
    path = svc.backup_if_due(force=True)
    data = bytearray(path.read_bytes())
    for i in range(20, min(len(data) - 8, 400)):
        data[i] ^= 0xFF                 # rozbitý deflate uvnitř platné gzip hlavičky
    err = backup.stage_restore(io.BytesIO(bytes(data)), svc.cfg.home)
    assert err and ("poškozený" in err or "není databáze" in err)
    assert not backup.has_pending(svc.cfg.home)
    assert leftovers(svc.cfg.home) == []


def test_corrupt_deflate_zlib_error_caught(svc, monkeypatch):
    """zlib.error (ne OSError) z gzipu musí skončit českou chybou, ne výjimkou (500)."""
    import zlib
    path = svc.backup_if_due(force=True)

    class Boom:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, *a):
            raise zlib.error("Error -3 while decompressing data")
    monkeypatch.setattr(backup.gzip, "open", Boom)
    err = backup.stage_restore(io.BytesIO(path.read_bytes()), svc.cfg.home)
    assert err == "soubor zálohy je poškozený nebo neúplný"
    assert leftovers(svc.cfg.home) == []


def test_old_cookie_rejected_after_restore(tmp_path, monkeypatch):
    monkeypatch.delenv("INVOCATION_ID", raising=False)
    s = Services(str(tmp_path))
    c = TestClient(webapp.create_app(s), follow_redirects=False)
    c.post("/setup", data=PW)
    assert c.get("/settings").status_code == 200
    path = s.backup_if_due(force=True)                      # záloha obsahuje i tuto relaci a klíč
    assert backup.stage_restore(io.BytesIO(enc(path, PW["password"])), s.cfg.home, password=PW["password"]) is None
    s2 = Services(str(tmp_path))
    assert s2.restored
    c2 = TestClient(webapp.create_app(s2), follow_redirects=False)
    c2.cookies = c.cookies
    r = c2.get("/settings")
    assert r.status_code == 303 and r.headers["location"] == "/login"
