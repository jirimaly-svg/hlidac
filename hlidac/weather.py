"""Počasí u měření LTE: zhoršuje déšť, sníh, vítr nebo mráz internet doma?

Zdroj zatím jen Open-Meteo (zdarma, bez klíče): hodinová data pro souřadnice obce. Později
k němu přibude vlastní meteostanice (Ecowitt) jako další ``source`` ve stejné tabulce - pro
vyhodnocení má pak přednost, protože měří přímo u domu.

Je to nové odchozí spojení (api.open-meteo.com, při nastavení obce i geocoding-api.open-meteo.com),
proto je ve výchozím stavu vypnuté a zapíná se na stránce Připojení. Ven jde jen poloha obce
(zaokrouhlená na 2 desetinná místa, tj. ~1 km), nic o síti ani zařízeních.

Na DNS cestu nesahá: stahuje se v hodinové údržbě (vlákno maintenance) a každá chyba
skončí jen tím, že data chybí (``settings.weather_error``).

Open-Meteo: hodinový údaj s časem T platí pro hodinu PŘED T (srážky = součet za T-1h..T,
nárazy = maximum za tu hodinu). Měření LTE v čase t proto patří k řádku s nejbližším
celým časem hodiny ``>= t``.
"""
from __future__ import annotations

import json
import logging
import statistics
import time
import urllib.error
import urllib.parse
import urllib.request

log = logging.getLogger(__name__)

FETCH_EVERY = 3300          # stahovat zhruba jednou za hodinu (údržba běží po hodině)
BACKFILL_DAYS = 92          # při prvním stažení: maximum, které Open-Meteo vrátí zpětně
RECENT_DAYS = 2             # pak už jen poslední dny (přepíší se zpřesněné hodnoty)
RESPONSE_LIMIT = 2_000_000
SOURCE_PRIORITY = ("ecowitt", "open-meteo")   # vlastní stanice má přednost

FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
HOURLY = ("temperature_2m", "relative_humidity_2m", "precipitation", "snowfall",
          "weather_code", "wind_speed_10m", "wind_gusts_10m")
FORECAST_EXTRA = ("precipitation_probability",)
CURRENT = ("temperature_2m", "relative_humidity_2m", "precipitation", "snowfall", "weather_code",
           "wind_speed_10m", "wind_gusts_10m")
FORECAST_DAYS = 3

# Varování z předpovědi na příštích WARN_HOURS hodin (jen když si je uživatel zapne).
WARN_HOURS = 6
WARN_REPEAT = 12 * 3600       # stejný druh varování nejdřív po 12 hodinách
WARN_RAIN_MM = 4.0
WARN_GUST_KMH = 60.0
WARN_SNOW_CM = 1.0
THUNDER_CODES = (95, 96, 99)
WARNINGS = {      # druh -> (název, podmínka vyhodnocení LTE, ke které patří)
    "bourka": ("Bouřka", "silny_dest"),
    "dest": ("Silný déšť", "silny_dest"),
    "vitr": ("Silný vítr", "vitr"),
    "snih": ("Sněžení", "snih"),
}

# Kódy počasí WMO (Open-Meteo) česky
WMO = {0: "jasno", 1: "skoro jasno", 2: "polojasno", 3: "zataženo", 45: "mlha", 48: "mlha s námrazou",
       51: "slabé mrholení", 53: "mrholení", 55: "silné mrholení", 56: "mrznoucí mrholení",
       57: "silné mrznoucí mrholení", 61: "slabý déšť", 63: "déšť", 65: "silný déšť",
       66: "mrznoucí déšť", 67: "silný mrznoucí déšť", 71: "slabé sněžení", 73: "sněžení",
       75: "silné sněžení", 77: "sněhová zrna", 80: "přeháňky", 81: "silné přeháňky",
       82: "prudké přeháňky", 85: "sněhové přeháňky", 86: "silné sněhové přeháňky",
       95: "bouřka", 96: "bouřka s kroupami", 99: "silná bouřka s kroupami"}


def describe(code) -> str:
    try:
        return WMO.get(int(code), "")
    except (TypeError, ValueError):
        return ""

# Hranice podmínek (za hodinu). Podmínky se mohou překrývat (déšť i vítr zároveň).
HEAVY_RAIN_MM = 2.0
RAIN_MM = 0.2
GUST_KMH = 50.0
CALM_GUST_KMH = 35.0
MIN_N = 30                  # méně měření nebo dní = „málo dat“
MIN_DAYS = 3

CONDITIONS = {
    "silny_dest": ("Silný déšť", f"od {HEAVY_RAIN_MM:g} mm za hodinu"),
    "dest": ("Déšť", f"{RAIN_MM:g}–{HEAVY_RAIN_MM:g} mm za hodinu"),
    "snih": ("Sněžení", "nový sníh"),
    "vitr": ("Silný vítr", f"nárazy od {GUST_KMH:g} km/h"),
    "mraz": ("Mráz", "teplota 0 °C a níž (námraza na anténě)"),
}


# ------------------------------------------------------------------ nastavení
def enabled(db) -> bool:
    return db.get_setting("weather_enabled") == "1"


def location(db) -> dict | None:
    try:
        lat, lon = float(db.get_setting("weather_lat") or ""), float(db.get_setting("weather_lon") or "")
    except ValueError:
        return None
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    return {"lat": lat, "lon": lon, "place": db.get_setting("weather_place") or ""}


def status(db) -> dict:
    with db.session() as conn:
        row = conn.execute("SELECT COUNT(*), MIN(ts), MAX(ts) FROM weather").fetchone()
    return {"enabled": enabled(db), "location": location(db),
            "fetched": int(db.get_setting("weather_fetched") or 0),
            "error": db.get_setting("weather_error") or "",
            "hours": row[0], "first": row[1], "last": row[2]}


# ------------------------------------------------------------------ síť
def _get_json(url: str, params: dict, timeout: float = 20) -> dict:
    """GET na pevnou adresu Open-Meteo. Vyhodí RuntimeError s českou zprávou."""
    if url not in (FORECAST_URL, GEOCODE_URL):
        raise RuntimeError("Neplatná adresa služby počasí")
    req = urllib.request.Request(url + "?" + urllib.parse.urlencode(params),
                                 headers={"User-Agent": "Hlidac (pocasi u mereni LTE)",
                                          "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 (pevná adresa Open-Meteo)
            raw = r.read(RESPONSE_LIMIT + 1)
    except urllib.error.HTTPError as exc:
        reason = ""
        try:   # Open-Meteo vrací u chyby 400 JSON {"error": true, "reason": "..."}
            reason = str(json.loads(exc.read(10_000).decode("utf-8")).get("reason") or "")[:200]
        except Exception:
            pass
        raise RuntimeError(f"Služba počasí vrátila chybu {exc.code}" + (f": {reason}" if reason else "")) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise RuntimeError("Služba počasí není dostupná – je počítač připojený k internetu?") from exc
    if len(raw) > RESPONSE_LIMIT:
        raise RuntimeError("Odpověď služby počasí je nečekaně velká")
    try:
        data = json.loads(raw.decode("utf-8"))
    except ValueError as exc:
        raise RuntimeError("Služba počasí vrátila nečitelnou odpověď") from exc
    if not isinstance(data, dict):
        raise RuntimeError("Služba počasí vrátila nečekanou odpověď")
    if data.get("error"):
        raise RuntimeError(f"Služba počasí: {str(data.get('reason') or 'chyba')[:200]}")
    return data


def geocode(name: str) -> dict:
    """Obec -> {'place', 'lat', 'lon'} (první shoda, česká má přednost). RuntimeError, když nic."""
    name = " ".join((name or "").split())[:80]
    if len(name) < 2:
        raise RuntimeError("Zadej název obce")
    data = _get_json(GEOCODE_URL, {"name": name, "count": 10, "language": "cs", "format": "json"})
    results = [r for r in data.get("results") or [] if isinstance(r, dict)]
    results.sort(key=lambda r: r.get("country_code") != "CZ")     # stabilní: CZ dopředu
    for r in results:
        try:
            lat, lon = float(r["latitude"]), float(r["longitude"])
        except (KeyError, TypeError, ValueError):
            continue
        parts = [str(r.get("name") or name)]
        parts += [str(r[k]) for k in ("admin2", "admin1") if r.get(k) and r.get(k) != r.get("name")]
        if r.get("country_code") and r.get("country_code") != "CZ":
            parts.append(str(r["country_code"]))
        return {"place": ", ".join(parts)[:120], "lat": round(lat, 2), "lon": round(lon, 2)}
    raise RuntimeError(f"Obec „{name}“ jsem nenašel – zkus přesnější název")


def parse_hourly(data: dict, now: float) -> list[tuple]:
    """Odpověď forecast API (timeformat=unixtime) -> řádky (ts, temp, vlhkost, srážky, sníh, kód,
    vítr, nárazy). Jen hodiny, které už proběhly (předpověď se do historie neukládá)."""
    h = data.get("hourly")
    if not isinstance(h, dict) or not isinstance(h.get("time"), list):
        raise RuntimeError("Služba počasí vrátila data v nečekaném tvaru")
    n = len(h["time"])
    cols = []
    for key in HOURLY:
        col = h.get(key)
        cols.append(col if isinstance(col, list) and len(col) == n else [None] * n)

    def num(v):
        return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None

    rows = []
    for i, t in enumerate(h["time"]):
        if not isinstance(t, int) or isinstance(t, bool) or t % 3600 or t > now:
            continue
        temp, hum, precip, snow, code, wind, gust = (num(c[i]) for c in cols)
        if precip is None and temp is None and wind is None:
            continue
        rows.append((t, temp, hum, precip, snow, int(code) if code is not None else None, wind, gust))
    return rows


def _num(v):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def parse_forecast(data: dict, now: float) -> list[tuple]:
    """Hodiny po „teď“: (ts, temp, vlhkost, srážky, sníh, kód, vítr, nárazy, pravděpodobnost srážek)."""
    h = data.get("hourly")
    if not isinstance(h, dict) or not isinstance(h.get("time"), list):
        return []
    n = len(h["time"])
    cols = []
    for key in HOURLY + FORECAST_EXTRA:
        col = h.get(key)
        cols.append(col if isinstance(col, list) and len(col) == n else [None] * n)
    rows = []
    for i, t in enumerate(h["time"]):
        if not isinstance(t, int) or isinstance(t, bool) or t % 3600 or t <= now:
            continue
        temp, hum, precip, snow, code, wind, gust, prob = (_num(c[i]) for c in cols)
        rows.append((t, temp, hum, precip, snow, int(code) if code is not None else None, wind, gust, prob))
    return rows


def parse_current(data: dict) -> dict | None:
    c = data.get("current")
    if not isinstance(c, dict) or not isinstance(c.get("time"), int):
        return None
    out = {"ts": c["time"]}
    for key in CURRENT:
        out[key] = _num(c.get(key))
    return out


def store_forecast(conn, rows: list[tuple], fetched: int) -> None:
    """Předpověď se pokaždé nahradí celá (stará předpověď nemá cenu)."""
    conn.execute("DELETE FROM weather_forecast")
    conn.executemany(
        "INSERT INTO weather_forecast(ts, temp_c, humidity, precip_mm, snow_cm, code, wind_kmh, gust_kmh, "
        "precip_prob, fetched) VALUES(?,?,?,?,?,?,?,?,?,?)", [(*r, fetched) for r in rows])


def store(conn, rows: list[tuple], source: str = "open-meteo") -> int:
    conn.executemany(
        "INSERT INTO weather(ts, source, temp_c, humidity, precip_mm, snow_cm, code, wind_kmh, gust_kmh) "
        "VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(ts, source) DO UPDATE SET temp_c=excluded.temp_c, "
        "humidity=excluded.humidity, precip_mm=excluded.precip_mm, snow_cm=excluded.snow_cm, "
        "code=excluded.code, wind_kmh=excluded.wind_kmh, gust_kmh=excluded.gust_kmh",
        [(r[0], source, *r[1:]) for r in rows])
    return len(rows)


def fetch(db, now: float | None = None) -> int:
    """Jedno stažení (bez ohledu na interval). Chybu uloží do settings, nevyhazuje. Vrací počet hodin."""
    now = now or time.time()
    loc = location(db)
    if not loc:
        db.set_setting("weather_error", "Není nastavená obec")
        return 0
    days = RECENT_DAYS if db.get_setting("weather_backfilled") == "1" else BACKFILL_DAYS
    params = {"latitude": f"{loc['lat']:.2f}", "longitude": f"{loc['lon']:.2f}",
              "hourly": ",".join(HOURLY + FORECAST_EXTRA), "current": ",".join(CURRENT),
              "past_days": days, "forecast_days": FORECAST_DAYS, "timezone": "UTC", "timeformat": "unixtime",
              "wind_speed_unit": "kmh", "precipitation_unit": "mm"}
    try:
        data = _get_json(FORECAST_URL, params)
        rows = parse_hourly(data, now)
    except RuntimeError as exc:
        db.set_setting("weather_error", str(exc)[:300])
        return 0
    forecast = parse_forecast(data, now)
    with db.session() as conn:
        n = store(conn, rows)
        store_forecast(conn, forecast, int(now))
    current = parse_current(data)
    if current:
        db.set_setting("weather_current", json.dumps(current))
    db.set_setting("weather_fetched", str(int(now)))
    db.set_setting("weather_error", "")
    if rows:
        db.set_setting("weather_backfilled", "1")
    try:
        check_warnings(db, now)
    except Exception:
        log.exception("Vyhodnocení varování z předpovědi selhalo")
    return n


def hourly_update(db, now: float | None = None) -> int | None:
    """Z údržby: jen když je zapnuté a od posledního stažení uběhla zhruba hodina."""
    now = now or time.time()
    if not enabled(db) or now - float(db.get_setting("weather_fetched") or 0) < FETCH_EVERY:
        return None
    return fetch(db, now)


# ------------------------------------------------------------------ vyhodnocení
def hour_of(ts: int) -> int:
    """Řádek počasí, ke kterému měření v čase ts patří (konec probíhající hodiny)."""
    return -(-int(ts) // 3600) * 3600


def conditions_of(w: dict) -> set[str]:
    out = set()
    p, snow, gust, temp = w.get("precip_mm"), w.get("snow_cm"), w.get("gust_kmh"), w.get("temp_c")
    if snow is not None and snow > 0:
        out.add("snih")
    elif p is not None and p >= HEAVY_RAIN_MM:
        out.add("silny_dest")
    elif p is not None and p >= RAIN_MM:
        out.add("dest")
    if gust is not None and gust >= GUST_KMH:
        out.add("vitr")
    if temp is not None and temp <= 0:
        out.add("mraz")
    return out


def is_calm(w: dict) -> bool:
    """Srovnávací počasí: sucho, slabý vítr, nad nulou (všechny údaje známé)."""
    p, gust, temp = w.get("precip_mm"), w.get("gust_kmh"), w.get("temp_c")
    return (p is not None and p < RAIN_MM and gust is not None and gust < CALM_GUST_KMH
            and temp is not None and temp > 0 and not (w.get("snow_cm") or 0) > 0)


def _median(vals):
    vals = [v for v in vals if v is not None]
    return round(statistics.median(vals), 1) if vals else None


def _diff(a, b):
    return None if a is None or b is None else round(a - b, 1)


def lte_effect(conn, days: int = 90, now: float | None = None) -> dict:
    """Porovná měření LTE za různého počasí se měřeními za klidného počasí.

    Podíl problémových měření (verdikt jiný než OK) se nesrovnává naslepo: večer bývá buňka
    přetížená, a kdyby večer víc pršelo, vyšlo by „déšť škodí“. Proto se pro každou podmínku
    počítá ``expected`` = kolik problémů by bylo za klidného počasí ve STEJNÝCH hodinách dne.
    Signál (RSRP, SNR) na zatížení buňky skoro nezávisí - ten se srovnává přímo (mediány)."""
    now = int(now or time.time())
    since = now - days * 86400
    weather = {}
    for r in conn.execute("SELECT * FROM weather WHERE ts>=? ORDER BY ts", (since,)):
        r = dict(r)
        if r["source"] not in SOURCE_PRIORITY:
            continue
        cur = weather.get(r["ts"])
        if cur is None or SOURCE_PRIORITY.index(r["source"]) < SOURCE_PRIORITY.index(cur["source"]):
            weather[r["ts"]] = r
    meas = conn.execute(
        "SELECT ts, verdict, rsrp, snr, latency_ms, "
        "CAST(strftime('%H', ts, 'unixepoch', 'localtime') AS INTEGER) AS h, "
        "date(ts, 'unixepoch', 'localtime') AS day FROM lte_measurements "
        "WHERE ts>=? AND verdict != 'BEZ SÍTĚ'", (since,)).fetchall()

    calm, groups, matched = [], {k: [] for k in CONDITIONS}, 0
    for m in meas:
        w = weather.get(hour_of(m["ts"]))
        if not w:
            continue
        matched += 1
        m = dict(m)
        m["bad"] = m["verdict"] != "OK"
        if is_calm(w):
            calm.append(m)
        for c in conditions_of(w):
            groups[c].append(m)

    base_rate = sum(m["bad"] for m in calm) / len(calm) if calm else None
    by_hour: dict[int, list] = {}
    for m in calm:
        by_hour.setdefault(m["h"], []).append(m["bad"])

    def rate_at(h):
        """Problémovost za klidu v hodině h; málo měření -> přibrat sousední hodiny (±1, ±2)."""
        for width in (0, 1, 2):
            v = [b for d in range(-width, width + 1) for b in by_hour.get((h + d) % 24, ())]
            if len(v) >= 5:
                return sum(v) / len(v)
        return base_rate

    baseline = {"n": len(calm), "days": len({m["day"] for m in calm}),
                "bad_pct": None if base_rate is None else round(100 * base_rate, 1),
                "rsrp": _median(m["rsrp"] for m in calm), "snr": _median(m["snr"] for m in calm),
                "latency_ms": _median(m["latency_ms"] for m in calm)}
    rows = []
    for key, (label, desc) in CONDITIONS.items():
        g = groups[key]
        n, ndays = len(g), len({m["day"] for m in g})
        row = {"key": key, "label": label, "desc": desc, "n": n, "days": ndays,
               "bad_pct": round(100 * sum(m["bad"] for m in g) / n, 1) if n else None,
               "expected_pct": None, "rsrp": _median(m["rsrp"] for m in g),
               "snr": _median(m["snr"] for m in g), "latency_ms": _median(m["latency_ms"] for m in g)}
        if n and base_rate is not None:
            row["expected_pct"] = round(100 * sum(rate_at(m["h"]) for m in g) / n, 1)
        row["rsrp_diff"] = _diff(row["rsrp"], baseline["rsrp"])
        row["snr_diff"] = _diff(row["snr"], baseline["snr"])
        row["verdict"] = _verdict(row, baseline)
        rows.append(row)
    return {"days": days, "measurements": len(meas), "matched": matched,
            "baseline": baseline, "rows": rows}


def _verdict(row: dict, baseline: dict) -> str:
    """'malo_dat' | 'zhorsuje' | 'slabsi_signal' | 'bez_vlivu'."""
    if row["n"] < MIN_N or row["days"] < MIN_DAYS or baseline["n"] < MIN_N or baseline["days"] < MIN_DAYS:
        return "malo_dat"
    obs, exp = row["bad_pct"], row["expected_pct"]
    if obs is not None and exp is not None and obs - exp >= 10 and obs >= 1.5 * exp:
        return "zhorsuje"
    if (row["snr_diff"] is not None and row["snr_diff"] <= -3) or \
            (row["rsrp_diff"] is not None and row["rsrp_diff"] <= -3):
        return "slabsi_signal"
    return "bez_vlivu"


VERDICTS = {
    "malo_dat": "zatím málo dat",
    "zhorsuje": "víc problémů než za klidného počasí",
    "slabsi_signal": "slabší signál, problémů ale ne víc",
    "bez_vlivu": "bez zjevného vlivu",
}


# ------------------------------------------------------------------ varování z předpovědi
def warnings_enabled(db) -> bool:
    return db.get_setting("weather_warn") == "1"


def upcoming_warnings(rows: list[dict], now: float) -> dict[str, dict]:
    """Z hodin předpovědi na příštích WARN_HOURS hodin: druh -> {od, do, max hodnota}."""
    found: dict[str, dict] = {}
    for r in rows:
        if not now < r["ts"] <= now + WARN_HOURS * 3600:
            continue
        kinds = []
        if r.get("code") in THUNDER_CODES:
            kinds.append(("bourka", r.get("precip_mm")))
        if (r.get("precip_mm") or 0) >= WARN_RAIN_MM and (r.get("snow_cm") or 0) <= 0:
            kinds.append(("dest", r["precip_mm"]))
        if (r.get("gust_kmh") or 0) >= WARN_GUST_KMH:
            kinds.append(("vitr", r["gust_kmh"]))
        if (r.get("snow_cm") or 0) >= WARN_SNOW_CM:
            kinds.append(("snih", r["snow_cm"]))
        for kind, value in kinds:
            w = found.setdefault(kind, {"start": r["ts"], "end": r["ts"], "max": value})
            w["end"] = r["ts"]
            if value is not None and (w["max"] is None or value > w["max"]):
                w["max"] = value
    return found


def check_warnings(db, now: float | None = None) -> list[str]:
    """Po stažení: blíží se bouřka, silný déšť, vítr nebo sněžení? Upozornění (a tím i zpráva do
    mobilu) jen když si to uživatel zapnul, a stejný druh nejdřív po WARN_REPEAT. Vrací nové druhy."""
    now = int(now or time.time())
    if not (enabled(db) and warnings_enabled(db)):
        return []
    with db.session() as conn:
        rows = [dict(r) for r in conn.execute("SELECT * FROM weather_forecast ORDER BY ts")]
    found = upcoming_warnings(rows, now)
    if not found:
        return []
    try:
        last = json.loads(db.get_setting("weather_warned") or "{}")
    except ValueError:
        last = {}
    with db.session() as conn:
        effect = {r["key"]: r["verdict"] for r in lte_effect(conn, now=now)["rows"]}
    new = []
    from datetime import datetime
    from .store import add_alert
    for kind, w in found.items():
        if now - int(last.get(kind) or 0) < WARN_REPEAT:
            continue
        label, cond = WARNINGS[kind]
        # řádek předpovědi platí pro hodinu PŘED svým časem
        start = datetime.fromtimestamp(w["start"] - 3600).strftime("%H:%M")
        end = datetime.fromtimestamp(w["end"]).strftime("%H:%M")
        unit = {"vitr": "km/h", "snih": "cm/h"}.get(kind, "mm/h")
        detail = {"kdy": f"{start}–{end}", "nejvíc": f"{w['max']:.0f} {unit}" if w["max"] is not None else "—",
                  "obec": (location(db) or {}).get("place", "")}
        verdict = effect.get(cond)
        if verdict in ("zhorsuje", "slabsi_signal"):
            detail["vliv na LTE"] = f"u tebe za takového počasí {VERDICTS[verdict]}"
        severity = "warn" if kind in ("bourka", "vitr") or verdict == "zhorsuje" else "info"
        with db.session() as conn:
            add_alert(conn, "weather_warning", severity,
                      f"{label} kolem {start}–{end} – internet může zlobit", detail=detail, ts=now)
        last[kind] = now
        new.append(kind)
    db.set_setting("weather_warned", json.dumps(last))
    return new


# ------------------------------------------------------------------ stránka Počasí
def current(db) -> dict | None:
    try:
        c = json.loads(db.get_setting("weather_current") or "null")
    except ValueError:
        return None
    if isinstance(c, dict):
        c["desc"] = describe(c.get("weather_code"))
    return c if isinstance(c, dict) else None


def forecast_rows(conn) -> list[dict]:
    rows = [dict(r) for r in conn.execute("SELECT * FROM weather_forecast ORDER BY ts")]
    for r in rows:
        r["desc"] = describe(r["code"])
    return rows


def forecast_days(rows: list[dict]) -> list[dict]:
    """Souhrn předpovědi po dnech (místní čas): min/max teplota, srážky, nárazy, nejhorší počasí."""
    from datetime import datetime
    days: dict[str, dict] = {}
    for r in rows:
        day = datetime.fromtimestamp(r["ts"] - 1).strftime("%Y-%m-%d")    # hodina končící o půlnoci patří dni
        d = days.setdefault(day, {"day": day, "tmin": None, "tmax": None, "precip": 0.0, "snow": 0.0,
                                  "gust": None, "prob": None, "code": None, "hours": 0})
        d["hours"] += 1
        t = r.get("temp_c")
        if t is not None:
            d["tmin"] = t if d["tmin"] is None else min(d["tmin"], t)
            d["tmax"] = t if d["tmax"] is None else max(d["tmax"], t)
        d["precip"] += r.get("precip_mm") or 0
        d["snow"] += r.get("snow_cm") or 0
        for k, src in (("gust", "gust_kmh"), ("prob", "precip_prob")):
            v = r.get(src)
            if v is not None and (d[k] is None or v > d[k]):
                d[k] = v
        c = r.get("code")
        if c is not None and (d["code"] is None or c > d["code"]):   # vyšší kód WMO = horší počasí
            d["code"] = c
    out = []
    for d in days.values():
        d["precip"], d["snow"] = round(d["precip"], 1), round(d["snow"], 1)
        d["desc"] = describe(d["code"])
        out.append(d)
    return out


def history(conn, days: int = 7, now: float | None = None) -> dict:
    """Počasí po hodinách za posledních `days` dní a k tomu LTE ve stejných hodinách
    (medián SNR, podíl problémových měření) - pro graf na stránce Počasí."""
    now = int(now or time.time())
    since = now - days * 86400
    wx: dict[int, dict] = {}
    for r in conn.execute("SELECT * FROM weather WHERE ts>? ORDER BY ts", (since,)):
        r = dict(r)
        if r["source"] not in SOURCE_PRIORITY:
            continue
        cur = wx.get(r["ts"])
        if cur is None or SOURCE_PRIORITY.index(r["source"]) < SOURCE_PRIORITY.index(cur["source"]):
            wx[r["ts"]] = r
    lte: dict[int, list] = {}
    for m in conn.execute("SELECT ts, snr, verdict FROM lte_measurements WHERE ts>? AND verdict != 'BEZ SÍTĚ'",
                          (since - 3600,)):
        lte.setdefault(hour_of(m["ts"]), []).append(m)
    hours = sorted(wx)
    series = {"temp_c": [], "precip_mm": [], "gust_kmh": [], "snr": [], "bad_pct": []}
    for h in hours:
        w = wx[h]
        series["temp_c"].append(w["temp_c"])
        series["precip_mm"].append(w["precip_mm"])
        series["gust_kmh"].append(w["gust_kmh"])
        ms = lte.get(h) or []
        series["snr"].append(_median(m["snr"] for m in ms))
        series["bad_pct"].append(round(100 * sum(m["verdict"] != "OK" for m in ms) / len(ms), 1) if ms else None)
    totals = {"precip_mm": round(sum(v or 0 for v in series["precip_mm"]), 1),
              "gust_max": max((v for v in series["gust_kmh"] if v is not None), default=None),
              "temp_min": min((v for v in series["temp_c"] if v is not None), default=None),
              "temp_max": max((v for v in series["temp_c"] if v is not None), default=None)}
    return {"days": days, "hours": hours, "series": series, "totals": totals}
