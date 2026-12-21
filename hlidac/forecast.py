"""Učení z předpovědi: archiv, přesnost, oprava podle vlastní stanice a výhled kvality internetu.

1. **Archiv** - při každém stažení počasí se uloží, co Open-Meteo předpovídalo na hodiny za
   1, 3, 6, 12, 24 a 48 h (``weather_forecast_archive``). Bez archivu by se nedalo zpětně
   zjistit, jak moc se předpověď u tebe plete.
   (Stanice je ve výšce asi 1,5 m u plotu: oprava učí předpověď na poměry u domu, ne na standardní
   měření; vítr tam bývá nižší než ve 10 m.)
2. **Přesnost** - archiv se porovná se skutečností: vlastní stanice Ecowitt (když má dost dat),
   jinak zpětné údaje Open-Meteo (ty jsou ale výstup téhož modelu, takže ukazují jen, jak se
   předpověď mění s blížícím se časem, ne skutečnou chybu u domu).
3. **Oprava předpovědi** - jen podle vlastní stanice (aspoň MIN_STATION_DAYS dní): průměrná
   chyba teploty a nárazů větru zvlášť podle předstihu a části dne, u srážek poměr naměřeno /
   předpovězeno. Obyčejná statistika (MOS), žádná AI. Počítá se v hodinové údržbě.
4. **Výhled kvality internetu** - předpověď (opravená, pokud to jde) + to, co Hlídač zjistil o
   vlivu počasí na LTE + obvyklé vytížení buňky v jednotlivých hodinách dne.
"""
from __future__ import annotations

import json
import logging
import time
from datetime import datetime

log = logging.getLogger(__name__)

LEADS = (1, 3, 6, 12, 24, 48)
ARCHIVE_DAYS = 730
RAIN_MM = 0.2                    # hodina se srážkami (předpověď i skutečnost)
MIN_STATION_HOURS = 7 * 24       # přesnost proti stanici, až má stanice aspoň týden dat
MIN_STATION_DAYS = 14            # oprava předpovědi až po 2 týdnech dat ze stanice
MIN_PAIRS = 30                   # dvojic předpověď/skutečnost v jedné skupině
MIN_RAIN_HOURS = 15
PARTS = (("noc", 0, 6), ("dopoledne", 6, 12), ("odpoledne", 12, 18), ("večer", 18, 24))


def lead_of(ts: int, now: float) -> int:
    return int(-(-(ts - int(now)) // 3600))


def lead_group(lead: int) -> str:
    return "do6" if lead <= 6 else ("do24" if lead <= 24 else "nad24")


LEAD_GROUPS = {"do6": "do 6 h", "do24": "7–24 h", "nad24": "víc než 24 h"}


def local_hour(ts: int) -> int:
    """Místní hodina dne, do které řádek (konec hodiny ``ts``) patří."""
    return datetime.fromtimestamp(ts - 1800).hour


def part_of(ts: int) -> str:
    h = local_hour(ts)
    return next(name for name, a, b in PARTS if a <= h < b)


# ------------------------------------------------------------------ archiv
def archive(conn, rows: list[tuple], now: float) -> int:
    """Řádky z weather.parse_forecast: (ts, temp, vlhkost, srážky, sníh, kód, vítr, nárazy, pravděp.)."""
    out = []
    for r in rows:
        lead = lead_of(r[0], now)
        if lead in LEADS:
            out.append((r[0], lead, int(now), r[1], r[2], r[3], r[4], r[6], r[7], r[8]))
    conn.executemany(
        "INSERT INTO weather_forecast_archive(ts, lead_h, issued, temp_c, humidity, precip_mm, snow_cm, "
        "wind_kmh, gust_kmh, precip_prob) VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(ts, lead_h) DO UPDATE SET "
        "issued=excluded.issued, temp_c=excluded.temp_c, humidity=excluded.humidity, "
        "precip_mm=excluded.precip_mm, snow_cm=excluded.snow_cm, wind_kmh=excluded.wind_kmh, "
        "gust_kmh=excluded.gust_kmh, precip_prob=excluded.precip_prob", out)
    return len(out)


def _station_hours(conn, since: int) -> int:
    return conn.execute("SELECT COUNT(*) FROM weather WHERE source='ecowitt' AND temp_c IS NOT NULL AND ts>=?",
                        (since,)).fetchone()[0]


def _pairs(conn, since: int, until: int, source: str) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT a.ts, a.lead_h, a.temp_c AS f_temp, a.gust_kmh AS f_gust, a.precip_mm AS f_precip, "
        "w.temp_c AS t_temp, w.gust_kmh AS t_gust, w.precip_mm AS t_precip "
        "FROM weather_forecast_archive a JOIN weather w ON w.ts=a.ts AND w.source=? "
        "WHERE a.ts>=? AND a.ts<=?", (source, since, until))]


def _err(pairs, f, t):
    d = [p[f] - p[t] for p in pairs if p[f] is not None and p[t] is not None]
    if not d:
        return None, None, 0
    return round(sum(d) / len(d), 1), round(sum(abs(x) for x in d) / len(d), 1), len(d)


def accuracy(conn, days: int = 90, now: float | None = None) -> dict:
    """Jak moc se předpověď plete podle předstihu (posledních ``days`` dní)."""
    now = int(now or time.time())
    since = now - days * 86400
    source = "ecowitt" if _station_hours(conn, since) >= MIN_STATION_HOURS else "open-meteo"
    pairs = _pairs(conn, since, now, source)
    leads = []
    for lead in LEADS:
        g = [p for p in pairs if p["lead_h"] == lead]
        tb, tm, _ = _err(g, "f_temp", "t_temp")
        gb, gm, _ = _err(g, "f_gust", "t_gust")
        hits = miss = false = 0
        for p in g:
            if p["f_precip"] is None or p["t_precip"] is None:
                continue
            fr, tr = p["f_precip"] >= RAIN_MM, p["t_precip"] >= RAIN_MM
            hits += fr and tr
            miss += tr and not fr
            false += fr and not tr
        rain_n = hits + miss + false
        leads.append({"lead": lead, "n": len(g), "temp_bias": tb, "temp_mae": tm, "gust_bias": gb, "gust_mae": gm,
                      "rain_hits": hits, "rain_miss": miss, "rain_false": false,
                      "rain_score": round(100 * hits / rain_n) if rain_n >= 5 else None})
    archived = conn.execute("SELECT COUNT(*), MIN(ts) FROM weather_forecast_archive").fetchone()
    return {"source": source, "days": days, "leads": leads, "pairs": len(pairs),
            "archived": archived[0], "since": archived[1]}


# ------------------------------------------------------------------ učení opravy
def learn(db, now: float | None = None, days: int = 120) -> dict:
    """Spočítá opravu předpovědi podle vlastní stanice a uloží ji (settings.forecast_model)."""
    now = int(now or time.time())
    since = now - days * 86400
    with db.session() as conn:
        conn.execute("DELETE FROM weather_forecast_archive WHERE ts < ?", (now - ARCHIVE_DAYS * 86400,))
        station_days = conn.execute(
            "SELECT COUNT(DISTINCT date(ts, 'unixepoch', 'localtime')) FROM weather "
            "WHERE source='ecowitt' AND temp_c IS NOT NULL AND ts>=?", (since,)).fetchone()[0]
        pairs = _pairs(conn, since, now, "ecowitt") if station_days >= MIN_STATION_DAYS else []
    model = {"computed": now, "station_days": station_days, "ready": False,
             "temp": {}, "gust": {}, "precip": {}, "pairs": len(pairs)}
    groups: dict[str, list] = {}
    for p in pairs:
        p["group"] = lead_group(p["lead_h"])
        groups.setdefault(f"{p['group']}|{part_of(p['ts'])}", []).append(p)
    for key, g in groups.items():
        for var, f, t in (("temp", "f_temp", "t_temp"), ("gust", "f_gust", "t_gust")):
            bias, _, n = _err(g, f, t)
            if n >= MIN_PAIRS and bias is not None:
                model[var][key] = bias
    for grp in LEAD_GROUPS:
        g = [p for p in pairs if p["group"] == grp and p["f_precip"] is not None and p["t_precip"] is not None
             and (p["f_precip"] >= RAIN_MM or p["t_precip"] >= RAIN_MM)]
        fs, ts = sum(p["f_precip"] for p in g), sum(p["t_precip"] for p in g)
        if len(g) >= MIN_RAIN_HOURS and fs >= 5:
            model["precip"][grp] = round(min(2.0, max(0.5, ts / fs)), 2)
    model["ready"] = bool(model["temp"] or model["gust"] or model["precip"])
    db.set_setting("forecast_model", json.dumps(model))
    return model


def load_model(db) -> dict | None:
    try:
        m = json.loads(db.get_setting("forecast_model") or "null")
    except ValueError:
        return None
    return m if isinstance(m, dict) else None


def correct(rows: list[dict], model: dict | None, now: float | None = None) -> list[dict]:
    """Doplní k řádkům předpovědi ``temp_adj``, ``gust_adj``, ``precip_adj`` (opravené hodnoty)."""
    now = now or time.time()
    for r in rows:
        r["temp_adj"] = r.get("temp_c")
        r["gust_adj"] = r.get("gust_kmh")
        r["precip_adj"] = r.get("precip_mm")
        r["corrected"] = False
        if not model or not model.get("ready"):
            continue
        grp = lead_group(max(1, lead_of(r["ts"], now)))
        key = f"{grp}|{part_of(r['ts'])}"
        tb, gb, pr = model["temp"].get(key), model["gust"].get(key), model["precip"].get(grp)
        if tb is not None and r.get("temp_c") is not None:
            r["temp_adj"] = round(r["temp_c"] - tb, 1)
            r["corrected"] = True
        if gb is not None and r.get("gust_kmh") is not None:
            r["gust_adj"] = round(max(0.0, r["gust_kmh"] - gb), 1)
            r["corrected"] = True
        if pr is not None and r.get("precip_mm") is not None:
            r["precip_adj"] = round(r["precip_mm"] * pr, 1)
            r["corrected"] = True
    return rows


# ------------------------------------------------------------------ výhled kvality internetu
BLOCK_HOURS = 6
DAYS_CS = ("po", "út", "st", "čt", "pá", "so", "ne")


def span_label(start: int, end: int) -> str:
    """„so 5. 12. 12–18 h“ (místní čas; konec o půlnoci = 24 h)."""
    a, b = datetime.fromtimestamp(start), datetime.fromtimestamp(end)
    end_h = b.hour if b.date() == a.date() or b.hour else 24
    return f"{DAYS_CS[a.weekday()]} {a.day}. {a.month}. {a.hour}–{end_h} h"


def outlook(rows: list[dict], effect: dict, now: float | None = None, hours: int = 48) -> dict:
    """Očekávaný podíl problémových měření LTE v příštích hodinách.

    Základ = problémovost za klidného počasí ve stejné hodině dne (obvyklé vytížení buňky).
    Když předpověď hlásí podmínky, u kterých vyhodnocení zjistilo víc problémů („zhoršuje“),
    základ se vynásobí naměřeným poměrem skutečnost / očekávání pro tu podmínku."""
    from . import weather
    now = int(now or time.time())
    rates = effect.get("hourly_rate") or []
    base = effect.get("baseline") or {}
    if len(rates) != 24 or any(r is None for r in rates) or base.get("n", 0) < weather.MIN_N \
            or base.get("days", 0) < weather.MIN_DAYS:
        return {"ready": False}
    factor, signal = {}, set()
    for row in effect.get("rows", []):
        if row["verdict"] == "zhorsuje" and row.get("expected_pct"):
            factor[row["key"]] = max(1.0, row["bad_pct"] / row["expected_pct"])
        elif row["verdict"] == "slabsi_signal":
            signal.add(row["key"])
    labels = {k: label for k, (label, _) in weather.CONDITIONS.items()}
    out = []
    for r in rows:
        if r["ts"] <= now or r["ts"] > now + hours * 3600:
            continue
        w = {"precip_mm": r.get("precip_adj", r.get("precip_mm")), "snow_cm": r.get("snow_cm"),
             "gust_kmh": r.get("gust_adj", r.get("gust_kmh")), "temp_c": r.get("temp_adj", r.get("temp_c"))}
        conds = weather.conditions_of(w)
        if "silny_dest" in conds and "silny_dest" not in factor and "silny_dest" not in signal:
            conds.add("dest")        # o silném dešti zatím nic nevíme - aspoň jako běžný déšť
        mult = max([factor[c] for c in conds if c in factor], default=1.0)
        pct = min(100.0, 100 * rates[local_hour(r["ts"])] * mult)
        out.append({"ts": r["ts"], "pct": round(pct, 1),
                    "worse": sorted(labels[c] for c in conds if c in factor),
                    "weaker": sorted(labels[c] for c in conds if c in signal)})
    if not out:
        return {"ready": False}
    usual = sorted(100 * x for x in rates)
    median = usual[12]
    blocks = []
    for i in range(0, len(out), BLOCK_HOURS):
        g = out[i:i + BLOCK_HOURS]
        pct = round(sum(x["pct"] for x in g) / len(g), 1)
        blocks.append({"start": g[0]["ts"] - 3600, "end": g[-1]["ts"], "pct": pct,
                       "label": span_label(g[0]["ts"] - 3600, g[-1]["ts"]),
                       "worse": sorted({c for x in g for c in x["worse"]}),
                       "weaker": sorted({c for x in g for c in x["weaker"]}),
                       "tone": "bad" if pct >= max(2 * median, median + 15) else
                               ("warn" if pct >= max(1.4 * median, median + 7) else "ok")})
    day = [x for x in out if x["ts"] <= now + 24 * 3600]
    best = None
    for i in range(0, max(0, len(day) - 2)):
        g = day[i:i + 3]
        avg = sum(x["pct"] for x in g) / 3
        if best is None or avg < best["pct"]:
            best = {"start": g[0]["ts"] - 3600, "end": g[-1]["ts"], "pct": round(avg, 1),
                    "label": span_label(g[0]["ts"] - 3600, g[-1]["ts"])}
    return {"ready": True, "hours": out, "blocks": blocks, "best": best, "usual_pct": round(median, 1),
            "weather_known": sorted(labels[k] for k in factor)}
