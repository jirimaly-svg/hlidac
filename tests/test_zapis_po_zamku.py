"""Zamčená databáze nezahodí dávku DNS dotazů: zápisové vlákno počká / zkusí znovu
(test_dns_odolnost::test_locked_database_still_forwards občas selhával, 6. 12. 2026)."""
import sqlite3
import threading
import time

from hlidac.categorize import Categorizer
from hlidac.config import Config
from hlidac.db import Database
from hlidac.store import QueryEvent, Recorder


def _rec(tmp_path):
    db = Database(tmp_path / "hlidac.db")
    db.init()
    return db, Recorder(db, Config(home=tmp_path), Categorizer())


def _batch(n=5):
    return [QueryEvent(ts=1_780_000_000 + i, client_ip="192.168.1.50", qname=f"zamek{i}.cz.",
                       qtype="A", rcode="NOERROR", latency_ms=5) for i in range(n)]


def _count(db):
    with db.session() as c:
        return c.execute("SELECT COUNT(*) FROM dns_queries").fetchone()[0]


def test_batch_waits_for_lock_held_by_other_writer(tmp_path):
    """Jiný zapisovatel drží zámek 2 s (s předchozím čtením): dávka se po uvolnění zapíše celá."""
    db, rec = _rec(tmp_path)
    blocker = sqlite3.connect(str(tmp_path / "hlidac.db"), isolation_level=None, check_same_thread=False)
    blocker.execute("BEGIN IMMEDIATE")
    blocker.execute("INSERT INTO settings(key, value) VALUES('x', '1')")
    threading.Timer(2.0, blocker.commit).start()
    t0 = time.monotonic()
    rec._write(_batch())
    blocker.close()
    assert time.monotonic() - t0 >= 1.5
    assert _count(db) == 5 and rec.processed == 5 and rec.failed == 0


def test_locked_batch_is_retried(tmp_path, monkeypatch):
    db, rec = _rec(tmp_path)
    monkeypatch.setattr(Recorder, "RETRY_DELAYS", (0.01, 0.01, 0.01))
    orig, calls = rec.process, []

    def flaky(batch):
        calls.append(1)
        if len(calls) < 3:
            raise sqlite3.OperationalError("database is locked")
        orig(batch)
    monkeypatch.setattr(rec, "process", flaky)
    rec._write(_batch())
    assert len(calls) == 3 and _count(db) == 5 and rec.processed == 5 and rec.failed == 0


def test_persistent_lock_gives_up_after_retries(tmp_path, monkeypatch):
    db, rec = _rec(tmp_path)
    monkeypatch.setattr(Recorder, "RETRY_DELAYS", (0.01, 0.01))
    calls = []

    def locked(batch):
        calls.append(1)
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(rec, "process", locked)
    rec._write(_batch())
    assert len(calls) == 3 and rec.failed == 5


def test_no_retry_for_other_errors_or_emergency_mode(tmp_path, monkeypatch):
    db, rec = _rec(tmp_path)
    calls = []

    def boom(batch):
        calls.append(1)
        raise RuntimeError("chyba kódu")
    monkeypatch.setattr(rec, "process", boom)
    rec._write(_batch())
    assert len(calls) == 1 and rec.failed == 5
    calls.clear()
    rec.discard = True                       # nouzový režim: neopakovat

    def locked(batch):
        calls.append(1)
        raise sqlite3.OperationalError("unable to open database file")
    monkeypatch.setattr(rec, "process", locked)
    rec._write(_batch())
    assert len(calls) == 1


def test_retried_batch_counts_once(tmp_path, monkeypatch):
    """Dávka přerušená uprostřed (rollback) a zopakovaná se do processed nepočítá dvakrát."""
    db, rec = _rec(tmp_path)
    monkeypatch.setattr(Recorder, "RETRY_DELAYS", (0.01,))
    orig, state = rec._record, {"n": 0}

    def once_locked(conn, device_id, ev):
        state["n"] += 1
        if state["n"] == 3:
            raise sqlite3.OperationalError("database is locked")
        return orig(conn, device_id, ev)
    monkeypatch.setattr(rec, "_record", once_locked)
    rec._write(_batch())
    assert _count(db) == 5 and rec.processed == 5


def test_non_lock_error_is_not_retried(tmp_path, monkeypatch):
    db, rec = _rec(tmp_path)
    calls = []

    def io_error(batch):
        calls.append(1)
        raise sqlite3.OperationalError("disk I/O error")
    monkeypatch.setattr(rec, "process", io_error)
    t0 = time.monotonic()
    rec._write(_batch())
    assert len(calls) == 1 and time.monotonic() - t0 < 0.5 and rec.failed == 5


def test_disk_full_on_one_event_skips_only_that_event(tmp_path, monkeypatch):
    db, rec = _rec(tmp_path)
    orig = rec._record

    def full(conn, device_id, ev):
        if ev.qname == "zamek2.cz.":
            raise sqlite3.OperationalError("database or disk is full")
        return orig(conn, device_id, ev)
    monkeypatch.setattr(rec, "_record", full)
    rec._write(_batch())
    assert _count(db) == 4 and rec.processed == 4 and rec.failed == 1


def test_stop_interrupts_waiting_between_retries(tmp_path, monkeypatch):
    db, rec = _rec(tmp_path)
    monkeypatch.setattr(Recorder, "RETRY_DELAYS", (30.0,))

    def locked(batch):
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(rec, "process", locked)
    threading.Timer(0.3, rec._stop.set).start()
    t0 = time.monotonic()
    rec._write(_batch())
    assert time.monotonic() - t0 < 2 and rec.failed == 5


def test_skipped_event_counted_once_when_batch_retried(tmp_path, monkeypatch):
    db, rec = _rec(tmp_path)
    monkeypatch.setattr(Recorder, "RETRY_DELAYS", (0.01,))
    orig, state = rec._record, {"n": 0}

    def flaky(conn, device_id, ev):
        state["n"] += 1
        if ev.qname == "zamek0.cz.":
            raise ValueError("vadná událost")
        if state["n"] == 4:
            raise sqlite3.OperationalError("database is locked")
        return orig(conn, device_id, ev)
    monkeypatch.setattr(rec, "_record", flaky)
    rec._write(_batch())
    assert _count(db) == 4 and rec.processed == 4 and rec.failed == 1


def test_lock_longer_than_busy_timeout_is_retried(tmp_path, monkeypatch):
    """Zámek delší než busy timeout spojení: BEGIN IMMEDIATE selže, _write zkusí znovu a zapíše."""
    from hlidac import db as dbmod
    db, rec = _rec(tmp_path)
    monkeypatch.setattr(Recorder, "RETRY_DELAYS", (0.3, 0.3, 0.3, 0.3, 0.3))
    orig_connect = dbmod.Database.connect

    def short(self):
        conn = orig_connect(self)
        conn.execute("PRAGMA busy_timeout=200")
        return conn
    monkeypatch.setattr(dbmod.Database, "connect", short)
    blocker = sqlite3.connect(str(tmp_path / "hlidac.db"), isolation_level=None, check_same_thread=False)
    blocker.execute("BEGIN IMMEDIATE")
    threading.Timer(0.8, blocker.rollback).start()
    rec._write(_batch())
    blocker.close()
    assert _count(db) == 5 and rec.failed == 0
