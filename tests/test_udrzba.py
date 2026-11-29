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
        for name, etld1, seen, src in [
                ("x1.cdn.example", "cdn.example", old, None),          # stará náhodná subdoména -> pryč
                ("x2.cdn.example", "cdn.example", recent, None),       # novější téže eTLD+1 zůstává
                ("jedina.example", "jedina.example", old, None),       # poslední své eTLD+1 -> zůstává
                ("rucni.example", "cdn.example", old - 1, "manual"),   # ručně kategorizovaná -> zůstává
                ("s-dotazem.cdn.example", "cdn.example", old - 2, None)]:
            conn.execute("INSERT INTO domains(name, etld1, category, category_source, first_seen, last_seen) "
                         "VALUES(?,?,?,?,?,?)", (name, etld1, "other", src, old, seen))
        dev = lambda i, key, rnd, known=0, name=None, seen=old: conn.execute(
            "INSERT INTO devices(id, key, mac, name, random_mac, first_seen, last_seen, known) VALUES(?,?,?,?,?,?,?,?)",
            (i, key, key if not key.startswith("ip-") else None, name, rnd, old, seen, known))
        dev(1, "aa:00", 1)                     # náhodná MAC, neznámé, staré -> pryč
        dev(2, "aa:01", 1, name="Tablet")      # pojmenované -> zůstává
        dev(3, "aa:02", 1, known=1)            # známé -> zůstává
        dev(4, "aa:03", 0)                     # pevná MAC -> zůstává (jinak by se znovu hlásilo)
        dev(5, "ip-192.168.1.9", 0)            # jen IP -> pryč
        dev(6, "aa:05", 1)                     # nejvyšší id -> zůstává (SQLite by ho znovu přidělil)
        dom = conn.execute("SELECT id FROM domains WHERE name='s-dotazem.cdn.example'").fetchone()[0]
        conn.execute("INSERT INTO dns_queries(ts, device_id, client_ip, domain_id, qtype) VALUES(?,3,'1.1.1.1',?,'A')",
                     (recent, dom))
        for title, sev, age in [("info-stare", "info", 120), ("warn-stare", "warn", 120), ("warn-velmi", "warn", 400),
                                ("info-nove", "info", 10)]:
            conn.execute("INSERT INTO alerts(ts, type, severity, title, acknowledged) VALUES(?, 'x', ?, ?, 0)",
                         (NOW - age * DAY, sev, title))
    out = store.prune_old(svc.db, NOW)
    assert out == {"domains": 1, "alerts": 2, "devices": 2}
    with svc.db.session() as conn:
        names = {r[0] for r in conn.execute("SELECT name FROM domains")}
        assert names == {"x2.cdn.example", "jedina.example", "rucni.example", "s-dotazem.cdn.example"}
        assert {r[0] for r in conn.execute("SELECT id FROM devices")} == {2, 3, 4, 6}
        assert {r[0] for r in conn.execute("SELECT title FROM alerts")} == {"warn-stare", "info-nove"}


def _cdn(n, seen=1):
    return [(f"d{i}.cdn.example", "cdn.example", "other", 1, seen) for i in range(n)]


def test_prune_in_batches(svc, monkeypatch):
    monkeypatch.setattr(store, "PRUNE_BATCH", 100)
    with svc.db.session() as conn:
        conn.executemany("INSERT INTO domains(name, etld1, category, first_seen, last_seen) VALUES(?,?,?,?,?)",
                         _cdn(350) + [("nova.cdn.example", "cdn.example", "other", 1, NOW)])
    assert store.prune_old(svc.db, NOW)["domains"] == 350


def test_delete_uses_indexes(svc):
    """Mazání domén nesmí procházet celé tabulky dotazů (kaskáda i NOT EXISTS) - na skutečné
    databázi s miliony dotazů by držela zámek zápisu minuty."""
    with svc.db.session() as conn:
        for sql in ("SELECT 1 FROM dns_queries WHERE domain_id = 1",
                    "SELECT 1 FROM device_domains WHERE domain_id = 1",
                    "SELECT 1 FROM alerts WHERE device_id = 1"):
            plan = " ".join(r[-1] for r in conn.execute("EXPLAIN QUERY PLAN " + sql))
            assert "SCAN" not in plan or "USING" in plan, (sql, plan)


def test_new_database_uses_incremental_vacuum(tmp_path):
    db = Database(tmp_path / "hlidac.db")
    db.init()
    with db.session() as conn:
        assert conn.execute("PRAGMA auto_vacuum").fetchone()[0] == 2
        conn.executemany("INSERT INTO domains(name, etld1, category, first_seen, last_seen) VALUES(?,?,?,?,?)",
                         [(f"d{i}.cdn.example" + "x" * 200, "cdn.example", "other", 1, 1) for i in range(3000)]
                         + [("nova.cdn.example", "cdn.example", "other", 1, NOW)])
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

@pytest.fixture(autouse=True)
def _reset_netutil(monkeypatch):
    monkeypatch.setattr(netutil, "_last_lan", None)
    monkeypatch.setattr(netutil, "vpn_active", False)


M24 = "255.255.255.0"


@pytest.mark.parametrize("default,ifaces,expected", [
    ("192.168.1.50", [("eth0", "192.168.1.50", M24)], "192.168.1.50"),                     # bez VPN
    ("10.8.0.2", [("eth0", "192.168.1.50", M24), ("tun0", "10.8.0.2", M24)], "192.168.1.50"),   # OpenVPN
    ("10.2.0.2", [("wlp3s0", "192.168.1.50", M24), ("wg0", "10.2.0.2", M24)], "192.168.1.50"),  # WireGuard
    ("100.101.1.2", [("eth0", "10.0.0.7", M24), ("tailscale0", "100.101.1.2", M24)], "10.0.0.7"),
    ("10.5.0.2", [("Wi-Fi", "192.168.0.20", M24), ("NordLynx", "10.5.0.2", M24)], "192.168.0.20"),
    ("85.1.2.3", [("ppp0", "85.1.2.3", M24), ("eth0", "192.168.1.50", M24)], "192.168.1.50"),
    ("85.1.2.3", [("ppp0", "85.1.2.3", M24)], "85.1.2.3"),                                   # jiná není: nechat
    # virtuální sítě nesmí vyhrát nad domácí 10.x
    ("10.8.0.2", [("tun0", "10.8.0.2", M24), ("virbr0", "192.168.122.1", M24), ("docker0", "172.17.0.1", "255.255.0.0"),
                  ("Local Area Connection* 10", "192.168.137.1", M24), ("enp3s0", "10.0.0.7", M24)], "10.0.0.7"),
    (None, [], "127.0.0.1"),
])
def test_local_ip_ignores_vpn(monkeypatch, default, ifaces, expected):
    monkeypatch.setattr(netutil, "_default_route_ip", lambda: default)
    monkeypatch.setattr(netutil, "_ipv4_interfaces", lambda: ifaces)
    assert netutil.local_ip() == expected


def test_local_ip_keeps_previous_lan_address_when_vpn_starts(monkeypatch):
    """Wi-Fi .51 a kabel .50 ve stejné síti: po zapnutí VPN zůstane adresa, na které DNS bylo."""
    state = {"default": "192.168.1.51"}
    ifaces = [("eth0", "192.168.1.50", M24), ("wlan0", "192.168.1.51", M24)]
    monkeypatch.setattr(netutil, "_default_route_ip", lambda: state["default"])
    monkeypatch.setattr(netutil, "_ipv4_interfaces", lambda: ifaces + ([("tun0", "10.8.0.2", M24)] if state["default"] == "10.8.0.2" else []))
    assert netutil.local_ip() == "192.168.1.51"
    state["default"] = "10.8.0.2"
    assert netutil.local_ip() == "192.168.1.51" and netutil.vpn_active


def test_local_ip_cold_start_with_vpn_prefers_router_network(monkeypatch):
    monkeypatch.setattr(netutil, "_default_route_ip", lambda: "10.8.0.2")
    monkeypatch.setattr(netutil, "_ipv4_interfaces", lambda: [
        ("tun0", "10.8.0.2", M24), ("eth1", "192.168.50.2", M24), ("eth0", "10.0.0.7", M24)])
    assert netutil.local_ip(hint="10.0.0.1") == "10.0.0.7"


def test_local_ip_never_raises(monkeypatch):
    import psutil
    monkeypatch.setattr(netutil, "_default_route_ip", lambda: "10.8.0.2")
    monkeypatch.setattr(psutil, "net_if_addrs", lambda: (_ for _ in ()).throw(OSError("rozbité")))
    assert netutil.local_ip() == "10.8.0.2"
    monkeypatch.setattr(netutil, "_ipv4_interfaces", lambda: (_ for _ in ()).throw(RuntimeError("x")))
    assert netutil.local_ip() == "10.8.0.2"


def test_home_page_warns_about_vpn(svc, monkeypatch):
    from hlidac import home
    from hlidac.dns_sensor import DNSSensor
    monkeypatch.setattr(DNSSensor, "running", property(lambda self: True))
    monkeypatch.setattr(netutil, "vpn_active", True)
    with svc.db.session() as conn:
        h = home.build(conn, svc)
    assert any(i["key"] == "vpn" and "povolení místní sítě" in i["text"] for i in h["issues"])


def test_dns_sensor_stays_on_lan_when_vpn_starts(monkeypatch, tmp_path):
    """Watchdog: zapnutí VPN dřív do 30 s přesunulo DNS na tunel a LAN zůstala bez DNS."""
    from hlidac.config import Config
    from hlidac.dns_sensor import DNSSensor
    state = {"default": "192.168.1.50", "ifaces": [("eth0", "192.168.1.50", M24)]}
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
    state["default"], state["ifaces"] = "10.8.0.2", [("eth0", "192.168.1.50", M24), ("tun0", "10.8.0.2", M24)]
    s.check()
    assert opened and set(opened) == {"192.168.1.50"}       # nikdy na tunel
