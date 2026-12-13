"""IPv6 v domácí síti: zařízení se pak můžou ptát DNS routeru místo Hlídače (13. 12. 2026)."""
import json

import pytest

from hlidac import health, ipv6
from hlidac.__main__ import Services

GLOBAL_ETH0 = "2a0012340000000102030405060708ff 02 40 00 00     eth0\n"
GLOBAL_WLAN0 = "2a001234000000010a0b0c0d0e0f1011 03 40 00 00    wlan0\n"
LOOPBACK = "00000000000000000000000000000001 01 80 10 80       lo\n"
LINKLOCAL = "fe800000000000000a0b0c0d0e0f1011 02 40 20 80     eth0\n"
TAILSCALE = "fd7a115ca1e0000000000000000000aa 05 80 00 80 tailscale0\n"
DOCKER = "2a00123400000002000000000000000a 06 40 00 80  docker0\n"


def write(tmp_path, text, name="if_inet6"):
    p = tmp_path / name
    p.write_text(text)
    return p


@pytest.mark.parametrize("line,iface", [(GLOBAL_ETH0, "eth0"), (GLOBAL_WLAN0, "wlan0")])
def test_global_address_on_lan_means_ipv6(tmp_path, line, iface):
    st = ipv6.stav(write(tmp_path, LOOPBACK + LINKLOCAL + line), tmp_path / "zadna_trasa")
    assert st["ipv6_v_siti"] is True and st["rozhrani"] == [iface] and st["chyba"] is None
    assert st["adresy"][0].startswith("2a00:1234:0:1:")


def test_only_link_local_and_loopback(tmp_path):
    st = ipv6.stav(write(tmp_path, LOOPBACK + LINKLOCAL), tmp_path / "x")
    assert st["ipv6_v_siti"] is False and st["adresy"] == []


def test_tailscale_and_docker_do_not_count(tmp_path):
    st = ipv6.stav(write(tmp_path, LOOPBACK + LINKLOCAL + TAILSCALE + DOCKER), tmp_path / "x")
    assert st["ipv6_v_siti"] is False


def test_missing_file_is_false_without_error(tmp_path):
    st = ipv6.stav(tmp_path / "neni", tmp_path / "neni2")
    assert st == {"ipv6_v_siti": False, "adresy": [], "rozhrani": [], "vychozi_trasa": False, "chyba": None}


def test_garbage_is_ignored(tmp_path):
    assert ipv6.stav(write(tmp_path, "nesmysl\n\n1 2 3\n"), tmp_path / "x")["ipv6_v_siti"] is False


def test_default_route_via_router(tmp_path):
    route = ("00000000000000000000000000000000 00 00000000000000000000000000000000 00 "
             "fe800000000000000000000000000001 00000400 00000001 00000000 00450003     eth0\n")
    st = ipv6.stav(write(tmp_path, GLOBAL_ETH0), write(tmp_path, route, "ipv6_route"))
    assert st["vychozi_trasa"] is True
    via_ts = route.replace("eth0", "tailscale0")
    assert ipv6.default_route_via_router(via_ts) is False


@pytest.fixture
def svc(tmp_path):
    return Services(str(tmp_path))


def health_alerts(svc):
    with svc.db.session() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM alerts WHERE type='health' ORDER BY id")]


ON = {"ipv6_v_siti": True, "adresy": ["2a00:1234::1"], "rozhrani": ["eth0"], "chyba": None}
OFF = {"ipv6_v_siti": False, "adresy": [], "rozhrani": [], "chyba": None}


def test_alert_text_and_type(svc):
    assert ipv6.check(svc.db, 1_000_000, ON) is True
    a = health_alerts(svc)[-1]
    assert a["type"] == "health" and a["title"] == (
        "V síti je zapnuté IPv6 – router rozdává IPv6 DNS operátora (Vodafone) a zařízení se můžou ptát jeho "
        "místo Hlídače (obcházení). "
        "Vypni IPv6 pro domácí síť v routeru (nový profil APN s typem IPv4), postup: README → Varianta B.")
    assert "eth0" in json.loads(a["detail"])["rozhraní"]


def test_alert_at_most_once_per_24h_and_reset(svc):
    t = 1_000_000
    assert ipv6.check(svc.db, t, ON)
    assert not ipv6.check(svc.db, t + 3600, ON)
    assert not ipv6.check(svc.db, t + 86400 - 1, ON)
    assert ipv6.check(svc.db, t + 86400, ON)
    assert len(health_alerts(svc)) == 2
    # vypnuto: žádná zpráva, jen vynulování -> další zapnutí se ohlásí hned
    assert not ipv6.check(svc.db, t + 90000, OFF)
    assert len(health_alerts(svc)) == 2 and svc.db.get_setting("ipv6_alert_ts") == "0"
    assert ipv6.check(svc.db, t + 90060, ON)
    assert len(health_alerts(svc)) == 3


def test_error_state_sends_nothing(svc):
    assert not ipv6.check(svc.db, 1_000_000, {"ipv6_v_siti": False, "chyba": "PermissionError"})
    assert health_alerts(svc) == []


class FakeDNS:
    running = False
    error = None


def test_health_tick_runs_ipv6_check_hourly(svc, tmp_path, monkeypatch):
    monkeypatch.setattr(ipv6, "IF_INET6", write(tmp_path, GLOBAL_ETH0))
    mon = health.HealthMonitor(svc.db, FakeDNS())
    monkeypatch.setattr(mon, "check_power", lambda t: None)
    monkeypatch.setattr(mon, "check_os", lambda t: None)
    mon.tick(1_000_000)
    assert sum(ipv6.ALERT_TITLE == a["title"] for a in health_alerts(svc)) == 1
    mon.tick(1_000_060)            # za minutu se znovu nekontroluje
    mon.tick(1_000_000 + 3600)     # za hodinu ano, ale limit 24 h drží
    assert sum(ipv6.ALERT_TITLE == a["title"] for a in health_alerts(svc)) == 1


def test_stav_page_row(svc, tmp_path, monkeypatch):
    from hlidac import sysinfo
    monkeypatch.setattr(ipv6, "IF_INET6", write(tmp_path, GLOBAL_ETH0))
    info = sysinfo.collect(svc)
    assert info["ipv6"]["ipv6_v_siti"] and any("IPv6" in i for i in info["issues"])
    assert info["ipv6_postup"].endswith("#varianta-b-celá-síť-router-archer-mr600")
    monkeypatch.setattr(ipv6, "IF_INET6", tmp_path / "neni")
    assert not any("IPv6" in i for i in sysinfo.collect(svc)["issues"])


def test_readme_has_ipv6_step_but_not_in_emergency():
    from pathlib import Path
    text = (Path(__file__).resolve().parents[1] / "README.md").read_text(encoding="utf-8")
    var_b = text.split("### Varianta B: celá síť (router Archer MR600)", 1)[1].split("\n## ", 1)[0]
    assert "Vypnout IPv6 pro domácí síť" in var_b and "PDP Type `IPv4`" in var_b and "ipconfig /all" in var_b
    emergency = text.split("## Nouzový postup", 1)[1].split("\n## ", 1)[0]
    assert "IPv6" not in emergency
