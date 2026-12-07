"""Přenos zálohy na jiný počítač (notebook → Linux Mint): 'Tento počítač' se musí přesunout na nový
počítač, starý zůstane jako běžné známé zařízení se svou historií."""
import pytest

from hlidac.db import Database
from hlidac.store import PREVIOUS_SELF_NAME, SELF_NAME, fix_self_device, upsert_device

NB_MAC, PC_MAC = "00:e0:4c:68:36:9a", "ec:4c:8c:75:97:2f"
NB_HOST, PC_HOST = "NOTEBOOK|Windows", "mint-pc|Linux"


@pytest.fixture()
def db(tmp_path):
    d = Database(tmp_path / "t.db")
    d.init()
    return d


def _dev(conn, mac):
    return conn.execute("SELECT * FROM devices WHERE key=?", (mac,)).fetchone()


def _notebook_db(conn, pc_seen: bool):
    """Databáze z notebooku: notebook je 'Tento počítač', PC v síti případně už viděl."""
    nb = upsert_device(conn, "192.168.1.100", NB_MAC, 1000, is_self=True)
    conn.execute("INSERT INTO domains(name, etld1, first_seen, last_seen) VALUES('www.seznam.cz', 'seznam.cz', 1000, 1000)")
    conn.execute("INSERT INTO dns_queries(ts, device_id, client_ip, domain_id, qtype) "
                 "VALUES(1000, ?, '192.168.1.100', 1, 'A')", (nb,))
    if pc_seen:
        upsert_device(conn, "192.168.1.50", PC_MAC, 2000)
    return nb


def test_obnova_na_pc_ktere_notebook_videl(db):
    with db.session() as conn:
        nb = _notebook_db(conn, pc_seen=True)
        fix_self_device(conn, PC_MAC, "192.168.1.50", host=PC_HOST)   # první záloha bez self_host
        old, new = _dev(conn, NB_MAC), _dev(conn, PC_MAC)
        assert old["is_self"] == 0 and old["known"] == 1 and old["name"] == PREVIOUS_SELF_NAME
        assert new["is_self"] == 1 and new["known"] == 1 and new["name"] == SELF_NAME
        assert conn.execute("SELECT COUNT(*) FROM devices WHERE is_self=1").fetchone()[0] == 1
        # historie dotazů zůstala notebooku
        assert conn.execute("SELECT device_id FROM dns_queries").fetchone()[0] == nb


def test_obnova_na_pc_ktere_notebook_nevidel_pozna_jiny_pocitac_podle_jmena(db):
    with db.session() as conn:
        nb = _notebook_db(conn, pc_seen=False)
        fix_self_device(conn, NB_MAC, "192.168.1.100", host=NB_HOST)  # notebook už s novou verzí
        fix_self_device(conn, PC_MAC, "192.168.1.50", host=PC_HOST)   # po obnově na PC
        assert _dev(conn, NB_MAC)["is_self"] == 0 and _dev(conn, NB_MAC)["name"] == PREVIOUS_SELF_NAME
        assert _dev(conn, PC_MAC)["is_self"] == 1 and _dev(conn, PC_MAC)["name"] == SELF_NAME
        assert conn.execute("SELECT device_id FROM dns_queries").fetchone()[0] == nb


def test_prejmenovany_notebook_si_jmeno_necha(db):
    with db.session() as conn:
        _notebook_db(conn, pc_seen=True)
        conn.execute("UPDATE devices SET name='Notebook Jirka' WHERE key=?", (NB_MAC,))
        fix_self_device(conn, PC_MAC, "192.168.1.50", host=PC_HOST)
        assert _dev(conn, NB_MAC)["name"] == "Notebook Jirka" and _dev(conn, NB_MAC)["is_self"] == 0


def test_stejny_pocitac_jina_sitova_karta_se_jen_opravi(db):
    """Původní chování: stejný počítač (stejné jméno), jen MAC jiné karty - záznam se přepíše."""
    with db.session() as conn:
        upsert_device(conn, "192.168.1.100", NB_MAC, 1, is_self=True)
        fix_self_device(conn, NB_MAC, "192.168.1.100", host=NB_HOST)
        fix_self_device(conn, PC_MAC, "192.168.1.100", host=NB_HOST)
        row = conn.execute("SELECT * FROM devices WHERE is_self=1").fetchone()
        assert row["mac"] == PC_MAC and row["name"] == SELF_NAME
        assert conn.execute("SELECT COUNT(*) FROM devices").fetchone()[0] == 1


def test_stejny_pocitac_s_existujici_mac_nic_neprepise(db):
    with db.session() as conn:
        upsert_device(conn, "192.168.1.100", NB_MAC, 1, is_self=True)
        upsert_device(conn, "192.168.1.101", PC_MAC, 1)
        fix_self_device(conn, NB_MAC, "192.168.1.100", host=NB_HOST)
        fix_self_device(conn, PC_MAC, "192.168.1.101", host=NB_HOST)
        assert _dev(conn, NB_MAC)["is_self"] == 1 and _dev(conn, PC_MAC)["is_self"] == 0


def test_zapise_jmeno_pocitace(db):
    with db.session() as conn:
        fix_self_device(conn, PC_MAC, "192.168.1.50", host=PC_HOST)
        assert conn.execute("SELECT value FROM settings WHERE key='self_host'").fetchone()[0] == PC_HOST


def test_postup_prechodu_je_v_readme():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    assert (root / "docs" / "PRECHOD_NA_RASPBERRY.md").exists()
    assert "docs/PRECHOD_NA_RASPBERRY.md" in (root / "README.md").read_text(encoding="utf-8")
