"""Dlouhodobé vytížení počítače s Hlídačem (hlavně Raspberry Pi 3B+ s 1 GB RAM).

Každých SAMPLE_EVERY sekund (plánuje ``health.HealthMonitor.tick``, žádné vlákno navíc) jeden řádek do
``system_load``: dostupná paměť (MemAvailable), použitý swap, zátěž za 1 min, vytížení procesoru
(rozdíl dvou čtení /proc/stat), teplota a příznak zpomalení procesoru. Drží se KEEP_DAYS dní
(maže ``store.apply_retention``). Jen měří: nic neinstaluje a systém nemění.

Stránka Stav systému z toho ukáže souhrn za SUMMARY_DAYS dní a slovní vyhodnocení (``summary``),
podle kterého jde rozhodnout o zram, odlehčení Hlídače nebo silnějším počítači. Žádné upozornění.

Mimo Linux nebo bez souboru v /proc a /sys je údaj ``None`` - nic nespadne.
"""
from __future__ import annotations

import logging
import os
import time
from pathlib import Path

from . import sysinfo

log = logging.getLogger(__name__)

PROC_MEMINFO = Path("/proc/meminfo")
PROC_STAT = Path("/proc/stat")
SAMPLE_EVERY = 5 * 60          # s: jeden INSERT za 5 minut (šetří SD kartu)
KEEP_DAYS = 30
SUMMARY_DAYS = 7
MIN_SAMPLES = 12               # pod hodinu měření se nic nevyhodnocuje

# Prahy vyhodnocení (Raspberry Pi 3B+: 1 GB RAM, 4 jádra)
MEM_LOW_KB = 100 * 1024        # dostupná paměť pod 100 MB (5. percentil) = paměti je málo
SWAP_ACTIVE_KB = 32 * 1024     # swap nad 32 MB se počítá jako „swap se používá“ (pár MB zůstává i bez tlaku)
SWAP_TIME_WARN_PCT = 20.0      # swap se používá aspoň 20 % času = paměti je málo
CPU_BUSY_P95_PCT = 80.0        # 95. percentil vytížení procesoru nad 80 % = procesor nestíhá
LOAD_HIGH = 4.0                # medián zátěže nad počtem jader (4) = procesor nestíhá
TEMP_HOT_P95_C = 75.0          # 95. percentil teploty nad 75 °C = blízko zpomalování (80 °C)


def read_meminfo(path: Path = PROC_MEMINFO) -> dict | None:
    """{"mem_total_kb", "mem_avail_kb", "swap_total_kb", "swap_used_kb"} z /proc/meminfo (hodnoty v kB)."""
    try:
        text = path.read_text()
    except OSError:
        return None
    vals: dict[str, int] = {}
    for line in text.splitlines():
        key, _, rest = line.partition(":")
        parts = rest.split()
        if parts:
            try:
                vals[key.strip()] = int(parts[0])
            except ValueError:
                pass
    if "MemAvailable" not in vals:
        return None
    swap_total = vals.get("SwapTotal")
    swap_free = vals.get("SwapFree")
    return {"mem_total_kb": vals.get("MemTotal"), "mem_avail_kb": vals["MemAvailable"],
            "swap_total_kb": swap_total,
            "swap_used_kb": max(0, swap_total - swap_free) if swap_total is not None and swap_free is not None
            else None}


def read_cpu_times(path: Path = PROC_STAT) -> tuple[int, int] | None:
    """(celkem, nečinně) v tikách z řádku „cpu“ v /proc/stat. Guest je už v user, proto jen prvních 8 polí."""
    try:
        with path.open() as f:
            line = f.readline()
    except OSError:
        return None
    parts = line.split()
    if not parts or parts[0] != "cpu" or len(parts) < 5:
        return None
    try:
        nums = [int(x) for x in parts[1:9]]
    except ValueError:
        return None
    idle = nums[3] + (nums[4] if len(nums) > 4 else 0)      # idle + iowait
    return sum(nums), idle


def cpu_percent(prev: tuple[int, int] | None, cur: tuple[int, int] | None) -> float | None:
    """Podíl času, kdy procesor pracoval, mezi dvěma čteními /proc/stat (0–100 %)."""
    if not prev or not cur:
        return None
    total, idle = cur[0] - prev[0], cur[1] - prev[1]
    if total <= 0 or idle < 0:
        return None         # restart systému mezi čteními nebo nesmyslná data
    return round(max(0.0, min(100.0, 100.0 * (total - idle) / total)), 1)


def load1() -> float | None:
    try:
        return round(os.getloadavg()[0], 2)
    except (OSError, AttributeError):
        return None


def throttled_flag(power: dict | None) -> int | None:
    """1 = procesor je právě zpomalený (napětím nebo teplotou), 0 = není, None = nejde zjistit."""
    if not power:
        return None
    return int(bool(power.get("throttled_now") or power.get("temp_limit_now")))


class Sampler:
    """Drží předchozí čtení /proc/stat; první vzorek po startu je bez vytížení procesoru."""

    def __init__(self, stat: Path = PROC_STAT, meminfo: Path = PROC_MEMINFO):
        self.stat, self.meminfo = stat, meminfo
        self._prev_cpu: tuple[int, int] | None = None

    def sample(self, t: float | None = None, power: dict | None = None, temp: float | None = None) -> dict:
        t = time.time() if t is None else t
        cur = read_cpu_times(self.stat)
        cpu = cpu_percent(self._prev_cpu, cur)
        self._prev_cpu = cur
        mem = read_meminfo(self.meminfo) or {}
        return {"ts": int(t), "mem_total_kb": mem.get("mem_total_kb"), "mem_avail_kb": mem.get("mem_avail_kb"),
                "swap_total_kb": mem.get("swap_total_kb"), "swap_used_kb": mem.get("swap_used_kb"),
                "load1": load1(), "cpu_pct": cpu,
                "temp_c": sysinfo.temperature() if temp is None else temp,
                "throttled": throttled_flag(sysinfo.throttled() if power is None else power)}

    def record(self, db, t: float | None = None, **kw) -> dict:
        """Jeden vzorek = jeden INSERT v jedné transakci."""
        s = self.sample(t, **kw)
        with db.session() as conn:
            conn.execute(
                "INSERT INTO system_load(ts, mem_total_kb, mem_avail_kb, swap_total_kb, swap_used_kb, load1, "
                "cpu_pct, temp_c, throttled) VALUES(?,?,?,?,?,?,?,?,?)",
                (s["ts"], s["mem_total_kb"], s["mem_avail_kb"], s["swap_total_kb"], s["swap_used_kb"],
                 s["load1"], s["cpu_pct"], s["temp_c"], s["throttled"]))
        return s


def _pct(values: list, p: float):
    """Percentil metodou nejbližšího pořadí (bez numpy); prázdný seznam = None."""
    if not values:
        return None
    v = sorted(values)
    return v[min(len(v) - 1, max(0, int(round(p * (len(v) - 1)))))]


def summarize(rows: list) -> dict:
    """Souhrn vzorků: medián a 95. percentil (u dostupné paměti 5. percentil - špatný směr je dolů),
    hodiny se zpomalením a slovní vyhodnocení."""
    def col(name):
        return [r[name] for r in rows if r[name] is not None]

    avail, swap, ld, cpu, temp = col("mem_avail_kb"), col("swap_used_kb"), col("load1"), col("cpu_pct"), col("temp_c")
    thr_hours = len({r["ts"] // 3600 for r in rows if r["throttled"]})
    out = {
        "samples": len(rows),
        "first": min((r["ts"] for r in rows), default=None),
        "mem_total_kb": max(col("mem_total_kb"), default=None),
        "mem_avail": {"p50": _pct(avail, 0.5), "p5": _pct(avail, 0.05), "min": min(avail, default=None)},
        "swap_used": {"p50": _pct(swap, 0.5), "p95": _pct(swap, 0.95), "max": max(swap, default=None)},
        "swap_time_pct": round(100.0 * sum(1 for s in swap if s > SWAP_ACTIVE_KB) / len(swap), 1) if swap else None,
        "load1": {"p50": _pct(ld, 0.5), "p95": _pct(ld, 0.95)},
        "cpu_pct": {"p50": _pct(cpu, 0.5), "p95": _pct(cpu, 0.95)},
        "temp_c": {"p50": _pct(temp, 0.5), "p95": _pct(temp, 0.95), "max": max(temp, default=None)},
        "throttled_hours": thr_hours,
        "throttled_known": any(r["throttled"] is not None for r in rows),
    }
    out["verdicts"] = verdicts(out)
    return out


def verdicts(s: dict) -> list[dict]:
    """Slovní vyhodnocení: [{"ok": bool, "text": …}]. Prahy jsou konstanty nahoře."""
    if s["samples"] < MIN_SAMPLES:
        return [{"ok": True, "text": "Zatím málo měření - souhrn bude po první hodině provozu."}]
    out = []
    p5 = s["mem_avail"]["p5"]
    swap_pct = s["swap_time_pct"]
    mem_low = p5 is not None and p5 < MEM_LOW_KB
    swap_hi = swap_pct is not None and swap_pct >= SWAP_TIME_WARN_PCT
    if p5 is None and swap_pct is None:
        pass
    elif mem_low or swap_hi:
        why = []
        if swap_pct is not None:
            why.append(f"swap se používá {_cz(swap_pct, 0)} % času")
        if p5 is not None:
            why.append(f"volno často jen {p5 // 1024} MB")
        out.append({"ok": False, "text": f"Paměti je málo ({', '.join(why)}) – zvážit zram nebo odlehčení."})
    else:
        out.append({"ok": True, "text": "Paměť stačí."})
    cpu95, ld50 = s["cpu_pct"]["p95"], s["load1"]["p50"]
    if (cpu95 is not None and cpu95 >= CPU_BUSY_P95_PCT) or (ld50 is not None and ld50 >= LOAD_HIGH):
        out.append({"ok": False, "text": "Procesor je hodně vytížený – zvážit odlehčení nebo silnější počítač."})
    elif cpu95 is not None or ld50 is not None:
        out.append({"ok": True, "text": "Procesor stačí."})
    t95 = s["temp_c"]["p95"]
    if t95 is not None and t95 >= TEMP_HOT_P95_C:
        out.append({"ok": False, "text": f"Teplota bývá vysoká ({_cz(t95, 1)} °C) – zlepšit chlazení krabičky."})
    if s["throttled_hours"]:
        out.append({"ok": False, "text": f"Procesor byl zpomalený v {s['throttled_hours']} h – zkontrolovat zdroj "
                                         "a chlazení."})
    return out


def _cz(x: float, nd: int) -> str:
    return f"{x:.{nd}f}".replace(".", ",")


def summary(db, now: float | None = None, days: int = SUMMARY_DAYS) -> dict | None:
    """Souhrn za posledních ``days`` dní pro stránku Stav systému. Chyba = None (stránka ukáže „—“)."""
    now = time.time() if now is None else now
    try:
        with db.session() as conn:
            rows = conn.execute("SELECT ts, mem_total_kb, mem_avail_kb, swap_used_kb, load1, cpu_pct, temp_c, "
                                "throttled FROM system_load WHERE ts >= ?", (int(now) - days * 86400,)).fetchall()
        return summarize(rows)
    except Exception:          # noqa: BLE001
        log.exception("Souhrn vytížení se nepodařilo spočítat")
        return None

