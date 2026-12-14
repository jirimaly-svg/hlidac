"""Zálohy databáze: vytvoření, promazávání, stažení, obnova (i přes web) a ochrana proti vadným souborům."""
import gzip
import io
import sqlite3
import time

import pytest
from fastapi.testclient import TestClient

from hlidac import backup
from hlidac.__main__ import Services
from hlidac.web import app as webapp

PW = {"password": "tajneheslo", "password2": "tajneheslo"}


@pytest.fixture
def svc(tmp_path, monkeypatch):
    monkeypatch.delenv("INVOCATION_ID", raising=False)
    return Services(str(tmp_path))


def logged_in(svc):
    c = TestClient(webapp.create_app(svc))
    c.post("/setup", data=PW)
    return c


def test_backup_is_consistent_copy(svc):
    svc.db.set_setting("znacka", "puvodni")
    path = svc.backup_if_due(force=True)
    assert path and path.name.endswith(".db.gz")
    raw = gzip.decompress(path.read_bytes())
    restored = svc.cfg.home / "kontrola.db"
    restored.write_bytes(raw)
    conn = sqlite3.connect(restored)
    assert conn.execute("SELECT value FROM settings WHERE key='znacka'").fetchone()[0] == "puvodni"
    conn.close()
    assert svc.db.get_setting("backup_last")


def test_daily_schedule_and_prune(svc):
    svc.db.set_setting("backup_last", str(int(time.time())))
    assert svc.backup_if_due() is None                      # dnes už zálohováno
    svc.db.set_setting("backup_last", str(int(time.time()) - 86400))
    assert svc.backup_if_due() is not None
    for _ in range(10):
        backup.make_backup(svc.cfg.db_path, svc.cfg.home, keep=3)
    assert len(backup.list_backups(svc.cfg.home)) == 3


def test_backup_path_rejects_traversal(svc):
    assert backup.backup_path(svc.cfg.home, "../hlidac.db") is None
    assert backup.backup_path(svc.cfg.home, "hlidac.toml") is None


def test_restore_roundtrip(tmp_path, monkeypatch):
    monkeypatch.delenv("INVOCATION_ID", raising=False)
    s = Services(str(tmp_path))
    s.db.set_setting("znacka", "ze-zalohy")
    data = s.backup_if_due(force=True).read_bytes()
    s.db.set_setting("znacka", "novejsi")

    assert backup.stage_restore(io.BytesIO(data), s.cfg.home) is None
    assert backup.has_pending(s.cfg.home)
    s2 = Services(str(tmp_path))                            # "restart"
    assert s2.restored
    assert s2.db.get_setting("znacka") == "ze-zalohy"
    assert not backup.has_pending(s2.cfg.home)
    before = [b for b in backup.list_backups(s2.cfg.home) if b["before_restore"]]
    assert len(before) == 1                                 # původní stav jde vrátit


@pytest.mark.parametrize("payload, hint", [
    (b"tohle neni databaze", "není databáze"),
    (gzip.compress(b"x" * 100), "není databáze"),
    (b"\x1f\x8b\x08\x00poskozene", "poškozený"),
])
def test_restore_rejects_bad_files(svc, payload, hint):
    err = backup.stage_restore(io.BytesIO(payload), svc.cfg.home)
    assert err and hint in err
    assert not backup.has_pending(svc.cfg.home)


def test_restore_rejects_foreign_and_newer_db(svc, tmp_path):
    foreign = tmp_path / "cizi.db"
    sqlite3.connect(foreign).execute("CREATE TABLE x(a)").connection.commit()
    assert "ne Hlídače" in backup.stage_restore(open(foreign, "rb"), svc.cfg.home)
    path = svc.backup_if_due(force=True)
    newer = tmp_path / "novejsi.db"
    newer.write_bytes(gzip.decompress(path.read_bytes()))
    c = sqlite3.connect(newer)
    c.execute("PRAGMA user_version=999")
    c.commit()
    c.close()
    assert "novější verze" in backup.stage_restore(open(newer, "rb"), svc.cfg.home)


def test_web_backup_download_and_restore(svc):
    c = logged_in(svc)
    r = c.post("/settings/backup/now")
    assert "Záloha vytvořena" in r.text
    name = backup.list_backups(svc.cfg.home)[0]["name"]
    assert name in r.text
    dl = c.post("/settings/backup/download", data={"name": name, "password": PW["password"]})
    assert dl.status_code == 200 and dl.content.startswith(b"HLIDAC-ZALOHA\x00")   # šifrovaná (sifra.py)
    assert c.post("/settings/backup/download", data={"name": "../hlidac.db", "password": PW["password"]}).status_code == 404
    # bez hesla (nebo se špatným) se záloha nestáhne ani přihlášenému (obsahuje hesla a tokeny)
    for pw in ("", "spatne-heslo"):
        r = c.post("/settings/backup/download", data={"name": name, "password": pw})
        assert not r.content.startswith(b"HLIDAC-ZALOHA") and "zadej heslo" in r.text
    assert c.get(f"/settings/backup/download/{name}").status_code in (404, 405)

    r = c.post("/settings/backup/restore", files={"file": (name, dl.content, "application/gzip")},
               data={"gui_password": PW["password"]})
    assert "příštím spuštění" in r.text and "Obnova čeká na restart" in r.text
    r = c.post("/settings/backup/cancel-restore")
    assert not backup.has_pending(svc.cfg.home)

    r = c.post("/settings/backup/restore", files={"file": ("x.db.gz", b"nesmysl", "application/gzip")},
               data={"gui_password": PW["password"]})
    assert "Obnova nepřipravena" in r.text


def test_backup_requires_login(svc):
    svc.backup_if_due(force=True)
    name = backup.list_backups(svc.cfg.home)[0]["name"]
    c = TestClient(webapp.create_app(svc), follow_redirects=False)
    c.post("/setup", data=PW)
    anon = TestClient(webapp.create_app(svc), follow_redirects=False)
    r = anon.post("/settings/backup/download", data={"name": name, "password": PW["password"]})
    assert r.status_code == 303 and r.headers["location"] in ("/login", "/setup")


def test_running_as_service_needs_hlidac_cgroup(monkeypatch, tmp_path):
    """INVOCATION_ID má každá služba systemd (i runner CI) - restartovat se smí jen hlidac.service."""
    import builtins
    import io
    from hlidac.web import app as webapp
    assert not webapp.running_as_service()                     # bez INVOCATION_ID
    monkeypatch.setenv("INVOCATION_ID", "abc")
    real_open = builtins.open

    def fake_open(path, *a, **k):
        if path == "/proc/self/cgroup":
            return io.StringIO(fake_open.cgroup)
        return real_open(path, *a, **k)
    monkeypatch.setattr(builtins, "open", fake_open)
    fake_open.cgroup = "0::/system.slice/actions.runner.service\n"
    assert not webapp.running_as_service()
    fake_open.cgroup = "0::/system.slice/hlidac.service\n"
    assert webapp.running_as_service()


def test_zalohy_pred_aktualizaci_jsou_videt_a_mazou_se(svc):
    """install.sh dělá před každou aktualizací zálohu s keep=10**6 a prefixem pred-aktualizaci.
    Dřív je správa záloh neznala: nebyly v GUI a nikdy se nemazaly (posudek 6. 12. 2026)."""
    home, dbp = svc.cfg.home, svc.cfg.db_path
    made = [backup.make_backup(dbp, home, keep=10**6, prefix="pred-aktualizaci").name for _ in range(5)]
    for _ in range(3):
        backup.make_backup(dbp, home, keep=7)
    lst = backup.list_backups(home)
    upd = [b["name"] for b in lst if b["before_update"]]
    assert len(upd) == backup.KEEP_BEFORE_UPDATE and made[-1] in upd       # nejnovější zůstává
    assert len([b for b in lst if b["kind"] == "hlidac"]) == 3               # pravidelné nedotčené
    assert backup.backup_path(home, made[-1]) is not None                    # jde stáhnout / obnovit
    backup.make_backup(dbp, home, keep=1)
    assert len([b for b in backup.list_backups(home) if b["kind"] == "hlidac"]) == 1
    assert len([b for b in backup.list_backups(home) if b["before_update"]]) == backup.KEEP_BEFORE_UPDATE


def test_backup_finishes_while_dns_queries_keep_writing(tmp_path):
    """Záloha po kouscích se při každém cizím zápisu vracela na začátek a na pomalém úložišti
    nedoběhla nikdy (6. 12. 2026). Teď se kopíruje najednou a souběžné zápisy nečekají."""
    import sqlite3
    import threading
    import time
    from hlidac import backup
    db = tmp_path / "hlidac.db"
    c = sqlite3.connect(str(db))
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("CREATE TABLE t(x)")
    c.executemany("INSERT INTO t VALUES(?)", [(b"x" * 2000,)] * 20000)    # ~40 MB
    c.commit()
    c.close()
    stop, commits, slowest = threading.Event(), [0], [0.0]

    def writer():
        w = sqlite3.connect(str(db), timeout=30)
        while not stop.is_set():
            t0 = time.monotonic()
            w.execute("INSERT INTO t VALUES(1)")
            w.commit()
            slowest[0] = max(slowest[0], time.monotonic() - t0)
            commits[0] += 1
            time.sleep(0.005)
        w.close()
    th = threading.Thread(target=writer)
    th.start()
    try:
        time.sleep(0.1)
        dest = backup.make_backup(db, tmp_path)
    finally:
        stop.set()
        th.join()
    assert dest.exists() and commits[0] > 5
    assert slowest[0] < 1.0                     # záloha zápis neblokovala
    import gzip
    raw = tmp_path / "obnova.db"
    raw.write_bytes(gzip.decompress(dest.read_bytes()))
    r = sqlite3.connect(str(raw))
    assert r.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert r.execute("SELECT COUNT(*) FROM t").fetchone()[0] >= 20000
    r.close()
