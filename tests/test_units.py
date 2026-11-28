from hlidac.categorize import Categorizer, Match, etld1
from hlidac.lists import parse_list
from hlidac.netutil import is_random_mac, parse_arp_output, vendor_for_mac

WIN_ARP_CS = """
Rozhraní: 192.168.1.50 --- 0x7
  Internetová adresa    Fyzická adresa        Typ
  192.168.1.1           50-c7-bf-11-22-33     dynamická
  192.168.1.23          7a-11-22-33-44-55     dynamická
  192.168.1.255         ff-ff-ff-ff-ff-ff     statická
  224.0.0.22            01-00-5e-00-00-16     statická
"""

LINUX_NEIGH = """
192.168.1.1 dev wlp2s0 lladdr 50:c7:bf:11:22:33 REACHABLE
192.168.1.40 dev wlp2s0 lladdr 00:1a:11:aa:bb:cc STALE
192.168.1.41 dev wlp2s0  FAILED
"""


def test_parse_arp_windows_czech():
    t = parse_arp_output(WIN_ARP_CS)
    assert t == {"192.168.1.1": "50:c7:bf:11:22:33", "192.168.1.23": "7a:11:22:33:44:55"}


def test_parse_arp_linux():
    t = parse_arp_output(LINUX_NEIGH)
    assert t == {"192.168.1.1": "50:c7:bf:11:22:33", "192.168.1.40": "00:1a:11:aa:bb:cc"}


def test_random_mac_and_vendor():
    assert is_random_mac("7a:11:22:33:44:55")
    assert not is_random_mac("00:1a:11:aa:bb:cc")
    assert vendor_for_mac("00:1a:11:aa:bb:cc") == "Google, Inc."
    assert vendor_for_mac("7a:11:22:33:44:55").startswith("Soukromá")


def test_parse_list_formats():
    text = """
# komentář
0.0.0.0 ads.example.com
127.0.0.1 tracker.example.net  # inline
0.0.0.0 localhost
plain.example.org
||adblock.example.io^
! adblock komentář
not a domain
192.168.1.1
"""
    assert parse_list(text) == {"ads.example.com", "tracker.example.net", "plain.example.org",
                                "adblock.example.io"}


def test_etld1():
    assert etld1("a.b.samsungacr.com") == "samsungacr.com"
    assert etld1("www.bbc.co.uk") == "bbc.co.uk"
    assert etld1("api.seznam.cz") == "seznam.cz"


def test_categorize_rules_and_lists():
    c = Categorizer()
    assert c.categorize("log-config.samsungacr.com").category == "telemetry"
    assert c.categorize("ads.samsung.com").category == "ads"
    assert c.categorize("www.google.com").category == "os"
    assert c.categorize("adservice.google.com").category == "ads"
    assert c.categorize("printer.local").category == "local"
    assert c.categorize("something-random.example").category == "unknown"
    # konkrétní záznam ze seznamu přebije obecné pravidlo vyšší úrovně
    c._lists = {"weird.tracker.google.com": Match("tracking", "list:test"),
                "evil.example": Match("malware", "list:test")}
    assert c.categorize("weird.tracker.google.com").category == "tracking"
    assert c.categorize("x.evil.example").category == "malware"


def test_seed_sources_updates_url(tmp_path):
    from hlidac.db import Database
    from hlidac.lists import seed_sources
    db = Database(tmp_path / "t.db")
    db.init()
    seed_sources(db)
    with db.session() as conn:
        conn.execute("UPDATE list_sources SET url='https://old.example/x', last_error='HTTP 410', enabled=0 "
                     "WHERE name LIKE 'URLhaus%'")
    seed_sources(db)
    with db.session() as conn:
        row = conn.execute("SELECT url, last_error, enabled FROM list_sources WHERE name LIKE 'URLhaus%'").fetchone()
    assert row["url"].startswith("https://malware-filter.gitlab.io/")
    assert row["last_error"] is None and row["enabled"] == 0


def test_own_mac_matches_local_interface():
    from hlidac import netutil
    mac = netutil.own_mac()
    assert netutil._MAC_RE.fullmatch(mac)
    found = netutil.mac_for_local_ip(netutil.local_ip())
    if found:  # v kontejneru bez sítě nemusí existovat
        assert mac == found


def test_fix_self_device(tmp_path):
    from hlidac.db import Database
    from hlidac.store import fix_self_device, upsert_device
    db = Database(tmp_path / "t.db")
    db.init()
    with db.session() as conn:
        upsert_device(conn, "192.168.1.100", "00:e0:4c:68:36:9a", 1, is_self=True)
        fix_self_device(conn, "ec:4c:8c:75:97:2f", "192.168.1.100")
        row = conn.execute("SELECT * FROM devices WHERE is_self=1").fetchone()
    assert row["mac"] == "ec:4c:8c:75:97:2f" and row["name"] == "Tento počítač (Hlídač)"


def test_categorize_precedence_real_cases():
    c = Categorizer()
    c._lists = {
        "googleads.g.doubleclick.net": Match("telemetry", "list:Perflyst – Smart TV"),
        "incoming.telemetry.mozilla.org": Match("ads", "list:StevenBlack"),
        "eu-mobile.events.data.microsoft.com": Match("tracking", "list:EasyPrivacy"),
        "bad.google.com": Match("malware", "list:URLhaus"),
    }
    assert c.categorize("googleads.g.doubleclick.net").category == "ads"           # pravidlo doubleclick.net
    assert c.categorize("incoming.telemetry.mozilla.org").category == "telemetry"  # heuristika
    assert c.categorize("eu-mobile.events.data.microsoft.com").category == "telemetry"  # pravidlo
    assert c.categorize("bad.google.com").category == "malware"                    # malware vždy
    assert c.categorize("uploads.example.org").category == "unknown"               # 'ads' jen jako celá část
    assert c.categorize("metrics.somevendor.example").category == "telemetry"      # heuristika pro neznámé


def test_version_label_from_archive(monkeypatch):
    import hlidac
    from hlidac import _build
    monkeypatch.setattr(_build, "COMMIT", "9aca8ee")
    monkeypatch.setattr(_build, "DATE", "2026-11-28 05:03:11 +0100")
    monkeypatch.setattr(hlidac, "BUILD_COMMIT", None)
    c, d = hlidac._detect_build()
    monkeypatch.setattr(hlidac, "BUILD_COMMIT", c)
    monkeypatch.setattr(hlidac, "BUILD_DATE", d)
    assert hlidac.version_label() == f"{hlidac.__version__} · 28. 11. 2026 05:03 · 9aca8ee"
    assert hlidac.version_label(short=True) == f"{hlidac.__version__} · 28. 11. 05:03"


def test_version_shown_in_web(tmp_path):
    from fastapi.testclient import TestClient
    from hlidac import version_label
    from hlidac.__main__ import Services
    from hlidac.web import app as webapp
    c = TestClient(webapp.create_app(Services(str(tmp_path))))
    assert version_label() in c.get("/login").text
    c.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    assert version_label(short=True) in c.get("/").text
    assert version_label() in c.get("/settings").text
