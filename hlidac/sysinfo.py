"""Stav počítače s Hlídačem (stránka /stav): napájení, teplota, místo, paměť, odezva DNS, zálohy,
čekající aktualizace systému (``oscheck.py``), IPv6 v domácí síti (``ipv6.py``).

Hlavně pro Raspberry Pi 3B+, kde je Hlídač jediný DNS domácnosti (audit 7. 12. 2026, posudek poradce):
  - podpětí ze slabého zdroje je nejčastější příčina poškozené SD karty,
  - odezva DNS (``dns_queries.latency_ms``) ukáže, jestli Hlídač nezdržuje internet; rozbor, proč je
    pomalé (kódy odpovědí, timeouty, domény, přípony, klienti), dělá ``dns_rozbor.py`` (A6),
  - paměť vlastního procesu (RSS) a zápisy na SD kartu (opotřebení karty),
  - záloha na stejné SD kartě nestačí: hlídá se, kdy byla naposledy stažena.

Všechno jen čte. Každý údaj se čte zvlášť a chyba (jiný systém než Raspberry Pi, chybějící soubor, sandbox systemd)
dá jen ``None`` - stránka ukáže „—“ a nic nespadne. Odezva DNS se počítá v hodinové údržbě
(``health.hourly`` → ``dns_rozbor.analyze``, histogramy přes GROUP BY, bez řazení celé tabulky) a výsledek
se ukládá do ``settings`` (klíč ``dns_rozbor``) - zobrazení stránky nad ``dns_queries`` nic nepočítá.
"""
from __future__ import annotations

import json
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
# Práh paměti (A6). Jde změnit v tabulce settings (klíč níž), GUI na to zatím není.
RSS_WARN_MB_KEY, RSS_WARN_MB_DEFAULT = "health_rss_mb", 300       # paměť procesu Hlídače (RSS)
SD_STAT = Path("/sys/block/mmcblk0/stat")                         # SD karta Raspberry Pi
SD_SAMPLES_KEY = "zdravi_sd"     # [[ts, zapsané sektory], ...] po hodinách (údržba)
RSS_KEY = "zdravi_rss"           # {"<začátek hodiny>": špička RSS v bajtech} za 24 h
DNS_KEY = "dns_rozbor"           # rozbor odezvy DNS za 24 h (health.hourly → dns_rozbor.analyze)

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


def setting_int(db, key: str, default: int) -> int:
    try:
        v = int(float(db.get_setting(key) or default))
        return v if v > 0 else default
    except (TypeError, ValueError):
        return default


def load_json(db, key: str, default):
    try:
        v = json.loads(db.get_setting(key) or "null")
        return default if v is None else v
    except (TypeError, ValueError):
        return default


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
        out = {"total": vm.total, "available": vm.available, "used_pct": round(vm.percent, 1),
               "boot": int(psutil.boot_time())}
        try:
            sw = psutil.swap_memory()
            out.update(swap_total=sw.total, swap_used=sw.used)
        except Exception:      # noqa: BLE001
            pass
        return out
    except Exception:          # noqa: BLE001 - psutil na neobvyklém systému: údaj jen chybí
        return None


def load() -> float | None:
    try:
        return round(os.getloadavg()[0], 2)
    except (OSError, AttributeError):
        return None


def process_rss() -> int | None:
    """Paměť, kterou Hlídač právě drží (RSS vlastního procesu, bajty)."""
    try:
        import psutil
        return int(psutil.Process().memory_info().rss)
    except Exception:          # noqa: BLE001
        return None


def rss_record(buckets: dict, rss: int, now: float) -> dict:
    """Zapíše vzorek RSS do hodinových špiček a zahodí starší než 24 h. Vrací nový slovník."""
    hour = str(int(now) // 3600 * 3600)
    out = {k: v for k, v in buckets.items() if k.isdigit() and int(k) > now - 86400}
    out[hour] = max(int(out.get(hour) or 0), int(rss))
    return out


def rss_peak(buckets: dict, now: float, current: int | None = None) -> int | None:
    vals = [int(v) for k, v in buckets.items() if k.isdigit() and int(k) > now - 86400]
    if current is not None:
        vals.append(current)
    return max(vals) if vals else None


def sd_sectors_written(path: Path = SD_STAT) -> int | None:
    """Počet sektorů (512 B) zapsaných na SD kartu od startu systému (7. pole /sys/block/…/stat).
    None = karta mmcblk0 tu není (PC, CI)."""
    try:
        return int(path.read_text().split()[6])
    except (OSError, ValueError, IndexError):
        return None


def sd_written(samples: list, now: float, current: int | None = None) -> dict | None:
    """Zapsané MB za posledních 24 h ze vzorků [ts, sektory]. Po restartu systému čítač začíná od nuly -
    pokles se bere jako „od restartu zapsáno tolik, kolik ukazuje nová hodnota“."""
    pts = sorted((int(t), int(v)) for t, v in samples if t >= now - 86400 - 1800)
    if current is not None:
        pts.append((int(now), int(current)))
    if not pts:
        return None
    total = 0
    for (_, a), (_, b) in zip(pts, pts[1:]):
        total += b - a if b >= a else b
    return {"mb": round(total * 512 / 1_000_000, 1), "hours": round((pts[-1][0] - pts[0][0]) / 3600, 1)}


def dns_latency(conn, since: int) -> dict | None:
    """Medián a 95. percentil odezvy DNS za období. Jeden SQL dotaz: histogram po milisekundách
    (stovky řádků), percentily se dopočítají z něj - bez řazení všech dotazů za období.
    Stránka Stav bere čísla z uloženého rozboru (dns_rozbor), tohle je přesný výpočet pro jedno období."""
    where, args = "ts >= ? AND latency_ms IS NOT NULL", [since]
    try:
        rows = [(r[0], r[1]) for r in conn.execute(
            f"SELECT latency_ms, COUNT(*) FROM dns_queries WHERE {where} GROUP BY latency_ms ORDER BY latency_ms",
            args)]
    except Exception:          # noqa: BLE001
        log.exception("Odezvu DNS se nepodařilo spočítat")
        return None
    n = sum(c for _, c in rows)
    if not n:
        return {"count": 0, "p50": None, "p95": None}

    def pct(p: float):
        off, acc = min(n - 1, int(n * p)), 0
        for v, c in rows:
            acc += c
            if acc > off:
                return v
        return rows[-1][0]
    return {"count": n, "p50": pct(0.5), "p95": pct(0.95)}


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

    db = svc.db
    info["prahy"] = {"dns_ms": DNS_SLOW_P95_MS, "rss_mb": setting_int(db, RSS_WARN_MB_KEY, RSS_WARN_MB_DEFAULT)}
    # odezvu DNS počítá hodinová údržba (health.hourly), tady se jen čte uložený výsledek
    z = load_json(db, DNS_KEY, None)
    info["dns_rozbor"] = z if isinstance(z, dict) and z.get("all") else None
    info["dns_latency"] = (info["dns_rozbor"] or {}).get("all")
    rss = process_rss()
    info["proces"] = {"rss": rss, "peak24": rss_peak(load_json(db, RSS_KEY, {}), now, rss)}
    cur = sd_sectors_written()
    info["sd"] = None if cur is None else sd_written(load_json(db, SD_SAMPLES_KEY, []), now, cur)
    from . import vytizeni
    info["vytizeni"] = _cached("vytizeni", lambda: vytizeni.summary(svc.db, now), now)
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
        out.append(f"DNS odpovídá pomalu (95 % dotazů do {lat['p95']} ms). Rozbor níž: Proč je DNS pomalé.")
    pr = info.get("proces") or {}
    lim = (info.get("prahy") or {}).get("rss_mb", RSS_WARN_MB_DEFAULT)
    if pr.get("rss") and pr["rss"] > lim * 1_000_000:
        out.append(f"Hlídač zabírá {pr['rss'] // 1_000_000} MB paměti (práh {lim} MB). Když to roste dál, "
                   "restartuj ho a pošli log.")
    r = info.get("recorder") or {}
    if r.get("dropped") or r.get("failed"):
        out.append("Některé DNS dotazy se nezapsaly do databáze (internet fungoval, chybí jen v historii).")
    for w in info.get("webs_down") or []:
        out.append(f"Web {w} neběží (Upozornění do mobilu → Hlídání webů).")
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

