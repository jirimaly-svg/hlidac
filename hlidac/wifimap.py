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

# (od dBm včetně, úroveň, barva, popis, co tam pojede) – od nejlepší
LEVELS = [
    (-60, "vyborny", "#1a9850", "výborný", "vše včetně kamery s videem"),
    (-67, "dobry", "#91cf60", "dobrý", "kamera, sekačka, telefon, videohovor"),
    (-75, "pouzitelny", "#fee08b", "použitelný", "sekačka, čidla, chytrá zásuvka; kamera může trhat"),
    (-82, "slaby", "#fc8d59", "slabý", "jen čidla, která posílají málo dat (ESP32, meteostanice); občas výpadky"),
    (-999, "nefunguje", "#d73027", "nefunguje spolehlivě", "nic spolehlivě – je potřeba opakovač nebo venkovní přístupový bod"),
]


def rate(rssi: float | None) -> dict | None:
    if rssi is None:
        return None
    for floor, key, color, label, works in LEVELS:
        if rssi >= floor:
            return {"key": key, "color": color, "label": label, "works": works}
    return None


def legend() -> list[dict]:
    out, upper = [], None
    for floor, key, color, label, works in LEVELS:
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
def meters(conn, now: float | None = None) -> list[dict]:
    """Přijatá čidla, která někdy poslala sílu Wi-Fi (wifi_dbm), s poslední hodnotou a jejím stářím."""
    now = time.time() if now is None else now
    rows = conn.execute(
        "SELECT s.id, s.key, s.name, r.ts, r.value FROM sensors s "
        "JOIN sensor_readings r ON r.sensor_id = s.id AND r.metric = ? "
        "WHERE s.status = 'ok' AND r.ts = (SELECT MAX(ts) FROM sensor_readings "
        "WHERE sensor_id = s.id AND metric = ?) ORDER BY s.name, s.key", (METER_METRIC, METER_METRIC)).fetchall()
    return [{"id": r["id"], "name": r["name"] or r["key"], "ts": r["ts"], "rssi": r["value"],
             "age": max(0, int(now - r["ts"])), "fresh": now - r["ts"] <= METER_MAX_AGE} for r in rows]


def meter_value(conn, sensor_id: int, now: float | None = None) -> tuple[float | None, str]:
    for m in meters(conn, now):
        if m["id"] == sensor_id:
            if not m["fresh"]:
                return None, (f"Měřidlo {m['name']} naposledy poslalo signál před {m['age']} s – "
                              "počkej na novou hodnotu (posílá ji zhruba co 20–60 s).")
            return m["rssi"], m["name"]
    return None, "Měřidlo nenalezeno (musí být přijaté v Čidla a posílat wifi_dbm)."


# ---------------------------------------------------------------- body
def _clip(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def add_point(conn, x: float, y: float, rssi: float, source: str = "manual", note: str = "",
              ts: int | None = None) -> int | None:
    """Uloží bod. x, y = zlomek šířky a výšky obrázku. Vrací id, nebo None pro nesmyslné hodnoty."""
    try:
        x, y, rssi = float(x), float(y), float(rssi)
    except (TypeError, ValueError):
        return None
    if not (0 <= x <= 1 and 0 <= y <= 1) or not (RSSI_MIN <= rssi <= RSSI_MAX):
        return None
    cur = conn.execute("INSERT INTO wifi_map_points(ts, x, y, rssi, source, note) VALUES(?,?,?,?,?,?)",
                       (int(ts or time.time()), x, y, round(rssi, 1), source[:40], (note or "").strip()[:NOTE_MAX]))
    return cur.lastrowid


def delete_point(conn, point_id: int) -> None:
    conn.execute("DELETE FROM wifi_map_points WHERE id=?", (point_id,))


def clear(conn) -> None:
    conn.execute("DELETE FROM wifi_map_points")


def points(conn) -> list[dict]:
    out = []
    for r in conn.execute("SELECT * FROM wifi_map_points ORDER BY ts, id"):
        p = dict(r)
        p["rate"] = rate(p["rssi"])
        out.append(p)
    return out


def summary(pts: list[dict]) -> dict:
    """Počty podle úrovní a místa vhodná pro opakovač.

    Opakovač potřebuje sám dobrý signál od routeru a má stát co nejblíž slabým místům. Kandidáti
    jsou proto body s dobrým signálem (−55 až −67 dBm; silnější bývá u routeru) nejblíž ke slabým (pod −75 dBm)."""
    counts = {lv[1]: 0 for lv in LEVELS}
    for p in pts:
        if p.get("rate"):
            counts[p["rate"]["key"]] += 1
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


def page_data(conn, home: Path) -> dict:
    pts = points(conn)
    return {"points": pts, "summary": summary(pts), "legend": legend(), "meters": meters(conn),
            "has_image": image(home) is not None, "image_v": image_version(home),
            # do šablony přes |tojson (poznámka je text od uživatele)
            "points_js": [{k: p[k] for k in ("id", "x", "y", "rssi", "note", "ts")}
                          | {"color": p["rate"]["color"] if p["rate"] else "#888",
                             "label": p["rate"]["label"] if p["rate"] else ""} for p in pts]}
