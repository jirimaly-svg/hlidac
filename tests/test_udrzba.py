"""Úklid růstu databáze (posudek S7) a DNS při zapnuté VPN (posudek S9)."""
import pytest

from hlidac import netutil, store
from hlidac.db import Database

DAY = 86400
NOW = 1_800_000_000


@pytest.fixture()
def svc(tmp_path):
    (tmp_path / "hlidac.toml").write_text('[dns]\nport=53530\n', encoding="utf-8")
    from hlidac.__main__ import Services
    return Services(str(tmp_path))


def test_prune_old_domains_alerts_devices(svc):
    old, recent = NOW - 120 * DAY, NOW - 10 * DAY
    with svc.db.session() as conn:
        for name, seen, src in [("stara-nahodna.cdn.example", old, None), ("rucni.example", old, "manual"),
                                ("cerstva.example", recent, None), ("s-dotazem.example", old, None)]:
            conn.execute("INSERT INTO domains(name, etld1, category, category_source, first_seen, last_seen) "
                         "VALUES(?,?,?,?,?,?)", (name, name, "other", src, old, seen))
        conn.execute("INSERT INTO devices(id, key, first_seen, last_seen, known) VALUES(1,'aa:00',?,?,0)", (old, old))
        conn.execute("INSERT INTO devices(id, key, name, first_seen, last_seen, known) VALUES(2,'aa:01','Tablet',?,?,0)", (old, old))
        conn.execute("INSERT INTO devices(id, key, first_seen, last_seen, known) VALUES(3,'aa:02',?,?,1)", (old, old))
        conn.execute("INSERT INTO devices(id, key, first_seen, last_seen, known) VALUES(4,'aa:03',?,?,0)", (old, recent))
        dom = conn.execute("SELECT id FROM domains WHERE name='s-dotazem.example'").fetchone()[0]
        conn.execute("INSERT INTO dns_queries(ts, device_id, client_ip, domain_id, qtype) VALUES(?,4,'1.1.1.1',?,'A')",
                     (recent, dom))
        conn.execute("INSERT INTO alerts(ts, type, severity, title, acknowledged) VALUES(?, 'x', 'info', 'stare', 0)", (old,))
        conn.execute("INSERT INTO alerts(ts, type, severity, title, acknowledged) VALUES(?, 'x', 'info', 'nove', 0)", (recent,))
    out = store.prune_old(svc.db, NOW)
    assert out == {"domains": 1, "alerts": 1, "devices": 1}
    with svc.db.session() as conn:
        names = {r[0] for r in conn.execute("SELECT name FROM domains")}
        assert names == {"rucni.example", "cerstva.example", "s-dotazem.example"}
        assert {r[0] for r in conn.execute("SELECT id FROM devices")} == {2, 3, 4}
        assert [r[0] for r in conn.execute("SELECT title FROM alerts")] == ["nove"]


def test_prune_in_batches(svc, monkeypatch):
    monkeypatch.setattr(store, "PRUNE_BATCH", 100)
    with svc.db.session() as conn:
        conn.executemany("INSERT INTO domains(name, etld1, category, first_seen, last_seen) VALUES(?,?,?,?,?)",
                         [(f"d{i}.example", "example", "other", 1, 1) for i in range(350)])
    assert store.prune_old(svc.db, NOW)["domains"] == 350


def test_new_database_uses_incremental_vacuum(tmp_path):
    db = Database(tmp_path / "hlidac.db")
    db.init()
    with db.session() as conn:
        assert conn.execute("PRAGMA auto_vacuum").fetchone()[0] == 2
        conn.executemany("INSERT INTO domains(name, etld1, category, first_seen, last_seen) VALUES(?,?,?,?,?)",
                         [(f"d{i}.example" + "x" * 200, "example", "other", 1, 1) for i in range(3000)])
    with db.session() as conn:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    size_full = (tmp_path / "hlidac.db").stat().st_size
    store.prune_old(db, NOW)
    with db.session() as conn:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        assert conn.execute("PRAGMA freelist_count").fetchone()[0] < 50
    assert (tmp_path / "hlidac.db").stat().st_size < size_full


def test_retention_runs_prune(svc, monkeypatch):
    called = []
    monkeypatch.setattr(store, "prune_old", lambda db, ts=None: called.append(1) or {"domains": 0, "alerts": 0, "devices": 0})
    store.apply_retention(svc.db, 30)
    assert called


# ------------------------------------------------------------------ VPN

@pytest.mark.parametrize("default,ifaces,expected", [
    ("192.168.1.50", [("eth0", "192.168.1.50")], "192.168.1.50"),                      # bez VPN
    ("10.8.0.2", [("eth0", "192.168.1.50"), ("tun0", "10.8.0.2")], "192.168.1.50"),     # OpenVPN
    ("10.2.0.2", [("wlp3s0", "192.168.1.50"), ("wg0", "10.2.0.2")], "192.168.1.50"),    # WireGuard
    ("100.101.1.2", [("eth0", "10.0.0.7"), ("tailscale0", "100.101.1.2")], "10.0.0.7"), # Tailscale (CGNAT)
    ("10.5.0.2", [("Wi-Fi", "192.168.0.20"), ("NordLynx", "10.5.0.2")], "192.168.0.20"),  # Windows
    ("85.1.2.3", [("ppp0", "85.1.2.3"), ("eth0", "192.168.1.50")], "192.168.1.50"),     # veřejná IP
    ("85.1.2.3", [("ppp0", "85.1.2.3")], "85.1.2.3"),                                   # jiná není: nechat
    (None, [], "127.0.0.1"),
])
def test_local_ip_ignores_vpn(monkeypatch, default, ifaces, expected):
    monkeypatch.setattr(netutil, "_default_route_ip", lambda: default)
    monkeypatch.setattr(netutil, "_ipv4_interfaces", lambda: ifaces)
    assert netutil.local_ip() == expected


def test_dns_sensor_stays_on_lan_when_vpn_starts(monkeypatch, tmp_path):
    """Watchdog: zapnutí VPN dřív do 30 s přesunulo DNS na tunel a LAN zůstala bez DNS."""
    from hlidac.config import Config
    from hlidac.dns_sensor import DNSSensor
    state = {"default": "192.168.1.50", "ifaces": [("eth0", "192.168.1.50")]}
    monkeypatch.setattr(netutil, "_default_route_ip", lambda: state["default"])
    monkeypatch.setattr(netutil, "_ipv4_interfaces", lambda: state["ifaces"])
    cfg = Config(home=tmp_path)
    cfg.dns_listen, cfg.dns_port = "auto", 53531

    class R:
        def submit(self, ev):
            pass
    s = DNSSensor(cfg, R())
    opened = []
    monkeypatch.setattr(s, "_open", lambda addr: opened.append(addr))
    s.check()
    state["default"], state["ifaces"] = "10.8.0.2", [("eth0", "192.168.1.50"), ("tun0", "10.8.0.2")]
    s.check()
    assert opened and set(opened) == {"192.168.1.50"}       # nikdy na tunel
