"""Síťové pomůcky: ARP tabulka, lokální IP, výrobce podle MAC.

Nepotřebuje Npcap ani práva správce: zařízení "probudíme" malým UDP
paketem (systém kvůli tomu sám udělá ARP dotaz) a pak čteme ARP tabulku
systému (`arp -a` na Windows, `ip neigh` na Linuxu).
"""
from __future__ import annotations

import ipaddress
import platform
import re
import socket
import subprocess
import uuid
from concurrent.futures import ThreadPoolExecutor

from netaddr import EUI, NotRegisteredError

IS_WINDOWS = platform.system() == "Windows"

_IP_RE = re.compile(r"\b(\d{1,3}(?:\.\d{1,3}){3})\b")
_MAC_RE = re.compile(r"\b([0-9a-fA-F]{2}(?:[:-][0-9a-fA-F]{2}){5})\b")


def normalize_mac(mac: str) -> str:
    return mac.replace("-", ":").lower()


def parse_arp_output(text: str) -> dict[str, str]:
    """Vrátí {ip: mac}. Funguje pro `arp -a` (Windows v libovolném jazyce),
    `arp -an` i `ip neigh` - hledá na řádku IP a MAC adresu."""
    table: dict[str, str] = {}
    for line in text.splitlines():
        ip_m = _IP_RE.search(line)
        mac_m = _MAC_RE.search(line)
        if not ip_m or not mac_m:
            continue
        ip = ip_m.group(1)
        mac = normalize_mac(mac_m.group(1))
        if mac in ("ff:ff:ff:ff:ff:ff", "00:00:00:00:00:00"):
            continue
        try:
            addr = ipaddress.ip_address(ip)
        except ValueError:
            continue
        if addr.is_multicast or ip.endswith(".255"):
            continue
        table[ip] = mac
    return table


def parse_proc_net_arp(text: str) -> dict[str, str]:
    """/proc/net/arp (Linux) - záloha, když chybí příkazy `ip` i `arp`.
    Neúplné záznamy (flags 0x0, MAC 00:00:...) se vynechají."""
    table: dict[str, str] = {}
    for line in text.splitlines()[1:]:
        parts = line.split()
        if len(parts) < 4 or parts[2] == "0x0":
            continue
        table.update(parse_arp_output(f"{parts[0]} {parts[3]}"))
    return table


def _run(cmd: list[str]) -> str | None:
    try:
        res = subprocess.run(
            cmd, capture_output=True, text=True, timeout=10, errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return res.stdout if res.returncode == 0 else None


def read_arp_table() -> dict[str, str]:
    if IS_WINDOWS:
        out = _run(["arp", "-a"])
        return parse_arp_output(out) if out is not None else {}
    # Linux: `ip -4 neigh` (balík iproute2), starší `arp -an` (net-tools), nakonec /proc/net/arp
    for cmd in (["ip", "-4", "neigh", "show"], ["arp", "-an"]):
        out = _run(cmd)
        if out is not None:
            return parse_arp_output(out)
    try:
        with open("/proc/net/arp", encoding="ascii", errors="replace") as f:
            return parse_proc_net_arp(f.read())
    except OSError:
        return {}


def _default_route_ip() -> str | None:
    """IP rozhraní, přes které vede výchozí cesta. Nic se neodesílá."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.0.2.1", 9))  # TEST-NET, UDP connect paket neposílá
        return s.getsockname()[0]
    except OSError:
        return None
    finally:
        s.close()


# Rozhraní VPN (Linux i Windows): když přes ně vede výchozí cesta, DNS pro domácí síť na nich
# poslouchat nesmí - zařízení v LAN by zůstala bez DNS (posudek S9).
_VPN_IFACE = re.compile(r"^(tun|tap|wg|ppp|tailscale|zt|utun|ipsec|vpn)|wireguard|openvpn|nordlynx|"
                        r"proton|mullvad|tap-windows|wintun|forticlient|anyconnect|cisco", re.I)
_CGNAT = ipaddress.ip_network("100.64.0.0/10")   # Tailscale apod.


# Virtuální rozhraní (Docker, virtuální počítače, hotspot Windows) - domácí síť to není.
# br0 záměrně ne: bývá to skutečná LAN přes most.
_VIRTUAL_IFACE = re.compile(r"^(docker|br-|veth|virbr|vmnet|vboxnet|lxcbr|lxdbr|podman|cni|flannel|"
                            r"vethernet|virtualbox|vmware|local area connection\*)", re.I)


def _ipv4_interfaces() -> list[tuple[str, str, str]]:
    """[(název rozhraní, IPv4, maska)] zapnutých rozhraní. Bez psutil (nebo při chybě) prázdné."""
    try:
        import psutil
        stats = psutil.net_if_stats()
        out = []
        for name, addrs in psutil.net_if_addrs().items():
            if name in stats and not stats[name].isup:
                continue
            out.extend((name, a.address, a.netmask or "") for a in addrs if a.family == socket.AF_INET)
        return out
    except Exception:
        return []


def _lan_candidate(ip: str) -> bool:
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return a.is_private and not a.is_loopback and not a.is_link_local and a not in _CGNAT


def _in_net(ip: str, mask: str, other: str) -> bool:
    try:
        return ipaddress.ip_address(other) in ipaddress.ip_network(f"{ip}/{mask}", strict=False)
    except ValueError:
        return False


_last_lan: str | None = None       # poslední IP v LAN, přes kterou vedla výchozí cesta (bez VPN)
vpn_active = False                 # výchozí cesta teď vede přes VPN (DNS zůstalo v LAN)


def local_ip(hint: str | None = None) -> str:
    """IP tohoto počítače v domácí síti. Normálně rozhraní s výchozí cestou; když ale výchozí
    cesta vede přes VPN (tunel, CGNAT, veřejná adresa), zůstane IP v domácí síti (posudek S9):
    jinak by `listen = "auto"` po zapnutí VPN přesunulo DNS na tunel a domácnost by zůstala
    bez DNS. Pořadí: (1) dosavadní adresa, pokud pořád existuje, (2) rozhraní, v jehož síti
    je router (`hint` = adresa upstreamu), (3) jiné běžné rozhraní v LAN. Nikdy nevyhodí
    výjimku (volá se při startu DNS). Nic se neodesílá."""
    global _last_lan, vpn_active
    ip = None
    try:
        ip = _default_route_ip()
        ifaces = _ipv4_interfaces()
        by_ip = {addr: name for name, addr, _ in ifaces}
        if ip and _lan_candidate(ip) and not _VPN_IFACE.search(by_ip.get(ip, "")):
            _last_lan, vpn_active = ip, False
            return ip
        lan = [(name, addr, mask) for name, addr, mask in ifaces
               if _lan_candidate(addr) and not _VPN_IFACE.search(name) and not _VIRTUAL_IFACE.search(name)]
        if not lan:
            vpn_active = False
            return ip or "127.0.0.1"
        vpn_active = bool(ip)
        if _last_lan and any(addr == _last_lan for _, addr, _ in lan):
            return _last_lan
        if hint:
            for _, addr, mask in lan:
                if mask and _in_net(addr, mask, hint):
                    return addr
        lan.sort(key=lambda t: (not t[1].startswith("192.168."), not t[1].startswith("10."), t[1]))
        return lan[0][1]
    except Exception:
        return ip or "127.0.0.1"


def mac_for_local_ip(ip: str) -> str | None:
    """MAC adresa síťové karty, která má danou IP (Wi-Fi vs. Ethernet vs. virtuální)."""
    try:
        import psutil
    except ImportError:
        return None
    for addrs in psutil.net_if_addrs().values():
        if any(a.family == socket.AF_INET and a.address == ip for a in addrs):
            for a in addrs:
                if a.family == psutil.AF_LINK and a.address:
                    mac = normalize_mac(a.address)
                    if _MAC_RE.fullmatch(mac) and mac != "00:00:00:00:00:00":
                        return mac
    return None


def own_mac() -> str:
    """MAC karty, přes kterou jde provoz do sítě (tu vidí i router).
    uuid.getnode() vrací libovolnou kartu, proto jen jako záloha."""
    mac = mac_for_local_ip(local_ip())
    if mac:
        return mac
    n = uuid.getnode()
    return ":".join(f"{(n >> s) & 0xff:02x}" for s in range(40, -1, -8))


def subnet_hosts(subnet: str) -> list[str]:
    net = ipaddress.ip_network(subnet, strict=False)
    if net.num_addresses > 1024:  # ochrana proti omylem obřímu rozsahu
        raise ValueError(f"Rozsah {subnet} je pro sken příliš velký (max /22)")
    return [str(h) for h in net.hosts()]


def default_subnet() -> str:
    ip = local_ip()
    return str(ipaddress.ip_network(f"{ip}/24", strict=False))


def _poke(ip: str) -> None:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(0.2)
        s.sendto(b"\x00", (ip, 9))  # port 9 = discard; cílem je jen vyvolat ARP
        s.close()
    except OSError:
        pass


def poke_subnet(subnet: str) -> None:
    hosts = subnet_hosts(subnet)
    with ThreadPoolExecutor(max_workers=64) as pool:
        list(pool.map(_poke, hosts))


def is_random_mac(mac: str) -> bool:
    """Lokálně spravovaná (náhodná/soukromá) MAC - telefony, novější Windows."""
    try:
        return bool(int(mac.split(":")[0], 16) & 0x02)
    except (ValueError, IndexError):
        return False


def vendor_for_mac(mac: str) -> str | None:
    if is_random_mac(mac):
        return "Soukromá (náhodná) MAC"
    from . import oui
    try:
        org = oui.lookup(mac)       # aktualizovaná databáze z Nastavení (zná i nové výrobce)
    except Exception:
        org = None
    if org:
        return org
    try:
        return EUI(mac).oui.registration().org
    except (NotRegisteredError, ValueError, IndexError, Exception):
        return None


def reverse_dns(ip: str, server: str, timeout: float = 1.0) -> str | None:
    """Jméno z reverzního DNS - ptáme se přímo routeru (zná jména z DHCP).
    Dotaz jde rovnou na router, ne přes systém, aby se nelogoval jako provoz."""
    from dnslib import DNSRecord, QTYPE

    try:
        q = DNSRecord.question(ipaddress.ip_address(ip).reverse_pointer, "PTR")
        reply = DNSRecord.parse(q.send(server, 53, timeout=timeout))
        for rr in reply.rr:
            if rr.rtype == QTYPE.PTR:
                return str(rr.rdata).rstrip(".") or None
    except Exception:
        return None
    return None
