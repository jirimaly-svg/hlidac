"""Překategorizace domén po dávkách (posudek N6): dřív jedna dlouhá transakce přes všechny
domény držela zámek zápisu a zapisovač DNS dotazů po 30 s čekání zahodil celou dávku."""
import sqlite3
import threading
import time

import pytest
from fastapi.testclient import TestClient

from hlidac import lists
from hlidac.categorize import Match


@pytest.fixture()
def svc(tmp_path):
    (tmp_path / "hlidac.toml").write_text('[dns]\nport=53530\n', encoding="utf-8")
    from hlidac.__main__ import Services
    return Services(str(tmp_path))


def add_domains(svc, n, category="other"):
    with svc.db.session() as conn:
        conn.executemany("INSERT INTO domains(name, etld1, category, first_seen, last_seen) VALUES(?,?,?,1,1)",
                         [(f"d{i}.example.com", "example.com", category) for i in range(n)])


class SlowAds:
    """Každá doména je reklama; výpočet je pomalý (statisíce domén na pomalém PC)."""
    def __init__(self, delay=0.0, hook=None):
        self.delay, self.hook = delay, hook

    def categorize(self, name):
        if self.hook:
            self.hook(name)
        time.sleep(self.delay)
        return Match("ads", "test-list", None)


def test_writer_is_not_blocked_while_categories_are_computed(svc):
    add_domains(svc, 200)
    t = threading.Thread(target=lists.recategorize_all, args=(svc.db, SlowAds(delay=0.01)))
    t.start()
    time.sleep(0.5)                                   # přepočet běží (≈2 s)
    c = sqlite3.connect(svc.cfg.db_path, timeout=0.5)
    try:
        c.execute("INSERT INTO settings(key, value) VALUES('zapis-behem-prepoctu', '1')")
        c.commit()                                    # dřív: database is locked
    finally:
        c.close()
    t.join()
    with svc.db.session() as conn:
        assert conn.execute("SELECT COUNT(*) FROM domains WHERE category='ads'").fetchone()[0] == 200


def test_written_in_batches_and_only_changed_rows(svc, monkeypatch):
    add_domains(svc, 1200)
    with svc.db.session() as conn:
        conn.execute("UPDATE domains SET category='ads', category_source='test-list' WHERE name='d0.example.com'")
        conn.execute("CREATE TABLE upd(n INTEGER)")
        conn.execute("CREATE TRIGGER t AFTER UPDATE ON domains BEGIN INSERT INTO upd VALUES(1); END")
    sessions = []
    real = svc.db.session

    def counting():
        sessions.append(1)
        return real()
    monkeypatch.setattr(svc.db, "session", counting)
    assert lists.recategorize_all(svc.db, SlowAds()) == 1199
    assert len(sessions) == 1 + 3                    # čtení + 3 dávky po 500
    with real() as conn:
        assert conn.execute("SELECT COUNT(*) FROM upd").fetchone()[0] == 1199   # nezměněná doména se nepíše


def test_manual_category_set_during_recompute_is_kept(svc):
    add_domains(svc, 50)

    def hook(name):
        if name == "d10.example.com":                # uživatel mezitím ručně nastaví kategorii jiné domény
            c = sqlite3.connect(svc.cfg.db_path, timeout=2)
            c.execute("UPDATE domains SET category='work', category_source='manual' WHERE name='d40.example.com'")
            c.commit()
            c.close()
    lists.recategorize_all(svc.db, SlowAds(hook=hook))
    with svc.db.session() as conn:
        row = conn.execute("SELECT category, category_source FROM domains WHERE name='d40.example.com'").fetchone()
    assert (row["category"], row["category_source"]) == ("work", "manual")


def _client(svc):
    from hlidac.web import app as webapp
    c = TestClient(webapp.create_app(svc))
    c.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    with svc.db.session() as conn:
        sid = conn.execute("SELECT id FROM list_sources LIMIT 1").fetchone()[0]
    return webapp, c, sid


def _enabled(svc, sid):
    with svc.db.session() as conn:
        return conn.execute("SELECT enabled FROM list_sources WHERE id=?", (sid,)).fetchone()[0]


def test_toggle_runs_in_background_and_busy_toggle_changes_nothing(svc, monkeypatch):
    from hlidac.web import app as webapp, settings_routes
    calls, gate = [], threading.Event()

    def slow(db, categorizer):
        calls.append(1)
        gate.wait(5)
        return 0
    monkeypatch.setattr(settings_routes, "recategorize_all", slow)
    webapp, c, sid = _client(svc)
    before = _enabled(svc, sid)
    t0 = time.time()
    r1 = c.post(f"/settings/lists/{sid}/toggle", follow_redirects=False)
    assert r1.status_code == 303 and time.time() - t0 < 2           # webový požadavek nečeká
    assert _enabled(svc, sid) == 1 - before
    r2 = c.post(f"/settings/lists/{sid}/toggle", follow_redirects=False)   # během přepočtu
    r3 = c.post("/settings/lists/update", follow_redirects=False)
    assert "msg=" in r2.headers["location"] and "msg=" in r3.headers["location"]
    assert _enabled(svc, sid) == 1 - before                         # druhé přepnutí se neprovedlo potichu
    time.sleep(0.2)
    assert len(calls) == 1
    gate.set()
    end = time.time() + 5
    while time.time() < end and c.post(f"/settings/lists/{sid}/toggle", follow_redirects=False).headers[
            "location"] != "/blokovani#lists":          # do 1.20.0 "/settings"
        time.sleep(0.1)
    assert _enabled(svc, sid) == before                              # po doběhnutí jde přepnout znovu


def test_lock_released_when_thread_cannot_start(svc, monkeypatch):
    """Vlákno se nespustí (málo paměti): zámek se nesmí zaseknout až do restartu Hlídače."""
    from hlidac.web import app as webapp, settings_routes
    calls = []
    monkeypatch.setattr(settings_routes, "update_source", lambda db, sid: (calls.append(sid), (0, None))[1])
    monkeypatch.setattr(settings_routes, "recategorize_all", lambda db, cat: 0)
    c = TestClient(webapp.create_app(svc), raise_server_exceptions=False)
    c.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    real_start, failed = threading.Thread.start, []

    def failing_start(self):
        # selhat jen vlákno úlohy se seznamy: na Pythonu 3.11/3.12 si TestClient (anyio) startuje
        # vlastní pracovní vlákno dřív a „první start“ by trefil to (padalo na CI)
        if not failed and getattr(getattr(self, "_target", None), "__name__", "") == "_run_list_update":
            failed.append(1)
            raise RuntimeError("can't start new thread")
        return real_start(self)
    monkeypatch.setattr(threading.Thread, "start", failing_start)
    assert c.post("/settings/lists/update", follow_redirects=False).status_code == 500
    r = c.post("/settings/lists/update", follow_redirects=False)
    assert r.headers["location"] == "/blokovani#lists"                # zámek je volný, úloha běží
    end = time.time() + 5
    while time.time() < end and not calls:
        time.sleep(0.05)
    assert calls


def test_startup_survives_failed_recategorize(tmp_path, monkeypatch):
    (tmp_path / "hlidac.toml").write_text('[dns]\nport=53530\n', encoding="utf-8")
    from hlidac import __main__ as main_mod
    monkeypatch.setattr(main_mod, "recategorize_all", lambda db, c: (_ for _ in ()).throw(sqlite3.OperationalError("database is locked")))
    svc = main_mod.Services(str(tmp_path))
    assert svc.storage_ok
    assert svc.db.get_setting("categorizer_version") in (None, "")   # při dalším startu se zopakuje


def test_failure_in_second_batch_keeps_data_and_next_run_finishes(svc, monkeypatch):
    add_domains(svc, 1200)
    with svc.db.session() as conn:
        conn.execute("UPDATE domains SET category='work', category_source='manual' WHERE name='d700.example.com'")
    real, n = svc.db.session, []

    class Boom:
        def __enter__(self):
            raise sqlite3.OperationalError("database is locked")

        def __exit__(self, *a):
            return False

    def flaky():
        n.append(1)
        return Boom() if len(n) == 3 else real()     # čtení, 1. dávka OK, 2. dávka selže
    monkeypatch.setattr(svc.db, "session", flaky)
    with pytest.raises(sqlite3.OperationalError):
        lists.recategorize_all(svc.db, SlowAds())
    monkeypatch.setattr(svc.db, "session", real)
    with real() as conn:
        assert 0 < conn.execute("SELECT COUNT(*) FROM domains WHERE category='ads'").fetchone()[0] < 1199
    lists.recategorize_all(svc.db, SlowAds())
    with real() as conn:
        assert conn.execute("SELECT COUNT(*) FROM domains WHERE category='ads'").fetchone()[0] == 1199
        assert conn.execute("SELECT category FROM domains WHERE name='d700.example.com'").fetchone()[0] == "work"
