"""Zařízení z routeru: parsování skutečné odpovědi Archer MR600 v5 (27. 11. 2026) a historie připojení."""
import pytest
from fastapi.testclient import TestClient

from hlidac import lte, wifi

# Skutečná odpověď routeru (zkráceno na čtené atributy)
HOSTS = [
    {"IPAddress": "192.168.1.100", "MACAddress": "EC:4C:8C:75:97:2F", "hostName": "STCPRANTB082",
     "X_TP_ConnType": "3", "active": "1"},
    {"IPAddress": "192.168.1.101", "MACAddress": "A2:22:D1:7A:E9:DC", "hostName": "Zarizeni-S24-uzivatele-Jiri",
     "X_TP_ConnType": "1", "active": "1"},
]
ASSOC = [
    {"associatedDeviceMACAddress": "A2:22:D1:7A:E9:DC", "X_TP_TotalPacketsSent": "2633",
     "X_TP_TotalPacketsReceived": "2290", "X_TP_HostName": "wlan0"},
    {"associatedDeviceMACAddress": "EC:4C:8C:75:97:2F", "X_TP_TotalPacketsSent": "38",
     "X_TP_TotalPacketsReceived": "65", "X_TP_HostName": "wlan5"},
]
WLANS = [{"name": "wlan0", "X_TP_Band": "2.4GHz", "SSID": "TP-Link_FC71"},
         {"name": "wlan5", "X_TP_Band": "5GHz", "SSID": "TP-Link_FC71"}]


def test_parse_real_router_response():
    c = wifi.parse_clients(HOSTS, ASSOC, WLANS)
    assert [(x["mac"], x["ip"], x["conn"]) for x in c] == [
        ("ec:4c:8c:75:97:2f", "192.168.1.100", "wifi_5g"),     # notebook je na 5 GHz (knihovna říká 2,4)
        ("a2:22:d1:7a:e9:dc", "192.168.1.101", "wifi_2g"),
    ]
    assert c[1]["hostname"] == "Zarizeni-S24-uzivatele-Jiri" and c[1]["packets_sent"] == 2633


def test_parse_edge_cases():
    # jediný záznam (router vrací dict místo seznamu), neaktivní zařízení, kabel, Wi-Fi bez DHCP
    c = wifi.parse_clients(
        [{"IPAddress": "192.168.1.5", "MACAddress": "00:1A:11:AA:BB:CC", "hostName": "", "X_TP_ConnType": "0", "active": "1"},
         {"IPAddress": "192.168.1.6", "MACAddress": "00:1A:11:AA:BB:CD", "hostName": "x", "X_TP_ConnType": "1", "active": "0"}],
        {"associatedDeviceMACAddress": "02:00:00:00:00:01", "X_TP_HostName": "wlan9"}, WLANS)
    assert [(x["mac"], x["conn"], x["ip"], x["hostname"]) for x in c] == [
        ("00:1a:11:aa:bb:cc", "wired", "192.168.1.5", None),
        ("02:00:00:00:00:01", "wifi", None, None),
    ]


def test_read_clients_requests_only_safe_attrs():
    class Fake:
        ActItem = type("A", (), {"GL": 5, "__init__": lambda s, t, oid, attrs=None: s.__dict__.update(t=t, oid=oid, attrs=attrs)})

        def req_act(self, acts):
            self.acts = acts
            return "", {"0": HOSTS, "1": ASSOC, "2": WLANS}
    f = Fake()
    assert len(wifi.read_clients(f)) == 2
    asked = [a for act in f.acts for a in act.attrs]
    assert asked and not any(s in a.lower() for a in asked for s in ("key", "pass", "psk"))


@pytest.fixture()
def svc(tmp_path):
    (tmp_path / "hlidac.toml").write_text('[dns]\nport=53530\n', encoding="utf-8")
    from hlidac.__main__ import Services
    s = Services(str(tmp_path))
    s.db.set_setting("devices_baseline_until", "0")   # testy mají pevné časy, základní okno vypnout
    return s


def test_sync_events_and_devices(svc):
    clients = wifi.parse_clients(HOSTS, ASSOC, WLANS)
    with svc.db.session() as conn:
        ev = wifi.sync(conn, clients, 1000, own_mac="EC-4C-8C-75-97-2F")
        assert sorted(e["event"] for e in ev) == ["present", "present"]       # první načtení
        assert conn.execute("SELECT COUNT(*) FROM alerts WHERE type='new_device'").fetchone()[0] == 0
        me = conn.execute("SELECT * FROM devices WHERE key='ec:4c:8c:75:97:2f'").fetchone()
        assert me["is_self"] == 1
        phone = conn.execute("SELECT * FROM devices WHERE key='a2:22:d1:7a:e9:dc'").fetchone()
        assert phone["hostname"] == "Zarizeni-S24-uzivatele-Jiri" and phone["random_mac"] == 1

        assert wifi.sync(conn, clients, 1060) == []                            # beze změny nic
        ev = wifi.sync(conn, clients[:1], 1120)                                 # telefon odešel
        assert [(e["mac"], e["event"]) for e in ev] == [("a2:22:d1:7a:e9:dc", "disconnect")]
        new = clients + [{"mac": "00:1a:11:aa:bb:cc", "ip": "192.168.1.50", "hostname": "Neznamy",
                          "conn": "wifi_2g", "packets_sent": 1, "packets_received": 1}]
        ev = wifi.sync(conn, new, 1180)                                         # telefon zpět + cizí zařízení
        assert sorted((e["mac"], e["event"]) for e in ev) == [("00:1a:11:aa:bb:cc", "connect"),
                                                              ("a2:22:d1:7a:e9:dc", "connect")]
        from hlidac.store import check_unknown_devices
        assert check_unknown_devices(conn, 1200) == 0            # upozornění až po chvíli
        assert check_unknown_devices(conn, 1180 + 120) == 1
        assert check_unknown_devices(conn, 1400) == 0            # jen jednou
        alerts = conn.execute("SELECT title, severity FROM alerts WHERE type='new_device'").fetchall()
        assert len(alerts) == 1 and "192.168.1.50" in alerts[0][0] and "Wi-Fi 2,4 GHz" in alerts[0][0]
        assert alerts[0][1] == "warn"
        since = conn.execute("SELECT since FROM router_clients WHERE mac='a2:22:d1:7a:e9:dc'").fetchone()[0]
        assert since == 1180
        assert len(wifi.current(conn)) == 3
        assert wifi.events(conn, 10)[0]["ts"] == 1180


def test_measure_reads_clients_in_same_login(svc, monkeypatch):
    monkeypatch.setattr(lte, "ping", lambda host, count=10: (40.0, 0, 5.0))
    monkeypatch.setattr(lte, "dns_time", lambda server, timeout=3.0: 30)
    logins = []

    class FakeSignal:
        url, password, model = "http://192.168.1.1", "x", "Fake"

        def read(self, with_clients=False, config_state=None, with_cell=False):
            logins.append(with_clients)
            return {"rsrp": -92, "rsrq": -11, "snr": 6.0, "lte_total": None, "rx_speed": None, "tx_speed": None,
                    "clients": wifi.parse_clients(HOSTS, ASSOC, WLANS), "stats": None}
    svc.db.set_setting("lte_router_password", "x")
    st = lte.load_settings(svc.db)
    st.speedtest_minutes = 0
    svc.lte._signal = FakeSignal()
    svc.lte.measure(st)
    assert logins == [True] and svc.lte.clients_count == 2

    from hlidac.web.app import create_app
    client = TestClient(create_app(svc))
    client.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    r = client.get("/devices")
    assert r.status_code == 200 and "Právě připojeno k routeru (2)" in r.text and "Wi-Fi 5 GHz" in r.text
    dev = client.get("/api/router/clients").json()
    assert {d["conn"] for d in dev} == {"wifi_2g", "wifi_5g"}
    did = next(d["device_id"] for d in dev if d["conn"] == "wifi_2g")
    r = client.get(f"/devices/{did}")
    assert r.status_code == 200 and "Router:" in r.text
    assert client.get("/api/router/events").json()
