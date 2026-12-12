"""Zařízení připojená k routeru (Wi-Fi 2,4/5 GHz, kabel) a historie připojení.

Data se čtou z routeru TP-Link ve stejném přihlášení jako signál LTE (viz lte.RouterSignal),
takže v logu routeru nepřibývají další přihlášení. Výhody proti skenu sítě:
router ví, kdo je připojený právě teď, přes jaké pásmo, a pozná i zařízení,
které na sken neodpovídá.
"""
from __future__ import annotations

import re
import time

CONN_LABELS = {
    "wifi_2g": "Wi-Fi 2,4 GHz",
    "wifi_5g": "Wi-Fi 5 GHz",
    "wifi": "Wi-Fi",
    "guest_2g": "Wi-Fi hosté 2,4 GHz",
    "guest_5g": "Wi-Fi hosté 5 GHz",
    "wired": "kabel",
    "unknown": "neznámé",
}

# X_TP_ConnType z tabulky LAN_HOST_ENTRY - jen záloha, když zařízení není v seznamu Wi-Fi klientů
_CONN_TYPE = {0: "wired", 1: "wifi_2g", 2: "guest_2g", 3: "wifi_5g", 4: "guest_5g"}

# Které položky z routeru čteme. Výslovně jen tyto atributy - nikdy hesla ani klíče Wi-Fi.
QUERY = [
    ("LAN_HOST_ENTRY", ["IPAddress", "MACAddress", "hostName", "X_TP_ConnType", "active"]),
    ("LAN_WLAN_ASSOC_DEV", ["associatedDeviceMACAddress", "X_TP_TotalPacketsSent",
                            "X_TP_TotalPacketsReceived", "X_TP_HostName"]),
    ("LAN_WLAN", ["name", "X_TP_Band", "SSID"]),
]


def norm_mac(mac: str | None) -> str | None:
    if not mac:
        return None
    mac = mac.strip().replace("-", ":").lower()
    return mac if len(mac) == 17 else None


def _as_list(x) -> list:
    if x is None:
        return []
    return x if isinstance(x, list) else [x]


def _int(x, default=None):
    try:
        return int(x)
    except (TypeError, ValueError):
        return default


def parse_clients(host_entries, assoc, wlans) -> list[dict]:
    """Spojí tři tabulky z routeru do seznamu připojených zařízení.

    Pásmo Wi-Fi se bere z rozhraní, ke kterému je klient přidružený (wlan0 = 2,4 GHz,
    wlan5 = 5 GHz podle LAN_WLAN). Knihovna tplinkrouterc6u ho u Archer MR600 hlásí špatně.
    """
    band_by_iface = {}
    for w in _as_list(wlans):
        band = (w.get("X_TP_Band") or "").lower()
        band_by_iface[w.get("name")] = "wifi_5g" if band.startswith("5") else "wifi_2g" if band.startswith("2") else "wifi"

    wifi = {}
    for a in _as_list(assoc):
        mac = norm_mac(a.get("associatedDeviceMACAddress"))
        if mac:
            wifi[mac] = {
                "conn": band_by_iface.get(a.get("X_TP_HostName"), "wifi"),
                "packets_sent": _int(a.get("X_TP_TotalPacketsSent")),
                "packets_received": _int(a.get("X_TP_TotalPacketsReceived")),
            }

    clients: dict[str, dict] = {}
    for h in _as_list(host_entries):
        mac = norm_mac(h.get("MACAddress"))
        if not mac or _int(h.get("active"), 1) == 0:
            continue
        c = {"mac": mac, "ip": (h.get("IPAddress") or "").strip() or None,
             "hostname": (h.get("hostName") or "").strip() or None,
             "conn": _CONN_TYPE.get(_int(h.get("X_TP_ConnType"), -1), "unknown"),
             "packets_sent": None, "packets_received": None}
        if mac in wifi:
            c.update(wifi[mac])
        clients[mac] = c
    for mac, w in wifi.items():  # Wi-Fi klient bez záznamu v tabulce (např. pevná IP)
        if mac not in clients:
            clients[mac] = {"mac": mac, "ip": None, "hostname": None, **w}
    return sorted(clients.values(), key=lambda c: (c["ip"] is None, c["ip"] or "", c["mac"]))


def read_clients(client) -> list[dict]:
    """Přečte klienty z přihlášeného klienta tplinkrouterc6u (řada MR)."""
    act = client.ActItem
    _, values = client.req_act([act(act.GL, oid, attrs=attrs) for oid, attrs in QUERY])
    values = values if isinstance(values, dict) else {}
    return parse_clients(values.get("0"), values.get("1"), values.get("2"))


# ---------------------------------------------------------------- síla signálu klientů (zjištění)
# Podklad pro mapu pokrytí Wi-Fi: vydá MR600 sílu signálu jednotlivých klientů? Jednou denně se
# přečte celý záznam LAN_WLAN_ASSOC_DEV (jen klienti Wi-Fi, ve stejném přihlášení jako měření LTE –
# router pustí jen jedno). Ukládají se jen NÁZVY polí a čísla z polí, která vypadají jako signál.
# Nikdy LAN_WLAN (tam může být klíč Wi-Fi) a nic se nezapisuje do logu (posudek poradce).
WIFI_PROBE_EVERY = 86400
SIGNAL_FIELD = re.compile(r"rssi|signal|strength|snr", re.I)     # síla signálu = podklad pro mapu
LINK_FIELD = re.compile(r"noise|quality|rate", re.I)             # doplňující údaje o spojení
SECRET_FIELD = re.compile(r"key|pass|psk|secret|pin|token", re.I)


_NUM = re.compile(r"-?\d+(?:\.\d+)?")


def _num(x):
    """Číslo i z „-62.5“ nebo „-62 dBm“ (jinak by stránka mylně hlásila, že router signál nevydává)."""
    m = _NUM.search(str(x)) if x is not None else None
    if not m:
        return None
    v = float(m.group())
    return int(v) if v.is_integer() else v


def summarize_assoc(values, ts: int | None = None) -> dict:
    rows = [r for r in _as_list(values) if isinstance(r, dict)]
    names = sorted({str(k) for r in rows for k in r if not SECRET_FIELD.search(str(k))})
    signal = [n for n in names if SIGNAL_FIELD.search(n)]
    link = [n for n in names if LINK_FIELD.search(n) and n not in signal]
    samples = {}
    for n in signal + link:
        nums = [v for v in (_num(r.get(n)) for r in rows) if v is not None]
        samples[n] = nums[:10]
    return {"ts": int(time.time() if ts is None else ts), "clients": len(rows), "fields": names,
            "signal_fields": signal, "link_fields": link, "samples": samples,
            "supported": any(samples.get(n) for n in signal), "error": None}


def probe_assoc(client) -> dict:
    """Celý záznam Wi-Fi klientů v rámci už přihlášeného klienta (žádné další přihlášení)."""
    act = client.ActItem
    _, values = client.req_act([act(act.GL, "LAN_WLAN_ASSOC_DEV")])
    return summarize_assoc(values)


def sync(conn, clients: list[dict], ts: int, own_mac: str | None = None) -> list[dict]:
    """Uloží aktuální stav a zapíše připojení/odpojení. Vrací nové události."""
    from .store import device_for_mac, upsert_device

    own_mac = norm_mac(own_mac)
    prev = {r["mac"]: dict(r) for r in conn.execute("SELECT * FROM router_clients WHERE online=1")}
    known_devices = conn.execute("SELECT COUNT(*) FROM devices WHERE is_self=0").fetchone()[0]
    first_sync = conn.execute("SELECT COUNT(*) FROM router_clients").fetchone()[0] == 0
    events = []
    seen = set()
    for c in clients:
        mac = c["mac"]
        seen.add(mac)
        is_self = mac == own_mac
        dev_id = None
        if c["ip"]:
            # nové zařízení -> upozornění (stejné jako ze skenu sítě), jen ne při úplně prvním běhu
            # první načtení routeru = základ (známá zařízení), i když sken sítě už něco našel
            dev_id = upsert_device(conn, c["ip"], mac, ts, is_self=is_self,
                                   alert_new=known_devices > 0 and not first_sync)
        elif not is_self:
            dev_id = device_for_mac(conn, mac, ts, alert_new=known_devices > 0 and not first_sync)
        if dev_id and c["hostname"]:
            conn.execute("UPDATE devices SET hostname=? WHERE id=? AND hostname IS NULL", (c["hostname"], dev_id))
        was = prev.get(mac)
        conn.execute(
            "INSERT INTO router_clients(mac, device_id, ip, hostname, conn, online, since, first_seen, last_seen, "
            "packets_sent, packets_received) VALUES(?,?,?,?,?,1,?,?,?,?,?) "
            "ON CONFLICT(mac) DO UPDATE SET device_id=COALESCE(excluded.device_id, device_id), "
            "ip=COALESCE(excluded.ip, ip), hostname=COALESCE(excluded.hostname, hostname), conn=excluded.conn, "
            "online=1, since=CASE WHEN online=1 THEN since ELSE excluded.since END, last_seen=excluded.last_seen, "
            "packets_sent=excluded.packets_sent, packets_received=excluded.packets_received",
            (mac, dev_id, c["ip"], c["hostname"], c["conn"], ts, ts, ts, c.get("packets_sent"), c.get("packets_received")),
        )
        if not was:
            events.append(_event(conn, ts, mac, dev_id, "connect" if not first_sync else "present", c))
        elif was.get("conn") != c["conn"]:
            events.append(_event(conn, ts, mac, dev_id, "band", c))
    for mac, was in prev.items():
        if mac not in seen:
            conn.execute("UPDATE router_clients SET online=0 WHERE mac=?", (mac,))
            events.append(_event(conn, ts, mac, was.get("device_id"), "disconnect", was))
    return events


def _event(conn, ts, mac, dev_id, kind, c) -> dict:
    conn.execute(
        "INSERT INTO wifi_events(ts, mac, device_id, event, conn, ip, hostname) VALUES(?,?,?,?,?,?,?)",
        (ts, mac, dev_id, kind, c.get("conn"), c.get("ip"), c.get("hostname")),
    )
    return {"ts": ts, "mac": mac, "device_id": dev_id, "event": kind, "conn": c.get("conn")}


EVENT_LABELS = {
    "connect": "připojeno",
    "disconnect": "odpojeno",
    "present": "připojeno (první načtení)",
    "band": "změna pásma",
}


def current(conn) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT rc.*, v.name, v.vendor, v.is_self, v.random_mac FROM router_clients rc "
        "LEFT JOIN devices v ON v.id = rc.device_id WHERE rc.online=1 ORDER BY rc.conn, rc.ip")]


def events(conn, limit: int = 50, device_id: int | None = None) -> list[dict]:
    where, params = "", []
    if device_id is not None:
        where, params = "WHERE e.device_id=?", [device_id]
    return [dict(r) for r in conn.execute(
        f"SELECT e.*, v.name, v.vendor FROM wifi_events e LEFT JOIN devices v ON v.id = e.device_id "
        f"{where} ORDER BY e.ts DESC, e.id DESC LIMIT ?", (*params, limit))]
