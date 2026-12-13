"""Upozornění „signál LTE je horší než obvykle“ (typ ``lte_degraded``).

Jednou za hodinu (v pravidelné kontrole vlákna upozornění, jako ``activity.py``) se spočítá medián
RSRP a SNR z měření za poslední celou hodinu a porovná se s obvyklou hodnotou STEJNÉ hodiny dne:
pro každý z posledních BASELINE_DAYS dní medián té hodiny a z nich zase medián. Bez aspoň MIN_DAYS
takových dní se nehlásí nic (měřítko by nebylo spolehlivé).

Zhoršení = hodinový medián RSRP horší o víc než ``notify_lte_rsrp_db`` dB (výchozí 6) NEBO SNR
o víc než ``notify_lte_snr_db`` dB (výchozí 4). Upozornění vznikne až po STREAK hodinách zhoršení
po sobě (jedna špatná hodina je běžný výkyv) a nejvýš jednou za REPEAT sekund. Hodina s výpadkem
internetu se nehodnotí (výpadek hlásí ``lte_outage``) a řadu zhoršených hodin přeruší.

K textu se přidá pravděpodobná souvislost: počasí teď (jen se zapnutým počasím) a přepnutí buňky
v posledních CELL_LOOKBACK sekundách (tabulka ``lte_cells``, jinak skok RSRP z ``lte_bunka.rsrp_jumps``).

Jen čte měření a zapisuje do ``alerts`` a ``settings``; na DNS cestu ani na router nesahá.
"""
from __future__ import annotations

import json
import logging
import statistics
from datetime import datetime, timedelta

from .db import now

log = logging.getLogger(__name__)

SETTING_CHECKED = "lte_degraded_checked"   # poslední vyhodnocená hodina (unix, začátek další hodiny)
SETTING_STREAK = "lte_degraded_streak"     # {"hour": unix, "n": počet zhoršených hodin po sobě}
SETTING_ALERTED = "lte_degraded_alerted"   # čas posledního upozornění (unix)

DEFAULT_RSRP_DB = 6.0
DEFAULT_SNR_DB = 4.0
BASELINE_DAYS = 14
MIN_DAYS = 7
MIN_HOUR_N = 5             # tolik měření se signálem v hodině, aby se hodina počítala
STREAK = 2                 # hodin zhoršení po sobě, než přijde upozornění
REPEAT = 24 * 3600         # nejvýš jednou za 24 h
CELL_LOOKBACK = 24 * 3600  # „přepnutí buňky v poslední době“


def _get(conn, key: str) -> str:
    r = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return (r[0] if r else "") or ""


def _set(conn, key: str, value: str) -> None:
    conn.execute("INSERT INTO settings(key, value) VALUES(?, ?) "
                 "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))


def _num(conn, key: str, default: float) -> float:
    try:
        v = float(_get(conn, key))
        return v if v > 0 else default
    except ValueError:
        return default


def thresholds(conn) -> tuple[float, float]:
    return _num(conn, "notify_lte_rsrp_db", DEFAULT_RSRP_DB), _num(conn, "notify_lte_snr_db", DEFAULT_SNR_DB)


def hour_stats(conn, start: int, end: int) -> dict | None:
    """Mediány RSRP a SNR za úsek [start, end). None = málo měření. 'outage' = v úseku byl výpadek."""
    rows = conn.execute("SELECT rsrp, snr, verdict FROM lte_measurements WHERE ts>=? AND ts<? "
                        "AND source='hlidac'", (start, end)).fetchall()
    outage = any(r["verdict"] == "VÝPADEK" for r in rows)
    ok = [r for r in rows if r["verdict"] not in ("VÝPADEK", "BEZ SÍTĚ")]
    rsrp = [r["rsrp"] for r in ok if r["rsrp"] is not None]
    snr = [r["snr"] for r in ok if r["snr"] is not None]
    return {"outage": outage,
            "rsrp": statistics.median(rsrp) if len(rsrp) >= MIN_HOUR_N else None,
            "snr": statistics.median(snr) if len(snr) >= MIN_HOUR_N else None}


def baseline(conn, hour_end: int) -> dict:
    """Obvyklé hodnoty stejné hodiny dne za posledních BASELINE_DAYS dní (místní čas, i přes změnu času).
    Hodnota je None, když dní s daty je méně než MIN_DAYS."""
    end_local = datetime.fromtimestamp(hour_end)
    per = {"rsrp": [], "snr": []}
    for d in range(1, BASELINE_DAYS + 1):
        e = end_local - timedelta(days=d)
        s = e - timedelta(hours=1)
        st = hour_stats(conn, int(s.timestamp()), int(e.timestamp()))
        if st["outage"]:
            continue
        for k in per:
            if st[k] is not None:
                per[k].append(st[k])
    return {k: (statistics.median(v) if len(v) >= MIN_DAYS else None) for k, v in per.items()} | \
        {"days_rsrp": len(per["rsrp"]), "days_snr": len(per["snr"])}


def degradation(cur: dict, base: dict, thr_rsrp: float, thr_snr: float) -> dict | None:
    """O kolik dB je hodina horší (jen veličiny nad prahem). None = v pořádku nebo nejde posoudit."""
    out = {}
    for k, thr in (("rsrp", thr_rsrp), ("snr", thr_snr)):
        if cur.get(k) is None or base.get(k) is None:
            continue
        drop = base[k] - cur[k]
        if drop > thr:
            out[k] = round(drop, 1)
    return out or None


def _fmt(v: float) -> str:
    return f"{v:.0f}".replace("-", "−")


def weather_context(conn, hour_end: int) -> str:
    """Počasí v hodinách se zhoršením. Prázdné, když počasí není zapnuté nebo chybí data."""
    if _get(conn, "weather_enabled") != "1":
        return ""
    try:
        from . import weather
        rows, paths = weather.weather_hours(conn, hour_end - STREAK * 3600)
        conds: set[str] = set()
        seen = False
        for h in range(hour_end - (STREAK - 1) * 3600, hour_end + 3600, 3600):
            w = rows.get(h)
            if w is None:
                continue
            seen = True
            conds |= weather.conditions_of(w, paths.get(h))
        if not seen:
            return ""
        if not conds:
            return "počasí je klidné, příčina asi nebude v něm"
        names = [weather.CONDITIONS[c][0].lower() for c in sorted(conds) if c in weather.CONDITIONS]
        return "teď: " + ", ".join(names)
    except Exception:
        log.exception("Počasí k upozornění na signál nejde načíst")
        return ""


def cell_context(conn, ts: int) -> str:
    """Přepnutí buňky v posledních CELL_LOOKBACK sekundách (z lte_cells, jinak podle skoku RSRP)."""
    from .lte_bunka import cell_summary, rsrp_jumps
    since = ts - CELL_LOOKBACK
    rows = conn.execute("SELECT id, key, first_ts, info FROM lte_cells ORDER BY id DESC LIMIT 20").fetchall()
    for i, r in enumerate(rows):
        if r["first_ts"] < since:
            break
        prev = rows[i + 1] if i + 1 < len(rows) else None
        if prev is not None and prev["key"] != r["key"]:
            try:
                info = json.loads(r["info"] or "{}")
            except ValueError:
                info = {}
            desc = cell_summary(info)
            hours = max(1, round((ts - r["first_ts"]) / 3600))
            return f"router se před {hours} h přepnul na jinou buňku" + (f" ({desc})" if desc else "")
    pts = conn.execute("SELECT ts, rsrp FROM lte_measurements WHERE ts>=? AND source='hlidac' "
                       "AND rsrp IS NOT NULL ORDER BY ts", (since,)).fetchall()
    jumps = [j for j in rsrp_jumps([(p["ts"], p["rsrp"]) for p in pts]) if j["after"] < j["before"]]
    if jumps:
        j = jumps[-1]
        hours = max(1, round((ts - j["ts"]) / 3600))
        return (f"před {hours} h skočil signál z {_fmt(j['before'])} na {_fmt(j['after'])} dBm "
                "– možná přepnutí na jiný vysílač")
    return ""


def check(conn, ts: int | None = None) -> int:
    """Vyhodnotí poslední celou hodinu (jen jednou za hodinu). Vrací počet vytvořených upozornění."""
    from .store import add_alert
    ts = ts or now()
    hour_end = (ts // 3600) * 3600
    if _get(conn, SETTING_CHECKED) == str(hour_end):
        return 0
    _set(conn, SETTING_CHECKED, str(hour_end))
    try:
        streak = json.loads(_get(conn, SETTING_STREAK) or "{}")
    except ValueError:
        streak = {}
    prev_n = int(streak.get("n") or 0) if streak.get("hour") == hour_end - 3600 else 0

    cur = hour_stats(conn, hour_end - 3600, hour_end)
    worse = None
    if not cur["outage"]:
        base = baseline(conn, hour_end)
        thr_rsrp, thr_snr = thresholds(conn)
        worse = degradation(cur, base, thr_rsrp, thr_snr)
    n = prev_n + 1 if worse else 0
    _set(conn, SETTING_STREAK, json.dumps({"hour": hour_end, "n": n}))
    if n < STREAK:
        return 0
    last = int(_get(conn, SETTING_ALERTED) or 0)
    if last and ts - last < REPEAT:
        return 0
    _set(conn, SETTING_ALERTED, str(ts))

    parts, now_txt, usual_txt = [], [], []
    if "rsrp" in worse:
        parts.append(f"RSRP o {worse['rsrp']:g} dB")
        now_txt.append(f"RSRP {_fmt(cur['rsrp'])} dBm")
        usual_txt.append(f"RSRP {_fmt(base['rsrp'])} dBm")
    if "snr" in worse:
        parts.append(f"SNR o {worse['snr']:g} dB")
        now_txt.append(f"SNR {_fmt(cur['snr'])} dB")
        usual_txt.append(f"SNR {_fmt(base['snr'])} dB")
    detail = {"teď (medián hodiny)": ", ".join(now_txt),
              f"obvykle v {datetime.fromtimestamp(hour_end - 3600):%H}–{datetime.fromtimestamp(hour_end):%H} h":
                  ", ".join(usual_txt) + f" (medián {max(base['days_rsrp'], base['days_snr'])} dní)"}
    wx = weather_context(conn, hour_end)
    if wx:
        detail["počasí"] = wx
    cell = cell_context(conn, ts)
    if cell:
        detail["buňka"] = cell
    add_alert(conn, "lte_degraded", "warn",
              f"Signál LTE je {n} h horší než obvykle: " + " a ".join(parts),
              detail=detail, ts=ts)
    return 1
