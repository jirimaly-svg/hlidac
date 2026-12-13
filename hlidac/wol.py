"""Wake-on-LAN: probuzení počítače v síti „magickým paketem“ (6× 0xFF + 16× MAC, UDP port 9).

Paket jde na všesměrovou adresu sítě – uspané PC ho dostane přes síťovou kartu, i když systém spí.
Funguje jen po kabelu a jen když je probouzení zapnuté v BIOSu i v systému (návod: docs/PRIRUCKA.md, sekce Wake-on-LAN).
Nic se nepřijímá a nic neopouští domácí síť."""
from __future__ import annotations

import ipaddress
import logging
import socket

from .netutil import normalize_mac

log = logging.getLogger("hlidac")
PORT = 9


def magic_packet(mac: str) -> bytes:
    m = normalize_mac(mac or "")
    raw = bytes.fromhex(m.replace(":", "")) if m else b""
    if len(raw) != 6 or raw == b"\xff" * 6 or raw == b"\0" * 6 or raw[0] & 1:
        raise ValueError("Neplatná MAC adresa pro probuzení")
    return b"\xff" * 6 + raw * 16


def targets(ip: str | None = None) -> list[str]:
    """Kam paket poslat: obecná všesměrová adresa a všesměrová adresa domácí /24 sítě."""
    out = ["255.255.255.255"]
    for cand in (ip,):
        try:
            if cand:
                net = ipaddress.ip_network(f"{cand}/24", strict=False)
                if net.is_private:
                    out.append(str(net.broadcast_address))
        except ValueError:
            pass
    return list(dict.fromkeys(out))


def wake(mac: str, ip: str | None = None) -> int:
    """Pošle magický paket (3×, UDP se může ztratit). Vrací počet odeslaných paketů."""
    pkt = magic_packet(mac)
    sent = 0
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        for _ in range(3):
            for t in targets(ip):
                try:
                    s.sendto(pkt, (t, PORT))
                    sent += 1
                except OSError as exc:
                    log.warning("Wake-on-LAN na %s se nepodařilo odeslat: %s", t, exc)
    if not sent:
        raise OSError("Paket pro probuzení se nepodařilo odeslat")
    log.info("Wake-on-LAN: probouzím %s", normalize_mac(mac))
    return sent
