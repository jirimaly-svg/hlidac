"""Stav počítače s Hlídačem (stránka /stav): napájení, teplota, místo, paměť, odezva DNS, zálohy,
čekající aktualizace systému (``oscheck.py``), IPv6 v domácí síti (``ipv6.py``).

Hlavně pro Raspberry Pi 3B+, kde je Hlídač jediný DNS domácnosti (audit 7. 12. 2026, posudek poradce):
  - podpětí ze slabého zdroje je nejčastější příčina poškozené SD karty,
  - odezva DNS (``dns_queries.latency_ms``) ukáže, jestli Hlídač nezdržuje internet,
  - záloha na stejné SD kartě nestačí: hlídá se, kdy byla naposledy stažena.

Všechno jen čte. Každý údaj se čte zvlášť a chyba (jiný systém než Raspberry Pi, chybějící soubor, sandbox systemd)
dá jen ``None`` - stránka ukáže „—“ a nic nespadne. Odezva DNS se počítá v SQL (bez smyček v Pythonu,
které by držely GIL a zdržovaly DNS) a výsledek se drží v paměti CACHE_S sekund.
"""
from __future__ import annotations

import logging
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path

from . import backup, ipv6, oscheck

log = logging.getLogger(__name__)

THERMAL = Path("/sys/class/thermal/thermal_zone0/temp")
# firmware Raspberry Pi vystavuje stav napájení i bez vcgencmd (služba má PrivateDevices=yes)
THROTTLED_SYSFS = Path("/sys/devices/platform/soc/soc:firmware/get_throttled")
CACHE_S = 300
TEMP_WARN = 80.0               # °C: od 80 °C Raspberry Pi zpomaluje
DISK_WARN_PCT = 10.0
DISK_WARN_BYTES = 1 << 30      # 1 GB
BACKUP_WARN_DAYS = 7
DNS_SLOW_P95_MS = 300

_cache: dict[str, tuple[float, object]] = {}
_lock = threading.Lock()


def _cached(key: str, fn, now: float):
    with _lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < CACHE_S:
            return hit[1]
    val = fn()
    with _lock:
        _cache[key] = (now, val)
    return val


def clear_cache() -> None:
    with _lock:
        _cache.clear()


def temperature(path: Path = THERMAL) -> float | None:
    try:
        return round(int(path.read_text().strip()) / 1000, 1)
    except (OSError, ValueError):
        return None


def parse_throttled(value: str) -> dict | None:
    """Bity podle dokumentace Raspberry Pi: 0 podpětí teď, 2 zpomaleno teď, 3 teplotní limit teď,
    16/18/19 totéž někdy od startu."""
    try:
        v = int(value.strip().split("=")[-1], 16)
    except (ValueError, AttributeError):
        return None
    return {"raw": hex(v),
            "undervoltage_now": bool(v & 1 << 0), "throttled_now": bool(v & 1 << 2),
            "temp_limit_now": bool(v & 1 << 3),
            "undervoltage_past": bool(v & 1 << 16), "throttled_past": bool(v & 1 << 18),
            "temp_limit_past": bool(v & 1 << 19)}


HWMON = Path("/sys/class/hwmon")
_hwmon_seen_low = False   # podpětí zachycené čidlem od startu Hlídače (čidlo samo historii nemá)


def hwmon_power(root: Path = HWMON) -> dict | None:
    """Podpětí z čidla rpi_volt (in0_lcrit_alarm). Novější jádra (např. 6.18 v Raspberry Pi OS 13)
    už nemají firmware/get_throttled a vcgencmd služba nesmí (PrivateDevices), čidlo ale číst jde."""
    global _hwmon_seen_low
    try:
        for d in sorted(root.iterdir()):
            try:
                if (d / "name").read_text().strip() != "rpi_volt":
                    continue
                now = (d / "in0_lcrit_alarm").read_text().strip() == "1"
            except OSError:
                continue
            _hwmon_seen_low = _hwmon_seen_low or now
            return {"raw": "rpi_volt", "undervoltage_now": now, "throttled_now": False, "temp_limit_now": False,
                    "undervoltage_past": _hwmon_seen_low, "throttled_past": False, "temp_limit_past": False}
    except OSError:
        pass
    return None


def throttled(sysfs: Path = THROTTLED_SYSFS, hwmon: Path = HWMON) -> dict | None:
    try:
        return parse_throttled(sysfs.read_text())
    except OSError:
        pass
    p = hwmon_power(hwmon)
    if p is not None:
        return p
    exe = shutil.which("vcgencmd")
    if not exe:
        return None
    try:
        out = subprocess.run([exe, "get_throttled"], capture_output=True, text=True, timeout=3)
        return parse_throttled(out.stdout) if out.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        return None


def disk(home: Path, db_path: Path) -> dict | None:
    try:
        du = shutil.disk_usage(home)
    except OSError:
        return None
    db = 0
    for suffix in ("", "-wal", "-shm"):
        try:
            db += Path(str(db_path) + suffix).stat().st_size
        except OSError:
            pass
    return {"total": du.total, "free": du.free, "free_pct": round(du.free / du.total * 100, 1) if du.total else None,
            "db": db}


def memory() -> dict | None:
    try:
        import psutil
        vm = psutil.virtual_memory()
        return {"total": vm.total, "available": vm.available, "used_pct": round(vm.percent, 1),
                "boot": int(psutil.boot_time())}
    except Exception:          # noqa: BLE001 - psutil na neobvyklém systému: údaj jen chybí
        return None


def load() -> float | None:
    try:
        return round(os.getloadavg()[0], 2)
    except (OSError, AttributeError):
        return None


def dns_latency(conn, since: int) -> dict | None:
    """Medián a 95. percentil odezvy DNS za období - jen SQL, výsledek pár čísel."""
    try:
        n = conn.execute("SELECT COUNT(*) FROM dns_queries WHERE ts >= ? AND latency_ms IS NOT NULL",
                         (since,)).fetchone()[0]
        if not n:
            return {"count": 0, "p50": None, "p95": None}

        def pct(p: float):
            off = min(n - 1, int(n * p))
            row = conn.execute("SELECT latency_ms FROM dns_queries WHERE ts >= ? AND latency_ms IS NOT NULL "
                               "ORDER BY latency_ms LIMIT 1 OFFSET ?", (since, off)).fetchone()
            return row[0] if row else None
        return {"count": n, "p50": pct(0.5), "p95": pct(0.95)}
    except Exception:          # noqa: BLE001
        log.exception("Odezvu DNS se nepodařilo spočítat")
        return None


def backups(home: Path, db) -> dict:
    items = backup.list_backups(home)
    regular = [b for b in items if b["kind"] == "hlidac"]
    try:
        downloaded = int(db.get_setting("backup_downloaded") or 0) or None
    except (TypeError, ValueError):
        downloaded = None
    out = {"last": regular[0]["ts"] if regular else None, "count": len(items), "downloaded": downloaded,
           "offcard": None, "copy_dir": "", "copy_last": None, "copy_error": ""}
    try:
        out["offcard"] = backup.offcard_last(db)
        out["copy_dir"] = (db.get_setting(backup.S_COPY_DIR) or "").strip()
        if out["copy_dir"]:
            out["copy_last"] = int(db.get_setting(backup.S_COPY_LAST) or 0) or None
            out["copy_error"] = db.get_setting(backup.S_COPY_ERROR) or ""
    except (TypeError, ValueError):
        pass
    return out


def collect(svc, now: float | None = None) -> dict:
    now = time.time() if now is None else now
    cfg = svc.cfg
    info = {
        "temp_c": temperature(),
        "power": throttled(),
        "disk": disk(cfg.home, cfg.db_path),
        "memory": memory(),
        "load": load(),
        "recorder": {"processed": svc.recorder.processed, "dropped": svc.recorder.dropped,
                     "failed": svc.recorder.failed},
        "dns_running": bool(svc.dns.running),
        "backups": backups(cfg.home, svc.db),
        "os": oscheck.read_state(now=now),
        "ipv6": ipv6.stav(),
        "ipv6_postup": ipv6.postup_url(),
    }

    def _lat():
        with svc.db.session() as conn:
            return dns_latency(conn, int(now) - 86400)
    info["dns_latency"] = _cached("dns_latency", _lat, now)
    try:
        from . import weby
        state = weby.load_state(svc.db)
        info["webs_down"] = [s["name"] for s in weby.load_sites(svc.db)
                             if (state.get(s["url"]) or {}).get("alerted")]
    except Exception:          # noqa: BLE001
        info["webs_down"] = []
    info["issues"] = issues(info, now)
    return info


def issues(info: dict, now: float) -> list[str]:
    out = []
    p = info.get("power") or {}
    if p.get("undervoltage_now"):
        out.append("Podpětí právě teď: slabý zdroj nebo kabel. Použij oficiální zdroj 5 V / 2,5 A.")
    elif p.get("undervoltage_past"):
        out.append("Od startu se objevilo podpětí: zdroj nebo kabel nestačí. Hrozí poškození SD karty.")
    t = info.get("temp_c")
    if t is not None and t >= TEMP_WARN:
        out.append(f"Teplota {t} °C: Raspberry Pi zpomaluje. Zkontroluj větrání krabičky.")
    d = info.get("disk")
    if d and (d["free"] < DISK_WARN_BYTES or (d["free_pct"] is not None and d["free_pct"] < DISK_WARN_PCT)):
        out.append("Na kartě dochází místo.")
    lat = info.get("dns_latency") or {}
    if lat.get("p95") is not None and lat["p95"] > DNS_SLOW_P95_MS:
        out.append(f"DNS odpovídá pomalu (95 % dotazů do {lat['p95']} ms).")
    r = info.get("recorder") or {}
    if r.get("dropped") or r.get("failed"):
        out.append("Některé DNS dotazy se nezapsaly do databáze (internet fungoval, chybí jen v historii).")
    for w in info.get("webs_down") or []:
        out.append(f"Web {w} neběží (Nastavení → Hlídání webů).")
    if (info.get("ipv6") or {}).get("ipv6_v_siti"):
        out.append("V domácí síti je zapnuté IPv6: router rozdává IPv6 DNS operátora (Vodafone), zařízení se můžou ptát jeho místo Hlídače "
                   "(README → Varianta B, Vypnout IPv6 pro domácí síť).")
    out.extend(oscheck.issues(info.get("os")))
    b = info.get("backups") or {}
    off = b.get("offcard") or b.get("downloaded")
    if not off or now - off > BACKUP_WARN_DAYS * 86400:
        out.append("Záloha nebyla mimo kartu (stažená nebo zkopírovaná na flashku) déle než 7 dní "
                   "(Nastavení → Zálohy).")
    if b.get("copy_dir"):
        if b.get("copy_error"):
            out.append(f"Kopie záloh do {b['copy_dir']} neproběhla: {b['copy_error']}.")
    return out
