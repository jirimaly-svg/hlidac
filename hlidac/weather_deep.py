"""Hlubší rozbor vlivu počasí na LTE: zpoždění po dešti, námraza, sezóna (listí), přepínání buněk."""
from __future__ import annotations

import json
import time

from .weather import GUST_KMH, RAIN_MM, THUNDER_CODES, VERDICTS, _Data, _diff, _median, hour_of, is_calm

LAG_RAIN_MM = 1.0            # „pršelo“ pro rozbor zpoždění: aspoň 1 mm/h doma nebo na trase
LAG_BUCKETS = ((1, 1, "1 h po dešti"), (2, 2, "2 h po dešti"), (3, 3, "3 h po dešti"),
               (4, 6, "4–6 h po dešti"), (7, 24, "7–24 h po dešti"))
ICING = (-4.0, 1.0, 92.0)    # námraza: teplota od–do (°C) a vlhkost od (%)
LEAF_MONTHS = range(5, 11)   # květen–říjen: stromy mají listí
MONTHS = ("leden", "únor", "březen", "duben", "květen", "červen", "červenec", "srpen", "září",
          "říjen", "listopad", "prosinec")
SWITCH_MIN_HOURS = 20


def _rain_hour(w: dict | None, path: dict | None) -> bool:
    return bool((w and (w.get("precip_mm") or 0) >= LAG_RAIN_MM) or (path and (path.get("precip_max") or 0) >= LAG_RAIN_MM))


def _dry_hour(w: dict, path: dict | None) -> bool:
    return (w.get("precip_mm") or 0) < RAIN_MM and not (path and (path.get("precip_max") or 0) >= RAIN_MM)


def deep(conn, days: int = 365, now: float | None = None) -> dict:
    """Hlubší rozbor: zpoždění po dešti, námraza, sezóna (listí) a přepínání buněk za počasí.
    Každá část má vlastní ``verdict``; dokud není dost dat, je to 'malo_dat'."""
    now = int(now or time.time())
    d = _Data(conn, days, now)
    return {"days": days, "measurements": d.total, "matched": len(d.meas),
            "lag": _lag(d), "icing": _icing(d), "season": _season(d), "switches": _switches(conn, d, now)}


def _lag(d: _Data) -> dict:
    """Zhoršuje se LTE ještě po dešti (mokré listí, voda na anténě)? Jen suché a jinak klidné hodiny,
    rozdělené podle toho, kolik hodin uplynulo od poslední hodiny s deštěm (doma nebo na trase)."""
    rain = {t for t in set(d.weather) | set(d.paths) if _rain_hour(d.weather.get(t), d.paths.get(t))}
    memo: dict[int, int | None] = {}

    def hours_since_rain(hour):
        if hour not in memo:
            memo[hour] = next((k for k in range(1, 25) if hour - k * 3600 in rain), None)
        return memo[hour]
    buckets = {label: [] for _, _, label in LAG_BUCKETS}
    dry = []                     # aspoň 24 h bez deště: srovnání
    for m in d.meas:
        if not is_calm(m["w"], m["path"]) or not _dry_hour(m["w"], m["path"]):
            continue
        k = hours_since_rain(m["hour"])
        if k is None:
            dry.append(m)
            continue
        for lo, hi, label in LAG_BUCKETS:
            if lo <= k <= hi:
                buckets[label].append(m)
    base = d._summary(dry)
    rows = [d.group(g, label, label, "", baseline=base) for label, g in buckets.items()]
    return {"baseline": base, "rows": rows}


def _icing(d: _Data) -> dict:
    lo, hi, hum = ICING
    ice, frost = [], []
    for m in d.meas:
        t, h = m["w"].get("temp_c"), m["w"].get("humidity")
        if t is None or h is None:
            continue
        if lo <= t <= hi and h >= hum:
            ice.append(m)
        elif t <= 0 and h < 85:
            frost.append(m)
    return {"baseline": d.baseline, "rows": [
        d.group(ice, "namraza", "Možná námraza", f"{lo:g} až {hi:g} °C a vlhkost od {hum:g} %"),
        d.group(frost, "mraz_sucho", "Suchý mráz", "pod nulou, vlhkost pod 85 %")]}


def _season(d: _Data) -> dict:
    """Po měsících (signál a problémy) a srovnání vlivu deště s listím (V–X) a bez listí (XI–IV)."""
    by_month: dict[int, list] = {}
    for m in d.meas:
        by_month.setdefault(m["month"], []).append(m)
    months = []
    for mo in sorted(by_month):
        g = by_month[mo]
        calm = [m for m in g if is_calm(m["w"], m["path"])]
        rain = [m for m in g if (m["w"].get("precip_mm") or 0) >= RAIN_MM]
        months.append({"month": mo, "name": MONTHS[mo - 1], **d._summary(g),
                       "rain_n": len(rain), "rain_snr_diff": _diff(_median(m["snr"] for m in rain),
                                                                   _median(m["snr"] for m in calm))
                       if len(rain) >= 10 and len(calm) >= 10 else None})
    seasons = []
    for key, label, cond in (("listi", "S listím (květen–říjen)", lambda mo: mo in LEAF_MONTHS),
                             ("bez_listi", "Bez listí (listopad–duben)", lambda mo: mo not in LEAF_MONTHS)):
        g = [m for m in d.meas if cond(m["month"])]
        calm = [m for m in g if is_calm(m["w"], m["path"])]
        rain = [m for m in g if (m["w"].get("precip_mm") or 0) >= RAIN_MM]
        base = d._summary(calm)
        row = d.group(rain, key, label, "déšť proti klidu ve stejném období", baseline=base)
        row["calm_snr"] = base["snr"]
        row["months"] = len({m["month"] for m in g})
        seasons.append(row)
    diff = None
    if all(r["verdict"] != "malo_dat" and r["snr_diff"] is not None for r in seasons):
        diff = round(seasons[0]["snr_diff"] - seasons[1]["snr_diff"], 1)
    return {"months": months, "seasons": seasons, "leaf_extra_db": diff}


def _switches(conn, d: _Data, now: int) -> dict:
    """Přepíná router buňky častěji za bouřky, větru nebo deště? Přepnutí na 100 měřených hodin."""
    hours = {m["hour"]: m for m in d.meas}                # měřené hodiny s počasím
    if not hours:
        return {"supported": False, "rows": [], "events": 0}
    first = min(hours) - 3600
    # + poslední buňka před obdobím: jinak by se první přepnutí v období nedalo poznat
    prev = conn.execute("SELECT first_ts, key FROM lte_cells WHERE last_ts<? ORDER BY last_ts DESC LIMIT 1",
                        (first,)).fetchall()
    cells = prev + conn.execute("SELECT first_ts, key FROM lte_cells WHERE last_ts>=? ORDER BY first_ts",
                                (first,)).fetchall()
    if not cells:
        return {"supported": False, "rows": [], "events": 0}
    events: dict[int, int] = {}
    for prev, cur in zip(cells, cells[1:]):
        if cur["key"] != prev["key"]:
            h = hour_of(cur["first_ts"])
            if h in hours:
                events[h] = events.get(h, 0) + 1
    groups = {
        "klid": ("Klidné počasí", lambda w, p: is_calm(w, p)),
        "bourka": ("Bouřka", lambda w, p: w.get("code") in THUNDER_CODES),
        "vitr": ("Silný vítr", lambda w, p: (w.get("gust_kmh") or 0) >= GUST_KMH),
        "dest": ("Déšť", lambda w, p: (w.get("precip_mm") or 0) >= RAIN_MM),
    }
    rows = []
    for key, (label, cond) in groups.items():
        hs = [h for h, m in hours.items() if cond(m["w"], m["path"])]
        n_ev = sum(events.get(h, 0) for h in hs)
        rows.append({"key": key, "label": label, "hours": len(hs), "events": n_ev,
                     "per100": round(100 * n_ev / len(hs), 1) if hs else None})
    calm = rows[0]
    for r in rows[1:]:
        if r["hours"] < SWITCH_MIN_HOURS or calm["hours"] < 2 * SWITCH_MIN_HOURS:
            r["verdict"] = "malo_dat"
        elif r["events"] >= 3 and r["per100"] >= 2 * max(calm["per100"] or 0, 0.5):
            r["verdict"] = "casteji"
        else:
            r["verdict"] = "bez_vlivu"
    calm["verdict"] = "srovnani"
    return {"supported": True, "rows": rows, "events": sum(events.values())}


DEEP_VERDICTS = VERDICTS | {"casteji": "přepíná častěji než za klidu", "srovnani": "srovnání"}


# Rozbor za rok se za hodinu skoro nezmění, a přitom stojí sekundy CPU ve stejném procesu jako DNS
# (posudek 5. 12. 2026): údržba ho přepočítá jednou denně v noci, stránka počítá jen když chybí.
DEEP_CACHE = 30 * 3600      # stránka bere výsledek, dokud není starší než tohle
DEEP_NIGHT = (2, 5)         # místní hodiny, kdy ho přepočítá údržba
DEEP_MIN_AGE = 12 * 3600    # v noci jen když je starší než tohle (jednou za noc)
DEEP_MAX_AGE = 26 * 3600    # starší přepočítat i mimo noc (kdyby údržba v noci neproběhla, např. po restartu Raspberry Pi)


def deep_due(db, now: float | None = None) -> bool:
    now = int(now or time.time())
    try:
        c = json.loads(db.get_setting("weather_deep") or "null")
        age = now - int(c.get("computed") or 0) if isinstance(c, dict) else None
    except (ValueError, TypeError):
        age = None
    if age is None or age < 0 or age >= DEEP_MAX_AGE:
        return True
    hour = time.localtime(now).tm_hour
    return DEEP_NIGHT[0] <= hour < DEEP_NIGHT[1] and age >= DEEP_MIN_AGE


def deep_cached(db, now: float | None = None, force: bool = False) -> dict:
    """Rozbor za rok trvá pár sekund - počítá ho hodinová údržba, stránka jen když v cache chybí."""
    now = int(now or time.time())
    if not force:
        try:
            c = json.loads(db.get_setting("weather_deep") or "null")
        except ValueError:
            c = None
        if isinstance(c, dict) and 0 <= now - int(c.get("computed") or 0) < DEEP_CACHE:
            return c
    with db.session() as conn:
        res = deep(conn, now=now)
    res["computed"] = now
    db.set_setting("weather_deep", json.dumps(res))
    return res
