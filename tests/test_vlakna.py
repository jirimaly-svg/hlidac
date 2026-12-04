"""Vlákna na pozadí (LTE, upozornění, údržba) nesmí natrvalo spadnout na jedné chybě databáze."""
import sqlite3
import threading

from hlidac import lte as lte_mod
from hlidac.__main__ import Services


class _Ticks:
    """Náhrada Event.wait: prvních ``n`` čekání vrátí hned False, pak smyčku ukončí."""

    def __init__(self, n):
        self.n = n
        self.calls = 0

    def wait(self, timeout=None):
        self.calls += 1
        return self.calls > self.n

    def is_set(self):
        return self.calls > self.n

    def set(self):
        pass

    def clear(self):
        pass


def test_lte_loop_survives_locked_database(tmp_path, monkeypatch):
    svc = Services(str(tmp_path))
    mon = svc.lte
    real = lte_mod.load_settings
    calls = {"n": 0}

    def flaky(db):
        calls["n"] += 1
        if calls["n"] == 1:
            raise sqlite3.OperationalError("database is locked")
        return real(db)

    monkeypatch.setattr(lte_mod, "load_settings", flaky)
    ticks = _Ticks(3)
    mon._stop = ticks
    mon._wake = ticks
    mon._run()                      # nesmí vyhodit výjimku
    assert calls["n"] >= 2          # po chybě se načítání zopakovalo


def test_notify_loop_survives_weekly_failure(tmp_path, monkeypatch):
    svc = Services(str(tmp_path))
    notifier = svc.notifier
    calls = {"n": 0}

    def broken(*a, **k):
        calls["n"] += 1
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(notifier, "weekly", broken)
    notifier._stop = _Ticks(2)
    notifier._run()                 # nesmí vyhodit výjimku
    assert calls["n"] == 2          # smyčka běžela dál i po první chybě


def test_maintenance_survives_backup_check_failure(tmp_path, monkeypatch):
    svc = Services(str(tmp_path))
    calls = {"n": 0}

    def broken(*a, **k):
        calls["n"] += 1
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(svc, "backup_if_due", broken)
    monkeypatch.setattr("hlidac.weather.hourly_update", lambda db: None)
    monkeypatch.setattr("hlidac.update.daily_check", lambda db: None)
    monkeypatch.setattr("hlidac.fwcheck.daily_check", lambda db: None)
    svc._stop = _Ticks(2)
    svc._maintenance()
    assert calls["n"] == 2


def test_crashed_thread_is_logged_and_alerted(tmp_path, caplog):
    svc = Services(str(tmp_path))
    old = threading.excepthook
    threading.excepthook = svc._thread_crashed
    try:
        def boom():
            raise RuntimeError("testovací pád")
        t = threading.Thread(target=boom, name="lte")
        t.start()
        t.join()
    finally:
        threading.excepthook = old
    assert any("Vlákno lte spadlo" in r.getMessage() for r in caplog.records)
    with svc.db.session() as conn:
        rows = conn.execute("SELECT severity, title FROM alerts WHERE type='health'").fetchall()
    assert any(r[0] == "high" and "lte" in r[1] for r in rows)


def _crash_in_thread(svc, exc):
    old = threading.excepthook
    threading.excepthook = svc._thread_crashed
    try:
        def boom():
            raise exc
        t = threading.Thread(target=boom, name="notify")
        t.start()
        t.join()
    finally:
        threading.excepthook = old


def test_crash_alert_does_not_contain_exception_text(tmp_path):
    """Upozornění jde do mobilu (ntfy je veřejný server) - text výjimky může nést token."""
    svc = Services(str(tmp_path))
    _crash_in_thread(svc, RuntimeError("https://api.telegram.org/bot123:SECRET/sendMessage"))
    with svc.db.session() as conn:
        details = [r[0] or "" for r in conn.execute("SELECT detail FROM alerts WHERE type='health'")]
    assert details and all("SECRET" not in d for d in details)
    assert any("RuntimeError" in d for d in details)


def test_system_exit_in_thread_creates_no_alert(tmp_path):
    svc = Services(str(tmp_path))
    _crash_in_thread(svc, SystemExit(0))
    with svc.db.session() as conn:
        assert conn.execute("SELECT COUNT(*) FROM alerts WHERE type='health' AND severity='high'").fetchone()[0] == 0


def test_excepthook_restored_after_stop(tmp_path, monkeypatch):
    svc = Services(str(tmp_path))
    for part in (svc.health, svc.recorder, svc.dns, svc.discovery, svc.lte, svc.notifier):
        monkeypatch.setattr(part, "start", lambda *a, **k: None)
        monkeypatch.setattr(part, "stop", lambda *a, **k: None)
    monkeypatch.setattr(threading.Thread, "start", lambda self: None)   # údržbové vlákno
    before = threading.excepthook
    svc.start()
    assert threading.excepthook == svc._thread_crashed
    svc.stop()
    assert threading.excepthook is before
