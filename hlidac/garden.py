"""Zahrada a včelín: doporučení z předpovědi a deník prací (od 1.39.0).

Čistá logika nad řádky předpovědi (``weather_forecast``, ``ts`` = konec hodiny) a jednoduchý deník
(tabulka ``garden_log``). Žádné spojení ven, do jiných tabulek se nezapisuje.

- **Včely:** jen víkend, duben až září, aspoň ``BEE_MIN_WINDOW_H`` hodin po sobě bez deště, bouřky,
  silného větru a nárazů.
- **Plodiny:** jen v sezóně plodiny (měsíc a den, bez roku). Den D se doporučí, když všechny úplné noci
  od D do konce předpovědi (aspoň dvě) jsou nad prahem a teplota půdy je nad prahem. Noc dne D jsou
  místní hodiny 0–6 dne D+1, tj. noc PO výsadbě.
- **Teplota půdy:** čidlo (``soil_temp_c``) má přednost, jinak předpověď Open-Meteo v 6 cm. Když není
  ani jedno, výsev s prahem pro půdu se nedoporučí.
- **Připomínky** (řez, česnek) nezávisí na předpovědi, jen na měsíci.

Prahy jsou NÁVRH poradce potvrzený uživatelem 22. 12. 2026, nejsou ověřené na skutečném včelíně ani
zahradě. Předpověď platí pro 2 m nad zemí; přízemní mrazík může přijít i při kladné teplotě.
"""
from __future__ import annotations

import json
import logging
import re
import time
import tomllib
from datetime import date, datetime, timedelta
from pathlib import Path

from . import weather

log = logging.getLogger(__name__)

# ------------------------------------------------------------------ včely
BEE_MIN_C = 15.0            # teplota od (°C)
BEE_MAX_WIND_KMH = 18.0     # 5 m/s
BEE_MAX_GUST_KMH = 36.0
BEE_MAX_PROB = 30.0         # pravděpodobnost srážek (%)
BEE_HOURS = range(9, 18)    # hodina začátku (místní čas), kdy se k úlům chodí
BEE_MIN_WINDOW_H = 2
BEE_SEASON = (4, 9)         # duben až září
FRESH_HOURS = 48            # předpověď je spolehlivá jen tak dlouho; dál jen orientačně

# ------------------------------------------------------------------ plodiny
NIGHT_HOURS = range(0, 7)   # hodiny začátku 0–6: minimum bývá kolem východu slunce
MIN_NIGHT_HOURS = 5         # úplná noc (5 kvůli přechodu na letní čas)
MIN_NIGHTS = 2
SOIL_SENSOR_MAX_AGE = 3 * 3600
SOIL_SENSOR_MIN_READINGS = 6
SOIL_FORECAST_HOURS = 48
SOIL_FORECAST_MIN_HOURS = 36

# Výchozí kalendář plodin: data/garden.toml (součást programu, aktualizace ho přepíše).
# Úpravy uživatele jsou v nastavení (S_CROPS) jako rozdíl proti výchozím hodnotám - viz crops().
S_CROPS = "garden_crops"
SOIL_RANGE = (-5.0, 35.0)      # povolený rozsah prahu půdy (°C)
NIGHT_RANGE = (-20.0, 25.0)    # povolený rozsah prahu nočního minima (°C)


def _md(v) -> tuple[int, int]:
    """[měsíc, den] -> (měsíc, den); neexistující datum vyhodí ValueError."""
    m, d = v
    date(2028, int(m), int(d))     # přestupný rok, aby prošel i 29. únor
    return int(m), int(d)


def _limits(c: dict) -> dict:
    """Ověřená sezóna a prahy; ValueError s českým textem, když nedávají smysl."""
    out = {"earliest": _md(c["earliest"]), "latest": _md(c["latest"]),
           "soil_min_c": float(c["soil_min_c"]), "night_min_c": float(c["night_min_c"])}
    if out["earliest"] > out["latest"]:
        raise ValueError("začátek sezóny je až po jejím konci")
    if not SOIL_RANGE[0] <= out["soil_min_c"] <= SOIL_RANGE[1]:
        raise ValueError(f"teplota půdy musí být {SOIL_RANGE[0]:.0f} až {SOIL_RANGE[1]:.0f} °C")
    if not NIGHT_RANGE[0] <= out["night_min_c"] <= NIGHT_RANGE[1]:
        raise ValueError(f"noční minimum musí být {NIGHT_RANGE[0]:.0f} až {NIGHT_RANGE[1]:.0f} °C")
    return out


def load_crops(path=None) -> list[dict]:
    """Výchozí kalendář z garden.toml. Při chybě prázdný seznam a zápis do logu (včely a deník jedou dál)."""
    path = Path(path) if path else Path(__file__).parent / "data" / "garden.toml"
    try:
        crops = [{"id": str(c["id"]), "name": str(c["name"]), "action": str(c["action"]), **_limits(c)}
                 for c in tomllib.loads(path.read_text(encoding="utf-8"))["crop"]]
        if len({c["id"] for c in crops}) != len(crops):
            raise ValueError("duplicitní id")
        return crops
    except Exception:
        log.exception("Kalendář plodin (%s) se nepodařilo načíst", path)
        return []


CROPS = load_crops()
CROPS_BY_ID = {c["id"]: c for c in CROPS}


def _overrides(raw: str | None) -> dict:
    try:
        v = json.loads(raw or "{}")
    except ValueError:
        v = {}
    return v if isinstance(v, dict) else {}


def page_settings(db) -> tuple[bool, list[dict]]:
    """(zapnutá upozornění, kalendář s úpravami) jedním dotazem - stránka Počasí má strop dotazů do DB."""
    with db.session() as conn:
        rows = {r["key"]: r["value"] for r in conn.execute(
            "SELECT key, value FROM settings WHERE key IN ('garden_enabled', ?)", (S_CROPS,))}
    return rows.get("garden_enabled") == "1", merge_crops(rows.get(S_CROPS))


def crops(db) -> list[dict]:
    """Kalendář s úpravami uživatele."""
    return merge_crops(db.get_setting(S_CROPS))


def merge_crops(raw: str | None) -> list[dict]:
    """Výchozí kalendář + uložené úpravy. Vadná uložená úprava = výchozí hodnoty té plodiny."""
    own, out = _overrides(raw), []
    for c in CROPS:
        item = dict(c, custom=False)
        if c["id"] in own:
            try:
                item.update(_limits(own[c["id"]]), custom=True)
            except (ValueError, TypeError, KeyError):
                log.warning("Uložené prahy plodiny %s jsou vadné, platí výchozí", c["id"])
        out.append(item)
    return out


def _parse_day(text: str) -> tuple[int, int]:
    """„16. 5.“ -> (5, 16)"""
    m = re.fullmatch(r"\s*(\d{1,2})\s*\.\s*(\d{1,2})\s*\.?\s*", text)
    try:
        return _md((m[2], m[1]))
    except (TypeError, ValueError):
        raise ValueError("datum napiš jako den a měsíc, např. 16. 5.") from None


def _parse_temp(text: str) -> float:
    try:
        return float(text.strip().replace(",", ".").replace("−", "-"))
    except ValueError:
        raise ValueError("teplota musí být číslo") from None


def save_crop(db, crop_id: str, earliest: str, latest: str, soil: str, night: str) -> dict:
    """Uloží vlastní sezónu a prahy plodiny. Neplatný vstup vyhodí ValueError a nic nezmění."""
    if crop_id not in CROPS_BY_ID:
        raise ValueError("neznámá plodina")
    new = _limits({"earliest": _parse_day(earliest), "latest": _parse_day(latest),
                   "soil_min_c": _parse_temp(soil), "night_min_c": _parse_temp(night)})
    own = _overrides(db.get_setting(S_CROPS))
    own[crop_id] = new
    db.set_setting(S_CROPS, json.dumps(own))
    return CROPS_BY_ID[crop_id]


def reset_crop(db, crop_id: str) -> dict:
    """Vrátí plodině výchozí hodnoty."""
    if crop_id not in CROPS_BY_ID:
        raise ValueError("neznámá plodina")
    own = _overrides(db.get_setting(S_CROPS))
    own.pop(crop_id, None)
    db.set_setting(S_CROPS, json.dumps(own))
    return CROPS_BY_ID[crop_id]


# (id, měsíc od, měsíc do, text) – nezávisí na předpovědi
REMINDERS = [
    ("rez_jabloni", 1, 3, "Řez jabloní: suchý den bez mrazu, nejlépe v lednu až březnu."),
    ("rez_revy", 2, 3, "Řez vinné révy: před rašením, nejpozději do konce března."),
    ("cesnek", 9, 11, "Výsadba česneku: stroužky do země na podzim, nejpozději do listopadu."),
]

KINDS = ("prohlidka_ulu", "vysev", "vysadba", "sklizen", "rez", "jine")
KIND_LABELS = {"prohlidka_ulu": "prohlídka úlu", "vysev": "výsev", "vysadba": "výsadba",
               "sklizen": "sklizeň", "rez": "řez", "jine": "jiné"}


def _local(ts: int) -> datetime:
    """Začátek hodiny, která končí v ts (předpověď je značená koncem hodiny)."""
    return datetime.fromtimestamp(ts - 3600)


def _in_range(md: tuple[int, int], a: tuple[int, int], b: tuple[int, int]) -> bool:
    return a <= md <= b if a <= b else (md >= a or md <= b)


# ------------------------------------------------------------------ včely
def _hour_ok(r: dict) -> bool:
    t, w, p = r.get("temp_c"), r.get("wind_kmh"), r.get("precip_mm")
    if t is None or w is None or p is None:
        return False
    if t < BEE_MIN_C or w > BEE_MAX_WIND_KMH or p > 0.0:
        return False
    g, prob, code = r.get("gust_kmh"), r.get("precip_prob"), r.get("code")
    if g is not None and g > BEE_MAX_GUST_KMH:
        return False
    if prob is not None and prob > BEE_MAX_PROB:
        return False
    return code not in weather.THUNDER_CODES


def bee_windows(rows: list[dict], now: float) -> list[dict]:
    """Víkendová okna pro prohlídku úlů (nejdelší v každém dni)."""
    by_day: dict[str, list[dict]] = {}
    for r in rows:
        if r["ts"] - 3600 < now:         # hodina, která už začala, se nepočítá
            continue
        loc = _local(r["ts"])
        if loc.weekday() < 5 or loc.hour not in BEE_HOURS or not BEE_SEASON[0] <= loc.month <= BEE_SEASON[1]:
            continue
        by_day.setdefault(loc.strftime("%Y-%m-%d"), []).append(r)
    out = []
    for day in sorted(by_day):
        best: list[dict] = []
        run: list[dict] = []
        for r in sorted(by_day[day], key=lambda x: x["ts"]):
            if _hour_ok(r):
                run = run + [r] if run and r["ts"] - run[-1]["ts"] == 3600 else [r]
            else:
                run = []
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


# ------------------------------------------------------------------ plodiny
def night_minima(rows: list[dict]) -> dict[str, float]:
    """Minimum ÚPLNÝCH nocí: klíč = den D (večer), hodiny 0–6 dne D+1 (místní čas)."""
    hours: dict[str, dict[int, float]] = {}
    for r in rows:
        loc = _local(r["ts"])
        t = r.get("temp_c")
        if loc.hour not in NIGHT_HOURS or t is None:
            continue
        key = (loc - timedelta(days=1)).strftime("%Y-%m-%d")
        hours.setdefault(key, {})[loc.hour] = t
    return {k: min(v.values()) for k, v in hours.items() if len(v) >= MIN_NIGHT_HOURS}


def soil_temp(conn, now: float) -> tuple[float | None, str | None]:
    """(teplota půdy, zdroj 'čidlo' | 'předpověď') nebo (None, None)."""
    now = int(now)
    best = None
    for r in conn.execute(
            "SELECT r.sensor_id, COUNT(*) AS n, AVG(r.value) AS avg, MAX(r.ts) AS last "
            "FROM sensor_readings r JOIN sensors s ON s.id = r.sensor_id "
            "WHERE s.status = 'ok' AND r.metric = 'soil_temp_c' AND r.ts > ? AND r.ts <= ? "
            "GROUP BY r.sensor_id", (now - 86400, now)):
        if r["n"] >= SOIL_SENSOR_MIN_READINGS and now - r["last"] <= SOIL_SENSOR_MAX_AGE:
            if best is None or r["last"] > best["last"]:
                best = r
    if best is not None:
        return round(best["avg"], 1), "čidlo"
    cols = {c[1] for c in conn.execute("PRAGMA table_info(weather_forecast)")}
    if "soil_temp_c" in cols:
        r = conn.execute("SELECT COUNT(*) AS n, AVG(soil_temp_c) AS avg FROM weather_forecast "
                         "WHERE soil_temp_c IS NOT NULL AND ts > ? AND ts <= ?",
                         (now, now + SOIL_FORECAST_HOURS * 3600)).fetchone()
        if r["n"] >= SOIL_FORECAST_MIN_HOURS:
            return round(r["avg"], 1), "předpověď"
    return None, None


def in_season(crop: dict, d: date) -> bool:
    return _in_range((d.month, d.day), crop["earliest"], crop["latest"])


def crop_status(rows: list[dict], crop: dict, soil: float | None, today: date) -> dict | None:
    """Stav plodiny v sezóně: {'ok', 'day', 'night_min', 'reason'}; mimo sezónu None."""
    if not in_season(crop, today):
        return None
    out = {"id": crop["id"], "name": crop["name"], "action": crop["action"], "ok": False, "day": None,
           "night_min": None, "soil": soil, "soil_min_c": crop["soil_min_c"], "night_min_c": crop["night_min_c"]}
    if soil is None:
        out["reason"] = "teplota půdy neznámá"
        return out
    if soil < crop["soil_min_c"]:
        out["reason"] = f"půda {soil:.0f} °C, potřeba od {crop['soil_min_c']:.0f} °C"
        return out
    nights = night_minima(rows)
    for d in sorted(nights):
        dd = datetime.strptime(d, "%Y-%m-%d").date()
        if dd < today or not in_season(crop, dd):
            continue
        later = [nights[k] for k in nights if k >= d]
        if len(later) < MIN_NIGHTS:
            break
        if min(later) >= crop["night_min_c"]:
            out.update(ok=True, day=d, night_min=round(min(later), 1), reason="")
            return out
    known = list(nights.values())
    if len(known) < MIN_NIGHTS:
        out["reason"] = "předpověď nemá dost úplných nocí"
    else:
        out["reason"] = f"noci až {min(known):.0f} °C, potřeba od {crop['night_min_c']:.0f} °C"
    return out


def reminders(today: date) -> list[tuple[str, str]]:
    """Připomínky platné v daném měsíci: [(id, text)]."""
    return [(rid, text) for rid, a, b, text in REMINDERS if a <= today.month <= b]


FRESH_MAX_AGE_H = 6


def is_fresh(enabled: bool, fetched: float, now: float) -> bool:
    return bool(enabled) and fetched > 0 and now - fetched <= FRESH_MAX_AGE_H * 3600


def forecast_fresh(db, now: float) -> bool:
    """Předpověď je zapnutá a stažená nejvýš před FRESH_MAX_AGE_H hodinami."""
    try:
        fetched = float(db.get_setting("weather_fetched") or 0)
    except ValueError:
        fetched = 0
    return is_fresh(weather.enabled(db), fetched, now)


def evaluate(db, now: float | None = None, fresh: bool | None = None, calendar: list[dict] | None = None) -> dict:
    """Vše pro stránku i upozornění. Bez čerstvé předpovědi jen připomínky.
    ``fresh`` a ``calendar`` může předat stránka, která je už načetla (méně dotazů do DB)."""
    now = now or time.time()
    today = datetime.fromtimestamp(now).date()
    out = {"fresh": forecast_fresh(db, now) if fresh is None else fresh, "windows": [], "crops": [], "soil": None, "soil_source": None,
           "soil_moisture": None, "reminders": reminders(today)}
    if not out["fresh"]:
        return out
    with db.session() as conn:
        rows = weather.forecast_rows(conn)
        out["soil"], out["soil_source"] = soil_temp(conn, now)
    moist = [r.get("soil_moisture") for r in rows if r.get("soil_moisture") is not None and r["ts"] > now]
    out["soil_moisture"] = round(100 * sum(moist[:24]) / len(moist[:24]), 0) if moist else None
    out["windows"] = bee_windows(rows, now)
    for c in crops(db) if calendar is None else calendar:
        st = crop_status(rows, c, out["soil"], today)
        if st:
            out["crops"].append(st)
    return out


# ------------------------------------------------------------------ deník
def log_add(db, kind: str, subject: str = "", note: str = "", ts: int | None = None) -> int:
    """Zapíše práci do deníku. Vrací id záznamu. Neznámý druh vyhodí ValueError."""
    if kind not in KINDS:
        raise ValueError(f"Neznámý druh záznamu: {kind}")
    with db.session() as conn:
        cur = conn.execute("INSERT INTO garden_log (ts, kind, subject, note) VALUES (?, ?, ?, ?)",
                           (int(ts or time.time()), kind, subject.strip()[:120], note.strip()[:1000]))
        return int(cur.lastrowid)


def log_list(db, limit: int = 20) -> list[dict]:
    """Nejnovější záznamy deníku."""
    with db.session() as conn:
        rows = [dict(r) for r in conn.execute(
            "SELECT id, ts, kind, subject, note FROM garden_log ORDER BY ts DESC, id DESC LIMIT ?", (limit,))]
    for r in rows:
        r["label"] = KIND_LABELS.get(r["kind"], r["kind"])
        r["when"] = datetime.fromtimestamp(r["ts"]).strftime("%d. %m. %Y %H:%M")
    return rows
