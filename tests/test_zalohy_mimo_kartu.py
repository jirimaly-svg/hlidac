"""Zálohy mimo kartu: připomínka, šifrovaná kopie do adresáře (flashka) a ověření poslední zálohy."""
import errno
import gzip
import io
import os
import re
import struct
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from hlidac import backup, sifra, sysinfo
from hlidac.__main__ import Services
from hlidac.web import app as webapp

PW = {"password": "tajneheslo", "password2": "tajneheslo"}
ROUTER_PW = "RouterHeslo-7f3a9c"


@pytest.fixture
def svc(tmp_path, monkeypatch):
    monkeypatch.delenv("INVOCATION_ID", raising=False)
    s = Services(str(tmp_path / "data"))
    s.db.set_setting("lte_router_password", ROUTER_PW)
    return s


@pytest.fixture
def flashka(tmp_path, monkeypatch):
    """Adresář, který se tváří jako jiné zařízení než DB (v testu leží na stejném disku)."""
    usb = tmp_path / "flashka"
    usb.mkdir()
    monkeypatch.setattr(backup, "other_device", lambda d, db: True)
    return usb


def logged_in(svc):
    c = TestClient(webapp.create_app(svc))
    c.post("/setup", data=PW)
    return c


def health_alerts(svc):
    with svc.db.session() as conn:
        return [r["title"] for r in conn.execute("SELECT title FROM alerts WHERE type='health'")]


def set_copy(c, directory, password="tajneheslo"):
    return c.post("/settings/backup/copy", data={"directory": str(directory), "password": password},
                  follow_redirects=False)


# ------------------------------------------------------------ připomínka

def test_pripominka_jednou_za_tyden(svc):
    home = svc.cfg.home
    now = time.time()
    assert backup.remind_offcard(svc.db, home, now) is False          # žádná záloha = není co stáhnout
    svc.backup_if_due(force=True)
    assert backup.remind_offcard(svc.db, home, now) is True           # nikdy mimo kartu
    assert backup.remind_offcard(svc.db, home, now + 3600) is False   # znovu až za týden
    assert backup.remind_offcard(svc.db, home, now + 6 * 86400) is False
    assert backup.remind_offcard(svc.db, home, now + 7 * 86400 + 60) is True
    assert len(health_alerts(svc)) == 2
    # čerstvé stažení = žádné upozornění
    svc.db.set_setting(backup.S_DOWNLOADED, str(int(now + 20 * 86400)))
    assert backup.remind_offcard(svc.db, home, now + 21 * 86400) is False


def test_stav_ukazuje_stari_zalohy_mimo_kartu(svc):
    now = time.time()
    info = {"backups": {"offcard": int(now - 8 * 86400)}}
    assert any("mimo kartu" in i for i in sysinfo.issues(info, now))
    info = {"backups": {"offcard": int(now - 86400)}}
    assert not any("mimo kartu" in i for i in sysinfo.issues(info, now))
    # kopie na jiné zařízení se počítá stejně jako stažení
    svc.db.set_setting(backup.S_COPY_OFFCARD, str(int(now - 3600)))
    assert sysinfo.backups(svc.cfg.home, svc.db)["offcard"] == int(now - 3600)


# ------------------------------------------------------------ kopie do adresáře

def files_in(d):
    return sorted(p.name for p in d.iterdir())


def assert_only_encrypted(d):
    for p in d.iterdir():
        data = p.read_bytes()
        assert sifra.is_encrypted(data), p.name
        assert not data.startswith(b"\x1f\x8b") and b"SQLite format 3" not in data
        assert ROUTER_PW.encode() not in data


def test_kopie_na_flashku_jen_sifrovana_a_obnovitelna(svc, flashka):
    usb = flashka
    c = logged_in(svc)
    assert set_copy(c, usb, password="spatne").status_code == 303
    assert not svc.db.get_setting(backup.S_COPY_DIR)                 # bez správného hesla nic
    set_copy(c, usb)
    assert svc.db.get_setting(backup.S_COPY_DIR) == str(usb)
    key = svc.db.get_setting(backup.S_COPY_KEY)
    assert key and "tajneheslo" not in key                           # heslo se neukládá

    path = svc.backup_if_due(force=True)
    assert files_in(usb) == [path.name + ".sifr"]
    assert_only_encrypted(usb)
    assert svc.db.get_setting(backup.S_COPY_ERROR) == ""
    assert backup.offcard_last(svc.db)                               # počítá se jako mimo kartu

    # kopie jde obnovit heslem do Hlídače jako stažená záloha
    with open(usb / files_in(usb)[0], "rb") as f:
        assert backup.stage_restore(f, svc.cfg.home, password="tajneheslo") is None
    backup.cancel_pending(svc.cfg.home)

    # stránky heslo ani klíč neukazují
    for page in ("/settings", "/stav"):
        text = c.get(page).text
        assert key not in text and "tajneheslo" not in text


def test_kopie_drzi_poslednich_n_a_cizi_soubory_necha(svc, flashka):
    usb = flashka
    (usb / "fotky.jpg").write_bytes(b"cizi")
    set_copy(logged_in(svc), usb)
    svc.cfg.backup_keep = 2
    for _ in range(4):
        svc.backup_if_due(force=True)
    copies = [n for n in files_in(usb) if n.endswith(".sifr")]
    assert len(copies) == 2 and "fotky.jpg" in files_in(usb)
    assert not [n for n in files_in(usb) if n.endswith(".tmp")]
    for n in copies:                                                 # formát verze 2
        assert (usb / n).read_bytes()[len(sifra.MAGIC)] == sifra.VERSION_KEY


def test_chybejici_flashka_nic_nerozbije(svc, flashka):
    usb = flashka
    set_copy(logged_in(svc), usb)
    usb.rmdir()                                                      # flashka vytažená
    path = svc.backup_if_due(force=True)
    assert path and path.exists()                                    # záloha na kartě vznikla
    assert not usb.exists()                                          # adresář se nezakládá
    err = svc.db.get_setting(backup.S_COPY_ERROR)
    assert "neexistuje" in err
    assert not backup.offcard_last(svc.db)
    sysinfo.clear_cache()
    assert any("neproběhla" in i for i in sysinfo.collect(svc)["issues"])


def test_stejne_zarizeni_nic_nezapise(svc, tmp_path):
    usb = tmp_path / "flashka"                     # v testu stejný disk jako DB = nepřipojená flashka
    usb.mkdir()
    set_copy(logged_in(svc), usb)
    assert svc.backup_if_due(force=True)
    assert files_in(usb) == []                     # na SD kartu se nikdy nepíše
    assert "stejné kartě" in svc.db.get_setting(backup.S_COPY_ERROR)
    assert not backup.offcard_last(svc.db)
    sysinfo.clear_cache()
    assert any("stejné kartě" in i for i in sysinfo.collect(svc)["issues"])


def test_selhani_sifrovani_nezapise_nic(svc, flashka, monkeypatch):
    usb = flashka
    set_copy(logged_in(svc), usb)

    def broken(*a, **k):
        raise ImportError("pycryptodome")
    monkeypatch.setattr(sifra, "encrypt_stream_key", broken)
    assert svc.backup_if_due(force=True)
    assert files_in(usb) == []
    assert "kopie selhala" in svc.db.get_setting(backup.S_COPY_ERROR)


def test_zmena_hesla_obnovi_klic(svc, flashka):
    usb = flashka
    c = logged_in(svc)
    set_copy(c, usb)
    old = svc.db.get_setting(backup.S_COPY_KEY)
    c.post("/settings/password", data={"old": "tajneheslo", "new": "noveheslo123"})
    assert svc.db.get_setting(backup.S_COPY_KEY) not in ("", old)
    svc.backup_if_due(force=True)
    with open(next(usb.iterdir()), "rb") as f:
        assert backup.stage_restore(f, svc.cfg.home, password="noveheslo123") is None


def test_vypnuti_a_neplatna_cesta(svc):
    c = logged_in(svc)
    set_copy(c, "relativni/cesta")
    assert not svc.db.get_setting(backup.S_COPY_DIR)
    set_copy(c, svc.cfg.home / backup.DIR_NAME)
    assert not svc.db.get_setting(backup.S_COPY_DIR)
    svc.db.set_setting(backup.S_COPY_DIR, "/neco")
    c.post("/settings/backup/copy", data={"clear": "1"})
    assert not svc.db.get_setting(backup.S_COPY_DIR) and not svc.db.get_setting(backup.S_COPY_KEY)


# ------------------------------------------------------------ ověření zálohy

def test_overeni_posledni_zalohy(svc):
    c = logged_in(svc)
    r = c.post("/settings/backup/verify")
    assert "Není co ověřit" in r.text
    svc.backup_if_due(force=True)
    r = c.post("/settings/backup/verify")
    assert "je v pořádku" in r.text
    d = svc.cfg.home / backup.DIR_NAME
    assert not [p for p in d.iterdir() if p.name.startswith("overeni-")]   # dočasný soubor smazán
    assert backup.has_pending(svc.cfg.home) is False                        # nic se neobnovuje


def test_overeni_poskozene_zalohy(svc):
    path = svc.backup_if_due(force=True)
    os.utime(path, (time.time() + 60, time.time() + 60))
    data = path.read_bytes()
    path.write_bytes(data[: len(data) // 2])                                # useknutá
    name, err = backup.verify_latest(svc.cfg.home)
    assert name == path.name and "poškozený" in err
    with gzip.open(path, "wb") as g:
        g.write(b"tohle neni databaze" * 100)
    name, err = backup.verify_latest(svc.cfg.home)
    assert err and "databáze" in err
    d = svc.cfg.home / backup.DIR_NAME
    assert not [p for p in d.iterdir() if p.name.startswith("overeni-")]


# ------------------------------------------------------------ formát verze 2 (klíč pro každý soubor)

def _db_gz(tmp_path):
    src = tmp_path / "x.db.gz"
    src.write_bytes(os.urandom(3 * sifra.CHUNK // 2))   # víc bloků
    return src


def _dec(data, password):
    out = Path(os.environ.get("TMPDIR", "/tmp")) / f"dec-{os.getpid()}-{time.monotonic_ns()}"
    try:
        err = sifra.decrypt_to(io.BytesIO(data), out, password)
        return err, (out.read_bytes() if not err else None)
    finally:
        out.unlink(missing_ok=True)


def test_v2_klicem_zasifrovane_otevre_heslo(tmp_path):
    src = _db_gz(tmp_path)
    blob = sifra.derive_key_blob("tajneheslo")
    data = b"".join(sifra.encrypt_stream_key(src, blob))
    assert data[len(sifra.MAGIC)] == sifra.VERSION_KEY
    err, plain = _dec(data, "tajneheslo")
    assert err is None and plain == src.read_bytes()
    assert _dec(data, "jineheslo")[0] == sifra.ERROR


def test_v2_kazda_kopie_jiny_klic(tmp_path):
    src = _db_gz(tmp_path)
    blob = sifra.derive_key_blob("tajneheslo")
    a = b"".join(sifra.encrypt_stream_key(src, blob))
    b = b"".join(sifra.encrypt_stream_key(src, blob))
    salt_a = a[sifra.HEADER_LEN2 - 36:sifra.HEADER_LEN2 - 4]
    salt_b = b[sifra.HEADER_LEN2 - 36:sifra.HEADER_LEN2 - 4]
    assert salt_a != salt_b
    assert a[sifra.HEADER_LEN2:] != b[sifra.HEADER_LEN2:]
    assert a[sifra.HEADER_LEN2 - 4:sifra.HEADER_LEN2] == b"\x00" * 4


def test_kopie_po_vraceni_nastaveni_se_neopakuje(svc, flashka):
    """Obnova starší DB (stejný klíč) nesmí vést ke stejnému šifrovému textu jako dřív."""
    set_copy(logged_in(svc), flashka)
    with svc.db.session() as conn:
        saved = {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM settings")}
    path = svc.backup_if_due(force=True)
    first = (flashka / (path.name + ".sifr")).read_bytes()
    for k, v in saved.items():                     # „obnova“: settings jako před kopií
        svc.db.set_setting(k, v)
    (flashka / (path.name + ".sifr")).unlink()
    data = b"".join(sifra.encrypt_stream_key(path, bytes.fromhex(saved[backup.S_COPY_KEY])))
    assert data[sifra.HEADER_LEN2:] != first[sifra.HEADER_LEN2:]
    assert data[:sifra.HEADER_LEN2] != first[:sifra.HEADER_LEN2]


def test_v1_se_dal_otevre(tmp_path):
    src = _db_gz(tmp_path)
    data = b"".join(sifra.encrypt_stream(src, "tajneheslo"))
    assert data[len(sifra.MAGIC)] == sifra.VERSION
    assert _dec(data, "tajneheslo") == (None, src.read_bytes())


def test_v2_s_jinymi_parametry_nebo_poskozenou_soli_odmitnuto(tmp_path):
    src = _db_gz(tmp_path)
    data = bytearray(b"".join(sifra.encrypt_stream_key(src, sifra.derive_key_blob("tajneheslo"))))
    m = len(sifra.MAGIC)
    weak = bytearray(data)
    weak[m + 1:m + 5] = struct.pack(">I", 2 ** 10)                 # slabší scrypt n
    assert _dec(bytes(weak), "tajneheslo")[0] == sifra.ERROR
    salt = bytearray(data)
    salt[sifra.HEADER_LEN2 - 10] ^= 1                              # poškozená file_salt
    assert _dec(bytes(salt), "tajneheslo")[0] == sifra.ERROR
    prefix = bytearray(data)
    prefix[sifra.HEADER_LEN2 - 1] = 1                              # nenulový prefix nonce
    assert _dec(bytes(prefix), "tajneheslo")[0] == sifra.ERROR
    ver = bytearray(data)
    ver[m] = 3
    assert _dec(bytes(ver), "tajneheslo")[0] == sifra.ERROR


# ------------------------------------------------------------ systemd, reset hesla, odolnost kopie

INSTALL = (Path(__file__).resolve().parents[1] / "scripts" / "linux" / "install.sh").read_text(encoding="utf-8")


def test_unit_smi_zapisovat_jen_do_dat_a_na_flashku():
    unit = INSTALL.split('cat > "$UNIT_FILE" <<UNIT', 1)[1].split("\nUNIT\n", 1)[0]
    rw = [line for line in unit.splitlines() if line.startswith("ReadWritePaths")]
    assert rw == ["ReadWritePaths=$DATA_DIR", "ReadWritePaths=-$BACKUP_USB_DIR"]
    assert "BACKUP_USB_DIR=/media/hlidac-zaloha" in INSTALL
    assert 'install -d -o root -g root -m 0755 "$BACKUP_USB_DIR"' in INSTALL
    managed = INSTALL.split("MANAGED=(", 1)[1].split(")", 1)[0]
    assert '"$UNIT_FILE"' in managed
    assert not re.search(r"BACKUP_USB_DIR=\$DATA_DIR|BACKUP_USB_DIR=/var/lib/hlidac", INSTALL)


def test_nove_heslo_po_resetu_smaze_klic(svc, flashka):
    c = logged_in(svc)
    set_copy(c, flashka)
    assert svc.db.get_setting(backup.S_COPY_KEY)
    svc.db.set_setting("password_hash", "")                        # reset hesla
    c2 = TestClient(webapp.create_app(svc))
    c2.post("/setup", data={"password": "noveheslo123", "password2": "noveheslo123"})
    assert svc.db.get_setting("password_hash")
    assert not svc.db.get_setting(backup.S_COPY_KEY)
    assert "znovu s heslem" in svc.db.get_setting(backup.S_COPY_ERROR)
    svc.backup_if_due(force=True)
    assert files_in(flashka) == []


def test_plna_flashka_smaze_nejstarsi_a_zkusi_znovu(svc, flashka, monkeypatch):
    set_copy(logged_in(svc), flashka)
    svc.cfg.backup_keep = 5
    for _ in range(3):
        svc.backup_if_due(force=True)
    oldest = backup._copies(flashka)[-1].name
    real = backup._write_copy
    calls = []

    def full_once(src, out, blob):
        calls.append(out.name)
        if len(calls) == 1:
            raise OSError(errno.ENOSPC, "No space left on device")
        return real(src, out, blob)
    monkeypatch.setattr(backup, "_write_copy", full_once)
    path = svc.backup_if_due(force=True)
    after = files_in(flashka)
    assert len(calls) == 2 and path.name + ".sifr" in after
    assert oldest not in after and len(after) == 3                   # nejstarší smazána
    assert svc.db.get_setting(backup.S_COPY_ERROR) == ""


def test_plna_flashka_bez_starych_kopii_jen_chyba(svc, flashka, monkeypatch):
    set_copy(logged_in(svc), flashka)

    def full(src, out, blob):
        raise OSError(errno.ENOSPC, "No space left on device")
    monkeypatch.setattr(backup, "_write_copy", full)
    assert svc.backup_if_due(force=True)
    assert "OSError" in svc.db.get_setting(backup.S_COPY_ERROR)


def test_zbyly_tmp_se_uklidi_cizi_zustane(svc, flashka):
    set_copy(logged_in(svc), flashka)
    (flashka / "hlidac-2026-01-01-0300.db.gz.sifr.tmp").write_bytes(b"zbytek")
    (flashka / "dokument.tmp").write_bytes(b"cizi")
    (flashka / "hlidac-2026-01-01-0300.db.gz.sifr.tmp.bak").write_bytes(b"cizi")
    svc.backup_if_due(force=True)
    names = files_in(flashka)
    assert "hlidac-2026-01-01-0300.db.gz.sifr.tmp" not in names
    assert "dokument.tmp" in names and "hlidac-2026-01-01-0300.db.gz.sifr.tmp.bak" in names


def test_vyjimka_v_unlink_neshodi_zalohu(svc, flashka, monkeypatch):
    set_copy(logged_in(svc), flashka)
    real_unlink = Path.unlink

    def bad_unlink(self, *a, **k):
        if str(self).startswith(str(flashka)):
            raise OSError(errno.EIO, "I/O error")
        return real_unlink(self, *a, **k)
    monkeypatch.setattr(Path, "unlink", bad_unlink)
    (flashka / "hlidac-2026-01-01-0300.db.gz.sifr.tmp").write_bytes(b"zbytek")
    path = svc.backup_if_due(force=True)
    assert path and path.exists()
    assert path.name + ".sifr" in files_in(flashka)


def test_zalohovat_ted_kopiruje_ve_vlakne(svc, flashka, monkeypatch):
    import threading
    c = logged_in(svc)
    set_copy(c, flashka)
    gate, started = threading.Event(), threading.Event()
    real = backup.copy_after_backup

    def slow(*a, **k):
        started.set()
        gate.wait(5)                                                  # „zaseknutá flashka“
        return real(*a, **k)
    monkeypatch.setattr(backup, "copy_after_backup", slow)
    r = c.post("/settings/backup/now")
    assert r.status_code == 200 and "Záloha vytvořena" in r.text     # web neblokuje
    assert started.wait(5)
    c.post("/settings/backup/now")                                    # druhá kopie se nespustí
    assert "ještě běží" in svc.db.get_setting(backup.S_COPY_ERROR)
    gate.set()
    for _ in range(100):
        if svc._copy_lock.acquire(blocking=False):
            svc._copy_lock.release()
            break
        time.sleep(0.05)
    assert any(n.endswith(".sifr") for n in files_in(flashka))


def test_zmeskana_kopie_se_dozene(svc, flashka):
    with logged_in(svc) as c:
        set_copy(c, flashka)
    pryc = flashka.with_name(flashka.name + "-pryc")
    flashka.rename(pryc)                                   # cíl nedostupný (vypnuté PC)
    path = svc.backup_if_due(force=True)
    pryc.rename(flashka)
    svc.copy_missed_backup()
    copy = flashka / (path.name + ".sifr")
    assert copy.is_file()
    assert not svc.db.get_setting("backup_copy_error")
    stamp = copy.stat().st_mtime_ns
    svc.copy_missed_backup()                               # podruhé se nepřepisuje
    assert copy.stat().st_mtime_ns == stamp
