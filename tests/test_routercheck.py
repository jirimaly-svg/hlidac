"""Hlídání nastavení routeru - na skutečné odpovědi Archer MR600 v5 (27. 11. 2026)."""
import json

import pytest

from hlidac import notify, routercheck

WLANS = [  # skutečné hodnoty z diagnostiky (bez klíčů)
    {"name": "wlan0", "enable": "1", "SSID": "TP-Link_FC71", "X_TP_Band": "2.4GHz", "beaconType": "11i",
     "basicEncryptionModes": "None", "WPAEncryptionModes": "AESEncryption", "IEEE11iEncryptionModes": "AESEncryption",
     "IEEE11iAuthenticationMode": "PSKAuthentication", "IEEEWPA3AuthenticationMode": "", "IEEEWPA3EncryptionModes": "",
     "SSIDAdvertisementEnabled": "1", "MACAddressControlEnabled": "0", "X_TP_IsolateClients": "0"},
    {"name": "wlan5", "enable": "1", "SSID": "TP-Link_FC71", "X_TP_Band": "5GHz", "beaconType": "11i",
     "basicEncryptionModes": "None", "WPAEncryptionModes": "AESEncryption", "IEEE11iEncryptionModes": "AESEncryption",
     "IEEE11iAuthenticationMode": "PSKAuthentication", "IEEEWPA3AuthenticationMode": "", "IEEEWPA3EncryptionModes": "",
     "SSIDAdvertisementEnabled": "1", "MACAddressControlEnabled": "0", "X_TP_IsolateClients": "0"},
]


class FakeRouter:
    class ActItem:
        GET, GL, GS = 1, 5, 6

        def __init__(self, typ, oid, stack="0,0,0,0,0,0", pstack="0,0,0,0,0,0", attrs=None):
            self.type, self.oid, self.attrs = typ, oid, attrs or []

    def __init__(self, wlans=WLANS, remote=None, wps=None):
        self.wlans, self.remote, self.wps, self.asked = wlans, remote, wps, []

    def req_act(self, acts):
        a = acts[0]
        self.asked.append((a.oid, a.type, list(a.attrs)))
        if a.oid == "LAN_WLAN":
            return "", self.wlans
        if a.oid == "LAN_WLAN_GUESTNET":
            return "", [{"enable": "0", "name": "g2"}, {"enable": "0", "name": "g5"}]
        if a.oid == "HTTP_CFG" and self.remote is not None:
            return "", {"httpRemoteEnabled": "1" if self.remote else "0", "httpRemotePort": "8080"}
        if a.oid == "LAN_WLAN_WPS" and a.type == 5 and self.wps is not None:
            return "", [{"enable": "1" if self.wps else "0"}]
        raise RuntimeError("500 Internal Server Error")

    def get_firmware(self):
        class F:
            model = "Archer MR600"
            hardware_version = "Archer MR600 v5.0 00000001"
            firmware_version = "1.7.0 0.9.1 v0001.0 Build 260518 Rel.67803n"
        return F()


def test_wifi_security_variants():
    assert routercheck.wifi_security(WLANS[0]) == ("WPA2 AES", "ok")
    assert routercheck.wifi_security({"beaconType": "None"})[1] == "high"
    assert routercheck.wifi_security({"beaconType": "Basic", "basicEncryptionModes": "WEPEncryption"})[1] == "high"
    assert routercheck.wifi_security({"beaconType": "WPAand11i", "IEEE11iEncryptionModes": "AESEncryption"})[1] == "warn"
    assert routercheck.wifi_security({"beaconType": "11i", "IEEE11iEncryptionModes": "TKIPandAESEncryption"})[1] == "warn"
    assert routercheck.wifi_security({"beaconType": "11i", "IEEEWPA3AuthenticationMode": "SAEAuthentication",
                                      "IEEE11iEncryptionModes": "AESEncryption"}) == ("WPA2/WPA3 AES", "ok")


def test_read_real_config_never_asks_for_secrets():
    r = FakeRouter()
    state = {}
    cfg = routercheck.read_config(r, state)
    assert [w["security"] for w in cfg["wifi"]] == ["WPA2 AES", "WPA2 AES"]
    assert cfg["guest"] == [False, False] and cfg["wps"] is None and cfg["remote"] is None
    assert state["wps"] == "none" and state["remote"] == "none"
    asked_attrs = [x for _, _, attrs in r.asked for x in attrs]
    assert not any(s in x.lower() for x in asked_attrs for s in ("key", "pass", "psk"))
    titles = [f["title"] for f in routercheck.evaluate(cfg)]
    assert "Wi-Fi 2,4 GHz: WPA2 AES" in titles and any(t.startswith("WPS: nezjištěno") for t in titles)
    assert any("Firmware 1.7.0 z 2026-05-18" == t for t in titles)
    # nezjištěné sondy se týden nezkouší znovu
    r.asked.clear()
    routercheck.read_config(r, state)
    assert not any(oid in ("HTTP_CFG", "LAN_WLAN_WPS") for oid, _, _ in r.asked)


def test_probe_finds_remote_and_wps():
    state = {}
    cfg = routercheck.read_config(FakeRouter(remote=False, wps=True), state)
    assert cfg["remote"] is False and cfg["wps"] is True
    assert state["remote"] == "HTTP_CFG|1" and state["wps"] == "LAN_WLAN_WPS|5"
    levels = {f["key"]: f["level"] for f in routercheck.evaluate(cfg)}
    assert levels["remote"] == "ok" and levels["wps"] == "warn"


@pytest.fixture()
def svc(tmp_path):
    (tmp_path / "hlidac.toml").write_text('[dns]\nport=53530\n', encoding="utf-8")
    from hlidac.__main__ import Services
    return Services(str(tmp_path))


def test_changes_create_alerts_and_notify(svc, monkeypatch):
    ok = routercheck.read_config(FakeRouter(remote=False, wps=False), {})
    with svc.db.session() as conn:
        assert routercheck.store(svc.db, conn, ok) == []                       # první kontrola, vše v pořádku
    bad_wlans = [dict(WLANS[0], beaconType="None"), WLANS[1]]
    bad = routercheck.read_config(FakeRouter(wlans=bad_wlans, remote=True, wps=False), {})
    with svc.db.session() as conn:
        found = routercheck.store(svc.db, conn, bad)
        alerts = conn.execute("SELECT severity, title FROM alerts WHERE type='router_config'").fetchall()
    assert ("high", "Vzdálená správa routeru byla ZAPNUTA – přihlášení je dostupné z internetu") in found
    assert any("bez šifrování" in a["title"] and a["severity"] == "high" for a in alerts)
    assert routercheck.load(svc.db)["remote"] is True
    st = notify.load_settings(svc.db)
    assert notify.wanted({"type": "router_config", "severity": "info"}, st)
    st.router = False
    assert notify.wanted({"type": "router_config", "severity": "high"}, st)
    assert not notify.wanted({"type": "router_config", "severity": "info"}, st)


def test_first_check_reports_existing_serious_problem(svc):
    bad = routercheck.read_config(FakeRouter(remote=True), {})
    with svc.db.session() as conn:
        found = routercheck.store(svc.db, conn, bad)
    assert found and found[0][0] == "high" and "Vzdálená správa" in found[0][1]


def test_measure_reads_config_hourly_and_settings_page(svc, monkeypatch):
    from hlidac import lte
    monkeypatch.setattr(lte, "ping", lambda host, count=10: (40.0, 0, 5.0))
    monkeypatch.setattr(lte, "dns_time", lambda server, timeout=3.0: 30)
    calls = []

    class FakeSignal:
        url, password, model = "http://192.168.1.1", "x", "Fake"

        def read(self, with_clients=False, config_state=None, with_cell=False):
            calls.append(config_state is not None)
            out = {"rsrp": -92, "rsrq": -12, "snr": 4.0, "lte_total": None, "rx_speed": None, "tx_speed": None,
                   "clients": None, "stats": None}
            if config_state is not None:
                out["config"] = routercheck.read_config(FakeRouter(remote=False, wps=False), config_state)
            return out
    svc.db.set_setting("lte_router_password", "x")
    svc.db.set_setting("lte_enabled", "1")
    st = lte.load_settings(svc.db)
    st.speedtest_minutes = 0
    svc.lte._signal = FakeSignal()
    svc.lte.measure(st)
    svc.lte.measure(st)
    svc.lte.check_config_now()
    svc.lte.measure(st)
    assert calls == [True, False, True]
    assert json.loads(svc.db.get_setting("router_probe"))["remote"] == "HTTP_CFG|1"

    from fastapi.testclient import TestClient
    from hlidac.web.app import create_app
    client = TestClient(create_app(svc))
    client.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    r = client.get("/router")                         # od 1.22.0 na stránce Router (dřív Nastavení)
    assert "Zabezpečení routeru" in r.text and "Vzdálená správa: vypnutá" in r.text and "WPA2 AES" in r.text
    assert "proběhne" in client.post("/settings/router-check").text
