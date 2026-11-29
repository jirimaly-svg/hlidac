"""Linuxové části: ARP z /proc a `ip neigh`, ping, DNS na "auto" adrese, práva dat, CLI import."""
import os
import socket
import stat
import sys

import pytest
from dnslib import DNSRecord

from hlidac import lte, netutil
from hlidac.config import load_config

linux_only = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="jen Linux")

IP_NEIGH = """192.168.1.1 dev enp3s0 lladdr 50:c7:bf:11:22:33 router REACHABLE
192.168.1.40 dev enp3s0 lladdr 00:1a:11:aa:bb:cc STALE
192.168.1.41 dev enp3s0 INCOMPLETE
192.168.1.42 dev enp3s0 FAILED
172.17.0.2 dev docker0 lladdr 02:42:ac:11:00:02 PERMANENT
"""
PROC_ARP = """IP address       HW type     Flags       HW address            Mask     Device
192.168.1.1      0x1         0x2         50:c7:bf:11:22:33     *        enp3s0
192.168.1.41     0x1         0x0         00:00:00:00:00:00     *        enp3s0
192.168.1.40     0x1         0x2         00:1a:11:aa:bb:cc     *        enp3s0
"""
LINUX_PING_LOSS = """PING 1.1.1.1 (1.1.1.1) 56(84) bytes of data.
64 bytes from 1.1.1.1: icmp_seq=1 ttl=57 time=23.4 ms
64 bytes from 1.1.1.1: icmp_seq=3 ttl=57 time=120 ms
64 bytes from 1.1.1.1: icmp_seq=3 ttl=57 time=121 ms (DUP!)

--- 1.1.1.1 ping statistics ---
4 packets transmitted, 2 received, +1 duplicates, 50% packet loss, time 603ms
rtt min/avg/max/mdev = 23.400/88.133/121.000/45.500 ms
"""


def test_parse_ip_neigh_and_proc_arp():
    t = netutil.parse_arp_output(IP_NEIGH)
    assert t["192.168.1.1"] == "50:c7:bf:11:22:33" and t["192.168.1.40"] == "00:1a:11:aa:bb:cc"
    assert "192.168.1.41" not in t and "192.168.1.42" not in t
    assert netutil.parse_proc_net_arp(PROC_ARP) == {
        "192.168.1.1": "50:c7:bf:11:22:33", "192.168.1.40": "00:1a:11:aa:bb:cc"}


def test_read_arp_falls_back_when_commands_missing(monkeypatch):
    monkeypatch.setattr(netutil, "IS_WINDOWS", False)
    monkeypatch.setattr(netutil, "_run", lambda cmd: None)  # ip ani arp nejsou
    t = netutil.read_arp_table()
    assert isinstance(t, dict)  # /proc/net/arp (na Linuxu) nebo prázdno, ale bez výjimky


def test_parse_ping_linux_with_loss_and_dup():
    assert lte.parse_ping(LINUX_PING_LOSS) == [23.4, 120.0, 121.0]
    assert lte.parse_ping("64 bytes from 1.1.1.1: icmp_seq=1 ttl=57 time=35,2 ms") == [35.2]  # cs locale


def test_ping_linux_command_and_missing_binary(monkeypatch):
    monkeypatch.setattr(lte, "IS_WINDOWS", False)
    seen = {}

    class R:
        stdout = LINUX_PING_LOSS

    def fake_run(cmd, **kw):
        seen["cmd"], seen["env"] = cmd, kw.get("env")
        return R()
    monkeypatch.setattr(lte.subprocess, "run", fake_run)
    med, loss, jit = lte.ping("1.1.1.1", 4)
    assert seen["cmd"][:3] == ["ping", "-n", "-c"] and seen["env"]["LC_ALL"] == "C"
    assert med == 120.0 and loss == 25

    def missing(cmd, **kw):
        raise FileNotFoundError(cmd[0])
    monkeypatch.setattr(lte.subprocess, "run", missing)
    assert lte.ping("1.1.1.1", 4) == (None, None, None)


@pytest.mark.skipif(os.name != "posix", reason="práva souborů jen na POSIX")
def test_data_dir_is_private(tmp_path):
    home = tmp_path / "data"
    home.mkdir(mode=0o755)
    (home / "hlidac.db").write_bytes(b"")
    os.chmod(home / "hlidac.db", 0o644)
    load_config(home)
    assert stat.S_IMODE(home.stat().st_mode) == 0o700
    assert stat.S_IMODE((home / "hlidac.db").stat().st_mode) == 0o600
    assert stat.S_IMODE((home / "hlidac.toml").stat().st_mode) == 0o600


def _free_port() -> int:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


@linux_only
def test_dns_auto_waits_for_network_and_follows_ip_change(tmp_path, monkeypatch):
    """listen = "auto": bez sítě čeká, pak poslouchá na IP v LAN a při změně IP se přesune.
    (127.0.0.2 / 127.0.0.3 tu zastupují LAN adresy - na Linuxu patří celé 127/8 smyčce.)"""
    from hlidac import dns_sensor
    port = _free_port()
    (tmp_path / "hlidac.toml").write_text(
        f'[dns]\nlisten="auto"\nport={port}\nupstream=["127.0.0.1:9"]\ntimeout=0.3\n', encoding="utf-8")
    cfg = load_config(tmp_path)

    class Rec:
        def submit(self, ev):
            pass
    ip = {"v": "127.0.0.1"}
    monkeypatch.setattr(dns_sensor.netutil, "local_ip", lambda *a: ip["v"])
    sensor = dns_sensor.DNSSensor(cfg, Rec())
    sensor.WATCH_SECONDS = 3600  # check() voláme ručně
    try:
        sensor.start()
        assert not sensor.running and "Čekám" in sensor.error
        ip["v"] = "127.0.0.2"
        sensor.check()
        assert sensor.running and sensor.address == "127.0.0.2" and sensor.error is None
        reply = DNSRecord.parse(DNSRecord.question("example.cz").send("127.0.0.2", port, timeout=3))
        assert reply.header.rcode == 2  # SERVFAIL - upstream neexistuje, ale senzor odpověděl
        ip["v"] = "127.0.0.3"
        sensor.check()
        assert sensor.address == "127.0.0.3"
        DNSRecord.question("example.cz").send("127.0.0.3", port, timeout=3)
        with pytest.raises(socket.timeout):
            DNSRecord.question("example.cz").send("127.0.0.2", port, timeout=0.5)
    finally:
        sensor.stop()
    assert not sensor.servers


@linux_only
def test_dns_bind_error_explains_linux(tmp_path):
    from hlidac import dns_sensor
    blocker = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    blocker.bind(("127.0.0.1", 0))
    port = blocker.getsockname()[1]
    (tmp_path / "hlidac.toml").write_text(f'[dns]\nlisten="127.0.0.1"\nport={port}\n', encoding="utf-8")
    sensor = dns_sensor.DNSSensor(load_config(tmp_path), None)
    sensor.WATCH_SECONDS = 3600
    try:
        sensor.start()
        assert not sensor.running and "ss -lunp" in sensor.error
    finally:
        sensor.stop()
        blocker.close()


def test_import_cli(tmp_path, capsys):
    from hlidac import import_lte
    csv_text = ("time,place,rsrp,rsrq,snr,latency_ms,download_mbps,error\n"
                "2026-11-20T10:00:00,kuchyň,-95,-12,8.5,60,7.2,\n"
                "2026-11-20T10:01:00,kuchyň,-96,-13,7.0,,,bez internetu\n")
    f = tmp_path / "lte_log.csv"
    f.write_bytes(csv_text.encode("cp1250"))  # starý skript na Windows mohl psát v cp1250
    home = tmp_path / "data"
    assert import_lte.main(["--home", str(home), str(f)]) == 0
    assert "Importováno 2 měření" in capsys.readouterr().out
    assert import_lte.main(["--home", str(home), str(f)]) == 0  # podruhé jen duplicity
    assert "přeskočeno 2" in capsys.readouterr().out
    from hlidac.db import Database
    with Database(home / "hlidac.db").session() as conn:
        assert conn.execute("SELECT place FROM lte_measurements LIMIT 1").fetchone()[0] == "kuchyň"
    assert import_lte.main(["--home", str(home), str(tmp_path / "neni.csv")]) == 1
    assert import_lte.decode("\ufeffa".encode("utf-8")) == "a"
