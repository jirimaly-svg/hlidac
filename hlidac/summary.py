"""Týdenní souhrn: co se v síti za týden dělo, v pár řádcích.

Počítá se ze záznamů, které se drží dlouhodobě (stats_hourly, stats_domains_daily,
device_traffic, lte_traffic, lte_measurements), takže jde ukázat i za starší týdny.
Jednou týdně (pondělí ráno) se pošle do mobilu, na stránce Týdenní souhrny jsou poslední týdny.

Volitelný denní souhrn (výchozí vypnutý): jednou denně v nastavenou hodinu za dnešek od půlnoci
do odeslání. Za zmeškané dny se nic zpětně neposílá. Volba „noční výhled“ (výchozí vypnutá) přidá
do denního souhrnu noc od teď do 8:00 z uložené předpovědi (weather_forecast); když je předpověď
stará nebo chybí, napíše to.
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
        "hives": _hives(conn, end, 7 * 24),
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
    if w.get("hives"):
        if short:      # bez jmen úlů, jen změny
            lines.append("Úly za týden: " + ", ".join(_kg(h["delta"], True) for h in w["hives"]))
        else:
            lines.append("Úly za týden:")
            for h in w["hives"]:
                lines.append(f"• {h['name']} {_kg(h['kg'])} ({_kg(h['delta'], True)})"
                             + (f" – {', '.join(h['notes'])}" if h["notes"] else ""))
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



# ---------------------------------------------------------------- denní souhrn

DAILY_SENT_KEY = "daily_summary_sent"      # datum (YYYY-MM-DD), pro které už souhrn odešel
DAILY_HOUR = 20
DAILY_TOP_DEVICES = 3
DAILY_TOP_DOMAINS = 2
DIGEST_MAX = 5                             # kolik méně důležitých upozornění vypsat jmenovitě
NIGHT_END_HOUR = 8                         # noční výhled končí ráno v 8:00
NIGHT_FROST_C = 1.0                        # nejníž v noci ≤ tohle a sucho → ráno možná námraza na autě
NIGHT_DRY_MM = 0.5                         # méně srážek za noc se počítá jako sucho
NIGHT_STALE = 3 * 3600                     # starší předpověď se nepoužije (Hlídač ji stahuje zhruba po hodině)


def day_bounds(ts: float | None = None) -> tuple[int, int]:
    """(půlnoc, ts) místního času dne, do kterého ts spadá: souhrn „dnes do teď“."""
    t = ts or time.time()
    d = datetime.fromtimestamp(t)
    return int(d.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()), int(t)


def day(conn, start: int, end: int, info_digest: bool = False) -> dict:
    """Údaje pro denní souhrn za [start, end). Jen čte."""
    from .outbound import download_field
    data = conn.execute("SELECT COALESCE(SUM(delta_bytes),0) AS t, COALESCE(SUM(own_bytes),0) AS o, COUNT(*) AS n "
                        "FROM lte_traffic WHERE ts>=? AND ts<?", (start, end)).fetchone()
    field = download_field(conn)        # směr ověřený testem; bez něj se stažené/odeslané nerozlišuje
    sums = conn.execute("SELECT COALESCE(SUM(rx_bytes),0) AS rx, COALESCE(SUM(tx_bytes),0) AS tx "
                        "FROM device_traffic WHERE ts>=? AND ts<?", (start, end)).fetchone()
    sent = sums["tx" if field == "rx" else "rx"] if field else None
    top = []
    for r in conn.execute(
            "SELECT t.mac, t.device_id, v.name, v.hostname, v.vendor, v.ip, SUM(t.rx_bytes + t.tx_bytes) AS total "
            "FROM device_traffic t LEFT JOIN devices v ON v.id = t.device_id WHERE t.ts>=? AND t.ts<? "
            "GROUP BY t.mac ORDER BY total DESC LIMIT ?", (start, end, DAILY_TOP_DEVICES)):
        domains = []
        if r["device_id"]:
            domains = [x[0] for x in conn.execute(
                "SELECT m.etld1 FROM dns_queries q JOIN domains m ON m.id = q.domain_id "
                "WHERE q.device_id=? AND q.ts>=? AND q.ts<? GROUP BY m.etld1 ORDER BY COUNT(*) DESC, m.etld1 LIMIT ?",
                (r["device_id"], start, end, DAILY_TOP_DOMAINS))]
        top.append({"who": _label(r), "bytes": r["total"], "domains": domains})
    new = conn.execute("SELECT name, hostname, vendor, ip, mac, known FROM devices "
                       "WHERE first_seen>=? AND first_seen<? AND is_self=0 ORDER BY first_seen", (start, end)).fetchall()
    unknown = conn.execute("SELECT COUNT(*) FROM devices WHERE known=0 AND is_self=0").fetchone()[0]
    outages = [o for o in queries.lte_outages(conn, hours=int((time.time() - start) / 3600) + 2, limit=500)
               if start <= o["start"] < end]
    unread = conn.execute("SELECT COUNT(*), COALESCE(SUM(severity='high'),0) FROM alerts "
                          "WHERE acknowledged=0 AND severity IN ('warn','high')").fetchone()
    digest = []
    if info_digest:
        digest = [r["title"] for r in conn.execute(
            "SELECT title FROM alerts WHERE ts>=? AND ts<? AND severity='info' AND type!='sms' ORDER BY ts",
            (start, end))]
    return {
        "start": start, "end": end,
        "label": time.strftime("%d.%m.", time.localtime(start)),
        "data": max(0, data["t"] - data["o"]) if data["n"] else None,
        "sent": sent,
        "top": top,
        "new_devices": [_label(r) for r in new], "new_unknown": sum(1 for r in new if not r["known"]),
        "unknown_total": unknown,
        "outages": len(outages), "outage_minutes": sum(o["minutes"] for o in outages),
        "unread": unread[0], "unread_high": unread[1],
        "digest": digest,
        "hives": _hives(conn, end),
    }


def _hives(conn, end: int, hours: int = 24) -> list[dict]:
    try:
        from .sensors import hives_day
        return hives_day(conn, end, hours)
    except Exception:          # chyba ve vahách nesmí zastavit denní ani týdenní souhrn
        import logging
        logging.getLogger(__name__).exception("Přehled úlů do souhrnu selhal")
        return []


def _kg(x: float, sign: bool = False) -> str:
    s = f"{x:+.1f}" if sign else f"{x:.1f}"
    return s.replace(".", ",").replace("-", "−") + " kg"


def night_outlook(conn, now: float) -> dict:
    """Noc od `now` do 8:00 z uložené předpovědi. Jen čte. Když chybí nebo je stará: {"ok": False}."""
    d = datetime.fromtimestamp(now)
    morning = d.replace(hour=NIGHT_END_HOUR, minute=0, second=0, microsecond=0)
    if morning.timestamp() <= now:
        morning += timedelta(days=1)
    end = int(morning.timestamp())
    fetched = conn.execute("SELECT MAX(fetched) FROM weather_forecast").fetchone()[0] or 0
    rows = conn.execute("SELECT temp_c, precip_mm, snow_cm, wind_kmh FROM weather_forecast "
                        "WHERE ts>? AND ts<=? ORDER BY ts", (int(now), end)).fetchall()
    temps = [r["temp_c"] for r in rows if r["temp_c"] is not None]
    if not temps or now - fetched > NIGHT_STALE:
        return {"ok": False}
    precip = sum(r["precip_mm"] or 0 for r in rows)
    snow = sum(r["snow_cm"] or 0 for r in rows)
    wind = max((r["wind_kmh"] or 0 for r in rows), default=0)
    return {"ok": True, "min_c": min(temps), "precip_mm": precip, "snow_cm": snow, "wind_kmh": wind,
            "frost": min(temps) <= NIGHT_FROST_C and precip < NIGHT_DRY_MM and snow == 0}


def _night_line(n: dict) -> str:
    """Řádek o noci do denního souhrnu, česky. Bez předpovědi napíše, že chybí."""
    if n.get("error"):
        return "Noc do 8:00: výhled se nepodařilo spočítat"
    if not n.get("ok"):
        return "Noc do 8:00: předpověď chybí (stará nebo se nestáhla)"
    parts = [f"nejníž {_cs(n['min_c'])} °C"]
    parts.append(f"srážky {_cs(n['precip_mm'])} mm" if n["precip_mm"] >= 0.1 else "bez srážek")
    if n["snow_cm"] >= 0.1:
        parts.append(f"sníh {_cs(n['snow_cm'])} cm")
    parts.append(f"vítr až {round(n['wind_kmh'])} km/h")
    if n["frost"]:
        parts.append("ráno možná námraza na autě")
    return "Noc do 8:00: " + ", ".join(parts)


def _cs(x: float) -> str:
    return f"{x:.1f}".replace(".", ",").replace("-", "−")


def day_text(w: dict, short: bool = False) -> str:
    """Denní zpráva do mobilu, česky a stručně. short = bez jmen zařízení a domén."""
    lines = []
    if w["data"] is not None:
        s = f"Data z LTE dnes: {_gb(w['data'])}"
        if w["sent"] is not None:
            s += f" (odesláno {_gb(w['sent'])})"
        lines.append(s)
    if w["top"]:
        if short:
            lines.append(f"Nejvíc dat: {len(w['top'])} zařízení, největší {_gb(w['top'][0]['bytes'])}")
        else:
            lines.append("Kdo co stahoval:")
            for t in w["top"]:
                lines.append(f"• {t['who']} {_gb(t['bytes'])}" + (f" – {', '.join(t['domains'])}" if t["domains"] else ""))
    if w["new_devices"]:
        s = f"Nová zařízení: {len(w['new_devices'])}"
        if w["new_unknown"]:
            s += f" (neznámá: {w['new_unknown']})"
        if not short:
            s += " – " + ", ".join(w["new_devices"][:5])
        lines.append(s)
    elif w["unknown_total"]:
        lines.append(f"Neschválená zařízení v síti: {w['unknown_total']}")
    lines.append("Internet: " + (f"{_plural(w['outages'], 'výpadek', 'výpadky', 'výpadků')} ({w['outage_minutes']} min)"
                                 if w["outages"] else "bez výpadků"))
    if w.get("night") is not None:
        lines.append(_night_line(w["night"]))
    if w.get("hives"):
        if short:      # bez jmen úlů, jen změny
            lines.append("Úly za 24 h: " + ", ".join(_kg(h["delta"], True) for h in w["hives"]))
        else:
            lines.append("Úly za 24 h:")
            for h in w["hives"]:
                lines.append(f"• {h['name']} {_kg(h['kg'])} ({_kg(h['delta'], True)})"
                             + (f" – {', '.join(h['notes'])}" if h["notes"] else ""))
    lines.append(f"Nepřečtená důležitá upozornění: {w['unread']}"
                 + (f" (vážná: {w['unread_high']})" if w["unread_high"] else ""))
    if w["digest"]:
        if short:
            lines.append(f"Méně důležitých upozornění: {len(w['digest'])}")
        else:
            lines.append("Méně důležité:")
            lines += [f"• {t}" for t in w["digest"][:DIGEST_MAX]]
            if len(w["digest"]) > DIGEST_MAX:
                lines.append(f"… a dalších {len(w['digest']) - DIGEST_MAX}")
    return "\n".join(lines)


def daily_due(db, ts: float | None = None, hour: int = DAILY_HOUR) -> tuple[int, int] | None:
    """Dnešní den (půlnoc, ts), pokud už je nastavená hodina a dnešní souhrn ještě nešel. Jinak None.
    Za dřívější dny, kdy Hlídač neběžel, se nic neposílá."""
    t = ts or time.time()
    if datetime.fromtimestamp(t).hour < hour:
        return None
    if db.get_setting(DAILY_SENT_KEY) == time.strftime("%Y-%m-%d", time.localtime(t)):
        return None
    return day_bounds(t)


def maybe_send_daily(db, send_fn, short: bool, hour: int = DAILY_HOUR, info_digest: bool = False,
                     night: bool = False, ts: float | None = None) -> bool:
    """Pošle denní souhrn, pokud je na řadě. Značka (dnešní datum) se zapíše až po odeslání
    (chyba sítě = zkusí se příště, ještě tentýž den). Vrací True, když se poslalo."""
    w = daily_due(db, ts, hour)
    if not w:
        return False
    with db.session() as conn:
        s = day(conn, *w, info_digest=info_digest)
        if night:
            try:
                s["night"] = night_outlook(conn, w[1])
            except Exception:       # chyba výhledu nesmí zastavit souhrn (jako _hives); není to chyba odesílání
                import logging
                logging.getLogger(__name__).exception("Noční výhled do souhrnu selhal")
                s["night"] = {"error": True}
    send_fn(f"Hlídač: dnes {s['label']}", day_text(s, short))
    db.set_setting(DAILY_SENT_KEY, time.strftime("%Y-%m-%d", time.localtime(w[1])))
    return True
