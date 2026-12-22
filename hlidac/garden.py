"""Zahrada a včelín: doporučení z předpovědi a deník prací (od 1.39.0).

Čistá logika nad řádky předpovědi (``weather_forecast``, ``ts`` = konec hodiny) a jednoduchý deník
(tabulka ``garden_log``). Žádné spojení ven, žádné zásahy do jiných tabulek.

- K úlům se chodí jen o víkendu, když jsou aspoň ``BEE_MIN_WINDOW_H`` hodin po sobě v pořádku.
- Výsevy a výsadby: první noc, kdy noční minimum dovolí danou plodinu, a to až od jejího nejčasnějšího data.
- Zimní připomínky (řez, výsadba česneku) nezávisí na předpovědi, jen na měsíci.

Všechny prahy jsou VÝCHOZÍ NÁVRH podle zadání uživatele z 22. 12. 2026 a nejsou ověřené na skutečném
včelíně ani na zahradě. Doladit podle zkušenosti.
"""
from __future__ import annotations

from datetime import datetime

BEE_MIN_C = 15.0            # teplota od (°C)
BEE_MAX_WIND_KMH = 18.0     # 5 m/s
BEE_HOURS = range(9, 18)    # místní čas (hodina začátku), kdy se k úlům chodí
BEE_MIN_WINDOW_H = 2
FRESH_HOURS = 48            # předpověď je spolehlivá jen tak dlouho; dál jen orientačně
NIGHT_HOURS = range(0, 6)   # hodiny začátku, ze kterých se bere noční minimum

# Plodiny: noční minimum, od kterého se výsev/výsadba doporučí, a nejčasnější datum (měsíc, den).
# Ledoví svatí (11.–15. 5.) jsou hranice pro citlivé plodiny.
CROPS = {
    "rajčata": {"min_night_c": 10.0, "earliest": (5, 15)},
    "papriky": {"min_night_c": 10.0, "earliest": (5, 15)},
    "okurky": {"min_night_c": 10.0, "earliest": (5, 15)},
    "cibule": {"min_night_c": -2.0, "earliest": (3, 15)},
    "řepa": {"min_night_c": 2.0, "earliest": (4, 1)},
    "brambory": {"min_night_c": 3.0, "earliest": (4, 15)},
    "bylinky": {"min_night_c": 5.0, "earliest": (4, 20)},
}

# Zimní a podzimní připomínky: (měsíc od, měsíc do, text). Nezávisí na předpovědi.
REMINDERS = [
    (1, 3, "Řez jabloní: suchý den bez mrazu, nejlépe v lednu až březnu."),
    (2, 3, "Řez vinné révy: před rašením, nejpozději do konce března."),
    (9, 11, "Výsadba česneku: stroužky do země na podzim, nejpozději do listopadu."),
]

KINDS = ("prohlidka_ulu", "vysev", "vysadba", "sklizen", "rez", "jine")
KIND_LABELS = {"prohlidka_ulu": "prohlídka úlu", "vysev": "výsev", "vysadba": "výsadba",
               "sklizen": "sklizeň", "rez": "řez", "jine": "jiné"}


def _local(ts: int) -> datetime:
    """Začátek hodiny, která končí v ts (předpověď je značená koncem hodiny)."""
    return datetime.fromtimestamp(ts - 3600)


def _hour_ok(r: dict) -> bool:
    t, w, p = r.get("temp_c"), r.get("wind_kmh"), r.get("precip_mm")
    return t is not None and w is not None and p is not None \
        and t >= BEE_MIN_C and w <= BEE_MAX_WIND_KMH and p <= 0.0


def bee_windows(rows: list[dict], now: float) -> list[dict]:
    """Víkendová okna pro prohlídku úlů. Každé okno: den, od–do (hodiny), zda je v čase spolehlivé."""
    by_day: dict[str, list[dict]] = {}
    for r in rows:
        if r["ts"] <= now:
            continue
        loc = _local(r["ts"])
        if loc.weekday() < 5 or loc.hour not in BEE_HOURS:
            continue
        by_day.setdefault(loc.strftime("%Y-%m-%d"), []).append(r)
    out = []
    for day in sorted(by_day):
        hours = sorted(by_day[day], key=lambda x: x["ts"])
        best, run = [], []
        for r in hours:
            if _hour_ok(r) and (not run or r["ts"] - run[-1]["ts"] == 3600):
                run.append(r)
            else:
                run = [r] if _hour_ok(r) else []
            if len(run) > len(best):
                best = list(run)
        if len(best) < BEE_MIN_WINDOW_H:
            continue
        first, last = _local(best[0]["ts"]), _local(best[-1]["ts"])
        out.append({
            "day": day,
            "weekday": "sobota" if first.weekday() == 5 else "neděle",
            "from_h": first.hour,
            "to_h": last.hour + 1,
            "tmax": max(x["temp_c"] for x in best),
            "wind_max": max(x["wind_kmh"] for x in best),
            "fresh": best[-1]["ts"] - now <= FRESH_HOURS * 3600,
        })
    return out


def night_minima(rows: list[dict]) -> dict[str, float]:
    """Noční minimum po dnech (hodiny začátku NIGHT_HOURS, místní čas)."""
    mins: dict[str, float] = {}
    for r in rows:
        loc = _local(r["ts"])
        t = r.get("temp_c")
        if loc.hour not in NIGHT_HOURS or t is None:
            continue
        day = loc.strftime("%Y-%m-%d")
        mins[day] = min(t, mins.get(day, t))
    return mins


def sowing_ready(rows: list[dict], crop: str, today: datetime) -> dict | None:
    """První den od nejčasnějšího data plodiny, kdy noční minimum dovolí výsev nebo výsadbu."""
    spec = CROPS.get(crop)
    if spec is None:
        raise KeyError(crop)
    month, day = spec["earliest"]
    for date_key, t in sorted(night_minima(rows).items()):
        d = datetime.strptime(date_key, "%Y-%m-%d")
        if d < today.replace(hour=0, minute=0, second=0, microsecond=0):
            continue
        if (d.month, d.day) < (month, day) and d.year == today.year:
            continue
        if t >= spec["min_night_c"]:
            return {"crop": crop, "day": date_key, "night_min": round(t, 1),
                    "threshold": spec["min_night_c"]}
    return None


def reminders(today: datetime) -> list[str]:
    """Zimní a podzimní připomínky platné v daném měsíci."""
    return [text for a, b, text in REMINDERS if a <= today.month <= b]


# ------------------------------------------------------------------ deník
def log_add(db, kind: str, subject: str = "", note: str = "", ts: int | None = None) -> int:
    """Zapíše práci do deníku. Vrací id záznamu. Neznámý druh vyhodí ValueError."""
    if kind not in KINDS:
        raise ValueError(f"Neznámý druh záznamu: {kind}")
    import time
    with db.session() as conn:
        cur = conn.execute("INSERT INTO garden_log (ts, kind, subject, note) VALUES (?, ?, ?, ?)",
                           (int(ts or time.time()), kind, subject.strip()[:120], note.strip()[:1000]))
        return int(cur.lastrowid)


def log_list(db, limit: int = 50) -> list[dict]:
    """Nejnovější záznamy deníku."""
    with db.session() as conn:
        rows = [dict(r) for r in conn.execute(
            "SELECT id, ts, kind, subject, note FROM garden_log ORDER BY ts DESC, id DESC LIMIT ?", (limit,))]
    for r in rows:
        r["label"] = KIND_LABELS.get(r["kind"], r["kind"])
        r["when"] = datetime.fromtimestamp(r["ts"]).strftime("%d. %m. %Y %H:%M")
    return rows
