"""Týdenní souhrn: co se v síti za týden dělo, v pár řádcích.

Počítá se ze záznamů, které se drží dlouhodobě (stats_hourly, stats_domains_daily,
device_traffic, lte_traffic, lte_measurements), takže jde ukázat i za starší týdny.
Jednou týdně (pondělí ráno) se pošle do mobilu, na stránce Týdenní souhrny jsou poslední týdny.
"""
from __future__ import annotations

import time
from datetime import datetime, timedelta

from . import queries
from .traffic import fmt_bytes

SEND_WEEKDAY = 0          # pondělí
SEND_HOUR = 8             # od 8:00 místního času
SENT_KEY = "weekly_summary_sent"


def week_bounds(ts: float | None = None, weeks_back: int = 1) -> tuple[int, int]:
    """(začátek, konec) kalendářního týdne pondělí 00:00 – pondělí 00:00 místního času.
    weeks_back=1 = minulý (celý) týden, 0 = tento (rozběhnutý)."""
    d = datetime.fromtimestamp(ts or time.time())
    monday = (d - timedelta(days=d.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    start = monday - timedelta(weeks=weeks_back)
    return int(start.timestamp()), int((start + timedelta(weeks=1)).timestamp())


def _label(r) -> str:
    return r["name"] or r["hostname"] or r["vendor"] or r["ip"] or r["mac"] or "neznámé"


def _latency(conn, start: int, end: int) -> float | None:
    v = conn.execute("SELECT AVG(latency_ms) FROM lte_measurements WHERE ts>=? AND ts<? AND latency_ms IS NOT NULL",
                     (start, end)).fetchone()[0]
    return round(v) if v is not None else None


def week(conn, start: int, end: int) -> dict:
    day_from = time.strftime("%Y-%m-%d", time.localtime(start))
    day_to = time.strftime("%Y-%m-%d", time.localtime(end - 1))
    data = conn.execute("SELECT COALESCE(SUM(delta_bytes),0) AS t, COALESCE(SUM(own_bytes),0) AS o, COUNT(*) AS n "
                        "FROM lte_traffic WHERE ts>=? AND ts<?", (start, end)).fetchone()
    from .outbound import upload_field
    up = {"rx": "t.rx_bytes", "tx": "t.tx_bytes"}.get(upload_field(conn) or "", "NULL")  # směr ověřený testem
    top = conn.execute(
        "SELECT t.mac, v.name, v.hostname, v.vendor, v.ip, SUM(t.rx_bytes + t.tx_bytes) AS total, "
        f"SUM({up}) AS sent FROM device_traffic t LEFT JOIN devices v ON v.id = t.device_id "
        "WHERE t.ts>=? AND t.ts<? GROUP BY t.mac ORDER BY total DESC LIMIT 3", (start, end)).fetchall()
    cats = {r["category"]: r["n"] for r in conn.execute(
        "SELECT category, SUM(queries) AS n FROM stats_hourly WHERE bucket>=? AND bucket<? GROUP BY category",
        (start, end))}
    tele = conn.execute(
        "SELECT s.device_id, v.name, v.hostname, v.vendor, v.ip, v.mac, SUM(s.queries) AS n "
        "FROM stats_domains_daily s LEFT JOIN devices v ON v.id = s.device_id "
        "WHERE s.day>=? AND s.day<=? AND s.category='telemetry' GROUP BY s.device_id ORDER BY n DESC LIMIT 3",
        (day_from, day_to)).fetchall()
    outages = [o for o in queries.lte_outages(conn, hours=int((time.time() - start) / 3600) + 1, limit=500)
               if start <= o["start"] < end]
    new_dev = conn.execute("SELECT COUNT(*), COALESCE(SUM(known=0),0) FROM devices WHERE first_seen>=? AND first_seen<? "
                           "AND is_self=0", (start, end)).fetchone()
    alerts = conn.execute("SELECT COUNT(*), COALESCE(SUM(severity='high'),0) FROM alerts WHERE ts>=? AND ts<?",
                          (start, end)).fetchone()
    return {
        "start": start, "end": end,
        "label": f"{time.strftime('%d.%m.', time.localtime(start))}–{time.strftime('%d.%m.%Y', time.localtime(end - 1))}",
        "data": max(0, data["t"] - data["o"]) if data["n"] else None,
        "top": [{"who": _label(r), "bytes": r["total"], "sent": r["sent"]} for r in top],
        "queries": sum(cats.values()),
        "privacy": sum(cats.get(c, 0) for c in ("ads", "tracking", "telemetry", "malware")),
        "malware": cats.get("malware", 0),
        "telemetry": [{"who": _label(r) if r["device_id"] else "neznámé zařízení", "n": r["n"]} for r in tele],
        "outages": len(outages), "outage_minutes": sum(o["minutes"] for o in outages),
        "latency": _latency(conn, start, end),
        "latency_before": _latency(conn, start - 7 * 86400, start),
        "new_devices": new_dev[0], "new_unknown": new_dev[1],
        "alerts": alerts[0], "alerts_high": alerts[1],
    }


def _plural(n: int, one: str, few: str, many: str) -> str:
    return f"{n} {one if n == 1 else few if 2 <= n <= 4 else many}"


def _gb(n) -> str:
    return fmt_bytes(n)


def text(w: dict, short: bool = False) -> str:
    """Zpráva do mobilu. short = bez jmen zařízení (nastavení „krátké zprávy“)."""
    lines = []
    if w["latency"] is not None or w["outages"]:
        s = "Internet: " + (f"{_plural(w['outages'], 'výpadek', 'výpadky', 'výpadků')} ({w['outage_minutes']} min)"
                            if w["outages"] else "bez výpadků")
        if w["latency"] is not None:
            s += f", odezva průměrně {w['latency']} ms"
            if w["latency_before"] is not None:
                s += f" (týden předtím {w['latency_before']} ms)"
        lines.append(s)
    if w["data"] is not None:
        lines.append(f"Data z LTE: {_gb(w['data'])}")
    if w["top"]:
        if short:
            lines.append(f"Nejvíc stahovala {len(w['top'])} zařízení, největší {_gb(w['top'][0]['bytes'])}")
        else:
            lines.append("Nejvíc stahovali: " + ", ".join(f"{t['who']} {_gb(t['bytes'])}" for t in w["top"]))
    if w["telemetry"]:
        if short:
            lines.append(f"Telemetrie: {sum(t['n'] for t in w['telemetry'])}×")
        else:
            lines.append("Telemetrie výrobců: " + ", ".join(f"{t['who']} {t['n']}×" for t in w["telemetry"]))
    if w["malware"]:
        lines.append(f"Škodlivé domény: {w['malware']} dotazů – zkontroluj Upozornění")
    if w["new_devices"]:
        lines.append(f"Nová zařízení: {w['new_devices']}" + (f" (neznámá: {w['new_unknown']})" if w["new_unknown"] else ""))
    lines.append(f"Upozornění: {w['alerts']}" + (f" (důležitá: {w['alerts_high']})" if w["alerts_high"] else ""))
    return "\n".join(lines)


def due(db, ts: float | None = None) -> tuple[int, int] | None:
    """Vrátí minulý týden, pokud je čas ho poslat a ještě nebyl poslaný (pondělí od 8:00, nebo
    kdykoli později v týdnu, když Hlídač v pondělí neběžel). Jinak None."""
    ts = ts or time.time()
    d = datetime.fromtimestamp(ts)
    start, end = week_bounds(ts)
    if d.weekday() == SEND_WEEKDAY and d.hour < SEND_HOUR:
        return None
    if db.get_setting(SENT_KEY) == str(start):
        return None
    return start, end


def maybe_send(db, send_fn, short: bool, ts: float | None = None) -> bool:
    """Pošle souhrn za minulý týden, pokud je na řadě. Značka se zapíše až po odeslání
    (chyba sítě = zkusí se příště). Vrací True, když se poslalo."""
    w = due(db, ts)
    if not w:
        return False
    with db.session() as conn:
        s = week(conn, *w)
    send_fn(f"Hlídač: týden {s['label']}", text(s, short))
    db.set_setting(SENT_KEY, str(w[0]))
    return True
