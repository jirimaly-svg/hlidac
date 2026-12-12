"""Vlastní čidla: obecný příjem měření v domácí síti (fáze 5a).

Zařízení (ESP32 u udírny, LoRa přijímač včelí váhy, …) pošle HTTP POST s JSON na
``http://<Hlídač>:8092/cidla``::

    {"sensor": "ul-1", "token": "<tajný řetězec zařízení>",
     "values": {"weight_kg": 41.25, "temp_c": 8.5},
     "battery_v": 3.28, "rssi": -97}

Bezpečnost (stejný vzor jako ecowitt.py):
  - příjem běží jen když ho uživatel zapne a přijímá jen z adres místní sítě,
  - každé čidlo se musí **přijmout**: první data neznámého čidla se neukládají, čidlo se jen
    objeví na stránce Čidla s tlačítkem „Přijmout“. Uloží se jen SHA-256 tokenu, ne token,
  - přijaté čidlo s jiným tokenem se ignoruje (podvržená data); token se mění odebráním
    a novým přijetím,
  - omezená velikost požadavku, počet čekajících čidel, frekvence na čidlo a celkový strop zápisů.
Do DNS cesty nezasahuje: samostatné vlákno, chyba v něm nic jiného nezastaví. Hlídač čidla jen
čte, nic neovládá.

Upozornění (kontrola každých CHECK_EVERY s): čidlo nehlásí, slabá baterie, hodnota mimo
rozsah, náhlá změna. S hysterezí a opakováním nejdřív po REPEAT_H hodinách. Údržba
(``muted_until``, „jsem u úlů“) ztlumí upozornění na hodnoty, ne na výpadek čidla.
"""
from __future__ import annotations

import hashlib
import ipaddress
import json
import logging
import math
import re
import threading
import time

from . import ecowitt
from .ecowitt import is_lan

log = logging.getLogger(__name__)

DEFAULT_PORT = 8092
PATH = "/cidla"
MAX_BODY = 4 * 1024
MAX_METRICS = 16
MAX_PENDING = 10            # víc čekajících čidel se nezakládá (ochrana proti zaplavení)
MIN_INTERVAL = 20           # s - častější data od stejného čidla se zahodí
# celkový strop zápisů z příjmu: dávka až BURST zápisů (přijímač váhy posílá 6 úlů naráz), pak
# WRITES_PER_S. Dřív pevná mezera 0,2 s mezi jakýmikoli dvěma zápisy odmítala úly 2–6 (posudek 6. 12. 2026).
BURST = 12
WRITES_PER_S = 2.0
PENDING_EVERY = 60          # s - čekající čidlo se obnoví nejvýš takhle často
CLOCK_SKEW = 15 * 60        # čas ze zařízení dál než tohle od hodin Hlídače = použít čas příjmu
RAW_DAYS = 400              # měření je málo (jednotky za hodinu), drží se přes rok kvůli sezónám
CHECK_EVERY = 300           # s - kontrola upozornění
REPEAT_H = 6                # trvající problém se připomene nejdřív po tolika hodinách
BATTERY_REPEAT_H = 24
BATTERY_HYST = 0.1          # V - baterie je zase v pořádku až nad hranicí + tohle
STEP_WINDOW = 2 * 3600      # náhlá změna = rozdíl proti měření nejvýš tak starému
MUTE_MAX_H = 24

KEY_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
METRIC_RE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
TOKEN_MIN, TOKEN_MAX = 16, 128

# srozumitelné názvy a jednotky známých veličin (ostatní se ukážou, jak je zařízení pošle)
METRICS = {
    "weight_kg": ("váha", "kg"), "temp_c": ("teplota", "°C"), "humidity": ("vlhkost", "%"),
    "temp_in_c": ("teplota uvnitř", "°C"), "temp_meat_c": ("teplota masa", "°C"),
    "temp_chamber_c": ("teplota v komoře", "°C"), "pressure_hpa": ("tlak", "hPa"),
    "battery_v": ("baterie", "V"), "rssi": ("signál", "dBm"),
    "soil_moisture": ("vlhkost půdy", "%"), "pm25": ("PM2,5", "µg/m³"), "pm10": ("PM10", "µg/m³"),
    "co2": ("CO₂", "ppm"), "leak": ("únik vody", ""), "lightning_km": ("blesk – vzdálenost", "km"),
    "lightning_count": ("blesky dnes", ""), "battery_low": ("slabá baterie", ""),
    "raw": ("surová hodnota", ""), "snr": ("odstup signálu", "dB"), "uptime_h": ("běží", "h"),
    "wifi_dbm": ("Wi-Fi", "dBm"), "uv": ("UV index", ""), "solar_wm2": ("sluneční záření", "W/m²"),
    # televizní signál DVB-T2 (tv.py, čidla tv-k<kanál>)
    "lock": ("naladěno", ""), "signal_dbm": ("síla signálu", "dBm"), "signal_pct": ("síla signálu", "%"),
    "cn_db": ("odstup signálu od šumu", "dB"), "ucb": ("neopravitelné chyby", ""), "quality": ("kvalita (0–3)", ""),
}
TV_PREFIX = "tv-k"             # čidla televizního signálu (tv.py)

ECOWITT_PREFIX = "ecowitt-"    # čidla z meteostanice (ecowitt.py): bez tokenu, přes HTTP je podvrhnout nejde
ECOWITT_STORE_EVERY = 300      # s - stanice posílá každou minutu; do historie stačí po 5 minutách
_internal_last: dict[tuple, float] = {}
_internal_lock = threading.Lock()


def enabled(db) -> bool:
    return db.get_setting("sensors_enabled") == "1"


def port(db) -> int:
    try:
        p = int(db.get_setting("sensors_port") or DEFAULT_PORT)
    except ValueError:
        return DEFAULT_PORT
    return p if 1024 <= p <= 65535 else DEFAULT_PORT


def _is_loopback(ip: str) -> bool:
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return False
    if isinstance(a, ipaddress.IPv6Address) and a.ipv4_mapped:
        a = a.ipv4_mapped
    return a.is_loopback


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _num(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    x = float(v)
    # 1e9: surové hodnoty převodníku HX711 (24 bitů, ±8,4 mil.) z včelí váhy musí projít
    return x if math.isfinite(x) and abs(x) < 1e9 else None


def parse(data, received: float) -> dict | None:
    """Ověří JSON od zařízení. Vrací {key, token, ts, values, battery_v, rssi}, nebo None."""
    if not isinstance(data, dict):
        return None
    key = data.get("sensor")
    token = data.get("token")
    if not isinstance(key, str) or not KEY_RE.match(key.strip().lower()):
        return None
    if not isinstance(token, str) or not TOKEN_MIN <= len(token) <= TOKEN_MAX:
        return None
    raw = data.get("values")
    if not isinstance(raw, dict) or not raw or len(raw) > MAX_METRICS:
        return None
    values = {}
    for k, v in raw.items():
        x = _num(v)
        if isinstance(k, str) and METRIC_RE.match(k) and x is not None:
            values[k] = round(x, 4)
    battery = _num(data.get("battery_v"))
    rssi = _num(data.get("rssi"))
    if not values and battery is None:
        return None
    ts = data.get("ts")                    # unixový čas měření (volitelný); _num by ho odmítl (> 1e6)
    ts = int(ts) if isinstance(ts, (int, float)) and not isinstance(ts, bool) and math.isfinite(ts) \
        and abs(ts - received) <= CLOCK_SKEW else int(received)
    return {"key": key.strip().lower(), "token": token, "ts": ts, "values": values,
            "battery_v": battery if battery is not None and 0 <= battery <= 30 else None,
            "rssi": rssi if rssi is not None and -200 <= rssi <= 50 else None}


class State:
    def __init__(self):
        self.lock = threading.Lock()
        self.last: dict[str, float] = {}
        self.pending: dict[str, float] = {}
        self.tokens = float(BURST)
        self.refilled = 0.0

    def take(self, now: float) -> bool:
        """Jeden zápis z dávky (volat pod zámkem)."""
        if self.refilled:
            self.tokens = min(BURST, self.tokens + max(0.0, now - self.refilled) * WRITES_PER_S)
        self.refilled = now
        if self.tokens < 1:
            return False
        self.tokens -= 1
        return True


def handle(db, data, client_ip: str, received: float | None = None, state: State | None = None) -> str:
    """Zpracuje jedno odeslání. Vrací 'ok' | 'pending' | 'ignored' | 'rate' | 'full' | 'bad'."""
    received = received or time.time()
    m = parse(data, received)
    if m is None:
        return "bad"
    if m["key"].startswith(TV_PREFIX) and not _is_loopback(client_ip):
        # televizní signál měří služba hlidac-tv na tomtéž počítači; jména tv-k21… jsou předvídatelná,
        # takže by si je jinak mohlo zabrat cizí zařízení v síti dřív, než je služba pošle
        return "ignored"
    th = token_hash(m["token"])
    now = int(received)
    with db.session() as conn:
        row = conn.execute("SELECT id, token_hash, status FROM sensors WHERE key=?", (m["key"],)).fetchone()
    if row is None or row["status"] != "ok":
        if row is not None and row["token_hash"] and row["token_hash"] != th:
            return "ignored"             # čekající čidlo nepřepíše nikdo jiný (prázdný = po odebrání s daty)
        if state is not None:
            with state.lock:
                if received - state.pending.get(m["key"], 0) < PENDING_EVERY:
                    return "pending"
                state.pending[m["key"]] = received
        with db.session() as conn:
            if row is None:
                n = conn.execute("SELECT COUNT(*) FROM sensors WHERE status='pending'").fetchone()[0]
                if n >= MAX_PENDING:
                    return "full"
                conn.execute("INSERT INTO sensors(key, token_hash, status, ip, first_seen, last_seen, last_values) "
                             "VALUES(?, ?, 'pending', ?, ?, ?, ?)",
                             (m["key"], th, client_ip, now, now, json.dumps(m["values"])))
            else:
                conn.execute("UPDATE sensors SET token_hash=?, ip=?, last_seen=?, last_values=? WHERE id=?",
                             (th, client_ip, now, json.dumps(m["values"]), row["id"]))
        return "pending"
    if row["token_hash"] != th:
        return "ignored"
    if state is not None:
        with state.lock:
            if received - state.last.get(m["key"], 0) < MIN_INTERVAL or not state.take(received):
                return "rate"
            state.last[m["key"]] = received
    store(db, row["id"], m, client_ip, now)
    return "ok"


def weight(raw: float, cal: dict | None) -> float | None:
    """Kilogramy ze surové hodnoty převodníku: (raw - offset) / scale. None = nekalibrováno."""
    if not cal or not cal.get("scale") or cal.get("offset") is None:
        return None
    return round((raw - cal["offset"]) / cal["scale"], 3)


def store(db, sensor_id: int, m: dict, client_ip: str, now: int) -> None:
    if "raw" in m["values"]:                     # včelí váha: přepočet na kg podle kalibrace čidla
        with db.session() as conn:
            row = conn.execute("SELECT calibration FROM sensors WHERE id=?", (sensor_id,)).fetchone()
        kg = weight(m["values"]["raw"], _js(row["calibration"] if row else None, {}))
        if kg is not None:
            m = dict(m, values={"weight_kg": kg, **m["values"]})
    vals = dict(m["values"])
    for extra in ("battery_v", "rssi"):
        if m.get(extra) is not None:
            vals[extra] = m[extra]
    with db.session() as conn:
        conn.executemany("INSERT INTO sensor_readings(sensor_id, ts, metric, value) VALUES(?, ?, ?, ?)",
                         [(sensor_id, m["ts"], k, v) for k, v in vals.items()])
        conn.execute("UPDATE sensors SET ip=?, last_seen=?, last_values=?, "
                     "battery_v=COALESCE(?, battery_v), rssi=COALESCE(?, rssi) WHERE id=?",
                     (client_ip, now, json.dumps(m["values"]), m.get("battery_v"), m.get("rssi"), sensor_id))


def ingest_internal(db, key: str, name: str, values: dict, battery_v: float | None = None,
                    ip: str = "", received: float | None = None, silent_min: int = 30,
                    battery_min: float | None = None, limits: dict | None = None) -> None:
    """Měření z přijatého zdroje uvnitř Hlídače (meteostanice Ecowitt): čidlo se založí rovnou jako
    přijaté (stanici už uživatel přijal), bez tokenu - přes HTTP příjem ho tedy nikdo nepodvrhne.
    Poslední hodnoty se obnoví pokaždé, do historie jde nejvýš jednou za ECOWITT_STORE_EVERY."""
    received = received or time.time()
    now = int(received)
    values = {k: round(v, 4) for k, v in values.items() if METRIC_RE.match(k) and _num(v) is not None}
    if not values and battery_v is None:
        return
    with db.session() as conn:
        row = conn.execute("SELECT id, status FROM sensors WHERE key=?", (key,)).fetchone()
        if row is None:
            cur = conn.execute(
                "INSERT INTO sensors(key, name, token_hash, status, ip, first_seen, last_seen, silent_min, "
                "battery_min, limits) VALUES(?, ?, '', 'ok', ?, ?, ?, ?, ?, ?)",
                (key, name, ip, now, now, silent_min, battery_min, json.dumps(limits or {})))
            sid = cur.lastrowid
        elif row["status"] != "ok":
            return
        else:
            sid = row["id"]
    with _internal_lock:
        lk = (db.path, key)
        last = _internal_last.get(lk, 0)
        due = received - last >= ECOWITT_STORE_EVERY or received < last   # čas couvl (test, přenos DB)
        if due:
            _internal_last[lk] = received
    m = {"ts": now, "values": values, "battery_v": battery_v, "rssi": None}
    if due:
        store(db, sid, m, ip, now)
    else:
        with db.session() as conn:
            conn.execute("UPDATE sensors SET ip=?, last_seen=?, last_values=?, battery_v=COALESCE(?, battery_v) "
                         "WHERE id=?", (ip, now, json.dumps(values), battery_v, sid))


# ------------------------------------------------------------------ kalibrace (včelí váha)
CAL_SAMPLES = 3          # tára a závaží z mediánu posledních měření (instalační režim posílá po 30 s)
CAL_MAX_AGE = 15 * 60    # starší měření se pro kalibraci nepoužijí (podložka se mezitím mohla změnit)


def _recent_raw(conn, sensor_id: int, now: int) -> float | None:
    rows = [r[0] for r in conn.execute(
        "SELECT value FROM sensor_readings WHERE sensor_id=? AND metric='raw' AND ts>=? ORDER BY ts DESC LIMIT ?",
        (sensor_id, now - CAL_MAX_AGE, CAL_SAMPLES))]
    if not rows:
        return None
    rows.sort()
    return rows[len(rows) // 2]


def _recompute(conn, sensor_id: int, cal: dict | None) -> int:
    """Historie weight_kg znovu ze surových hodnot (po změně kalibrace)."""
    conn.execute("DELETE FROM sensor_readings WHERE sensor_id=? AND metric='weight_kg'", (sensor_id,))
    if not cal:
        return 0
    rows = conn.execute("SELECT ts, value FROM sensor_readings WHERE sensor_id=? AND metric='raw'",
                        (sensor_id,)).fetchall()
    conn.executemany("INSERT INTO sensor_readings(sensor_id, ts, metric, value) VALUES(?, ?, 'weight_kg', ?)",
                     [(sensor_id, r["ts"], weight(r["value"], cal)) for r in rows])
    return len(rows)


def calibrate(db, sensor_id: int, action: str, known_kg: str = "", now: float | None = None) -> str:
    """Tára (prázdná podložka), známé závaží (kg na podložce), nebo zrušení. Vrací zprávu pro uživatele."""
    now = int(now or time.time())
    with db.session() as conn:
        row = conn.execute("SELECT calibration, last_values FROM sensors WHERE id=? AND status='ok'",
                           (sensor_id,)).fetchone()
        if row is None:
            return "Čidlo nenalezeno."
        cal = _js(row["calibration"], {})
        if action == "reset":
            conn.execute("UPDATE sensors SET calibration=NULL WHERE id=?", (sensor_id,))
            _recompute(conn, sensor_id, None)
            return "Kalibrace zrušena, ukazuje se jen surová hodnota."
        raw = _recent_raw(conn, sensor_id, now)
        if raw is None:
            return "Za posledních 15 minut nepřišlo žádné měření – počkej na další (po zapnutí uzlu chodí po 30 s)."
        if action == "tare":
            cal = {"offset": raw, "scale": cal.get("scale"), "tared": now}
            msg = "Tára uložena (prázdná podložka = 0 kg)."
            if not cal["scale"]:
                msg += " Teď polož známé závaží, počkej na další měření a zadej jeho hmotnost."
        elif action == "known":
            try:
                kg = float(known_kg.replace(",", "."))
            except ValueError:
                return "Zadej hmotnost závaží v kg, např. 10 nebo 12,5."
            if cal.get("offset") is None:
                return "Nejdřív ulož táru (prázdná podložka)."
            if not 0.5 <= kg <= 500:
                return "Hmotnost závaží musí být 0,5–500 kg."
            diff = raw - cal["offset"]
            if abs(diff) < 100:
                return "Hodnota se od táry skoro neliší – leží závaží opravdu na podložce a přišlo už nové měření?"
            cal = {"offset": cal["offset"], "scale": diff / kg, "tared": cal.get("tared"), "known_kg": kg,
                   "calibrated": now}
            msg = f"Kalibrace uložena: {kg:g} kg. Váha teď ukazuje kilogramy."
        else:
            return "Neznámá akce."
        conn.execute("UPDATE sensors SET calibration=? WHERE id=?", (json.dumps(cal), sensor_id))
        if cal.get("scale"):
            n = _recompute(conn, sensor_id, cal)
            if action == "tare" and n:
                msg += f" Přepočteno {n} měření."
            # poslední hodnoty na stránce hned v kg
            values = _js(row["last_values"], {})
            if "raw" in values:
                values = {"weight_kg": weight(values["raw"], cal), **{k: v for k, v in values.items() if k != "weight_kg"}}
                conn.execute("UPDATE sensors SET last_values=? WHERE id=?", (json.dumps(values), sensor_id))
        return msg


# ------------------------------------------------------------------ poznámky a denní přehled úlů
NOTE_MAX = 200
QUICK_NOTES = ("prohlídka", "vytáčení medu", "krmení", "nástavek přidán", "nástavek odebrán", "léčení")


def add_note(db, sensor_id: int, text: str, now: float | None = None) -> bool:
    text = " ".join((text or "").split())[:NOTE_MAX]
    if not text:
        return False
    with db.session() as conn:
        if conn.execute("SELECT 1 FROM sensors WHERE id=? AND status='ok'", (sensor_id,)).fetchone() is None:
            return False
        conn.execute("INSERT INTO sensor_notes(sensor_id, ts, text) VALUES(?, ?, ?)",
                     (sensor_id, int(now or time.time()), text))
    return True


def delete_note(db, note_id: int) -> None:
    with db.session() as conn:
        conn.execute("DELETE FROM sensor_notes WHERE id=?", (note_id,))


def notes(conn, sensor_id: int, limit: int = 5) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT id, ts, text FROM sensor_notes WHERE sensor_id=? ORDER BY ts DESC, id DESC LIMIT ?", (sensor_id, limit))]


def hives_day(conn, end: int, hours: int = 24) -> list[dict]:
    """Váhy (čidla s weight_kg) za posledních ``hours``: poslední hmotnost, změna proti stavu před
    ``hours`` hodinami a poznámky z té doby (vytáčení, krmení vysvětlí skok). Jen čte."""
    start = end - hours * 3600
    out = []
    for s in conn.execute("SELECT id, key, name FROM sensors WHERE status='ok' ORDER BY COALESCE(name, key)"):
        last = conn.execute("SELECT ts, value FROM sensor_readings WHERE sensor_id=? AND metric='weight_kg' "
                            "AND ts<=? ORDER BY ts DESC LIMIT 1", (s["id"], end)).fetchone()
        if last is None or last["ts"] < start:
            continue
        before = conn.execute("SELECT value FROM sensor_readings WHERE sensor_id=? AND metric='weight_kg' "
                              "AND ts<=? ORDER BY ts DESC LIMIT 1", (s["id"], start)).fetchone()
        if before is None:      # váha běží kratší dobu: od prvního měření v okně
            before = conn.execute("SELECT value FROM sensor_readings WHERE sensor_id=? AND metric='weight_kg' "
                                  "AND ts>=? ORDER BY ts LIMIT 1", (s["id"], start)).fetchone()
        n = [r["text"] for r in conn.execute(
            "SELECT text FROM sensor_notes WHERE sensor_id=? AND ts>? AND ts<=? ORDER BY ts", (s["id"], start, end))]
        out.append({"name": s["name"] or s["key"], "kg": last["value"],
                    "delta": round(last["value"] - before["value"], 2), "notes": n})
    return out


# ------------------------------------------------------------------ správa z GUI
def approve(db, sensor_id: int, name: str = "") -> bool:
    with db.session() as conn:
        cur = conn.execute("UPDATE sensors SET status='ok', name=COALESCE(NULLIF(?, ''), name, key) "
                           "WHERE id=? AND status='pending'", (name.strip()[:60], sensor_id))
        return cur.rowcount == 1


def forget(db, sensor_id: int, keep_data: bool = False) -> None:
    """Odebrat čidlo. S daty: jen se znovu zařadí mezi čekající (nový token přijme až uživatel)."""
    with db.session() as conn:
        if keep_data:
            conn.execute("UPDATE sensors SET status='pending', token_hash='' WHERE id=?", (sensor_id,))
        else:
            conn.execute("DELETE FROM sensors WHERE id=?", (sensor_id,))


def mute(db, sensor_id: int, hours: float, now: float | None = None) -> None:
    now = int(now or time.time())
    hours = max(0.0, min(float(hours), MUTE_MAX_H))
    with db.session() as conn:
        conn.execute("UPDATE sensors SET muted_until=? WHERE id=?", (now + int(hours * 3600) if hours else 0, sensor_id))


def parse_limits(text: str) -> dict:
    """Řádky „veličina min max [změna]“, prázdné = nehlídat („-“). Např. ``weight_kg 10 - 2``."""
    out = {}
    for line in (text or "").splitlines()[:MAX_METRICS]:
        parts = line.replace(",", ".").split()
        if not parts or not METRIC_RE.match(parts[0]):
            continue
        lim = {}
        for name, raw in zip(("min", "max", "step"), parts[1:4]):
            try:
                x = float(raw)
            except ValueError:
                continue
            if math.isfinite(x):
                lim[name] = abs(x) if name == "step" else x
        if lim:
            out[parts[0]] = lim
    return out


def limits_text(limits: dict) -> str:
    def f(v):
        return "-" if v is None else f"{v:g}"
    return "\n".join(f"{k} {f(v.get('min'))} {f(v.get('max'))} {f(v.get('step'))}".rstrip(" -")
                     for k, v in (limits or {}).items())


def update(db, sensor_id: int, name: str, limits: str, silent_min: int, battery_min: str) -> None:
    try:
        bmin = float(battery_min.replace(",", ".")) if battery_min.strip() else None
    except ValueError:
        bmin = None
    with db.session() as conn:
        conn.execute("UPDATE sensors SET name=?, limits=?, silent_min=?, battery_min=? WHERE id=?",
                     (name.strip()[:60] or None, json.dumps(parse_limits(limits)),
                      max(0, min(int(silent_min), 7 * 24 * 60)), bmin, sensor_id))


def _js(v, default):
    try:
        x = json.loads(v or "null")
    except ValueError:
        return default
    return x if isinstance(x, type(default)) else default


def listing(db, now: float | None = None) -> list[dict]:
    now = int(now or time.time())
    with db.session() as conn:
        rows = [dict(r) for r in conn.execute("SELECT * FROM sensors ORDER BY status DESC, COALESCE(name, key)")]
    for r in rows:
        r.pop("token_hash", None)
        r["values"] = _js(r.pop("last_values"), {})
        r["calibration"] = _js(r.get("calibration"), {})
        r["limits"] = _js(r["limits"], {})
        r["limits_text"] = limits_text(r["limits"])
        r["fresh"] = bool(r["silent_min"] == 0 or now - r["last_seen"] <= r["silent_min"] * 60)
        r["muted"] = r["muted_until"] > now
        r["labels"] = {k: METRICS.get(k, (k, "")) for k in r["values"]}
    return rows


def history(conn, sensor_id: int, metric: str, hours: int = 24 * 7, now: float | None = None) -> list[tuple]:
    now = int(now or time.time())
    return [tuple(r) for r in conn.execute(
        "SELECT ts, value FROM sensor_readings WHERE sensor_id=? AND metric=? AND ts>=? ORDER BY ts",
        (sensor_id, metric, now - hours * 3600))]


def status(db) -> dict:
    return {"enabled": enabled(db), "port": port(db), "path": PATH,
            "error": db.get_setting("sensors_error") or ""}


def clean(db, now: float | None = None) -> None:
    now = int(now or time.time())
    with db.session() as conn:
        conn.execute("DELETE FROM sensor_readings WHERE ts < ?", (now - RAW_DAYS * 86400,))
        # čekající čidla, která se týden neozvala, nechat zmizet (nikdo je nepřijal)
        conn.execute("DELETE FROM sensors WHERE status='pending' AND last_seen < ?", (now - 7 * 86400,))


# ------------------------------------------------------------------ upozornění
def _label(s: dict) -> str:
    return s.get("name") or s["key"]


def check(db, now: float | None = None) -> int:
    """Projde přijatá čidla a založí upozornění. Vrací počet nových upozornění."""
    from .store import add_alert
    now = int(now or time.time())
    made = 0
    eco_on = ecowitt.enabled(db)
    with db.session() as conn:
        rows = [dict(r) for r in conn.execute("SELECT * FROM sensors WHERE status='ok'")]
        for s in rows:
            st = _js(s["alert_state"], {})
            new = dict(st)
            name = _label(s)

            def fire(key, type_, title, detail, repeat_h):
                nonlocal made
                prev = st.get(key)
                if prev and now - prev < repeat_h * 3600:
                    new[key] = prev
                    return
                add_alert(conn, type_, "warn", title, detail=detail, ts=now)
                new[key] = now
                made += 1

            # čidlo nehlásí (hlídá se i při údržbě: výpadek baterie nebo spoje je potřeba vědět);
            # čidla meteostanice ne, když je příjem ze stanice vypnutý (to uživatel ví)
            watch_silent = s["silent_min"] and not (s["key"].startswith(ECOWITT_PREFIX) and not eco_on)
            if watch_silent and now - s["last_seen"] > s["silent_min"] * 60:
                fire("silent", "sensor_silent", f"Čidlo {name} nehlásí",
                     {"naposledy": time.strftime("%d.%m. %H:%M", time.localtime(s["last_seen"]))}, REPEAT_H * 4)
            elif "silent" in st and now - s["last_seen"] <= (s["silent_min"] or 10 ** 9) * 60:
                new.pop("silent")
                add_alert(conn, "sensor_back", "info", f"Čidlo {name} zase posílá data", ts=now)
                made += 1
            # baterie (s hysterezí); čidla, která hlásí jen „slabá ano/ne“, posílají battery_low
            b, bmin = s["battery_v"], s["battery_min"]
            low_flag = _js(s["last_values"], {}).get("battery_low")
            if b is not None and bmin is not None and b < bmin:
                fire("battery", "sensor_battery", f"Slabá baterie čidla {name}",
                     {"napětí": f"{b:.2f} V", "hranice": f"{bmin:.2f} V"}, BATTERY_REPEAT_H)
            elif low_flag == 1:
                fire("battery", "sensor_battery", f"Slabá baterie čidla {name}", {"stav": "čidlo hlásí slabou baterii"},
                     BATTERY_REPEAT_H)
            elif "battery" in st and low_flag != 1 and (b is None or bmin is None or b >= bmin + BATTERY_HYST):
                new.pop("battery")
            # hodnoty: rozsah a náhlá změna (při údržbě ne)
            muted = s["muted_until"] > now
            limits = _js(s["limits"], {})
            values = _js(s["last_values"], {})
            for metric, lim in limits.items():
                v = values.get(metric)
                if not isinstance(lim, dict) or not isinstance(v, (int, float)):
                    continue
                lo, hi = lim.get("min"), lim.get("max")
                span = abs(hi - lo) if lo is not None and hi is not None else max(abs(v), 1.0)
                hyst = 0.02 * span
                rk = f"range:{metric}"
                unit = METRICS.get(metric, (metric, ""))[1]
                label = METRICS.get(metric, (metric, ""))[0]
                out_lo = lo is not None and v < lo
                out_hi = hi is not None and v > hi
                if (out_lo or out_hi) and not muted:
                    fire(rk, "sensor_range",
                         f"{name}: {label} {'pod' if out_lo else 'nad'} hranicí ({v:g} {unit})".rstrip(),
                         {"hodnota": f"{v:g} {unit}".strip(), "hranice": f"{lo if out_lo else hi:g} {unit}".strip()},
                         REPEAT_H)
                elif rk in st and not out_lo and not out_hi and \
                        (lo is None or v >= lo + hyst) and (hi is None or v <= hi - hyst):
                    new.pop(rk)
                step = lim.get("step")
                if step and not muted:
                    last = conn.execute(
                        "SELECT ts, value FROM sensor_readings WHERE sensor_id=? AND metric=? ORDER BY ts DESC LIMIT 2",
                        (s["id"], metric)).fetchall()
                    sk = f"step:{metric}"
                    if len(last) == 2 and last[0]["ts"] - last[1]["ts"] <= STEP_WINDOW \
                            and last[0]["ts"] > st.get(sk, 0) and last[0]["ts"] > s["muted_until"]:
                        d = last[0]["value"] - last[1]["value"]
                        if abs(d) >= step:
                            add_alert(conn, "sensor_step", "warn",
                                      f"{name}: {label} se náhle změnila o {d:+g} {unit}".rstrip(),
                                      detail={"před": f"{last[1]['value']:g} {unit}".strip(),
                                              "teď": f"{last[0]['value']:g} {unit}".strip()}, ts=now)
                            new[sk] = last[0]["ts"]
                            made += 1
            if new != st:
                conn.execute("UPDATE sensors SET alert_state=? WHERE id=?", (json.dumps(new), s["id"]))
    return made


# ------------------------------------------------------------------ HTTP příjem
class _Handler(ecowitt._Handler):
    server_version = "Hlidac-Cidla"

    def do_POST(self):
        rx: Hub = self.server.receiver      # type: ignore[attr-defined]
        ip = self.client_address[0]
        if not is_lan(ip):
            self._reply(403, b"LAN only")
            return
        if self.path.split("?", 1)[0].rstrip("/") != PATH:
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
            body = self.rfile.read(length)
            try:
                data = json.loads(body.decode("utf-8"))
            except ValueError:
                data = None
            result = handle(rx.db, data, ip, state=rx.state)
        except (OSError, TimeoutError):
            return
        except Exception:
            log.exception("Zpracování dat z čidla selhalo")
            self._reply(500, b"error")
            return
        code = {"bad": 400, "ignored": 403, "full": 429, "rate": 429}.get(result, 200)
        self._reply(code, result.encode())


class _Server(ecowitt._Server):
    handler_class = _Handler


class Hub:
    """Příjem dat z čidel + pravidelná kontrola upozornění. ``apply()`` zapne/vypne příjem podle nastavení."""

    def __init__(self, db, host: str = "0.0.0.0"):
        self.db = db
        self.host = host
        self.state = State()
        self._server: _Server | None = None
        self._thread: threading.Thread | None = None
        self._port: int | None = None
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._checker: threading.Thread | None = None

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
                    log.warning("Příjem z čidel: %s", msg)
                    self.db.set_setting("sensors_error", msg)
                    return
                t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 1},
                                     name="cidla", daemon=True)
                try:
                    t.start()
                except Exception as exc:
                    srv.server_close()
                    self.db.set_setting("sensors_error", f"Příjem se nepodařilo spustit ({exc}).")
                    log.exception("Příjem z čidel se nespustil")
                    return
                self._server, self._thread, self._port = srv, t, p
                self.db.set_setting("sensors_error", "")
                log.info("Příjem z čidel poslouchá na %s:%d", self.host, p)
            if (want or ecowitt.enabled(self.db)) and self._checker is None:
                self._checker = threading.Thread(target=self._check_loop, name="cidla-kontrola", daemon=True)
                self._checker.start()

    def _check_loop(self) -> None:
        while not self._stop.wait(CHECK_EVERY):
            if not enabled(self.db) and not ecowitt.enabled(self.db):
                continue
            try:
                check(self.db)
            except Exception:
                log.exception("Kontrola čidel selhala")

    def _stop_locked(self) -> None:
        srv, t = self._server, self._thread
        self._server, self._thread, self._port = None, None, None
        if srv:
            if t is not None and t.is_alive():
                srv.shutdown()
            srv.server_close()

    def stop(self) -> None:
        self._stop.set()
        with self._lock:
            self._stop_locked()
