"""Vysílač LTE a počasí na trase dům → vysílač (Open-Meteo pro body trasy)."""
from __future__ import annotations

import json
import time

from .weather import BACKFILL_DAYS, FORECAST_URL, HOURLY, RECENT_DAYS, _get_json_any, location, parse_hourly

PATH_POINTS = 3              # body trasy: 1/3, 2/3 cesty a vysílač (dům je hlavní místo)
TOWER_MAX_KM = 40            # dál LTE vysílač nebývá; větší vzdálenost = překlep v souřadnicích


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
