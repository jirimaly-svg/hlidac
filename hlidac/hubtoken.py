"""Token pro čtení dat Hubem (od 1.31.0).

Hub (lokální AI na herním PC) smí Hlídač jen číst, a to jen cesty pod /api/hub/. Token je
náhodný (256 bitů), v databázi je jen jeho SHA-256, a platí jen pro GET z domácí sítě nebo
Tailscale. K nastavení, SMS, routeru ani ke GUI nedá přístup. Hlídač na Hubu nezávisí:
bez tokenu se jen vrací 401."""
from __future__ import annotations

import hmac
import ipaddress
import secrets
import time

from .sensors import token_hash

KEY = "hub_token_hash"
KEY_IP = "hub_token_ip"            # volitelně: token se přijímá jen z téhle adresy
KEY_USED = "hub_token_used"        # čas posledního použití (s), zapisuje se nejvýš za minutu
PREFIX = "hlh_"                    # předpona jen proto, aby šel uniklý token snadno poznat
CGNAT = ipaddress.ip_network("100.64.0.0/10")      # Tailscale
LOCAL_NAMES = {"localhost", "testclient"}          # adresa testovacího klienta, ze sítě nepřijde


def active(db) -> bool:
    return bool(db.get_setting(KEY))


def generate(db) -> str:
    """Vytvoří nový token (starý přestane platit). Vrací ho jen jednou, uložený je jen hash."""
    token = PREFIX + secrets.token_urlsafe(32)
    db.set_setting(KEY, token_hash(token))
    db.set_setting(KEY_USED, "")
    return token


def revoke(db) -> None:
    db.set_setting(KEY, "")
    db.set_setting(KEY_USED, "")


def verify(db, presented: str) -> bool:
    stored = db.get_setting(KEY) or ""
    if not stored or not presented:
        return False
    return hmac.compare_digest(token_hash(presented), stored)


def parse_ip(text: str) -> str | None:
    """Vrací normalizovanou IP adresu, nebo None, když to není adresa."""
    try:
        return str(ipaddress.ip_address((text or "").strip()))
    except ValueError:
        return None


def client_ok(db, ip: str, key_ip: str | None = KEY_IP) -> bool:
    """Token se přijímá jen z domácí sítě, z localhostu a z Tailscale (100.64.0.0/10);
    je-li zadaná adresa Hubu, jen z ní."""
    only = (db.get_setting(key_ip) or "") if key_ip else ""
    if ip in LOCAL_NAMES:
        return not only
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return False
    if isinstance(a, ipaddress.IPv6Address) and a.ipv4_mapped:
        a = a.ipv4_mapped
    if not (a.is_loopback or a.is_private or a.is_link_local or a in CGNAT):
        return False
    return not only or str(a) == only


def touch(db, now: float | None = None) -> None:
    """Zapíše čas posledního použití (nejvýš jednou za minutu, ať se databáze nezatěžuje)."""
    now = int(now or time.time())
    try:
        last = int(db.get_setting(KEY_USED) or 0)
    except ValueError:
        last = 0
    if now - last >= 60:
        db.set_setting(KEY_USED, str(now))


def status(db) -> dict:
    try:
        used = int(db.get_setting(KEY_USED) or 0)
    except ValueError:
        used = 0
    return {"active": active(db), "ip": db.get_setting(KEY_IP) or "", "last_used": used or None}
