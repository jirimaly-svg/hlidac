"""Wake-on-LAN: magický paket, kam se posílá a tlačítko u zařízení."""
import pytest
from fastapi.testclient import TestClient

from hlidac import wol


def test_magic_packet():
    pkt = wol.magic_packet("AA-BB-CC-DD-EE-01")
    assert len(pkt) == 102 and pkt[:6] == b"\xff" * 6
    assert pkt[6:12] == bytes.fromhex("aabbccddee01") and pkt[6:12] * 16 == pkt[6:]


@pytest.mark.parametrize("bad", ["", "aa:bb", "zz:bb:cc:dd:ee:ff", "ff:ff:ff:ff:ff:ff", "00:00:00:00:00:00",
                                 "01:00:5e:00:00:01"])
def test_bad_mac(bad):
    with pytest.raises(ValueError):
        wol.magic_packet(bad)


def test_targets_stay_in_home_network():
    assert wol.targets("192.168.1.101") == ["255.255.255.255", "192.168.1.255"]
    assert wol.targets("8.8.8.8") == ["255.255.255.255"]       # veřejná adresa: jen místní broadcast
    assert wol.targets(None) == ["255.255.255.255"]


def test_wake_sends_broadcast(monkeypatch):
    sent = []

    class Sock:
        def __init__(self, *a):
            self.opts = []

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def setsockopt(self, *a):
            self.opts.append(a)

        def sendto(self, data, addr):
            sent.append((len(data), addr))

    monkeypatch.setattr(wol.socket, "socket", Sock)
    assert wol.wake("aa:bb:cc:dd:ee:01", "192.168.1.101") == 6
    assert set(sent) == {(102, ("255.255.255.255", 9)), (102, ("192.168.1.255", 9))}


@pytest.fixture()
def client(tmp_path):
    (tmp_path / "hlidac.toml").write_text('[dns]\nport=53534\n', encoding="utf-8")
    from hlidac.__main__ import Services
    from hlidac.web.app import create_app
    svc = Services(str(tmp_path))
    c = TestClient(create_app(svc))
    c.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    with svc.db.session() as conn:
        conn.execute("INSERT INTO devices(id, key, mac, name, first_seen, last_seen, known) "
                     "VALUES(5, 'aa:bb:cc:dd:ee:01', 'aa:bb:cc:dd:ee:01', 'Herní PC', 1, 1, 1)")
        conn.execute("INSERT INTO devices(id, key, mac, first_seen, last_seen) VALUES(6, 'ip-192.168.1.50', NULL, 1, 1)")
    return c


def test_wake_button(client, monkeypatch):
    calls = []
    monkeypatch.setattr(wol, "wake", lambda mac, ip=None: calls.append(mac) or 6)
    assert "Probudit (Wake-on-LAN)" in client.get("/devices/5").text
    r = client.post("/devices/5/wake")
    assert calls == ["aa:bb:cc:dd:ee:01"] and "Probouzecí paket odeslán" in r.text


def test_wake_without_mac(client, monkeypatch):
    monkeypatch.setattr(wol, "wake", lambda *a, **k: pytest.fail("nesmí se volat"))
    assert "Probudit (Wake-on-LAN)" not in client.get("/devices/6").text
    assert "probudit nejde" in client.post("/devices/6/wake").text


def test_wake_error_shown(client, monkeypatch):
    def boom(*a, **k):
        raise OSError("síť nedostupná")
    monkeypatch.setattr(wol, "wake", boom)
    assert "Probuzení se nepovedlo: síť nedostupná" in client.post("/devices/5/wake").text
