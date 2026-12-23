"""Vlastní meteostanice Ecowitt: příjem dat přímo v domácí síti, bez cloudu.

Počítá se s bránou GW2000 (LAN, bez displeje), venkovní jednotkou WS69 (7v1: teplota, vlhkost,
vítr, nárazy, směr, srážky, UV a světlo) a teploměry WH31 (kanály 1–8). Hlídač běží na Raspberry Pi.
Z WS69 se ukládá teplota, vlhkost, vítr, nárazy, směr větru, srážky, UV index a sluneční záření.

Upozornění: WS69 je u nás na plotě ve výšce asi 1,5 m, ne na standardních 10 m (vítr) a 2 m
na volném prostranství (teplota). Vítr je tam slabší a turbulentní, teplotu ovlivňuje plot a zeď
(sálání, stín). Hodnoty ukazují poměry u domu, ne oficiální meteorologické měření.

Brány a konzole Ecowitt (GW1100, GW2000, HP2550, WS2910 …) umějí v aplikaci WS View Plus /
Ecowitt v části *Weather Services → Customized* posílat data na vlastní server. Hlídač pro to
otevře malý HTTP příjem na zvoleném portu (výchozí 8091) a přijímá protokol „Ecowitt“
(POST formulář s imperiálními jednotkami, pole PASSKEY, tempf, humidity, baromrelin, …).

Bezpečnost:
  - příjem běží jen když ho uživatel zapne, a přijímá jen z adres místní sítě,
  - stanice se musí **schválit**: první data s neznámým PASSKEY (otisk MAC adresy stanice) se
    neukládají, jen se ukážou na stránce Počasí s tlačítkem „Přijmout“. Data jiné stanice se
    ignorují stejně,
  - omezená velikost požadavku a frekvence (nejvýš jednou za MIN_INTERVAL s).
Do DNS cesty nezasahuje - je to samostatné vlákno a chyba v něm nic jiného nezastaví.

Surová data jdou do ``ecowitt_raw`` (drží se RAW_DAYS dní), hodinová údržba z nich skládá
hodinové řádky ``weather`` se ``source='ecowitt'``. Ty mají při vyhodnocení LTE přednost
před Open-Meteo a slouží jako „skutečnost“ pro učení oprav předpovědi (forecast.py).
"""
from __future__ import annotations

import hashlib
import ipaddress
import json
import logging
import math
import threading
import time
import urllib.parse
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

log = logging.getLogger(__name__)

DEFAULT_PORT = 8091
DEFAULT_PATH = "/data/report/"
MAX_BODY = 16 * 1024
MIN_INTERVAL = 5            # s - častější data od stejné stanice se zahodí
RAW_DAYS = 30
CLOCK_SKEW = 15 * 60        # čas ze stanice dál než tohle od hodin Hlídače = použít čas příjmu
STALE = 15 * 60             # bez dat déle = stanice „nehlásí“
REQUEST_TIMEOUT = 10        # s - spojení, které nic neposílá, se zavře (pomalá spojení nevyčerpají vlákna)
MAX_CONNECTIONS = 8         # souběžných spojení; další se hned zavřou
PENDING_EVERY = 60          # s - neznámá stanice se do nastavení zapíše nejvýš takhle často
MIN_WRITE_GAP = 1.0         # s - celkový strop zápisů do databáze z příjmu
RAIN_GAP = 30 * 60          # přírůstek srážek přes delší mezeru v datech se nepočítá
MIN_HOUR_SPAN = 20 * 60     # hodina s daty kratšími než tohle se do souhrnů nepočítá

# Věrohodné rozsahy - mimo ně se hodnota zahodí (vadné čidlo, podvržená data)
RANGES = {"temp_c": (-60, 60), "humidity": (0, 100), "pressure_hpa": (850, 1100), "wind_kmh": (0, 300),
          "gust_kmh": (0, 300), "rain_rate_mm": (0, 500), "rain_total_mm": (0, 100000), "rain_hour_mm": (0, 500),
          "wind_dir": (0, 360), "uv": (0, 20), "solar_wm2": (0, 2000)}

IN_TO_MM = 25.4
INHG_TO_HPA = 33.8638866667
MPH_TO_KMH = 1.609344


def enabled(db) -> bool:
    return db.get_setting("ecowitt_enabled") == "1"


def port(db) -> int:
    try:
        p = int(db.get_setting("ecowitt_port") or DEFAULT_PORT)
    except ValueError:
        return DEFAULT_PORT
    return p if 1024 <= p <= 65535 else DEFAULT_PORT


def _f(form: dict, *keys):
    for k in keys:
        v = form.get(k)
        if v in (None, ""):
            continue
        try:
            x = float(v)
        except (TypeError, ValueError):
            continue
        if x == x and abs(x) < 1e6:          # bez NaN a nesmyslů
            return x
    return None


def _round(v, n=2):
    return None if v is None else round(v, n)


def parse_time(value: str | None, received: float) -> int:
    """``dateutc`` ze stanice („2026-12-05 10:00:00“ v UTC nebo „now“). Nesmysl = čas příjmu."""
    if value and value != "now":
        try:
            ts = datetime.strptime(value.strip(), "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).timestamp()
            if abs(ts - received) <= CLOCK_SKEW:
                return int(ts)
        except ValueError:
            pass
    return int(received)


def parse(form: dict, received: float | None = None) -> dict:
    """Formulář protokolu Ecowitt -> měření v metrických jednotkách."""
    received = received or time.time()
    tf = _f(form, "tempf")
    baro = _f(form, "baromrelin")       # relativní tlak (na hladinu moře); absolutní se nebere jako relativní
    rate = _f(form, "rainratein", "rrain_piezo")
    total = _f(form, "totalrainin", "train_piezo", "yearlyrainin", "yrain_piezo")
    hour = _f(form, "hourlyrainin", "hrain_piezo")
    wind = _f(form, "windspeedmph")
    gust = _f(form, "windgustmph")
    m = {
        "ts": parse_time(form.get("dateutc"), received),
        "temp_c": _round((tf - 32) * 5 / 9) if tf is not None else None,
        "humidity": _f(form, "humidity"),
        "pressure_hpa": _round(baro * INHG_TO_HPA, 1) if baro is not None else None,
        "wind_kmh": _round(wind * MPH_TO_KMH, 1) if wind is not None else None,
        "gust_kmh": _round(gust * MPH_TO_KMH, 1) if gust is not None else None,
        "rain_rate_mm": _round(rate * IN_TO_MM) if rate is not None else None,
        "rain_total_mm": _round(total * IN_TO_MM) if total is not None else None,
        "rain_hour_mm": _round(hour * IN_TO_MM) if hour is not None else None,
        "wind_dir": _f(form, "winddir"),          # bez převodu: ° / index / W/m2
        "uv": _f(form, "uv"),
        "solar_wm2": _f(form, "solarradiation"),
    }
    for k, (lo, hi) in RANGES.items():
        if m[k] is not None and not lo <= m[k] <= hi:
            m[k] = None
    # vnitřní čidlo brány a teploměry WH31 (kanály 1–8), aby přehled Počasí ukázal všechna čidla
    m["indoor"] = {"temp_c": _c(form, "tempinf"), "humidity": _f(form, "humidityin")}
    m["kanaly"] = {str(n): {"temp_c": _c(form, f"temp{n}f"), "humidity": _f(form, f"humidity{n}")}
                   for n in range(1, 9) if _f(form, f"temp{n}f") is not None}
    return m


def _ranged(v, name: str):
    """Hodnota v rozsahu RANGES[name], jinak None."""
    lo, hi = RANGES[name]
    return v if v is not None and lo <= v <= hi else None


def _c(form: dict, key: str):
    """°F -> °C, nebo None."""
    f = _f(form, key)
    return None if f is None or not -80 <= f <= 200 else _round((f - 32) * 5 / 9, 1)


def _low_flag(form: dict, key: str):
    """Baterie jako příznak 0 = v pořádku / 1 = slabá (WH31, WH65, WH25, WH26)."""
    v = _f(form, key)
    return None if v is None else (1 if v >= 1 else 0)


def _low_level(form: dict, key: str):
    """Baterie jako stupeň 0–5 (WH41, WH55, WH57) nebo 0–6 (WH45, 6 = napájení z USB): 1 a méně = slabá."""
    v = _f(form, key)
    return None if v is None else (1 if v <= 1 else 0)


def extra_sensors(form: dict) -> list[dict]:
    """Přídavná čidla brány (GW1100/GW2000 …) pro vrstvu čidel (sensors.py).

    Vrací [{key, name, values, battery_v, battery_min, limits}]. Hodinové řádky ``weather`` z toho
    nic nebere - to dál dělá jen venkovní stanice přes ``parse()``."""
    out = []

    def add(key, name, values, battery_v=None, low=None, battery_min=None, limits=None):
        values = {k: v for k, v in values.items() if v is not None}
        if low is not None:
            values["battery_low"] = low
        if values or battery_v is not None:
            out.append({"key": "ecowitt-" + key, "name": name, "values": values, "battery_v": battery_v,
                        "battery_min": battery_min, "limits": limits or {}})

    # venkovní stanice: teplota a vlhkost (kvůli hranicím, např. mráz) a stav baterie
    outdoor_v = next((v for v in (_f(form, k) for k in ("wh80batt", "wh90batt", "ws90cap_volt")) if v is not None), None)
    outdoor_low = next((v for v in (_low_flag(form, k) for k in ("wh65batt", "wh26batt", "wh32batt")) if v is not None), None)
    tf = _f(form, "tempf")
    wind, gust, rate = _f(form, "windspeedmph"), _f(form, "windgustmph"), _f(form, "rainratein", "rrain_piezo")
    add("venku", "Ecowitt venku", {"temp_c": _c(form, "tempf") if tf is not None else None,
                                    "humidity": _f(form, "humidity"),
                                    # rychlost větru, nárazy a intenzita srážek jsou průměrovatelné
                                    "wind_kmh": _ranged(_round(wind * MPH_TO_KMH, 1) if wind is not None else None, "wind_kmh"),
                                    "gust_kmh": _ranged(_round(gust * MPH_TO_KMH, 1) if gust is not None else None, "gust_kmh"),
                                    "rain_rate_mm": _ranged(_round(rate * IN_TO_MM) if rate is not None else None, "rain_rate_mm"),
                                    # směr větru se do vrstvy čidel NEdává: graf průměruje a průměr
                                    # úhlů (350° a 10°) je nesmysl; poslední hodnota je v ecowitt_raw
                                    "uv": _ranged(_f(form, "uv"), "uv"),
                                    "solar_wm2": _ranged(_f(form, "solarradiation"), "solar_wm2")},
        battery_v=outdoor_v, low=outdoor_low, battery_min=2.4 if _f(form, "wh80batt") is not None else None)
    add("brana", "Ecowitt brána (uvnitř)", {"temp_c": _c(form, "tempinf"), "humidity": _f(form, "humidityin")})
    if _f(form, "wh40batt") is not None:
        add("srazkomer", "Ecowitt srážkoměr", {}, battery_v=_f(form, "wh40batt"), battery_min=1.2)
    for n in range(1, 9):     # WN31/WH31/WN30: teplota a vlhkost, kanály 1–8
        add(f"teplota-{n}", f"Ecowitt teplota {n}", {"temp_c": _c(form, f"temp{n}f"), "humidity": _f(form, f"humidity{n}")},
            low=_low_flag(form, f"batt{n}") if (_f(form, f"temp{n}f") is not None) else None)
    for n in range(1, 9):     # WN34: teplotní sonda, baterie ve voltech
        add(f"sonda-{n}", f"Ecowitt sonda {n}", {"temp_c": _c(form, f"tf_ch{n}")},
            battery_v=_f(form, f"tf_batt{n}") if _f(form, f"tf_ch{n}") is not None else None, battery_min=1.2)
    for n in range(1, 17):    # WH51/WH52: vlhkost půdy
        add(f"puda-{n}", f"Ecowitt půda {n}", {"soil_moisture": _f(form, f"soilmoisture{n}")},
            battery_v=_f(form, f"soilbatt{n}") if _f(form, f"soilmoisture{n}") is not None else None, battery_min=1.2)
    for n in range(1, 5):     # WH41/WH43: PM2,5
        pm = _f(form, f"pm25_ch{n}")
        add(f"pm25-{n}", f"Ecowitt prach {n}", {"pm25": pm}, low=_low_level(form, f"pm25batt{n}") if pm is not None else None)
    for n in range(1, 5):     # WH55: únik vody - upozornit hned (hranice max 0,5)
        lk = _f(form, f"leak_ch{n}")
        add(f"unik-{n}", f"Ecowitt únik vody {n}", {"leak": lk},
            low=_low_level(form, f"leakbatt{n}") if lk is not None else None, limits={"leak": {"max": 0.5}})
    if _f(form, "co2") is not None:   # WH45/WH46: CO2, prach, teplota a vlhkost v jednom
        add("vzduch", "Ecowitt kvalita vzduchu", {"co2": _f(form, "co2"), "pm25": _f(form, "pm25_co2"),
                                                 "pm10": _f(form, "pm10_co2"), "temp_c": _c(form, "tf_co2"),
                                                 "humidity": _f(form, "humi_co2")},
            low=_low_level(form, "co2_batt"))
    if "lightning_num" in form or "wh57batt" in form:   # WH57: blesky (vzdálenost posledního, počet dnes)
        add("blesky", "Ecowitt blesky", {"lightning_count": _f(form, "lightning_num"),
                                         "lightning_km": _f(form, "lightning")},
            low=_low_level(form, "wh57batt"))
    for item in out:
        for k, v in list(item["values"].items()):
            if k in ("humidity", "soil_moisture") and not 0 <= v <= 100:
                del item["values"][k]
    return out


def to_sensors(db, form: dict, client_ip: str, received: float) -> None:
    """Přídavná čidla do vrstvy čidel. Chyba tady nesmí zastavit příjem počasí."""
    from . import sensors
    try:
        for it in extra_sensors(form):
            sensors.ingest_internal(db, it["key"], it["name"], it["values"], battery_v=it["battery_v"],
                                    ip=client_ip, received=received, battery_min=it["battery_min"],
                                    limits=it["limits"])
    except Exception:
        log.exception("Přídavná čidla ze stanice Ecowitt se nepodařilo uložit")


RAW_COLS = ("ts", "temp_c", "humidity", "pressure_hpa", "wind_kmh", "gust_kmh",
            "rain_rate_mm", "rain_total_mm", "rain_hour_mm", "wind_dir", "uv", "solar_wm2")


def store_raw(db, m: dict, station_ip: str = "") -> None:
    """Jedno měření: řádek do ecowitt_raw + poslední hodnota a IP do nastavení, vše v jedné transakci."""
    with db.session() as conn:
        conn.execute(f"INSERT INTO ecowitt_raw({','.join(RAW_COLS)}) VALUES({','.join('?' * len(RAW_COLS))})",
                     [m.get(c) for c in RAW_COLS])
        conn.executemany("INSERT INTO settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                         [("ecowitt_last", json.dumps(m))] + ([("ecowitt_station_ip", station_ip)] if station_ip else []))


def fingerprint(passkey: str, ip: str) -> str:
    """Otisk stanice pro tlačítko Přijmout (celý PASSKEY do stránky nepatří)."""
    return hashlib.sha256(f"{passkey}|{ip}".encode()).hexdigest()[:16]


def is_lan(ip: str) -> bool:
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return False
    if isinstance(a, ipaddress.IPv6Address) and a.ipv4_mapped:
        a = a.ipv4_mapped
    return a.is_private or a.is_loopback or a.is_link_local


class State:
    """Sdílený stav příjmu mezi vlákny: omezení frekvence a odložený zápis neznámé stanice."""

    def __init__(self):
        self.lock = threading.Lock()
        self.last: dict[str, float] = {}        # PASSKEY -> čas posledního uloženého měření
        self.pending_written = 0.0
        self.last_write = 0.0


def handle(db, form: dict, client_ip: str, received: float | None = None, state: State | None = None) -> str:
    """Zpracuje jedno odeslání stanice. Vrací 'ok' | 'pending' | 'ignored' | 'rate' | 'bad'.

    Uloží se jen data od schválené stanice: schválený PASSKEY **a** schválená IP adresa
    (PASSKEY je jen MD5 z MAC adresy stanice, v síti ho zná kdokoli)."""
    received = received or time.time()
    passkey = (form.get("PASSKEY") or form.get("passkey") or "").strip()[:64]
    if not passkey or not _has_measurement(form):
        return "bad"
    approved = db.get_setting("ecowitt_passkey") or ""
    approved_ip = db.get_setting("ecowitt_ip") or ""
    if passkey != approved or (approved_ip and client_ip != approved_ip):
        fp = fingerprint(passkey, client_ip)
        pending = {"fp": fp, "ip": client_ip, "ts": int(received),
                   "model": str(form.get("model") or form.get("stationtype") or "")[:40],
                   "new_ip": passkey == approved, "passkey": passkey}
        if state is not None:
            with state.lock:
                # neschválenou stanici (kteroukoli, i jinou než minule) zapsat nejvýš jednou za PENDING_EVERY
                if received - state.pending_written < PENDING_EVERY:
                    return "pending" if not approved else "ignored"
                state.pending_written = received
        db.set_setting("ecowitt_pending", json.dumps(pending))
        return "pending" if not approved else "ignored"
    if state is not None:
        with state.lock:
            if received - state.last.get(passkey, 0) < MIN_INTERVAL or received - state.last_write < MIN_WRITE_GAP:
                return "rate"
            state.last[passkey] = received
            state.last_write = received
    store_raw(db, parse(form, received), client_ip)
    to_sensors(db, form, client_ip, received)
    return "ok"


def _has_measurement(form: dict) -> bool:
    """Formulář má aspoň jednu měřenou hodnotu: venkovní, vnitřní nebo kanálové teploty, nebo tlak."""
    if any(_f(form, k) is not None for k in ("tempf", "tempinf", "baromrelin", "baromabsin")):
        return True
    return any(k.startswith("temp") and k.endswith("f") and _f(form, k) is not None for k in form)


def approve(db, fp: str = "") -> bool:
    """Schválí čekající stanici - jen tu, kterou uživatel viděl na stránce (otisk ``fp``)."""
    try:
        p = json.loads(db.get_setting("ecowitt_pending") or "null")
    except ValueError:
        p = None
    if not isinstance(p, dict) or not p.get("passkey") or not fp or p.get("fp") != fp:
        return False
    db.set_setting("ecowitt_passkey", p["passkey"])
    db.set_setting("ecowitt_ip", p.get("ip") or "")
    db.set_setting("ecowitt_pending", "")
    return True


def forget(db) -> None:
    """Odebrat schválenou stanici (data zůstanou)."""
    db.set_setting("ecowitt_passkey", "")
    db.set_setting("ecowitt_ip", "")
    db.set_setting("ecowitt_pending", "")


def dew_point_c(temp_c, humidity):
    """Rosný bod (°C) z teploty a relativní vlhkosti – Magnusův vzorec. None, když chybí vstup."""
    if temp_c is None or humidity is None or not 0 < humidity <= 100:
        return None
    a, b = 17.62, 243.12
    gamma = math.log(humidity / 100) + a * temp_c / (b + temp_c)
    return _round(b * gamma / (a - gamma), 1)


def vpd_kpa(temp_c, humidity):
    """Deficit tlaku sytých par (kPa): kolik vodní páry vzduchu ještě zbývá do nasycení. None, když chybí vstup."""
    if temp_c is None or humidity is None or not 0 <= humidity <= 100:
        return None
    es = 0.6108 * math.exp(17.27 * temp_c / (temp_c + 237.3))     # tlak nasycených par (Tetens)
    return _round(es * (1 - humidity / 100), 2)


def status(db, now: float | None = None) -> dict:
    now = now or time.time()

    def js(key):
        try:
            v = json.loads(db.get_setting(key) or "null")
        except ValueError:
            v = None
        return v if isinstance(v, dict) else None

    last = js("ecowitt_last")
    if last:   # rosný bod a VPD se počítají z teploty a vlhkosti, nic se neukládá navíc
        last = dict(last, dew_point_c=dew_point_c(last.get("temp_c"), last.get("humidity")),
                    vpd_kpa=vpd_kpa(last.get("temp_c"), last.get("humidity")))
    pending = js("ecowitt_pending")
    if pending:
        pending = {k: v for k, v in pending.items() if k != "passkey"}
    return {"enabled": enabled(db), "port": port(db), "path": DEFAULT_PATH,
            "approved": bool(db.get_setting("ecowitt_passkey")),
            "pending": pending, "last": last, "approved_ip": db.get_setting("ecowitt_ip") or "",
            "fresh": bool(last and now - last.get("ts", 0) <= STALE),
            "venku": bool(last and last.get("temp_c") is not None),
            "station_ip": db.get_setting("ecowitt_station_ip") or "",
            "error": db.get_setting("ecowitt_error") or ""}


# ------------------------------------------------------------------ hodinové souhrny
def _avg(vals):
    vals = [v for v in vals if v is not None]
    return round(sum(vals) / len(vals), 2) if vals else None


def rain_increment(points: list[tuple[int, float]]) -> float | None:
    """Srážky z kumulativního počítadla: součet kladných přírůstků mezi sousedními údaji.
    Pokles = vynulování (Nový rok, ruční reset) - počítá se jen to, co přibylo po něm.
    Přírůstek přes mezeru delší než RAIN_GAP se nepočítá (nevíme, kdy pršelo)."""
    if len(points) < 2:
        return None
    total = 0.0
    for (t1, a), (t2, b) in zip(points, points[1:]):
        if t2 - t1 > RAIN_GAP:
            continue
        inc = b - a if b >= a else b
        if inc <= 200:
            total += inc
    return round(total, 2)


def clean(db, now: float | None = None) -> None:
    now = int(now or time.time())
    with db.session() as conn:
        conn.execute("DELETE FROM ecowitt_raw WHERE ts < ?", (now - RAW_DAYS * 86400,))


def aggregate(db, now: float | None = None, hours_back: int = 48) -> int:
    """Z ``ecowitt_raw`` složí hodinové řádky ``weather`` (source='ecowitt') pro skončené hodiny
    za posledních ``hours_back`` hodin (opakovat je bezpečné - přepíše se). Vrací počet hodin.
    Hodina, ze které jsou data kratší než MIN_HOUR_SPAN (stanice zrovna naběhla), se vynechá."""
    now = int(now or time.time())
    end = now - now % 3600                     # konec poslední celé hodiny
    start = end - hours_back * 3600
    with db.session() as conn:
        rows = [dict(r) for r in conn.execute(
            "SELECT * FROM ecowitt_raw WHERE ts>? AND ts<=? ORDER BY ts", (start - 3600, end))]
        by_hour: dict[int, list] = {}
        for r in rows:
            h = -(-r["ts"] // 3600) * 3600   # konec hodiny, jako u weather
            by_hour.setdefault(h, []).append(r)
        out = 0
        for h in sorted(by_hour):
            if h <= start:
                continue
            g = by_hour[h]
            if g[-1]["ts"] - g[0]["ts"] < MIN_HOUR_SPAN:
                continue
            # poslední údaj předchozí hodiny jako začátek (jen když navazuje)
            prev = [r for r in by_hour.get(h - 3600, []) if r["rain_total_mm"] is not None]
            pts = ([(prev[-1]["ts"], prev[-1]["rain_total_mm"])] if prev else []) + \
                [(r["ts"], r["rain_total_mm"]) for r in g if r["rain_total_mm"] is not None]
            precip = rain_increment(pts)
            if precip is None:
                hourly = [r["rain_hour_mm"] for r in g if r["rain_hour_mm"] is not None]
                precip = hourly[-1] if hourly else None
            gusts = [r["gust_kmh"] for r in g if r["gust_kmh"] is not None]
            if all(v is None for v in (_avg(r["temp_c"] for r in g), _avg(r["humidity"] for r in g),
                                       precip, _avg(r["wind_kmh"] for r in g))):
                continue                    # hodina jen s tlakem: nic k zapsání, počasí zůstane z Open-Meteo
            conn.execute(
                "INSERT INTO weather(ts, source, temp_c, humidity, precip_mm, snow_cm, code, wind_kmh, gust_kmh, "
                "pressure_hpa) VALUES(?, 'ecowitt', ?, ?, ?, NULL, NULL, ?, ?, ?) ON CONFLICT(ts, source) DO UPDATE SET "
                "temp_c=excluded.temp_c, humidity=excluded.humidity, precip_mm=excluded.precip_mm, "
                "wind_kmh=excluded.wind_kmh, gust_kmh=excluded.gust_kmh, pressure_hpa=excluded.pressure_hpa",
                (h, _avg(r["temp_c"] for r in g), _avg(r["humidity"] for r in g), precip,
                 _avg(r["wind_kmh"] for r in g), max(gusts) if gusts else None,
                 _avg(r["pressure_hpa"] for r in g)))
            out += 1
    return out


def pressure_trend(conn, now: float | None = None, hours: int = 3) -> dict | None:
    """Změna tlaku za posledních ``hours`` hodin ze stanice. Rychlý pokles = blíží se zhoršení."""
    now = int(now or time.time())
    rows = conn.execute("SELECT ts, pressure_hpa FROM ecowitt_raw WHERE ts>=? AND pressure_hpa IS NOT NULL "
                        "ORDER BY ts", (now - hours * 3600 - 900,)).fetchall()
    if len(rows) < 2 or rows[-1]["ts"] < now - STALE or rows[-1]["ts"] - rows[0]["ts"] < (hours - 0.5) * 3600:
        return None
    change = round(rows[-1]["pressure_hpa"] - rows[0]["pressure_hpa"], 1)
    if change <= -3:
        text, tone = "tlak rychle klesá – během několika hodin se počasí pravděpodobně zhorší (vítr, srážky)", "bad"
    elif change <= -1.5:
        text, tone = "tlak klesá – možná změna k horšímu", "warn"
    elif change >= 3:
        text, tone = "tlak rychle stoupá – vyjasnění, ale může foukat", "ok"
    elif change >= 1.5:
        text, tone = "tlak stoupá – zlepšování počasí", "ok"
    else:
        text, tone = "tlak je stálý", "ok"
    return {"change": change, "hours": hours, "now": rows[-1]["pressure_hpa"], "text": text, "tone": tone}


# ------------------------------------------------------------------ HTTP příjem
class _Handler(BaseHTTPRequestHandler):
    server_version = "Hlidac-Ecowitt"
    sys_version = ""
    timeout = REQUEST_TIMEOUT          # StreamRequestHandler ho nastaví socketu

    def log_message(self, fmt, *args):      # žádný výpis každého požadavku do konzole
        pass

    def _reply(self, code: int, body: bytes = b"OK") -> None:
        self.send_response(code)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self._reply(405, b"POST only")

    def do_POST(self):
        rx: Receiver = self.server.receiver      # type: ignore[attr-defined]
        ip = self.client_address[0]
        if not is_lan(ip):
            self._reply(403, b"LAN only")
            return
        if self.path.split("?", 1)[0].rstrip("/") != DEFAULT_PATH.rstrip("/"):
            self._reply(404, b"not found")
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if length <= 0 or length > MAX_BODY:
            self._reply(413 if length > MAX_BODY else 400, b"bad length")
            return
        try:
            body = self.rfile.read(length).decode("utf-8", errors="replace")
            form = {k: v[0] for k, v in urllib.parse.parse_qs(body, keep_blank_values=False).items()}
            result = handle(rx.db, form, ip, state=rx.state)
        except (OSError, TimeoutError):
            return                            # pomalé / přerušené spojení - zavře se samo
        except Exception:
            log.exception("Zpracování dat ze stanice Ecowitt selhalo")
            self._reply(500, b"error")
            return
        self._reply(400 if result == "bad" else 200)


class _Server(ThreadingHTTPServer):
    """HTTP server se stropem souběžných spojení, odmítnutím cizích adres ještě před vláknem
    a s rychlým znovuotevřením portu po restartu (SO_REUSEADDR – na Linuxu port s jiným programem nesdílí)."""
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 16
    handler_class = _Handler       # příjem čidel (sensors.py) používá stejný server s vlastním handlerem

    def __init__(self, addr, receiver):
        self.receiver = receiver
        self._slots = threading.BoundedSemaphore(MAX_CONNECTIONS)
        super().__init__(addr, self.handler_class)

    def verify_request(self, request, client_address):
        return is_lan(client_address[0])

    def process_request(self, request, client_address):
        if not self._slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()

    def handle_error(self, request, client_address):
        log.debug("Příjem dat: chyba spojení z %s", client_address, exc_info=True)


class Receiver:
    """Příjem dat ze stanice. ``apply()`` ho zapne/vypne podle nastavení (volá se po startu a po uložení)."""

    def __init__(self, db, host: str = "0.0.0.0"):
        self.db = db
        self.host = host
        self.state = State()
        self._server: _Server | None = None
        self._thread: threading.Thread | None = None
        self._port: int | None = None
        self._lock = threading.Lock()

    @property
    def running(self) -> bool:
        return self._server is not None

    def apply(self) -> None:
        with self._lock:
            want = enabled(self.db)
            p = port(self.db)
            if self._server and (not want or p != self._port):
                self._stop_locked()
            if want and not self._server:
                try:
                    srv = _Server((self.host, p), self)
                except OSError as exc:
                    msg = f"Port {p} nejde otevřít ({exc.strerror or exc}) – zkus jiný port."
                    log.warning("Příjem ze stanice Ecowitt: %s", msg)
                    self.db.set_setting("ecowitt_error", msg)
                    return
                t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 1},
                                     name="ecowitt", daemon=True)
                try:
                    t.start()
                except Exception as exc:
                    srv.server_close()
                    self.db.set_setting("ecowitt_error", f"Příjem se nepodařilo spustit ({exc}).")
                    log.exception("Příjem ze stanice Ecowitt se nespustil")
                    return
                self._server, self._thread, self._port = srv, t, p
                self.db.set_setting("ecowitt_error", "")
                log.info("Příjem ze stanice Ecowitt poslouchá na %s:%d", self.host, p)

    def _stop_locked(self) -> None:
        srv, t = self._server, self._thread
        self._server, self._thread, self._port = None, None, None
        if srv:
            if t is not None and t.is_alive():
                srv.shutdown()
            srv.server_close()

    def stop(self) -> None:
        with self._lock:
            self._stop_locked()
