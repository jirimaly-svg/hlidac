"""Dlouhodobé souhrny DNS (posudek S6): dřív se stats_hourly nikde neplnila a po 30 dnech
zmizela veškerá historie. Bez ní nejde poznat „normál“ zařízení ani trendy (fáze 4)."""
import pytest
from fastapi.testclient import TestClient

from hlidac import queries, store

H = 3600
T0 = 1_700_000_000 // H * H          # začátek nějaké hodiny


@pytest.fixture()
def svc(tmp_path):
    (tmp_path / "hlidac.toml").write_text('[dns]\nport=53530\n', encoding="utf-8")
    from hlidac.__main__ import Services
    return Services(str(tmp_path))


def add_queries(svc, items):
    """items: [(ts, device_id, doména, kategorie)]"""
    with svc.db.session() as conn:
        for dev in {i[1] for i in items}:
            conn.execute("INSERT OR IGNORE INTO devices(id, key, first_seen, last_seen) VALUES(?,?,0,0)",
                         (dev, f"aa:bb:cc:00:00:{dev:02x}"))
        for ts, dev, name, cat in items:
            etld1 = ".".join(name.split(".")[-2:])
            conn.execute("INSERT OR IGNORE INTO domains(name, etld1, category, first_seen, last_seen) "
                         "VALUES(?,?,?,?,?)", (name, etld1, cat, ts, ts))
            dom = conn.execute("SELECT id FROM domains WHERE name=?", (name,)).fetchone()[0]
            conn.execute("INSERT INTO dns_queries(ts, device_id, client_ip, domain_id, qtype) VALUES(?,?,?,?,?)",
                         (ts, dev, "192.168.1.9", dom, "A"))


def test_hours_are_aggregated_once(svc):
    add_queries(svc, [(T0 + 10, 1, "www.seznam.cz", "news"), (T0 + 20, 1, "img.seznam.cz", "news"),
                      (T0 + 30, 1, "ads.example.com", "ads"), (T0 + H + 5, 2, "www.seznam.cz", "news"),
                      (T0 + 2 * H + 5, 1, "www.seznam.cz", "news")])              # rozběhnutá hodina
    assert store.aggregate_stats(svc.db, T0 + 2 * H + 600) == 2
    assert store.aggregate_stats(svc.db, T0 + 2 * H + 900) == 0                     # podruhé nic
    with svc.db.session() as conn:
        hourly = {(r[0], r[1], r[2]): r[3] for r in conn.execute("SELECT * FROM stats_hourly")}
        daily = {(r["device_id"], r["etld1"]): r["queries"] for r in conn.execute("SELECT * FROM stats_domains_daily")}
    assert hourly == {(T0, 1, "news"): 2, (T0, 1, "ads"): 1, (T0 + H, 2, "news"): 1}
    assert daily == {(1, "seznam.cz"): 2, (1, "example.com"): 1, (2, "seznam.cz"): 1}
    store.aggregate_stats(svc.db, T0 + 3 * H + 600)                                 # další hodina se přičte
    with svc.db.session() as conn:
        n = sum(r[0] for r in conn.execute("SELECT queries FROM stats_domains_daily WHERE device_id=1 AND etld1='seznam.cz'"))
    assert n == 3


def test_retention_keeps_history_after_raw_queries_are_gone(svc, monkeypatch):
    now = T0 + 40 * 86400
    monkeypatch.setattr(store, "now", lambda: now)
    add_queries(svc, [(T0 + 10, 1, "www.seznam.cz", "news"), (now - 7200, 1, "www.seznam.cz", "news")])
    store.apply_retention(svc.db, 30)
    with svc.db.session() as conn:
        assert conn.execute("SELECT COUNT(*) FROM dns_queries").fetchone()[0] == 1      # starý dotaz smazán
        assert conn.execute("SELECT SUM(queries) FROM stats_hourly").fetchone()[0] == 2  # ale v souhrnu je


def test_raw_queries_not_deleted_when_aggregation_fails(svc, monkeypatch):
    now = T0 + 40 * 86400
    monkeypatch.setattr(store, "now", lambda: now)
    add_queries(svc, [(T0 + 10, 1, "www.seznam.cz", "news")])
    monkeypatch.setattr(store, "aggregate_stats", lambda db, ts=None: (_ for _ in ()).throw(RuntimeError("x")))
    store.apply_retention(svc.db, 30)
    with svc.db.session() as conn:
        assert conn.execute("SELECT COUNT(*) FROM dns_queries").fetchone()[0] == 1      # bez souhrnu nemazat


def test_history_queries_and_api(svc):
    import time
    t = (int(time.time()) - 2 * 86400) // H * H
    add_queries(svc, [(t + 1, 1, "www.seznam.cz", "news"), (t + 2, 1, "t.tracker.example", "tracking"),
                      (t + 3, 2, "www.seznam.cz", "news")])
    store.aggregate_stats(svc.db)
    with svc.db.session() as conn:
        days = queries.history_daily(conn, 7)
        top = queries.history_top_domains(conn, 7, device_id=1)
    assert sum(d["queries"] for d in days) == 3 and {d["category"] for d in days} == {"news", "tracking"}
    assert [x["etld1"] for x in top] == ["seznam.cz", "tracker.example"] or len(top) == 2
    from hlidac.web.app import create_app
    c = TestClient(create_app(svc))
    assert c.get("/api/history/daily", follow_redirects=False).status_code in (401, 303, 307)  # jen přihlášený
    c.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    assert sum(d["queries"] for d in c.get("/api/history/daily?days=7").json()) == 3
    assert len(c.get("/api/history/domains?days=7&device_id=1").json()) == 2


def test_backfill_in_short_chunks(svc, monkeypatch):
    """První běh po aktualizaci (30 dní dotazů) nesmí držet zámek databáze v jedné dlouhé transakci."""
    add_queries(svc, [(T0 + i * H + 1, 1, "www.seznam.cz", "news") for i in range(48)])
    calls = []
    real = store._aggregate_range
    monkeypatch.setattr(store, "_aggregate_range", lambda conn, a, b: (calls.append((a, b)), real(conn, a, b)))
    assert store.aggregate_stats(svc.db, T0 + 48 * H + 600) == 48
    assert len(calls) == 8 and all(b - a <= store.STATS_CHUNK for a, b in calls)
    with svc.db.session() as conn:
        assert conn.execute("SELECT SUM(queries) FROM stats_hourly").fetchone()[0] == 48
