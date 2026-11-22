"""Čtecí dotazy pro GUI, API a (později) AI nástroje.

Vše je jen SELECT. Stejné funkce budou ve fázi 4 vystaveny jako nástroje
pro lokální AI (Ollama), aby model pracoval s přesnými čísly.
"""
from __future__ import annotations

from .categorize import PRIVACY_CATEGORIES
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
