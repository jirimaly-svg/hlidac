"""Čtecí dotazy pro GUI, API a (později) AI nástroje.

Vše je jen SELECT. Stejné funkce budou ve fázi 4 vystaveny jako nástroje
pro lokální AI (Ollama), aby model pracoval s přesnými čísly.
"""
from __future__ import annotations

import time

from .categorize import PRIVACY_CATEGORIES
from .cause import _median
from .db import now

PRIV = "('" + "','".join(PRIVACY_CATEGORIES) + "')"


def summary(conn, hours: int = 24) -> dict:
    since = now() - hours * 3600
    total = conn.execute("SELECT COUNT(*) FROM dns_queries WHERE ts>=?", (since,)).fetchone()[0]
    priv = conn.execute(
        f"SELECT COUNT(*) FROM dns_queries q JOIN domains d ON d.id=q.domain_id "
        f"WHERE q.ts>=? AND d.category IN {PRIV}", (since,)
    ).fetchone()[0]
    devices = conn.execute("SELECT COUNT(*) FROM devices").fetchone()[0]
    online = conn.execute("SELECT COUNT(*) FROM devices WHERE last_seen>=?", (now() - 900,)).fetchone()[0]
    unread = conn.execute("SELECT COUNT(*) FROM alerts WHERE acknowledged=0").fetchone()[0]
    new_domains = conn.execute(
        "SELECT COUNT(DISTINCT etld1) FROM domains WHERE first_seen>=?", (since,)
    ).fetchone()[0]
    return {
        "queries": total, "privacy_queries": priv,
        "privacy_pct": round(100 * priv / total, 1) if total else 0.0,
        "devices": devices, "online": online, "unread_alerts": unread,
        "new_domains": new_domains, "hours": hours,
    }


def timeline(conn, hours: int = 24, device_id: int | None = None) -> dict:
    """Počet dotazů po hodinách, rozdělený na 'soukromí' (reklama…) a ostatní."""
    end_bucket = (now() // 3600) * 3600
    start = end_bucket - (hours - 1) * 3600
    params: list = [start]
    dev_sql = ""
    if device_id is not None:
        dev_sql = " AND q.device_id=?"
        params.append(device_id)
    rows = conn.execute(
        "SELECT (q.ts/3600)*3600 AS b, d.category AS c, COUNT(*) AS n "
        "FROM dns_queries q JOIN domains d ON d.id=q.domain_id "
        f"WHERE q.ts>=?{dev_sql} GROUP BY b, c", params,
    ).fetchall()
    buckets = [start + i * 3600 for i in range(hours)]
    series: dict[str, list[int]] = {}
    index = {b: i for i, b in enumerate(buckets)}
    for r in rows:
        cat = r["c"] if r["c"] in PRIVACY_CATEGORIES else "other"
        arr = series.setdefault(cat, [0] * hours)
        i = index.get(r["b"])
        if i is not None:
            arr[i] += r["n"]
    return {"buckets": buckets, "series": series}


def top_devices(conn, hours: int = 24, limit: int = 20) -> list[dict]:
    since = now() - hours * 3600
    rows = conn.execute(
        f"SELECT v.id, v.name, v.hostname, v.vendor, v.ip, v.key, v.type, COUNT(*) AS n, "
        f"SUM(CASE WHEN d.category IN {PRIV} THEN 1 ELSE 0 END) AS p "
        "FROM dns_queries q JOIN devices v ON v.id=q.device_id JOIN domains d ON d.id=q.domain_id "
        "WHERE q.ts>=? GROUP BY v.id ORDER BY n DESC LIMIT ?", (since, limit),
    ).fetchall()
    return [dict(r) | {"privacy_pct": round(100 * r["p"] / r["n"], 1) if r["n"] else 0} for r in rows]


def top_domains(conn, hours: int = 24, device_id: int | None = None, category: str | None = None,
                limit: int = 20) -> list[dict]:
    since = now() - hours * 3600
    where, params = ["q.ts>=?"], [since]
    if device_id is not None:
        where.append("q.device_id=?")
        params.append(device_id)
    if category == "privacy":
        where.append(f"d.category IN {PRIV}")
    elif category:
        where.append("d.category=?")
        params.append(category)
    params.append(limit)
    rows = conn.execute(
        # seskupeno podle (eTLD+1, kategorie): samsung.com se může objevit jako
        # 'ads' (ads.samsung.com) i 'os' (ostatní subdomény) - to je správně
        "SELECT d.etld1, d.category, MAX(d.vendor) AS vendor, COUNT(*) AS n, "
        "COUNT(DISTINCT q.device_id) AS devices, MIN(d.first_seen) AS first_seen, "
        "COUNT(DISTINCT d.id) AS subdomains "
        "FROM dns_queries q JOIN domains d ON d.id=q.domain_id "
        f"WHERE {' AND '.join(where)} GROUP BY d.etld1, d.category ORDER BY n DESC LIMIT ?", params,
    ).fetchall()
    return [dict(r) for r in rows]


def category_breakdown(conn, hours: int = 24, device_id: int | None = None) -> dict[str, int]:
    since = now() - hours * 3600
    params: list = [since]
    dev_sql = ""
    if device_id is not None:
        dev_sql = " AND q.device_id=?"
        params.append(device_id)
    rows = conn.execute(
        "SELECT d.category, COUNT(*) AS n FROM dns_queries q JOIN domains d ON d.id=q.domain_id "
        f"WHERE q.ts>=?{dev_sql} GROUP BY d.category ORDER BY n DESC", params,
    ).fetchall()
    return {r["category"]: r["n"] for r in rows}


def new_domains(conn, hours: int = 24, device_id: int | None = None, limit: int = 50) -> list[dict]:
    """Registrovatelné domény, které se v síti (nebo u zařízení) objevily poprvé."""
    since = now() - hours * 3600
    if device_id is None:
        rows = conn.execute(
            "SELECT etld1, MIN(first_seen) AS first_seen, MIN(category) AS category, MAX(vendor) AS vendor "
            "FROM domains GROUP BY etld1 HAVING MIN(first_seen)>=? ORDER BY first_seen DESC LIMIT ?",
            (since, limit),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT d.etld1, MIN(dd.first_seen) AS first_seen, MIN(d.category) AS category, MAX(d.vendor) AS vendor "
            "FROM device_domains dd JOIN domains d ON d.id=dd.domain_id WHERE dd.device_id=? "
            "GROUP BY d.etld1 HAVING MIN(dd.first_seen)>=? ORDER BY first_seen DESC LIMIT ?",
            (device_id, since, limit),
        ).fetchall()
    return [dict(r) for r in rows]


def recent_queries(conn, device_id: int | None = None, limit: int = 100) -> list[dict]:
    params: list = []
    where = ""
    if device_id is not None:
        where = "WHERE q.device_id=?"
        params.append(device_id)
    params.append(limit)
    rows = conn.execute(
        "SELECT q.ts, q.qtype, q.rcode, q.client_ip, d.name AS domain, d.category, v.id AS device_id, "
        "COALESCE(v.name, v.hostname, v.vendor, v.ip) AS device "
        "FROM dns_queries q JOIN domains d ON d.id=q.domain_id LEFT JOIN devices v ON v.id=q.device_id "
        f"{where} ORDER BY q.id DESC LIMIT ?", params,
    ).fetchall()
    return [dict(r) for r in rows]


def alerts(conn, only_unread: bool = False, limit: int = 200, device_id: int | None = None) -> list[dict]:
    where, params = [], []
    if only_unread:
        where.append("a.acknowledged=0")
    if device_id is not None:
        where.append("a.device_id=?")
        params.append(device_id)
    params.append(limit)
    w = ("WHERE " + " AND ".join(where)) if where else ""
    rows = conn.execute(
        "SELECT a.*, COALESCE(v.name, v.hostname, v.vendor, v.ip) AS device FROM alerts a "
        f"LEFT JOIN devices v ON v.id=a.device_id {w} ORDER BY a.ts DESC, a.id DESC LIMIT ?", params,
    ).fetchall()
    return [dict(r) for r in rows]


def device_activity(conn, device_id: int, hours: int = 24) -> dict:
    """Souhrn aktivity zařízení - základ pro AI dotaz 'Co dnes dělala televize?'."""
    dev = conn.execute("SELECT * FROM devices WHERE id=?", (device_id,)).fetchone()
    if not dev:
        return {}
    return {
        "device": dict(dev),
        "categories": category_breakdown(conn, hours, device_id),
        "top_domains": top_domains(conn, hours, device_id, limit=15),
        "new_domains": new_domains(conn, hours, device_id, limit=30),
        "alerts": alerts(conn, limit=30, device_id=device_id),
        "hours": hours,
    }


# ---------------------------------------------------------------- připojení (LTE)

_LTE_COLS = ("rsrp", "rsrq", "snr", "latency_ms", "loss_pct", "jitter_ms", "router_ms", "dns_ms",
             "download_mbps")


def lte_summary(conn, hours: int = 24) -> dict:
    """Mediány a podíly verdiktů za období."""
    since = now() - hours * 3600
    rows = conn.execute(f"SELECT {', '.join(_LTE_COLS)}, verdict FROM lte_measurements WHERE ts>=?",
                        (since,)).fetchall()
    out: dict = {"count": len(rows), "hours": hours}
    for c in _LTE_COLS:
        m = _median([r[c] for r in rows])
        out[c] = None if m is None else round(m, 1)
    verdicts = {v: 0 for v in ("OK", "ZHORŠENÉ", "POMALÉ", "VÝPADEK", "BEZ SÍTĚ")}
    for r in rows:
        verdicts[r["verdict"]] = verdicts.get(r["verdict"], 0) + 1
    out["verdicts"] = verdicts
    online = len(rows) - verdicts["BEZ SÍTĚ"]   # měření, kdy byl počítač v síti
    out["ok_pct"] = round(100 * verdicts["OK"] / online, 1) if online else None
    lost = [r["loss_pct"] for r in rows if r["loss_pct"] is not None]
    out["loss_avg"] = round(sum(lost) / len(lost), 1) if lost else None
    out["with_loss_pct"] = round(100 * sum(1 for x in lost if x > 0) / len(lost), 1) if lost else None
    last = conn.execute("SELECT * FROM lte_measurements ORDER BY ts DESC LIMIT 1").fetchone()
    out["last"] = dict(last) if last else None
    out["total"] = conn.execute("SELECT COUNT(*) FROM lte_measurements").fetchone()[0]
    first = conn.execute("SELECT MIN(ts) FROM lte_measurements").fetchone()[0]
    out["first_ts"] = first
    return out


def lte_series(conn, hours: int = 24) -> dict:
    """Průměry po časových úsecích pro grafy (10 min / 1 h / 3 h podle délky období)."""
    step = 600 if hours <= 24 else 3600 if hours <= 168 else 3 * 3600
    end = (now() // step + 1) * step
    start = end - ((hours * 3600) // step) * step
    rows = conn.execute(
        f"SELECT (ts/{step})*{step} AS b, AVG(rsrp) AS rsrp, AVG(rsrq) AS rsrq, AVG(snr) AS snr, "
        "AVG(latency_ms) AS latency_ms, MAX(latency_ms) AS latency_max, AVG(loss_pct) AS loss_pct, "
        "AVG(jitter_ms) AS jitter_ms, AVG(router_ms) AS router_ms, AVG(dns_ms) AS dns_ms, "
        "AVG(download_mbps) AS download_mbps, SUM(verdict='VÝPADEK') AS outages, COUNT(*) AS n "
        "FROM lte_measurements WHERE ts>=? GROUP BY b ORDER BY b", (start,),
    ).fetchall()
    by_b = {r["b"]: r for r in rows}
    buckets = list(range(start, end, step))
    keys = ("rsrp", "rsrq", "snr", "latency_ms", "latency_max", "loss_pct", "jitter_ms", "router_ms",
            "dns_ms", "download_mbps", "outages", "n")
    series = {k: [] for k in keys}
    for b in buckets:
        r = by_b.get(b)
        for k in keys:
            v = r[k] if r else None
            series[k].append(None if v is None else round(v, 1))
    from .cause import busy_threshold, capacity_mbps, home_series
    series["home_mbps"] = home_series(conn, buckets, step)
    cap = capacity_mbps(conn)
    return {"buckets": buckets, "step": step, "series": series,
            "capacity": cap, "busy_threshold": busy_threshold(cap)}


def lte_by_hour(conn, days: int = 30) -> list[dict]:
    """Profil podle hodiny dne (místní čas): kdy je síť přetížená."""
    since = now() - days * 86400
    rows = conn.execute(
        "SELECT CAST(strftime('%H', ts, 'unixepoch', 'localtime') AS INTEGER) AS h, COUNT(*) AS n, "
        "AVG(latency_ms) AS latency_ms, AVG(loss_pct) AS loss_pct, AVG(snr) AS snr, AVG(rsrp) AS rsrp, "
        "AVG(download_mbps) AS download_mbps, AVG(jitter_ms) AS jitter_ms, "
        "100.0 * SUM(verdict != 'OK') / COUNT(*) AS bad_pct "
        "FROM lte_measurements WHERE ts>=? AND verdict != 'BEZ SÍTĚ' GROUP BY h", (since,),
    ).fetchall()
    by_h = {r["h"]: dict(r) for r in rows}
    out = []
    for h in range(24):
        r = by_h.get(h, {"h": h, "n": 0})
        out.append({k: (round(v, 1) if isinstance(v, float) else v) for k, v in r.items()})
    return out


DNY = ("Po", "Út", "St", "Čt", "Pá", "So", "Ne")


def lte_heatmap(conn, days: int = 30, now_ts: float | None = None) -> dict:
    """Kdy bývá LTE horší: mřížka den v týdnu (Po–Ne) × hodina (místní čas) za posledních `days` dní.
    Buňka: počet měření, podíl problémových (verdikt jiný než OK, v %) a průměrná odezva. Bez měření = n 0.
    „Bez sítě“ (počítač s Hlídačem odpojený) se nepočítá. Jen čte."""
    since = int(now_ts or now()) - days * 86400
    rows = conn.execute(
        "SELECT CAST(strftime('%w', ts, 'unixepoch', 'localtime') AS INTEGER) AS d, "
        "CAST(strftime('%H', ts, 'unixepoch', 'localtime') AS INTEGER) AS h, COUNT(*) AS n, "
        "100.0 * SUM(verdict != 'OK') / COUNT(*) AS bad_pct, AVG(latency_ms) AS latency_ms "
        "FROM lte_measurements WHERE ts>=? AND verdict != 'BEZ SÍTĚ' GROUP BY d, h", (since,)).fetchall()
    cells = {((r["d"] + 6) % 7, r["h"]): r for r in rows}        # %w: 0 = neděle -> 6; pondělí = 0
    grid = []
    for d in range(7):
        row = []
        for h in range(24):
            r = cells.get((d, h))
            row.append({"n": r["n"], "bad_pct": round(r["bad_pct"], 1),
                        "latency_ms": None if r["latency_ms"] is None else round(r["latency_ms"])}
                       if r else {"n": 0, "bad_pct": None, "latency_ms": None})
        grid.append({"den": DNY[d], "hodiny": row})
    worst = [(g["den"], h, c) for g in grid for h, c in enumerate(g["hodiny"]) if c["n"] >= MIN_MERENI_BUNKY]
    worst.sort(key=lambda x: -x[2]["bad_pct"])
    horsi = [{"den": d, "hodina": h, "bad_pct": c["bad_pct"], "n": c["n"]} for d, h, c in worst[:3] if c["bad_pct"] > 0]
    return {"days": days, "grid": grid, "horsi": horsi, "total": sum(r["n"] for r in rows),
            "min_n": MIN_MERENI_BUNKY}


MIN_MERENI_BUNKY = 5       # buňka s méně měřeními se v „nejhorších“ nepočítá (náhoda)


def lte_outages(conn, hours: int = 24 * 30, gap: int = 180, limit: int = 50) -> list[dict]:
    """Souvislé výpadky: po sobě jdoucí měření bez odezvy (mezera max. `gap` s)."""
    since = now() - hours * 3600
    ts_list = [r[0] for r in conn.execute(
        "SELECT ts FROM lte_measurements WHERE ts>=? AND verdict='VÝPADEK' ORDER BY ts", (since,))]
    episodes = []
    for ts in ts_list:
        if episodes and ts - episodes[-1]["end"] <= gap:
            episodes[-1]["end"] = ts
            episodes[-1]["samples"] += 1
        else:
            episodes.append({"start": ts, "end": ts, "samples": 1})
    for e in episodes:
        e["minutes"] = max(1, round((e["end"] - e["start"]) / 60) + 1)
    episodes.sort(key=lambda e: e["start"], reverse=True)
    return episodes[:limit]


def lte_recent(conn, limit: int = 60) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT * FROM lte_measurements ORDER BY ts DESC LIMIT ?", (limit,))]


def lte_cells(conn, hours: int = 24 * 7, limit: int = 30) -> list[dict]:
    """Buňky LTE v období (nejnovější první): od kdy do kdy na nich router byl."""
    import json
    since = now() - hours * 3600
    rows = conn.execute("SELECT first_ts, last_ts, key, info FROM lte_cells WHERE last_ts>=? "
                        "ORDER BY first_ts DESC LIMIT ?", (since, limit)).fetchall()
    out = []
    for r in rows:
        try:
            info = json.loads(r["info"])
        except ValueError:
            info = {}
        out.append({"first_ts": r["first_ts"], "last_ts": r["last_ts"], "key": r["key"], "info": info})
    for i, c in enumerate(out):  # přepnutí = jiná buňka než v předchozím (starším) řádku; stejná = po mezeře v měření
        c["switch"] = i + 1 < len(out) and out[i + 1]["key"] != c["key"]
    return out


def lte_rsrp_jumps(conn, hours: int = 24 * 7) -> list[dict]:
    """Možná přepnutí buňky podle skoku síly signálu (nejnovější první)."""
    from . import lte
    rows = conn.execute("SELECT ts, rsrp FROM lte_measurements WHERE ts>=? AND rsrp IS NOT NULL ORDER BY ts",
                        (now() - hours * 3600,)).fetchall()
    return list(reversed(lte.rsrp_jumps([(r["ts"], r["rsrp"]) for r in rows])))


# ---------------------------------------------------------------- dlouhodobá historie DNS
# Ze souhrnů (stats_hourly, stats_domains_daily) - drží se i po smazání jednotlivých dotazů.

def history_daily(conn, days: int = 90, device_id: int | None = None) -> list[dict]:
    """Dotazy za den (místní čas) podle kategorie: [{"day", "category", "queries"}]."""
    since = int(time.time()) - days * 86400
    where, params = "bucket >= ?", [since]
    if device_id is not None:
        where += " AND device_id = ?"
        params.append(device_id)
    return [dict(r) for r in conn.execute(
        f"SELECT date(bucket, 'unixepoch', 'localtime') AS day, category, SUM(queries) AS queries "
        f"FROM stats_hourly WHERE {where} GROUP BY day, category ORDER BY day, category", params)]


def history_top_domains(conn, days: int = 30, device_id: int | None = None, limit: int = 30) -> list[dict]:
    """Kam se zařízení (nebo celá síť) za posledních N dní ptalo nejvíc."""
    where, params = "day >= date(?, 'unixepoch', 'localtime')", [int(time.time()) - days * 86400]
    if device_id is not None:
        where += " AND device_id = ?"
        params.append(device_id)
    return [dict(r) for r in conn.execute(
        f"SELECT etld1, MAX(category) AS category, SUM(queries) AS queries, COUNT(DISTINCT day) AS days "
        f"FROM stats_domains_daily WHERE {where} GROUP BY etld1 ORDER BY queries DESC LIMIT ?",
        (*params, limit))]


# ---------------------------------------------------------------- obcházení DNS

BYPASS_MIN_BYTES = 20_000_000   # za 24 h - pod tím může zařízení prostě spát
BYPASS_DNS_ACTIVE = 100         # Hlídač musí být DNS pro domácnost (aspoň tolik dotazů od jiných)


def dns_bypass(conn, ts: int | None = None) -> dict[int, int]:
    """Zařízení, která za posledních 24 h přenesla data, ale Hlídači neposlala ani jeden DNS dotaz:
    mají vlastní DNS (Android „Soukromé DNS“, DoH v prohlížeči, napevno nastavené 8.8.8.8).
    Hlídač je pak nevidí a neblokuje jim reklamy ani telemetrii. Vrací {device_id: bajty}.
    Prázdné, dokud Hlídač zjevně není DNS pro domácnost (jinak by „obcházela“ všechna)."""
    ts = ts or now()
    since = ts - 86400
    active = conn.execute("SELECT COUNT(*), COUNT(DISTINCT device_id) FROM dns_queries q "
                          "JOIN devices v ON v.id = q.device_id WHERE q.ts>=? AND v.is_self=0", (since,)).fetchone()
    if active[0] < BYPASS_DNS_ACTIVE or active[1] < 2:
        return {}
    rows = conn.execute(
        "SELECT t.device_id, SUM(t.rx_bytes + t.tx_bytes) AS b FROM device_traffic t "
        "JOIN devices v ON v.id = t.device_id WHERE t.ts>=? AND v.is_self=0 "
        "AND NOT EXISTS (SELECT 1 FROM dns_queries q WHERE q.device_id = t.device_id AND q.ts>=?) "
        "GROUP BY t.device_id HAVING b >= ?", (since, since, BYPASS_MIN_BYTES)).fetchall()
    return {r[0]: r[1] for r in rows}
