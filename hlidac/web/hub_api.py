"""Čtecí rozhraní pro Hub (/api/hub/*, od 1.31.0).

Jen čtení. Smí sem i Hub s tokenem (hubtoken.py), proto každá odpověď má vlastní výslovný výběr polí:
nikdy `SELECT *` ani `dict(row)` (nová pole v databázi se tak k Hubu nedostanou sama), žádné
texty výjimek, žádný obsah SMS, žádné tokeny, MAC adresy ani poznámky uživatele. Čísla počítají
stejné funkce jako stránky Hlídače; Hub je jen vyhodnocuje.

Odpovědi jsou drahé na Raspberry Pi 3B+, proto se souhrny drží v paměti 60 s (počasí 5 min)."""
from __future__ import annotations

import threading
import time

from fastapi import FastAPI, HTTPException

from .. import __version__, forecast, queries, sensors, traffic, weather

SKRYTE_TYPY = {"sms"}              # upozornění s obsahem SMS se k Hubu nedostane ani jako titulek
MAX_BODU = 1500                    # nejvíc bodů jedné řady (delší řady se prořeďují)


def _meze(v: int, lo: int, hi: int) -> int:
    return max(lo, min(int(v), hi))


def _redit(rows: list, limit: int = MAX_BODU) -> list:
    if len(rows) <= limit:
        return [[t, v] for t, v in rows]
    krok = -(-len(rows) // limit)
    return [[t, v] for t, v in rows[::krok]]


def _lte_bez_chyb(summary: dict) -> dict:
    """Poslední měření nese text chyby (`error`) a označení místa; Hub dostane jen ano/ne."""
    out = dict(summary)
    last = out.get("last")
    if isinstance(last, dict):
        out["last"] = {k: v for k, v in last.items() if k not in ("error", "place")} | {
            "has_error": bool(last.get("error"))}
    return out


class _Cache:
    def __init__(self):
        self._lock = threading.Lock()
        self._data: dict[str, tuple[float, object]] = {}

    def get(self, key: str, ttl: float, fn):
        now = time.time()
        with self._lock:
            hit = self._data.get(key)
            if hit and now - hit[0] < ttl:
                return hit[1]
        value = fn()
        with self._lock:
            self._data[key] = (now, value)
            if len(self._data) > 60:
                self._data.pop(min(self._data, key=lambda k: self._data[k][0]))
        return value


def register(app: FastAPI, ctx) -> None:
    svc = ctx.svc
    db = ctx.db
    cache = _Cache()

    # ---------------------------------------------------------------- pomocné výběry polí
    def stav() -> dict:
        """Jen ano/ne a krátký kód problému, ne texty chyb (v nich by mohlo být cokoli)."""
        dns_ok = bool(svc.dns.running) and not svc.dns.error
        lte_last = getattr(svc.lte, "last", None) or {}
        sens = getattr(svc, "sensors", None)
        return {
            "version": __version__,
            "dns": {"ok": dns_ok, "problem": None if dns_ok else "dns_error"},
            "recorder": {"processed": svc.recorder.processed, "dropped": svc.recorder.dropped,
                         "queue": svc.recorder.queue.qsize()},
            "discovery": {"ok": not svc.discovery.error, "devices": svc.discovery.last_count,
                          "last_scan": svc.discovery.last_scan},
            "lte": {"ok": not svc.lte.last_error, "problem": "lte_error" if svc.lte.last_error else None,
                    "last_ts": lte_last.get("ts") if isinstance(lte_last, dict) else None},
            "sensors": {"running": bool(sens and sens.running)},
            "now": int(time.time()),
        }

    def zarizeni() -> list[dict]:
        with db.session() as conn:
            rows = conn.execute(
                "SELECT id, COALESCE(name, hostname, vendor, ip) AS display, type, known, is_self, ip, "
                "first_seen, last_seen FROM devices ORDER BY last_seen DESC").fetchall()
        return [{"id": r["id"], "name": r["display"], "type": r["type"], "known": bool(r["known"]),
                 "is_self": bool(r["is_self"]), "ip": r["ip"], "first_seen": r["first_seen"],
                 "last_seen": r["last_seen"]} for r in rows]

    def upozorneni(hours: int, unread: bool, limit: int) -> list[dict]:
        with db.session() as conn:
            rows = queries.alerts(conn, only_unread=unread, limit=limit * 2)
        since = time.time() - hours * 3600
        out = []
        for a in rows:
            if a["type"] in SKRYTE_TYPY or a["ts"] < since:
                continue
            out.append({"id": a["id"], "ts": a["ts"], "type": a["type"], "severity": a["severity"],
                        "title": a["title"], "device": a.get("device"),
                        "acknowledged": bool(a["acknowledged"])})
            if len(out) >= limit:
                break
        return out

    def cidla() -> list[dict]:
        out = []
        for s in sensors.listing(db):
            if s["status"] != "ok":
                continue
            out.append({"id": s["id"], "key": s["key"], "name": s["name"] or s["key"],
                        "last_seen": s["last_seen"], "fresh": s["fresh"], "muted": s["muted"],
                        "battery_v": s["battery_v"], "rssi": s["rssi"], "values": s["values"],
                        "limits": s["limits"]})
        return out

    def vypadky_proudu(days: int) -> list[dict]:
        import json
        since = int(time.time()) - days * 86400
        with db.session() as conn:
            rows = conn.execute("SELECT start_ts, end_ts, related FROM power_outages WHERE end_ts>=? "
                                "ORDER BY start_ts DESC LIMIT 100", (since,)).fetchall()
        out = []
        for r in rows:
            try:
                rel = [str(x.get("text", "")) for x in json.loads(r["related"])] if r["related"] else []
            except (ValueError, AttributeError, TypeError):
                rel = []
            out.append({"start": r["start_ts"], "end": r["end_ts"], "seconds": r["end_ts"] - r["start_ts"],
                        "related": rel})
        return out

    def predpoved() -> list[dict]:
        """Předpověď po dnech od dneška (opravená podle stanice, když už to jde). Bez souřadnic."""
        if not weather.enabled(db):
            return []
        with db.session() as conn:
            rows = forecast.correct(weather.forecast_rows(conn), forecast.load_model(db))
        dnes = time.strftime("%Y-%m-%d")
        klice = ("day", "tmin", "tmax", "tmin_adj", "tmax_adj", "precip", "snow", "gust", "prob", "desc")
        return [{k: d.get(k) for k in klice} for d in weather.forecast_days(rows) if d["day"] >= dnes][:3]

    def pocasi(days: int) -> dict:
        with db.session() as conn:
            effect = weather.lte_effect(conn, days)
        return {"current": weather.current(db), "lte_effect": effect}

    def pocasi_po_dnech(days: int) -> list[dict]:
        """Vlastní stanice po dnech (místní čas): z toho Hub skládá stránku Počasí a pohoda."""
        od = time.strftime("%Y-%m-%d", time.localtime(time.time() - days * 86400))
        with db.session() as conn:
            return [dict(r) for r in conn.execute(
                "SELECT date(ts,'unixepoch','localtime') AS day, COUNT(*) AS hours, "
                "ROUND(AVG(pressure_hpa),1) AS pressure_avg, MIN(pressure_hpa) AS pressure_min, "
                "MAX(pressure_hpa) AS pressure_max, MIN(temp_c) AS temp_min, MAX(temp_c) AS temp_max, "
                "MAX(gust_kmh) AS gust_max FROM weather WHERE source='ecowitt' AND "
                "date(ts,'unixepoch','localtime')>=? GROUP BY day ORDER BY day", (od,))]

    # ---------------------------------------------------------------- cesty
    @app.get("/api/hub/status")
    def hub_status():
        return stav()

    @app.get("/api/hub/lte")
    def hub_lte(hours: int = 24):
        hours = _meze(hours, 1, 24 * 90)

        def spocti():
            with db.session() as conn:
                return {"summary": _lte_bez_chyb(queries.lte_summary(conn, hours)),
                        "outages": queries.lte_outages(conn, hours),
                        "by_hour": queries.lte_by_hour(conn, 30)}
        return cache.get(f"lte:{hours}", 60, spocti)

    @app.get("/api/hub/traffic")
    def hub_traffic(days: int = 30):
        days = _meze(days, 1, 366)

        def spocti():
            with db.session() as conn:
                return {"summary": traffic.summary(conn), "daily": traffic.daily(conn, days)}
        return cache.get(f"traffic:{days}", 60, spocti)

    @app.get("/api/hub/devices")
    def hub_devices():
        return cache.get("devices", 60, zarizeni)

    @app.get("/api/hub/alerts")
    def hub_alerts(hours: int = 24 * 7, unread: bool = False, limit: int = 50):
        return upozorneni(_meze(hours, 1, 24 * 90), unread, _meze(limit, 1, 200))

    @app.get("/api/hub/sensors")
    def hub_sensors():
        return cache.get("sensors", 30, cidla)

    @app.get("/api/hub/sensors/{sensor_id}/series")
    def hub_sensor_series(sensor_id: int, hours: int = 24 * 7):
        hours = _meze(hours, 1, 24 * 31)
        row = next((s for s in sensors.listing(db) if s["id"] == sensor_id and s["status"] == "ok"), None)
        if not row:
            raise HTTPException(404, "Čidlo nenalezeno")
        with db.session() as conn:
            series = sensors.chart_series(conn, sensor_id, row["values"], hours)
        return {"id": sensor_id, "hours": hours, "series": {m: _redit(v) for m, v in series.items()}}

    @app.get("/api/hub/weather")
    def hub_weather(days: int = 90):
        days = _meze(days, 7, 365)
        return cache.get(f"weather:{days}", 300, lambda: pocasi(days))

    @app.get("/api/hub/weather/daily")
    def hub_weather_daily(days: int = 62):
        days = _meze(days, 1, 366)
        return cache.get(f"weather_daily:{days}", 300, lambda: pocasi_po_dnech(days))

    @app.get("/api/hub/power/outages")
    def hub_power(days: int = 90):
        return vypadky_proudu(_meze(days, 1, 730))

    def mereni_stanice():
        """Vlastní stanice po hodinách za 72 h: z toho Hub počítá místní předpověď."""
        with db.session() as conn:
            return [dict(r) for r in conn.execute(
                "SELECT ts, temp_c, humidity, pressure_hpa, wind_kmh, gust_kmh, precip_mm FROM weather "
                "WHERE source='ecowitt' AND ts>? ORDER BY ts", (int(time.time()) - 72 * 3600,))]

    @app.get("/api/hub/snapshot")
    def hub_snapshot():
        """Jeden souhrn pro vyhodnocení (Hub se má ptát nejvýš jednou za 5–15 minut)."""
        def spocti():
            with db.session() as conn:
                summary = queries.summary(conn, 24)
                lte_sum = _lte_bez_chyb(queries.lte_summary(conn, 24))
                prenos = traffic.summary(conn)
            return {"generated": int(time.time()), "status": stav(), "summary": summary,
                    "lte": lte_sum, "traffic": prenos, "alerts": upozorneni(24, False, 30),
                    "sensors": cidla(), "power_outages": vypadky_proudu(30),
                    "weather": {"current": weather.current(db), "forecast": predpoved(),
                                "station_hours": mereni_stanice()}}
        return cache.get("snapshot", 60, spocti)
