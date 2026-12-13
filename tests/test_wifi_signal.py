"""Vydá router sílu Wi-Fi signálu jednotlivých zařízení? (podklad pro mapu pokrytí pozemku)"""
import json

import pytest
from fastapi.testclient import TestClient

from hlidac import lte, wifi

ASSOC = [
    {"associatedDeviceMACAddress": "AA:BB:CC:00:00:01", "X_TP_HostName": "wlan0", "X_TP_TotalPacketsSent": "10",
     "X_TP_RSSI": "-62", "X_TP_TxRate": "72", "X_TP_PreSharedKey": "tajny-klic-wifi"},
    {"associatedDeviceMACAddress": "AA:BB:CC:00:00:02", "X_TP_HostName": "wlan5", "X_TP_RSSI": "-71",
     "X_TP_TxRate": "x"},
]


def test_souhrn_najde_signal_a_vynecha_tajemstvi():
    r = wifi.summarize_assoc(ASSOC, ts=100)
    assert r["supported"] and r["signal_fields"] == ["X_TP_RSSI"] and r["link_fields"] == ["X_TP_TxRate"]
    assert r["samples"] == {"X_TP_RSSI": [-62, -71], "X_TP_TxRate": [72]} and r["clients"] == 2
    dump = json.dumps(r)
    assert "PreSharedKey" not in dump and "tajny-klic-wifi" not in dump
    assert "AA:BB:CC" not in dump                     # MAC adresy ani jiné hodnoty se neukládají


def test_hodnoty_s_jednotkou_a_desetinnou_carkou():
    r = wifi.summarize_assoc([{"rssi": "-62.5"}, {"rssi": "-70 dBm"}, {"rssi": "n/a"}])
    assert r["samples"]["rssi"] == [-62.5, -70] and r["supported"]
    r = wifi.summarize_assoc([{"signalStrength": "good"}])
    assert not r["supported"] and r["signal_fields"] == ["signalStrength"]


def test_router_bez_signalu():
    r = wifi.summarize_assoc([{"associatedDeviceMACAddress": "x", "X_TP_TotalPacketsSent": "1"}])
    assert r["supported"] is False and r["signal_fields"] == [] and r["clients"] == 1
    assert wifi.summarize_assoc([])["clients"] == 0
    assert wifi.summarize_assoc(ASSOC[0])["clients"] == 1    # jeden klient = slovník, ne seznam


def test_dotaz_na_router_cely_zaznam_jen_wifi_klientu():
    class Client:
        ActItem = type("A", (), {"GL": 5, "__init__": lambda s, t, oid, stack=None, attrs=None:
                                 s.__dict__.update(t=t, oid=oid, attrs=attrs)})
        calls = []

        def req_act(self, acts):
            self.calls.append(acts)
            return "", list(ASSOC)
    c = Client()
    assert wifi.probe_assoc(c)["supported"]
    assert [a.oid for a in c.calls[0]] == ["LAN_WLAN_ASSOC_DEV"] and not c.calls[0][0].attrs


@pytest.fixture
def svc(tmp_path):
    from hlidac.__main__ import Services
    return Services(str(tmp_path))


def _sig(probe):
    class Sig:
        model = None
        seen = []

        def __init__(self, *a, **kw):
            self.url, self.password = "http://192.168.1.1", "heslo"

        def read(self, with_clients=False, config_state=None, with_cell=False):
            Sig.seen.append(getattr(self, "want_wifi_probe", None))
            out = {"rsrp": -92, "rsrq": -11, "snr": 5.4, "lte_total": None, "rx_speed": None,
                   "tx_speed": None, "clients": None, "stats": None}
            if getattr(self, "want_wifi_probe", False):
                out["wifi_probe"] = dict(probe)
            return out

        def failed(self):
            pass
    return Sig


def _measure(svc, monkeypatch, sig):
    monkeypatch.setattr(lte, "RouterSignal", sig)
    monkeypatch.setattr(lte, "ping", lambda host, count=10: (42.0, 0, 3.0) if count == 10 else (2.0, 0, None))
    monkeypatch.setattr(lte, "dns_time", lambda server, timeout=3.0: 33)
    st = lte.load_settings(svc.db)
    st.password, st.router_url, st.speedtest_minutes = "heslo", "http://192.168.1.1", 0
    svc.lte.measure(st)
    return st


def test_zjisteni_jednou_denne_a_stranka(svc, monkeypatch):
    sig = _sig(wifi.summarize_assoc(ASSOC))
    st = _measure(svc, monkeypatch, sig)
    svc.lte.measure(st)
    assert sig.seen == [True, False]                  # druhé měření už se neptá (do zítřka)
    assert json.loads(svc.db.get_setting("wifi_signal_probe"))["supported"] is True
    from hlidac.web.app import create_app
    c = TestClient(create_app(svc))
    c.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    c.post("/connection/settings", data={"enabled": "", "router_url": "http://192.168.1.1", "password": "heslo"})
    r = c.get("/router")                                       # od 1.22.0 na stránce Router
    assert r.status_code == 200 and "Síla Wi-Fi u zařízení" in r.text and "X_TP_RSSI" in r.text
    assert "-62" in r.text and "tajny-klic-wifi" not in r.text


def test_bez_klientu_zkusit_za_hodinu(svc, monkeypatch):
    sig = _sig(wifi.summarize_assoc([]))
    _measure(svc, monkeypatch, sig)
    p = json.loads(svc.db.get_setting("wifi_signal_probe"))
    import time
    assert time.time() - p["ts"] >= wifi.WIFI_PROBE_EVERY - 3600 - 5


def test_chyba_zjisteni_neprerusi_mereni():
    from types import SimpleNamespace

    class Client:
        ActItem = type("A", (), {"GL": 5, "GET": 1, "__init__": lambda s, *a, **k: None})

        def __init__(self, *a, **kw):
            pass

        def authorize(self):
            pass

        def logout(self):
            pass

        def get_lte_status(self):
            return SimpleNamespace(rsrp=-92, rsrq=-11, snr=54, total_statistics=None,
                                   cur_rx_speed=None, cur_tx_speed=None)

        order = []

        def req_act(self, acts):
            Client.order.append(acts[0].oid if acts and hasattr(acts[0], "oid") else "?")
            raise RuntimeError("router: 500 associatedDeviceMACAddress=AA:BB:CC:00:00:01")
    Client.ActItem = type("A", (), {"GL": 5, "GET": 1, "__init__": lambda s, t, oid, *a, **k: s.__dict__.update(oid=oid)})
    sig = lte.RouterSignal("http://192.168.1.1", "heslo")
    sig._cls = Client
    sig.want_wifi_probe = True
    out = sig.read(with_clients=True)
    assert out["rsrp"] == -92 and out["wifi_probe"]["error"] and out["wifi_probe"]["supported"] is None
    assert "AA:BB" not in out["wifi_probe"]["error"] and "500" in out["wifi_probe"]["error"]
    Client.order.clear()
    sig.read(with_clients=True, with_cell=True, config_state={})
    assert Client.order[-1] == "LAN_WLAN_ASSOC_DEV" and "LTE_NET_STATUS" in Client.order   # až po buňce a nastavení
    sig.want_wifi_probe = False
    assert "wifi_probe" not in sig.read(with_clients=True)
