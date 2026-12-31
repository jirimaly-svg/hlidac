"""Stahování zálohy na PC (1.46.0): vlastní token, jen šifrovaně, potvrzení uložení."""
import io
import os
import sqlite3

from fastapi.testclient import TestClient

import pytest

from hlidac import backup, hubtoken, sifra, zaloha_pc
from hlidac.__main__ import Services
from hlidac.web import app as webapp

_app = webapp.create_app

PW = "dlouhe-heslo-123456"
LAN = ("192.168.1.50", 1)


@pytest.fixture
def svc(tmp_path):
    return Services(str(tmp_path / "data"))


def _setup(svc):
    from hlidac.web.app import hash_password
    svc.db.set_setting("password_hash", hash_password(PW))
    path = backup.make_backup(svc.cfg.db_path, svc.cfg.home)
    token = zaloha_pc.generate(svc.db, PW)
    c = TestClient(_app(svc), client=LAN)
    return c, path, {"Authorization": f"Bearer {token}"}


def test_stazeni_je_sifrovane_a_jde_obnovit(svc, tmp_path):
    c, path, h = _setup(svc)
    r = c.get(zaloha_pc.PATH, headers=h)
    assert r.status_code == 200
    assert r.headers["etag"] == f'"{path.name}"'
    assert int(r.headers["content-length"]) == len(r.content)
    assert sifra.is_encrypted(r.content)
    assert backup.stage_restore(io.BytesIO(r.content), tmp_path, password="spatne-heslo") is not None
    assert backup.stage_restore(io.BytesIO(r.content), tmp_path, password=PW) is None


def test_mimo_kartu_az_po_potvrzeni(svc):
    c, path, h = _setup(svc)
    c.get(zaloha_pc.PATH, headers=h)
    assert backup.offcard_last(svc.db) is None
    r = c.get(zaloha_pc.PATH, headers={**h, "If-None-Match": f'"{path.name}"'})
    assert r.status_code == 304
    assert backup.offcard_last(svc.db) == int(path.stat().st_mtime)


def test_jiny_pristup_neprojde(svc):
    c, _, h = _setup(svc)
    assert c.get(zaloha_pc.PATH, follow_redirects=False).status_code in (303, 401)
    assert c.get("/api/hub/status", headers=h).status_code == 401
    assert c.get("/zalohy", headers=h).status_code == 401
    hub = {"Authorization": "Bearer " + hubtoken.generate(svc.db)}
    assert c.get(zaloha_pc.PATH, headers=hub).status_code == 401
    venku = TestClient(_app(svc), client=("8.8.8.8", 1))
    assert venku.get(zaloha_pc.PATH, headers=h).status_code == 403


def test_prihlaseny_bez_tokenu_nestahne(svc):
    c, _, _ = _setup(svc)
    assert c.post("/login", data={"password": PW}, headers={"Origin": "http://testserver"},
                  follow_redirects=False).status_code == 303
    assert c.get(zaloha_pc.PATH).status_code == 401


def test_heslo_zmenene_jinudy_nevyda_nic(svc):
    c, _, h = _setup(svc)
    svc.db.set_setting("password_hash", "jiny-otisk")
    assert c.get(zaloha_pc.PATH, headers=h).status_code == 409


def test_zruseny_token_a_strop(svc):
    c, _, h = _setup(svc)
    assert [c.get(zaloha_pc.PATH, headers=h).status_code for _ in range(7)] == [200] * 6 + [429]
    zaloha_pc.revoke(svc.db)
    assert c.get(zaloha_pc.PATH, headers=h).status_code == 401


def test_delka_sifrovaneho_vystupu(tmp_path):
    blob = sifra.derive_key_blob(PW)
    for size in (0, 1, sifra.CHUNK, sifra.CHUNK + 1):
        p = tmp_path / "x"
        p.write_bytes(os.urandom(size))
        assert sum(len(x) for x in sifra.encrypt_stream_key(p, blob)) == sifra.encrypted_len_key(size)


def test_stranka_a_zmena_hesla(svc):
    c, _, h = _setup(svc)
    o = {"Origin": "http://testserver"}
    c.post("/login", data={"password": PW}, headers=o)
    assert "Záloha na PC" in c.get("/zalohy").text
    r = c.post("/settings/pcbackup/token", data={"password": PW}, headers=o)
    assert "hlz_" in r.text and r.headers["cache-control"] == "no-store"
    c.post("/settings/password", data={"old": PW, "new": PW + "x"}, headers=o)
    assert zaloha_pc.key_blob(svc.db)
    c.post("/settings/pcbackup/revoke", data={"password": PW + "x"}, headers=o)
    assert not zaloha_pc.active(svc.db)
