"""Počasí u měření LTE: zhoršuje déšť, sníh, vítr nebo mráz internet doma?

Zdroj: Open-Meteo (zdarma, bez klíče): hodinová data pro souřadnice obce. Vlastní meteostanice
Ecowitt (ecowitt.py: WS69 na plotě ve výšce asi 1,5 m + brána GW2000) je další ``source`` ve stejné
tabulce - pro vyhodnocení má přednost, protože měří přímo u domu. Pozor: ve výšce 1,5 m u plotu je
vítr slabší a teplotu ovlivňuje okolí, takže to není standardní stanice (10 m vítr, 2 m teplota).
Open-Meteo zůstává zálohou a zdrojem předpovědi.

Je to nové odchozí spojení (api.open-meteo.com, při nastavení obce i geocoding-api.open-meteo.com),
proto je ve výchozím stavu vypnuté a zapíná se na stránce Připojení. Ven jde jen poloha obce
(zaokrouhlená na 2 desetinná místa, tj. ~1 km), nic o síti ani zařízeních.

Na DNS cestu nesahá: stahuje se v hodinové údržbě (vlákno maintenance) a každá chyba
skončí jen tím, že data chybí (``settings.weather_error``).

Open-Meteo: hodinový údaj s časem T platí pro hodinu PŘED T (srážky = součet za T-1h..T,
nárazy = maximum za tu hodinu). Měření LTE v čase t proto patří k řádku s nejbližším
celým časem hodiny ``>= t``.

Vysílač a trasa k němu jsou ve ``weather_path``, hlubší rozbor (zpoždění, námraza, sezóna,
přepínání buněk) ve ``weather_deep``.
"""
from __future__ import annotations

import json
import logging
import statistics
import sys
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
# Půda (od 1.39.0, pro zahradu): přidáno NA KONEC, aby se nezměnilo pořadí hodnot, které čte archiv předpovědí.
FORECAST_EXTRA = ("precipitation_probability", "soil_temperature_6cm", "soil_moisture_3_to_9cm")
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
    "dest_trasa": ("Déšť jen na trase", "k vysílači prší, doma sucho"),
}
PATH_RAIN_MM = 1.0           # „na trase prší“: aspoň v jednom bodě trasy za hodinu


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
    """GET na pevnou adresu Open-Meteo, odpověď musí být objekt. RuntimeError s českou zprávou."""
    data = _get_json_any(url, params, timeout)
    if not isinstance(data, dict):
        raise RuntimeError("Služba počasí vrátila nečekanou odpověď")
    return data


def _get_json_any(url: str, params: dict, timeout: float = 20):
    """GET na pevnou adresu Open-Meteo (objekt, nebo seznam u více míst). RuntimeError s českou zprávou."""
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
    if isinstance(data, dict) and data.get("error"):
        raise RuntimeError(f"Služba počasí: {str(data.get('reason') or 'chyba')[:200]}")
    if not isinstance(data, (dict, list)):
        raise RuntimeError("Služba počasí vrátila nečekanou odpověď")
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


def _num(v):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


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
    rows = []
    for i, t in enumerate(h["time"]):
        if not isinstance(t, int) or isinstance(t, bool) or t % 3600 or t > now:
            continue
        temp, hum, precip, snow, code, wind, gust = (_num(c[i]) for c in cols)
        if precip is None and temp is None and wind is None:
            continue
        rows.append((t, temp, hum, precip, snow, int(code) if code is not None else None, wind, gust))
    return rows


def parse_forecast(data: dict, now: float) -> list[tuple]:
    """Hodiny po „teď“: (ts, temp, vlhkost, srážky, sníh, kód, vítr, nárazy, pravděpodobnost srážek,
    teplota půdy v 6 cm, vlhkost půdy 3–9 cm v m³/m³). Nové hodnoty vždy jen na konec n-tice."""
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
        temp, hum, precip, snow, code, wind, gust, prob, soil_t, soil_m = (_num(c[i]) for c in cols)
        rows.append((t, temp, hum, precip, snow, int(code) if code is not None else None, wind, gust, prob,
                     soil_t, soil_m))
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
        "precip_prob, soil_temp_c, soil_moisture, fetched) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
        [(*r[:11], *([None] * (11 - len(r))), fetched) for r in rows])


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
        try:
            from . import forecast as fc_mod
            fc_mod.archive(conn, forecast, now)
        except Exception:
            log.exception("Archiv předpovědi selhal")
    current = parse_current(data)
    if current:
        db.set_setting("weather_current", json.dumps(current))
    db.set_setting("weather_fetched", str(int(now)))
    db.set_setting("weather_error", "")
    if rows:
        db.set_setting("weather_backfilled", "1")
    from . import weather_path
    if weather_path.tower(db):
        weather_path.fetch_path(db, now)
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
    n = fetch(db, now)
    from . import weather_deep
    if weather_deep.deep_due(db, now):
        try:      # rozbor za rok trvá i pár sekund - spočítat tady v údržbě, stránka pak bere hotový
            weather_deep.deep_cached(db, now, force=True)
        except Exception:
            log.exception("Hlubší rozbor počasí selhal")
    return n


# ------------------------------------------------------------------ vyhodnocení
def hour_of(ts: int) -> int:
    """Řádek počasí, ke kterému měření v čase ts patří (konec probíhající hodiny)."""
    return -(-int(ts) // 3600) * 3600


def conditions_of(w: dict, path: dict | None = None) -> set[str]:
    out = set()
    p_home = w.get("precip_mm")
    if path and (path.get("precip_max") or 0) >= PATH_RAIN_MM and p_home is not None and p_home < RAIN_MM:
        out.add("dest_trasa")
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


def is_calm(w: dict, path: dict | None = None) -> bool:
    """Srovnávací počasí: sucho (doma i na trase k vysílači, pokud ji známe), slabý vítr, nad nulou."""
    p, gust, temp = w.get("precip_mm"), w.get("gust_kmh"), w.get("temp_c")
    if path and (path.get("precip_max") or 0) >= RAIN_MM:
        return False
    return (p is not None and p < RAIN_MM and gust is not None and gust < CALM_GUST_KMH
            and temp is not None and temp > 0 and not (w.get("snow_cm") or 0) > 0)


def _median(vals):
    vals = [v for v in vals if v is not None]
    return round(statistics.median(vals), 1) if vals else None


def _diff(a, b):
    return None if a is None or b is None else round(a - b, 1)


SETTLE_GAP = 20 * 60        # mezera v měření delší než tohle = Hlídač (Raspberry Pi) neběžel
SETTLE_SECONDS = 15 * 60    # po startu měření nebo po výpadku internetu se 15 min nepočítá do vlivu počasí


def iter_settled(rows, since: int):
    """Měření, která do vlivu počasí patří: bez „BEZ SÍTĚ“ a bez úvodní řady problémových
    měření po výpadku internetu nebo po startu měření (nejvýš SETTLE_SECONDS). Router po výpadku
    nebo po restartu Raspberry Pi chvíli hledá síť a měření pak vypadají špatně bez ohledu na počasí
    (špičky 1. a 4. 12. 2026). První měření v pořádku okno ukončí - dobrá data se nezahazují."""
    prev = None
    settle_until = 0
    for m in rows:
        ts = m["ts"]
        if prev is None or ts - prev > SETTLE_GAP:
            settle_until = ts + SETTLE_SECONDS
        prev = ts
        if m["verdict"] == "BEZ SÍTĚ":
            settle_until = ts + SETTLE_SECONDS
            continue
        if ts < settle_until:
            if m["verdict"] != "OK":
                continue
            settle_until = 0
        if ts >= since:
            yield m


def settled(rows, since: int) -> list:
    return list(iter_settled(rows, since))


class _M:
    """Jedno měření LTE pro rozbor. Třída se __slots__ místo dict: za rok je měření přes půl milionu
    a dict na každé by stál stovky MB paměti (posudek 5. 12. 2026). Čte se jako dict (m["snr"])."""
    __slots__ = ("ts", "verdict", "rsrp", "snr", "latency_ms", "h", "month", "day", "bad", "hour", "w", "path")

    def __init__(self, r, hour, w, path, day):
        # verdikt je jeden z pár řetězců - sdílet ho místo kopie na každé měření
        self.ts, self.verdict, self.rsrp, self.snr, self.latency_ms = r[0], sys.intern(r[1]), r[2], r[3], r[4]
        self.h, self.month, self.day = r[5], r[6], day
        self.bad = self.verdict != "OK"
        self.hour, self.w, self.path = hour, w, path

    def __getitem__(self, key):
        return getattr(self, key)

    def get(self, key, default=None):
        return getattr(self, key, default)


def _merge_by_ts(rows) -> dict[int, dict]:
    """Jeden řádek na hodinu: vlastní stanice má přednost, ale prázdná pole (třeba teplota, když stanice
    poslala jen tlak) se doplní z dalšího zdroje. Bez toho by částečný řádek stanice přebil celou hodinu."""
    by_ts: dict[int, list] = {}
    for r in rows:
        r = dict(r)
        if r["source"] in SOURCE_PRIORITY:
            by_ts.setdefault(r["ts"], []).append(r)
    merged: dict[int, dict] = {}
    for ts, cands in by_ts.items():
        cands.sort(key=lambda r: SOURCE_PRIORITY.index(r["source"]))
        out = dict(cands[0])
        for other in cands[1:]:
            for k, v in other.items():
                if k not in ("ts", "source") and out.get(k) is None and v is not None:
                    out[k] = v
        # srážky: nevyhřátý srážkoměr v mrazu ukáže 0 i tehdy, když model hlásí déšť nebo sníh -> vezmi vyšší hodnotu
        precips = [c.get("precip_mm") for c in cands if c.get("precip_mm") is not None]
        if precips:
            out["precip_mm"] = max(precips)
        merged[ts] = out
    return merged


def weather_hours(conn, since: int) -> tuple[dict[int, dict], dict[int, dict]]:
    """Počasí po hodinách od ``since`` (vlastní stanice má přednost) a srážky na trase k vysílači."""
    weather = _merge_by_ts(conn.execute("SELECT * FROM weather WHERE ts>=? ORDER BY ts", (since - 86400,)))
    paths = {r["ts"]: dict(r) for r in conn.execute("SELECT * FROM weather_path WHERE ts>=?", (since - 86400,))}
    return weather, paths


class _Data:
    """Počasí, trasa a měření LTE za období + srovnávací „klidné počasí“ (sdílí lte_effect a deep)."""

    def __init__(self, conn, days: int, now: int):
        since = now - days * 86400
        self.weather, self.paths = weather_hours(conn, since)
        rows = conn.execute(
            "SELECT ts, verdict, rsrp, snr, latency_ms, "
            "CAST(strftime('%H', ts, 'unixepoch', 'localtime') AS INTEGER) AS h, "
            "CAST(strftime('%m', ts, 'unixepoch', 'localtime') AS INTEGER) AS month, "
            "date(ts, 'unixepoch', 'localtime') AS day FROM lte_measurements "
            "WHERE ts>=? ORDER BY ts", (since - SETTLE_GAP,))
        # průběžně po řádcích (ne fetchall): v paměti zůstanou jen malé objekty _M
        self.total = 0
        self.meas = []       # jen měření, ke kterým je počasí
        days: dict[str, str] = {}       # stejný řetězec dne sdílí všechna měření toho dne
        for r in iter_settled(rows, since):
            self.total += 1
            hour = hour_of(r["ts"])
            w = self.weather.get(hour)
            if not w:
                continue
            day = days.setdefault(r["day"], r["day"])
            self.meas.append(_M(r, hour, w, self.paths.get(hour), day))
        self.calm = [m for m in self.meas if is_calm(m["w"], m["path"])]
        self.base_rate = sum(m["bad"] for m in self.calm) / len(self.calm) if self.calm else None
        self._by_hour: dict[int, tuple] = {}      # hodina dne -> (problémových, celkem) za klidu
        for m in self.calm:
            bad, n = self._by_hour.get(m["h"], (0, 0))
            self._by_hour[m["h"]] = (bad + m["bad"], n + 1)
        self._rates: dict[int, float | None] = {}
        self.baseline = self._summary(self.calm)

    def rate_at(self, h):
        """Problémovost za klidu v hodině h; málo měření -> přibrat sousední hodiny (±1, ±2).
        Jen 24 možných hodnot - spočítají se jednou (měření jsou statisíce)."""
        if h not in self._rates:
            self._rates[h] = self.base_rate
            for width in (0, 1, 2):
                v = [self._by_hour.get((h + d) % 24, (0, 0)) for d in range(-width, width + 1)]
                n = sum(x[1] for x in v)
                if n >= 5:
                    self._rates[h] = sum(x[0] for x in v) / n
                    break
        return self._rates[h]

    @staticmethod
    def _summary(g):
        return {"n": len(g), "days": len({m["day"] for m in g}),
                "bad_pct": round(100 * sum(m["bad"] for m in g) / len(g), 1) if g else None,
                "rsrp": _median(m["rsrp"] for m in g), "snr": _median(m["snr"] for m in g),
                "latency_ms": _median(m["latency_ms"] for m in g)}

    def group(self, g: list, key: str = "", label: str = "", desc: str = "", baseline: dict | None = None) -> dict:
        """Souhrn skupiny měření proti srovnání (výchozí: klidné počasí ve stejných hodinách)."""
        base = baseline or self.baseline
        row = {"key": key, "label": label, "desc": desc, **self._summary(g), "expected_pct": None}
        if g and self.base_rate is not None:
            row["expected_pct"] = round(100 * sum(self.rate_at(m["h"]) for m in g) / len(g), 1)
        row["rsrp_diff"] = _diff(row["rsrp"], base["rsrp"])
        row["snr_diff"] = _diff(row["snr"], base["snr"])
        row["verdict"] = _verdict(row, base)
        return row


def lte_effect(conn, days: int = 90, now: float | None = None) -> dict:
    """Porovná měření LTE za různého počasí se měřeními za klidného počasí.

    Podíl problémových měření (verdikt jiný než OK) se nesrovnává naslepo: večer bývá buňka
    přetížená, a kdyby večer víc pršelo, vyšlo by „déšť škodí“. Proto se pro každou podmínku
    počítá ``expected`` = kolik problémů by bylo za klidného počasí ve STEJNÝCH hodinách dne.
    Signál (RSRP, SNR) na zatížení buňky skoro nezávisí - ten se srovnává přímo (mediány)."""
    now = int(now or time.time())
    d = _Data(conn, days, now)
    groups = {k: [] for k in CONDITIONS}
    for m in d.meas:
        for c in conditions_of(m["w"], m["path"]):
            groups[c].append(m)
    rows = [d.group(groups[k], k, label, desc) for k, (label, desc) in CONDITIONS.items()]
    return {"days": days, "measurements": d.total, "matched": len(d.meas),
            "baseline": d.baseline, "rows": rows,
            "hourly_rate": [d.rate_at(h) for h in range(24)],   # problémovost za klidu po hodinách dne
            "path_hours": sum(1 for ts in d.paths if ts >= now - days * 86400)}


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


# ------------------------------------------------------------------ televizní signál (tv.py)
TV_CN_DROP_DB = 2.0          # o tolik nižší odstup C/N než za klidu = „slabší signál“
TV_LOSS_PP = 5.0             # o tolik procentních bodů častější výpadek naladění = „vypadává“
TV_VERDICTS = {"malo_dat": "zatím málo dat", "vypadava": "multiplex vypadává častěji",
               "slabsi_signal": "slabší signál", "bez_vlivu": "bez zjevného vlivu"}


def tv_effect(conn, days: int = 90, now: float | None = None) -> list[dict]:
    """Vliv počasí na televizní signál: pro každý přijatý multiplex (čidlo tv-k…) srovná odstup
    signálu od šumu (C/N) a podíl měření bez naladění za jednotlivých podmínek s klidným počasím.
    Televizní vysílač je silný a daleko výš než LTE buňka, takže se čeká hlavně vliv sněhu a námrazy
    na anténě a silného deště; srovnání přímo (bez hodin dne – TV nemá večerní přetížení)."""
    from .sensors import TV_PREFIX
    now = int(now or time.time())
    since = now - days * 86400
    sensors = [dict(r) for r in conn.execute(
        "SELECT id, key, name FROM sensors WHERE status='ok' AND key LIKE ? ORDER BY key", (TV_PREFIX + "%",))]
    if not sensors:
        return []
    wx, paths = weather_hours(conn, since)
    out = []
    for s in sensors:
        hours: dict[int, dict] = {}
        for r in conn.execute("SELECT ts, metric, value FROM sensor_readings WHERE sensor_id=? AND ts>=? "
                              "AND metric IN ('lock', 'cn_db')", (s["id"], since)):
            m = hours.setdefault(r["ts"], {"ts": r["ts"]})
            m[r["metric"]] = r["value"]
        meas = []
        for m in hours.values():
            hour = hour_of(m["ts"])
            w = wx.get(hour)
            if w is None or "lock" not in m:
                continue
            m["w"], m["path"] = w, paths.get(hour)
            m["day"] = time.strftime("%Y-%m-%d", time.localtime(m["ts"]))
            meas.append(m)

        def summary(g):
            loss = [1 - (m["lock"] >= 0.5) for m in g]
            return {"n": len(g), "days": len({m["day"] for m in g}),
                    "cn": _median(m.get("cn_db") for m in g if m["lock"] >= 0.5),
                    "loss_pct": round(100 * sum(loss) / len(loss), 1) if loss else None}

        base = summary([m for m in meas if is_calm(m["w"], m["path"])])
        rows = []
        for key, (label, desc) in CONDITIONS.items():
            if key == "dest_trasa":            # trasa k vysílači LTE s televizním vysílačem nesouvisí
                continue
            row = {"key": key, "label": label, "desc": desc,
                   **summary([m for m in meas if key in conditions_of(m["w"], m["path"])])}
            row["cn_diff"] = _diff(row["cn"], base["cn"])
            row["loss_diff"] = _diff(row["loss_pct"], base["loss_pct"])
            if row["n"] < MIN_N or row["days"] < MIN_DAYS or base["n"] < MIN_N or base["days"] < MIN_DAYS:
                row["verdict"] = "malo_dat"
            elif row["loss_diff"] is not None and row["loss_diff"] >= TV_LOSS_PP:
                row["verdict"] = "vypadava"
            elif row["cn_diff"] is not None and row["cn_diff"] <= -TV_CN_DROP_DB:
                row["verdict"] = "slabsi_signal"
            else:
                row["verdict"] = "bez_vlivu"
            rows.append(row)
        out.append({"key": s["key"], "name": s["name"] or s["key"].replace(TV_PREFIX, "K"),
                    "baseline": base, "rows": rows, "measurements": len(hours), "matched": len(meas)})
    return out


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
                                  "gust": None, "prob": None, "code": None, "hours": 0,
                                  "tmin_adj": None, "tmax_adj": None, "corrected": False})
        d["hours"] += 1
        ta = r.get("temp_adj")
        if r.get("corrected") and ta is not None:      # opravená předpověď podle vlastní stanice
            d["corrected"] = True
            d["tmin_adj"] = ta if d["tmin_adj"] is None else min(d["tmin_adj"], ta)
            d["tmax_adj"] = ta if d["tmax_adj"] is None else max(d["tmax_adj"], ta)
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
    wx = _merge_by_ts(conn.execute("SELECT * FROM weather WHERE ts>? ORDER BY ts", (since,)))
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
