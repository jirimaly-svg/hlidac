"""Mapa pokrytí Wi-Fi na pozemku: kam co umístit a kde bude potřeba opakovač.

Podklad je obrázek pozemku od uživatele (fotka, snímek z katastru, náčrt), žádné mapy z internetu.
Body se zadávají na mobilu klepnutím do obrázku; poloha je zlomek šířky a výšky obrázku (0–1),
takže nezávisí na velikosti displeje. Síla signálu bodu je:

  - **ručně** – číslo z aplikace v telefonu (např. WiFiAnalyzer na Androidu), nebo
  - **z měřidla** – poslední hodnota ``wifi_dbm`` od čidla přes příjem čidel (sensors.py), třeba
    přijímač včelí váhy nebo ESP32 na powerbance; použije se jen čerstvá (do ``METER_MAX_AGE`` s).

Vyhodnocení platí pro 2,4 GHz, na kterém jezdí skoro všechna venkovní zařízení (čidla, sekačky,
kamery, udírna). Jen čte a zapisuje vlastní tabulku ``wifi_map_points``; do DNS ani routeru nesahá.
"""
from __future__ import annotations

import io
import time
from pathlib import Path

IMAGE_NAME = "mapa-wifi.img"
IMAGE_MAX_BYTES = 8 * 1024 * 1024
IMAGE_MAX_SIDE = 2000            # větší obrázek se zmenší (karta Raspberry Pi, data do mobilu)
METER_METRIC = "wifi_dbm"
METER_MAX_AGE = 90               # s – starší hodnota z měřidla neodpovídá místu, kde uživatel stojí
RSSI_MIN, RSSI_MAX = -100, -20
NOTE_MAX = 80

# Vrstvy mapy: Wi-Fi (2,4 GHz) a LoRa (868 MHz, spoj včelí váhy). Každá má vlastní měřidlo
# (čidlo posílá wifi_dbm, resp. lora_dbm), rozsah hodnot a stupnici.
BANDS = {
    "wifi": {"label": "Wi-Fi", "metric": "wifi_dbm", "min": RSSI_MIN, "max": RSSI_MAX},
    "lora": {"label": "LoRa 868 MHz", "metric": "lora_dbm", "min": -140, "max": -20},
}
DEFAULT_BAND = "wifi"


def band_of(value) -> str:
    return value if value in BANDS else DEFAULT_BAND

# (od dBm včetně, úroveň, barva, popis, co tam pojede) – od nejlepší
LEVELS = [
    (-60, "vyborny", "#1a9850", "výborný", "vše včetně kamery s videem"),
    (-67, "dobry", "#91cf60", "dobrý", "kamera, sekačka, telefon, videohovor"),
    (-75, "pouzitelny", "#fee08b", "použitelný", "sekačka, čidla, chytrá zásuvka; kamera může trhat"),
    (-82, "slaby", "#fc8d59", "slabý", "jen čidla, která posílají málo dat (ESP32, meteostanice); občas výpadky"),
    (-999, "nefunguje", "#d73027", "nefunguje spolehlivě", "nic spolehlivě – je potřeba opakovač nebo venkovní přístupový bod"),
]

# LoRa (SF7, 125 kHz – nastavení firmwaru včelí váhy): spolehlivé spojení je nad −110 dBm (README firmwaru),
# citlivost přijímače je kolem −123 dBm. Hodnoty jsou pravidlo palce, ne měření.
LORA_LEVELS = [
    (-90, "vyborny", "#1a9850", "výborný", "velká rezerva – zvládne i horší počasí a listí"),
    (-100, "dobry", "#91cf60", "dobrý", "spoj drží s rezervou"),
    (-110, "pouzitelny", "#fee08b", "použitelný", "spolehlivé spojení (SF7); rezerva je malá"),
    (-118, "slaby", "#fc8d59", "slabý", "na hraně; výpadky zpráv, uzel by musel posílat opakovaně"),
    (-999, "nefunguje", "#d73027", "nefunguje spolehlivě", "uzel tam nedosáhne – jiné místo, výš položená anténa nebo pomalejší nastavení rádia"),
]
LEVEL_SETS = {"wifi": LEVELS, "lora": LORA_LEVELS}


def rate(rssi: float | None, band: str = DEFAULT_BAND) -> dict | None:
    if rssi is None:
        return None
    for floor, key, color, label, works in LEVEL_SETS[band_of(band)]:
        if rssi >= floor:
            return {"key": key, "color": color, "label": label, "works": works}
    return None


def legend(band: str = DEFAULT_BAND) -> list[dict]:
    out, upper = [], None
    for floor, key, color, label, works in LEVEL_SETS[band_of(band)]:
        rng = (f"od {floor} dBm" if upper is None else
               f"{floor} až {upper - 1} dBm" if floor > -999 else f"pod {upper} dBm")
        out.append({"key": key, "color": color, "label": label, "works": works, "range": rng})
        upper = floor
    return out


# ---------------------------------------------------------------- obrázek pozemku
def _kind(data: bytes) -> str | None:
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def save_image(home: Path, data: bytes) -> str:
    """Uloží obrázek pozemku. Vrací chybovou hlášku, nebo "" při úspěchu.
    S Pillow se obrázek otočí podle EXIF (fotka z mobilu), zmenší a uloží jako JPEG bez metadat
    (poloha GPS z fotky nezůstane na kartě)."""
    if not data:
        return "Vyber obrázek."
    if len(data) > IMAGE_MAX_BYTES:
        return f"Obrázek je moc velký (nejvýš {IMAGE_MAX_BYTES // (1024 * 1024)} MB)."
    kind = _kind(data)
    if not kind:
        return "Podporované jsou jen obrázky JPEG, PNG a WebP."
    try:
        from PIL import Image, ImageOps
        with Image.open(io.BytesIO(data)) as im:
            im = ImageOps.exif_transpose(im)
            im.thumbnail((IMAGE_MAX_SIDE, IMAGE_MAX_SIDE))
            if im.mode not in ("RGB", "L"):
                im = im.convert("RGB")
            buf = io.BytesIO()
            im.save(buf, "JPEG", quality=82)
            data, kind = buf.getvalue(), "image/jpeg"
    except ImportError:
        pass                                      # bez Pillow uložit tak, jak je
    except Exception:                             # noqa: BLE001 - poškozený obrázek
        return "Obrázek se nepodařilo přečíst."
    tmp = home / (IMAGE_NAME + ".tmp")
    tmp.write_bytes(data)
    tmp.replace(home / IMAGE_NAME)
    (home / (IMAGE_NAME + ".type")).write_text(kind, encoding="utf-8")
    return ""


def image(home: Path) -> tuple[bytes, str] | None:
    try:
        data = (home / IMAGE_NAME).read_bytes()
    except OSError:
        return None
    try:
        kind = (home / (IMAGE_NAME + ".type")).read_text(encoding="utf-8").strip()
    except OSError:
        kind = ""
    return data, (kind if kind in ("image/jpeg", "image/png", "image/webp") else (_kind(data) or "image/jpeg"))


def image_version(home: Path) -> int:
    try:
        return int((home / IMAGE_NAME).stat().st_mtime)
    except OSError:
        return 0


# ---------------------------------------------------------------- měřidlo
def meters(conn, now: float | None = None, band: str = DEFAULT_BAND) -> list[dict]:
    """Přijatá čidla, která někdy poslala sílu signálu vrstvy (wifi_dbm / lora_dbm), s poslední hodnotou a stářím."""
    now = time.time() if now is None else now
    metric = BANDS[band_of(band)]["metric"]
    rows = conn.execute(
        "SELECT s.id, s.key, s.name, r.ts, r.value FROM sensors s "
        "JOIN sensor_readings r ON r.sensor_id = s.id AND r.metric = ? "
        "WHERE s.status = 'ok' AND r.ts = (SELECT MAX(ts) FROM sensor_readings "
        "WHERE sensor_id = s.id AND metric = ?) ORDER BY s.name, s.key", (metric, metric)).fetchall()
    return [{"id": r["id"], "name": r["name"] or r["key"], "ts": r["ts"], "rssi": r["value"],
             "age": max(0, int(now - r["ts"])), "fresh": now - r["ts"] <= METER_MAX_AGE} for r in rows]


def meter_value(conn, sensor_id: int, now: float | None = None, band: str = DEFAULT_BAND) -> tuple[float | None, str]:
    for m in meters(conn, now, band):
        if m["id"] == sensor_id:
            if not m["fresh"]:
                return None, (f"Měřidlo {m['name']} naposledy poslalo signál před {m['age']} s – "
                              "počkej na novou hodnotu (posílá ji zhruba co 20–60 s).")
            return m["rssi"], m["name"]
    return None, f"Měřidlo nenalezeno (musí být přijaté v Čidla a posílat {BANDS[band_of(band)]['metric']})."


# ---------------------------------------------------------------- body
def add_point(conn, x: float, y: float, rssi: float, source: str = "manual", note: str = "",
              ts: int | None = None, band: str = DEFAULT_BAND) -> int | None:
    """Uloží bod vrstvy ``band``. x, y = zlomek šířky a výšky obrázku. Vrací id, nebo None pro nesmyslné hodnoty."""
    band = band_of(band)
    try:
        x, y, rssi = float(x), float(y), float(rssi)
    except (TypeError, ValueError):
        return None
    if not (0 <= x <= 1 and 0 <= y <= 1) or not (BANDS[band]["min"] <= rssi <= BANDS[band]["max"]):
        return None
    cur = conn.execute("INSERT INTO wifi_map_points(ts, x, y, rssi, source, note, layer) VALUES(?,?,?,?,?,?,?)",
                       (int(ts or time.time()), x, y, round(rssi, 1), source[:40], (note or "").strip()[:NOTE_MAX], band))
    return cur.lastrowid


def delete_point(conn, point_id: int) -> None:
    conn.execute("DELETE FROM wifi_map_points WHERE id=?", (point_id,))


def clear(conn, band: str = DEFAULT_BAND) -> None:
    """Smaže body jedné vrstvy (druhá zůstane)."""
    conn.execute("DELETE FROM wifi_map_points WHERE layer=?", (band_of(band),))


def points(conn, band: str = DEFAULT_BAND) -> list[dict]:
    band = band_of(band)
    out = []
    for r in conn.execute("SELECT * FROM wifi_map_points WHERE layer=? ORDER BY ts, id", (band,)):
        p = dict(r)
        p["rate"] = rate(p["rssi"], band)
        out.append(p)
    return out


def summary(pts: list[dict], band: str = DEFAULT_BAND) -> dict:
    """Počty podle úrovní a místa vhodná pro opakovač.

    Opakovač potřebuje sám dobrý signál od routeru a má stát co nejblíž slabým místům. Kandidáti
    jsou proto body s dobrým signálem (−55 až −67 dBm; silnější bývá u routeru) nejblíž ke slabým (pod −75 dBm)."""
    band = band_of(band)
    counts = {lv[1]: 0 for lv in LEVEL_SETS[band]}
    for p in pts:
        if p.get("rate"):
            counts[p["rate"]["key"]] += 1
    if band == "lora":      # u LoRa se opakovač nenavrhuje: špatná místa jen označit
        weak = [p for p in pts if p["rssi"] < -110]
        return {"total": len(pts), "counts": counts, "weak": len(weak), "repeater_ids": [],
                "need_repeater": bool(weak)}
    weak = [p for p in pts if p["rssi"] < -75]
    good = [p for p in pts if -67 <= p["rssi"] < -55]
    cands = []
    if weak and good:
        def dist(a, b):
            return ((a["x"] - b["x"]) ** 2 + (a["y"] - b["y"]) ** 2) ** 0.5
        ranked = sorted(good, key=lambda g: min(dist(g, w) for w in weak))
        cands = [g["id"] for g in ranked[:2]]
    return {"total": len(pts), "counts": counts, "weak": len(weak), "repeater_ids": cands,
            "need_repeater": bool(weak)}


def page_data(conn, home: Path, band: str = DEFAULT_BAND) -> dict:
    band = band_of(band)
    pts = points(conn, band)
    return {"band": band, "band_label": BANDS[band]["label"], "metric": BANDS[band]["metric"],
            "rssi_min": BANDS[band]["min"],
            "points": pts, "summary": summary(pts, band), "legend": legend(band), "meters": meters(conn, band=band),
            "has_image": image(home) is not None, "image_v": image_version(home),
            # do šablony přes |tojson (poznámka je text od uživatele)
            "points_js": [{k: p[k] for k in ("id", "x", "y", "rssi", "note", "ts")}
                          | {"color": p["rate"]["color"] if p["rate"] else "#888",
                             "label": p["rate"]["label"] if p["rate"] else ""} for p in pts]}


# ---------------------------------------------------------------- letecký snímek z ČÚZK
# Ortofoto České republiky (ČÚZK, otevřená data, bez registrace). Stahuje se jen na pokyn uživatele,
# jednou: obrázek pak leží v Hlídači jako by ho nahrál sám. Pevná adresa, žádné parametry od uživatele
# kromě souřadnic a velikosti výřezu (čísla). Jen území ČR – jinde ČÚZK nemá snímky.
ORTHO_URL = "https://ags.cuzk.gov.cz/arcgis1/services/ORTOFOTO/MapServer/WMSServer"
ORTHO_ATTRIBUTION = "Ortofoto © ČÚZK"
ORTHO_SIZES = (150, 250, 400, 600)     # strana čtvercového výřezu v metrech
ORTHO_PX = 1600                         # 400 m → 25 cm na bod; víc dat po LTE netřeba
ORTHO_LIMIT = 8 * 1024 * 1024
CZ_BOUNDS = (48.5, 51.1, 12.0, 18.9)    # lat min, lat max, lon min, lon max
GEO_SETTING = "wifimap_geo"
_EARTH_R = 6378137.0


def parse_coords(text: str) -> tuple[float, float] | None:
    """„49.3712, 15.3988“, „49.3712322N, 15.3987667E“ (Mapy.cz) i s mezerami. Pořadí šířka, délka."""
    import re
    parts = re.findall(r"(-?\d+(?:[.,]\d+)?)\s*°?\s*([NSEWnsew])?", (text or "").replace(";", " "))
    vals = []
    for num, hemi in parts[:2]:
        try:
            v = float(num.replace(",", "."))
        except ValueError:
            return None
        if hemi and hemi.upper() in "SW":
            v = -abs(v)
        vals.append((v, hemi.upper() if hemi else ""))
    if len(vals) != 2:
        return None
    (a, ha), (b, hb) = vals
    if ha in "EW" and ha and hb in "NS" and hb:     # zapsáno obráceně: 15.39E, 49.37N
        a, b = b, a
    return a, b


def in_cz(lat: float, lon: float) -> bool:
    return CZ_BOUNDS[0] <= lat <= CZ_BOUNDS[1] and CZ_BOUNDS[2] <= lon <= CZ_BOUNDS[3]


def ortho_bbox(lat: float, lon: float, side_m: float) -> tuple[float, float, float, float]:
    """Čtverec side_m × side_m kolem bodu v EPSG:3857 (Web Mercator zvětšuje k pólům o 1/cos φ)."""
    import math
    x = _EARTH_R * math.radians(lon)
    y = _EARTH_R * math.log(math.tan(math.pi / 4 + math.radians(lat) / 2))
    half = side_m / 2 / math.cos(math.radians(lat))
    return x - half, y - half, x + half, y + half


def ortho_url(lat: float, lon: float, side_m: float) -> str:
    import urllib.parse
    bbox = ",".join(f"{v:.2f}" for v in ortho_bbox(lat, lon, side_m))
    return ORTHO_URL + "?" + urllib.parse.urlencode({
        "SERVICE": "WMS", "VERSION": "1.3.0", "REQUEST": "GetMap", "LAYERS": "0", "STYLES": "default",   # prázdné STYLES ČÚZK odmítá
        "CRS": "EPSG:3857", "BBOX": bbox, "WIDTH": ORTHO_PX, "HEIGHT": ORTHO_PX, "FORMAT": "image/jpeg"})


def fetch_ortho(lat: float, lon: float, side_m: float, timeout: float = 40) -> bytes:
    """Stáhne snímek. RuntimeError s českou zprávou (bez textu odpovědi serveru)."""
    import urllib.error
    import urllib.request
    if not in_cz(lat, lon):
        raise RuntimeError("Souřadnice nejsou v Česku – ČÚZK má snímky jen z území ČR.")
    if side_m not in ORTHO_SIZES:
        raise RuntimeError("Neplatná velikost výřezu.")
    req = urllib.request.Request(ortho_url(lat, lon, side_m), headers={"User-Agent": "Hlidac (mapa Wi-Fi)"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 (pevná adresa ČÚZK)
            ctype = (r.headers.get("Content-Type") or "").split(";")[0].strip()
            data = r.read(ORTHO_LIMIT + 1)
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"Server ČÚZK odpověděl chybou {exc.code}. Zkus to později.") from None
    except (urllib.error.URLError, TimeoutError, OSError):
        raise RuntimeError("Server ČÚZK se nepodařilo zastihnout (internet, nebo je mimo provoz).") from None
    if len(data) > ORTHO_LIMIT or ctype != "image/jpeg" or _kind(data) != "image/jpeg":
        raise RuntimeError("Server ČÚZK nevrátil obrázek. Zkus to později.")
    return data


def save_ortho(db, home: Path, lat: float, lon: float, side_m: float, fetch=None) -> str:
    """Stáhne a uloží snímek jako obrázek pozemku. Vrací chybovou hlášku, nebo "" při úspěchu."""
    import json as _json
    try:
        data = (fetch or fetch_ortho)(lat, lon, side_m)
    except RuntimeError as exc:
        return str(exc)
    err = save_image(home, data)
    if err:
        return err
    db.set_setting(GEO_SETTING, _json.dumps({"lat": round(lat, 6), "lon": round(lon, 6), "side_m": side_m,
                                             "source": ORTHO_ATTRIBUTION, "ts": int(time.time())}))
    return ""


def gps_to_xy(g: dict, lat: float, lon: float) -> tuple[float, float] | None:
    """GPS → poloha v obrázku (zlomek šířky a výšky, 0–1), obrácením ortho_bbox uloženého výřezu.
    Jde jen u ortofota z ČÚZK (g = uložené wifimap_geo). Mimo snímek vrací None."""
    import math
    try:
        x0, y0, x1, y1 = ortho_bbox(float(g["lat"]), float(g["lon"]), float(g["side_m"]))
        mx = _EARTH_R * math.radians(lon)
        my = _EARTH_R * math.log(math.tan(math.pi / 4 + math.radians(lat) / 2))
    except (KeyError, TypeError, ValueError):
        return None
    x, y = (mx - x0) / (x1 - x0), (y1 - my) / (y1 - y0)       # obrázek má počátek vlevo nahoře
    return (x, y) if 0 <= x <= 1 and 0 <= y <= 1 else None


def forget_geo(db) -> None:
    """Vlastní obrázek nemá známé souřadnice: uložený výřez ortofota k němu nepatří."""
    db.set_setting(GEO_SETTING, "")


def geo(db) -> dict | None:
    import json as _json
    try:
        g = _json.loads(db.get_setting(GEO_SETTING) or "null")
    except ValueError:
        return None
    return g if isinstance(g, dict) and g.get("side_m") else None
