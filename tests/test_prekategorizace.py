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


def test_toggle_runs_in_background_once(svc, monkeypatch):
    from hlidac.web import app as webapp
    calls, gate = [], threading.Event()

    def slow(db, categorizer):
        calls.append(1)
        gate.wait(5)
        return 0
    monkeypatch.setattr(webapp, "recategorize_all", slow)
    c = TestClient(webapp.create_app(svc))
    c.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    with svc.db.session() as conn:
        sid = conn.execute("SELECT id FROM list_sources LIMIT 1").fetchone()[0]
    t0 = time.time()
    r1 = c.post(f"/settings/lists/{sid}/toggle", follow_redirects=False)
    r2 = c.post(f"/settings/lists/{sid}/toggle", follow_redirects=False)
    r3 = c.post("/settings/lists/update", follow_redirects=False)
    assert time.time() - t0 < 2 and {r1.status_code, r2.status_code, r3.status_code} == {303}
    time.sleep(0.2)
    assert len(calls) == 1                           # druhý přepočet / aktualizace neběží souběžně
    gate.set()
