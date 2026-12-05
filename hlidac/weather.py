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
    "dest_trasa": ("Déšť jen na trase", "k vysílači prší, doma sucho"),
}
PATH_RAIN_MM = 1.0           # „na trase prší“: aspoň v jednom bodě trasy za hodinu
PATH_POINTS = 3              # body trasy: 1/3, 2/3 cesty a vysílač (dům je hlavní místo)
TOWER_MAX_KM = 40            # dál LTE vysílač nebývá; větší vzdálenost = překlep v souřadnicích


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
    if tower(db):
        fetch_path(db, now)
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
    if deep_due(db, now):
        try:      # rozbor za rok trvá i pár sekund - spočítat tady v údržbě, stránka pak bere hotový
            deep_cached(db, now, force=True)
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


SETTLE_GAP = 20 * 60        # mezera v měření delší než tohle = Hlídač (notebook) neběžel
SETTLE_SECONDS = 15 * 60    # po startu měření nebo po výpadku internetu se 15 min nepočítá do vlivu počasí


def iter_settled(rows, since: int):
    """Měření, která do vlivu počasí patří: bez „BEZ SÍTĚ“ a bez úvodní řady problémových
    měření po výpadku internetu nebo po startu měření (nejvýš SETTLE_SECONDS). Router po výpadku
    nebo po probuzení notebooku chvíli hledá síť a měření pak vypadají špatně bez ohledu na počasí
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


class _Data:
    """Počasí, trasa a měření LTE za období + srovnávací „klidné počasí“ (sdílí lte_effect a deep)."""

    def __init__(self, conn, days: int, now: int):
        since = now - days * 86400
        self.weather: dict[int, dict] = {}
        for r in conn.execute("SELECT * FROM weather WHERE ts>=? ORDER BY ts", (since - 86400,)):
            r = dict(r)
            if r["source"] not in SOURCE_PRIORITY:
                continue
            cur = self.weather.get(r["ts"])
            if cur is None or SOURCE_PRIORITY.index(r["source"]) < SOURCE_PRIORITY.index(cur["source"]):
                self.weather[r["ts"]] = r
        self.paths = {r["ts"]: dict(r) for r in conn.execute("SELECT * FROM weather_path WHERE ts>=?",
                                                              (since - 86400,))}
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


# ------------------------------------------------------------------ vysílač a trasa
def tower(db) -> dict | None:
    """Poloha vysílače LTE, kterou uživatel zadal (klik do mapy nebo souřadnice)."""
    try:
        lat, lon = float(db.get_setting("weather_tower_lat") or ""), float(db.get_setting("weather_tower_lon") or "")
    except ValueError:
        return None
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    out = {"lat": lat, "lon": lon, "name": db.get_setting("weather_tower_name") or ""}
    home = location(db)
    if home:
        out["km"] = round(distance_km(home["lat"], home["lon"], lat, lon), 1)
        out["dir"] = compass(bearing(home["lat"], home["lon"], lat, lon))
    return out


def parse_coords(text: str) -> tuple[float, float]:
    """'49.1234, 15.5678' / '49,1234 15,5678' / '49.1234N 15.5678E' -> (lat, lon). ValueError jinak."""
    import re
    t = (text or "").upper().replace("N", " ").replace("E", " ").replace("°", " ")
    nums = re.findall(r"-?\d+(?:[.,]\d+)?", t)
    if len(nums) != 2:
        raise ValueError("Zadej dvě čísla: zeměpisnou šířku a délku, např. 49.3712, 15.3998")
    lat, lon = (float(n.replace(",", ".")) for n in nums)
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValueError("Souřadnice jsou mimo rozsah")
    return lat, lon


def set_tower(db, lat: float, lon: float, name: str = "") -> dict:
    """Uloží polohu vysílače (zaokrouhleno na ~100 m). ValueError, když nedává smysl."""
    home = location(db)
    if not home:
        raise ValueError("Nejdřív nastav obec")
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValueError("Souřadnice jsou mimo rozsah")
    km = distance_km(home["lat"], home["lon"], lat, lon)
    if km > TOWER_MAX_KM:
        raise ValueError(f"Vysílač by byl {km:.0f} km od obce – to je na LTE moc, zkontroluj souřadnice")
    db.set_setting("weather_tower_lat", f"{lat:.3f}")
    db.set_setting("weather_tower_lon", f"{lon:.3f}")
    db.set_setting("weather_tower_name", " ".join((name or "").split())[:60])
    clear_path(db)
    return tower(db)


def clear_tower(db) -> None:
    for k in ("weather_tower_lat", "weather_tower_lon", "weather_tower_name"):
        db.set_setting(k, "")
    clear_path(db)


def clear_path(db) -> None:
    """Jiná trasa = stará data o srážkách na trase k ní nepatří."""
    with db.session() as conn:
        conn.execute("DELETE FROM weather_path")
    db.set_setting("weather_path_backfilled", "0")
    db.set_setting("weather_path_error", "")


def distance_km(lat1, lon1, lat2, lon2) -> float:
    import math
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(a))


def bearing(lat1, lon1, lat2, lon2) -> float:
    import math
    p1, p2, dl = math.radians(lat1), math.radians(lat2), math.radians(lon2 - lon1)
    x = math.sin(dl) * math.cos(p2)
    y = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return (math.degrees(math.atan2(x, y)) + 360) % 360


def compass(deg: float) -> str:
    return ("S", "SV", "V", "JV", "J", "JZ", "Z", "SZ")[int((deg + 22.5) // 45) % 8]


def path_points(home: dict, tw: dict, n: int = PATH_POINTS) -> list[tuple[float, float]]:
    """Body na spojnici dům -> vysílač (bez domu, ten má hlavní stažení), bez duplicit po zaokrouhlení."""
    pts = []
    for i in range(1, n + 1):
        f = i / n
        p = (round(home["lat"] + f * (tw["lat"] - home["lat"]), 2), round(home["lon"] + f * (tw["lon"] - home["lon"]), 2))
        if p not in pts and p != (round(home["lat"], 2), round(home["lon"], 2)):
            pts.append(p)
    return pts or [(round(tw["lat"], 2), round(tw["lon"], 2))]


def parse_path(data, now: float) -> list[tuple]:
    """Odpověď pro více míst (seznam) -> řádky (ts, srážky max, srážky průměr, nárazy max, počet bodů)."""
    items = data if isinstance(data, list) else [data]
    per_ts: dict[int, list] = {}
    for item in items:
        if not isinstance(item, dict):
            raise RuntimeError("Služba počasí vrátila data trasy v nečekaném tvaru")
        for r in parse_hourly(item, now):
            per_ts.setdefault(r[0], []).append((r[3], r[7]))
    rows = []
    for ts in sorted(per_ts):
        precip = [p for p, _ in per_ts[ts] if p is not None]
        gust = [g for _, g in per_ts[ts] if g is not None]
        if not precip:
            continue
        rows.append((ts, max(precip), round(sum(precip) / len(precip), 2), max(gust) if gust else None, len(per_ts[ts])))
    return rows


def fetch_path(db, now: float | None = None) -> int:
    """Srážky a nárazy v bodech na trase k vysílači (jeden požadavek na Open-Meteo pro všechny body).
    Chyba se uloží do settings.weather_path_error; hlavní stažení počasí tím netrpí."""
    now = now or time.time()
    home, tw = location(db), tower(db)
    if not (home and tw):
        return 0
    pts = path_points(home, tw)
    days = RECENT_DAYS if db.get_setting("weather_path_backfilled") == "1" else BACKFILL_DAYS
    params = {"latitude": ",".join(f"{p[0]:.2f}" for p in pts), "longitude": ",".join(f"{p[1]:.2f}" for p in pts),
              "hourly": ",".join(HOURLY), "past_days": days, "forecast_days": 1, "timezone": "UTC",
              "timeformat": "unixtime", "wind_speed_unit": "kmh", "precipitation_unit": "mm"}
    try:
        rows = parse_path(_get_json_any(FORECAST_URL, params), now)
    except RuntimeError as exc:
        db.set_setting("weather_path_error", str(exc)[:300])
        return 0
    with db.session() as conn:
        conn.executemany(
            "INSERT INTO weather_path(ts, precip_max, precip_mean, gust_max, points) VALUES(?,?,?,?,?) "
            "ON CONFLICT(ts) DO UPDATE SET precip_max=excluded.precip_max, precip_mean=excluded.precip_mean, "
            "gust_max=excluded.gust_max, points=excluded.points", rows)
    db.set_setting("weather_path_error", "")
    if rows:
        db.set_setting("weather_path_backfilled", "1")
    return len(rows)


def path_status(db) -> dict:
    with db.session() as conn:
        n = conn.execute("SELECT COUNT(*) FROM weather_path").fetchone()[0]
    tw = tower(db)
    home = location(db)
    return {"tower": tw, "hours": n, "error": db.get_setting("weather_path_error") or "",
            "points": path_points(home, tw) if (home and tw) else []}


def current_cell(conn) -> dict | None:
    """Buňka, na které je router teď (z lte_cells), pro nápovědu při hledání vysílače."""
    r = conn.execute("SELECT key, info, last_ts FROM lte_cells ORDER BY last_ts DESC LIMIT 1").fetchone()
    if not r:
        return None
    try:
        info = json.loads(r["info"])
    except ValueError:
        info = {}
    return {"key": r["key"], "info": info, "last_ts": r["last_ts"]}


# ------------------------------------------------------------------ hlubší rozbor (fáze 5)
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
DEEP_MAX_AGE = 26 * 3600    # starší přepočítat i mimo noc (PC v noci neběží)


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
