"""Hlídání nastavení routeru: zabezpečení Wi-Fi, síť pro hosty, firmware, WPS, vzdálená správa.

Jednou za hodinu (ve stejném přihlášení jako měření LTE) se přečte stav, vyhodnotí se
a porovná s minulým. Změna = upozornění (např. Wi-Fi bez šifrování, zapnutá vzdálená správa).

Čtou se jen vybrané atributy - nikdy hesla ani klíče Wi-Fi. Co Archer MR600 v5 vydává
(LAN_WLAN, LAN_WLAN_GUESTNET, firmware), je ověřené diagnostikou z 27. 11. 2026.
WPS a vzdálenou správu router v ověřených tabulkách nevydává; zkouší se několik možných
míst a když žádné neodpoví, je stav "nezjištěno" (zkusí se znovu za týden).
"""
from __future__ import annotations

import json
import re
import time
from datetime import datetime

WLAN_ATTRS = ["name", "enable", "SSID", "X_TP_Band", "beaconType", "basicEncryptionModes",
              "WPAEncryptionModes", "IEEE11iEncryptionModes", "IEEE11iAuthenticationMode",
              "IEEEWPA3AuthenticationMode", "IEEEWPA3EncryptionModes", "SSIDAdvertisementEnabled",
              "MACAddressControlEnabled", "X_TP_IsolateClients"]

# (oid, typ akce) - kandidáti; z odpovědi se berou jen zapnuto/vypnuto, nic jiného se neukládá
WPS_PROBES = [("LAN_WLAN_WPS", 5), ("LAN_WLAN_WPS", 6), ("WPS_CFG", 1)]
REMOTE_PROBES = [("HTTP_CFG", 1), ("APP_CFG", 1), ("REMOTE_MANAGE_CFG", 1), ("X_TP_REMOTE_MANAGEMENT", 1)]
PROBE_RETRY = 7 * 86400

LEVEL_ORDER = {"high": 0, "warn": 1, "info": 2, "ok": 3}


def _band(w: dict) -> str:
    b = (w.get("band") or "").replace(" ", "")
    return {"2.4GHz": "2,4 GHz", "5GHz": "5 GHz", "6GHz": "6 GHz"}.get(b, b or w.get("name") or "")


def _as_list(x):
    return [] if x is None else x if isinstance(x, list) else [x]


def wifi_security(w: dict) -> tuple[str, str]:
    """(popis zabezpečení, úroveň) z atributů LAN_WLAN."""
    beacon = (w.get("beaconType") or "").lower()
    wpa3 = bool((w.get("IEEEWPA3AuthenticationMode") or "").strip()) or "wpa3" in beacon
    enc = (w.get("IEEE11iEncryptionModes") or w.get("WPAEncryptionModes") or "").lower()
    if beacon in ("none", "") and not wpa3:
        return "bez šifrování", "high"
    if beacon == "basic":
        wep = "wep" in (w.get("basicEncryptionModes") or "").lower()
        return ("WEP (zastaralé, prolomitelné)" if wep else "bez šifrování"), "high"
    if beacon == "wpa":
        return "WPA (zastaralé)", "high"
    if wpa3 and "11i" in beacon:
        label, level = "WPA2/WPA3", "ok"
    elif wpa3:
        label, level = "WPA3", "ok"
    elif beacon == "wpaand11i":
        label, level = "WPA/WPA2 (smíšené, zbytečně povoluje staré WPA)", "warn"
    elif beacon == "11i":
        label, level = "WPA2", "ok"
    else:
        return f"neznámé ({w.get('beaconType')})", "info"
    if "tkip" in enc:
        return label + " s TKIP (zastaralé)", "warn"
    return label + (" AES" if "aes" in enc else ""), level


def _bool(v) -> bool | None:
    if v is None or v == "":
        return None
    return str(v).strip().lower() in ("1", "true", "on", "enable", "enabled", "yes")


def _find_flag(values, words: tuple[str, ...]) -> bool | None:
    """V odpovědi routeru najde atribut typu enable/enabled u daného tématu (remote, wps)."""
    for item in _as_list(values):
        if not isinstance(item, dict):
            continue
        for k, v in item.items():
            kl = k.lower()
            if any(w in kl for w in words) and ("enable" in kl or kl.endswith("enabled")):
                b = _bool(v)
                if b is not None:
                    return b
        if words == ("wps",) and "enable" in item:   # LAN_WLAN_WPS: přímo {"enable": "1"}
            b = _bool(item["enable"])
            if b is not None:
                return b
    return None


def firmware_build_date(version: str | None) -> str | None:
    """'1.7.0 ... Build 260518 Rel.67803n' -> '2026-05-18'."""
    m = re.search(r"Build\s+(\d{2})(\d{2})(\d{2})", version or "")
    if not m:
        return None
    try:
        return datetime(2000 + int(m[1]), int(m[2]), int(m[3])).strftime("%Y-%m-%d")
    except ValueError:
        return None


def read_config(client, probe_state: dict) -> dict:
    """Přečte stav nastavení z přihlášeného klienta tplinkrouterc6u."""
    act = client.ActItem
    cfg: dict = {"ts": int(time.time())}
    _, values = client.req_act([act(act.GL, "LAN_WLAN", attrs=WLAN_ATTRS)])
    cfg["wifi"] = []
    for w in _as_list(values):
        sec, level = wifi_security(w)
        cfg["wifi"].append({
            "name": w.get("name"), "band": w.get("X_TP_Band"), "ssid": w.get("SSID"),
            "enabled": _bool(w.get("enable")), "security": sec, "level": level,
            "hidden": _bool(w.get("SSIDAdvertisementEnabled")) is False,
            "mac_filter": _bool(w.get("MACAddressControlEnabled")),
        })
    try:
        _, g = client.req_act([act(act.GL, "LAN_WLAN_GUESTNET", attrs=["enable", "name"])])
        cfg["guest"] = [bool(_bool(x.get("enable"))) for x in _as_list(g)]
    except Exception:
        cfg["guest"] = None
    try:
        fw = client.get_firmware()
        cfg["firmware"] = {"model": getattr(fw, "model", None), "hardware": getattr(fw, "hardware_version", None),
                           "version": getattr(fw, "firmware_version", None)}
    except Exception:
        cfg["firmware"] = None
    for key, probes, words in (("wps", WPS_PROBES, ("wps",)), ("remote", REMOTE_PROBES, ("remote",))):
        cfg[key] = _probe(client, act, key, probes, words, probe_state)
    return cfg


def _probe(client, act, key, probes, words, state) -> bool | None:
    known = state.get(key)
    if known == "none" and time.time() - state.get(key + "_ts", 0) < PROBE_RETRY:
        return None
    order = [p for p in probes if f"{p[0]}|{p[1]}" == known] + [p for p in probes if f"{p[0]}|{p[1]}" != known]
    for oid, typ in order:
        try:
            _, values = client.req_act([act(typ, oid)])
        except Exception:
            continue
        flag = _find_flag(values, words)
        if flag is not None:
            state[key] = f"{oid}|{typ}"
            return flag
    state[key], state[key + "_ts"] = "none", time.time()
    return None


# ---------------------------------------------------------------- vyhodnocení

def evaluate(cfg: dict) -> list[dict]:
    """Seznam zjištění {key, level, title}. level: high | warn | info | ok."""
    out = []
    for w in cfg.get("wifi") or []:
        band = _band(w)
        if not w.get("enabled"):
            out.append({"key": f"wifi:{w['name']}", "level": "ok", "title": f"Wi-Fi {band}: vypnutá"})
            continue
        out.append({"key": f"wifi:{w['name']}", "level": w["level"], "title": f"Wi-Fi {band}: {w['security']}"})
        if w.get("hidden"):
            out.append({"key": f"hidden:{w['name']}", "level": "info",
                        "title": f"Wi-Fi {band}: skrytý název sítě (nechrání, jen komplikuje připojení)"})
    guest = cfg.get("guest")
    if guest is not None:
        on = any(guest)
        out.append({"key": "guest", "level": "info" if on else "ok",
                    "title": "Síť pro hosty: zapnutá" if on else "Síť pro hosty: vypnutá"})
    wps = cfg.get("wps")
    out.append({"key": "wps", "level": "info" if wps is None else ("warn" if wps else "ok"),
                "title": "WPS: nezjištěno – zkontroluj ručně (Advanced → Wireless → WPS)" if wps is None
                else ("WPS: zapnuté – doporučuji vypnout" if wps else "WPS: vypnuté")})
    rem = cfg.get("remote")
    out.append({"key": "remote", "level": "info" if rem is None else ("high" if rem else "ok"),
                "title": "Vzdálená správa: nezjištěno – zkontroluj ručně (Advanced → System Tools → Administration)"
                if rem is None else ("Vzdálená správa: ZAPNUTÁ – přihlašovací stránka je vidět z internetu"
                                     if rem else "Vzdálená správa: vypnutá")})
    fw = cfg.get("firmware") or {}
    if fw.get("version"):
        built = firmware_build_date(fw["version"])
        old = built and (datetime.now() - datetime.fromisoformat(built)).days > 365
        out.append({"key": "firmware", "level": "info" if old else "ok",
                    "title": f"Firmware {fw['version'].split(' ')[0]}" + (f" z {built}" if built else "")
                    + (" – starší než rok, zkontroluj aktualizace" if old else "")})
    return sorted(out, key=lambda f: (LEVEL_ORDER.get(f["level"], 9), f["key"]))


def changes(prev: dict | None, cur: dict) -> list[tuple[str, str]]:
    """Změny důležité pro bezpečnost: [(závažnost, text)]."""
    if not prev:
        return []
    out = []
    pw = {w["name"]: w for w in prev.get("wifi") or []}
    for w in cur.get("wifi") or []:
        p = pw.get(w["name"])
        band = _band(w)
        if not p:
            continue
        if p.get("security") != w.get("security") and w.get("enabled"):
            out.append((w["level"] if w["level"] in ("high", "warn") else "warn",
                        f"Wi-Fi {band}: zabezpečení změněno z „{p.get('security')}“ na „{w.get('security')}“"))
        if p.get("ssid") != w.get("ssid"):
            out.append(("warn", f"Wi-Fi {band}: název sítě změněn na „{w.get('ssid')}“"))
        if not p.get("enabled") and w.get("enabled"):
            out.append(("info", f"Wi-Fi {band}: zapnuta"))
    if prev.get("guest") is not None and cur.get("guest") is not None and not any(prev["guest"]) and any(cur["guest"]):
        out.append(("warn", "Síť pro hosty byla zapnuta"))
    if prev.get("wps") is False and cur.get("wps") is True:
        out.append(("warn", "WPS bylo zapnuto"))
    if prev.get("remote") is not True and cur.get("remote") is True:
        out.append(("high", "Vzdálená správa routeru byla ZAPNUTA – přihlášení je dostupné z internetu"))
    pf, cf = (prev.get("firmware") or {}).get("version"), (cur.get("firmware") or {}).get("version")
    if pf and cf and pf != cf:
        out.append(("info", f"Firmware routeru změněn: {pf.split(' ')[0]} → {cf.split(' ')[0]}"))
    return out


def store(db, conn, cfg: dict) -> list[tuple[str, str]]:
    """Uloží stav, z rozdílu vytvoří upozornění (typ router_config). Vrací změny."""
    from .store import add_alert
    row = conn.execute("SELECT value FROM settings WHERE key='router_config'").fetchone()
    prev = json.loads(row[0]) if row and row[0] else None
    found = changes(prev, cfg)
    if prev is None:  # první kontrola: hlásí jen vážné problémy, které už existují
        found = [("high", "Kontrola routeru: " + f["title"]) for f in evaluate(cfg) if f["level"] == "high"]
    for severity, text in found:
        add_alert(conn, "router_config", severity, text, detail={"source": "router"}, ts=cfg["ts"])
    conn.execute("INSERT INTO settings(key, value) VALUES('router_config', ?) "
                 "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (json.dumps(cfg, ensure_ascii=False),))
    return found


def load(db) -> dict | None:
    raw = db.get_setting("router_config")
    return json.loads(raw) if raw else None
