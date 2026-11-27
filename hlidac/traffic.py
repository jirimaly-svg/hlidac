"""Spotřeba dat: celkem přes LTE a podle zařízení.

Zdroje (ověřeno na Archer MR600 v5, 27. 11. 2026):
  - LTE: počítadlo `totalStatistics` v bajtech (od posledního vynulování) a okamžitá rychlost
    `curRxSpeed` / `curTxSpeed` v B/s - čte se už s signálem (get_lte_status),
  - zařízení: tabulka STAT_ENTRY (`totalBytesRx` / `totalBytesTx` v bajtech na zařízení).
    Funguje jen se zapnutými statistikami provozu v routeru (Traffic Monitor).

Ukládají se přírůstky mezi měřeními. Vynulování počítadla (restart routeru, vypnutí statistik)
se pozná podle poklesu - pak se jako přírůstek bere nová hodnota. Když Hlídač neběžel,
připadne celý přírůstek za tu dobu na první měření po spuštění (sloupec `span` říká, za jak dlouho).
"""
from __future__ import annotations

import time
from datetime import datetime

from .wifi import norm_mac

STAT_ATTRS = ["macAddress", "totalBytesRx", "totalBytesTx"]
IMPORT_SPEEDTEST_MB = 10  # lte_monitor.py stahuje při testu rychlosti 10 MB


def _int(x):
    try:
        return int(float(x))
    except (TypeError, ValueError, OverflowError):
        return None


def parse_stats(entries) -> dict[str, dict]:
    """STAT_ENTRY -> {mac: {"rx": bajty, "tx": bajty}}."""
    if entries is None:
        return {}
    entries = entries if isinstance(entries, list) else [entries]
    out = {}
    for e in entries:
        mac = norm_mac(e.get("macAddress"))
        rx, tx = _int(e.get("totalBytesRx")), _int(e.get("totalBytesTx"))
        if mac and rx is not None and tx is not None:
            out[mac] = {"rx": rx, "tx": tx}
    return out


def read_stats(client) -> dict[str, dict]:
    act = client.ActItem
    _, values = client.req_act([act(act.GL, "STAT_ENTRY", attrs=STAT_ATTRS)])
    return parse_stats(values)


# ---------------------------------------------------------------- zápis

def record_lte(conn, ts: int, total: int | None, rx_speed=None, tx_speed=None, own_bytes: int = 0) -> int | None:
    """Uloží stav počítadla LTE a vrátí přírůstek (None u prvního měření)."""
    if total is None:
        return None
    prev = conn.execute("SELECT ts, total_bytes FROM lte_traffic WHERE ts < ? ORDER BY ts DESC LIMIT 1",
                        (ts,)).fetchone()
    delta = span = None
    if prev:
        delta = total - prev["total_bytes"]
        if delta < 0:          # počítadlo se vynulovalo
            delta = total
        span = ts - prev["ts"]
    conn.execute(
        "INSERT OR REPLACE INTO lte_traffic(ts, total_bytes, delta_bytes, span, rx_speed, tx_speed, own_bytes) "
        "VALUES(?,?,?,?,?,?,?)", (ts, total, delta, span, rx_speed, tx_speed, own_bytes or 0))
    return delta


def recompute_lte(conn) -> None:
    """Přepočítá přírůstky celé tabulky (po importu starších dat mezi existující)."""
    prev = None
    for r in conn.execute("SELECT ts, total_bytes FROM lte_traffic ORDER BY ts").fetchall():
        delta = span = None
        if prev:
            delta = r["total_bytes"] - prev["total_bytes"]
            if delta < 0:
                delta = r["total_bytes"]
            span = r["ts"] - prev["ts"]
        conn.execute("UPDATE lte_traffic SET delta_bytes=?, span=? WHERE ts=?", (delta, span, r["ts"]))
        prev = r


def record_devices(conn, ts: int, stats: dict[str, dict]) -> int:
    """Uloží přírůstky provozu zařízení. Vrací počet zařízení s nějakým provozem."""
    n = 0
    for mac, s in stats.items():
        prev = conn.execute("SELECT rx_total, tx_total, ts FROM traffic_counters WHERE mac=?", (mac,)).fetchone()
        conn.execute(
            "INSERT INTO traffic_counters(mac, rx_total, tx_total, ts) VALUES(?,?,?,?) "
            "ON CONFLICT(mac) DO UPDATE SET rx_total=excluded.rx_total, tx_total=excluded.tx_total, ts=excluded.ts",
            (mac, s["rx"], s["tx"], ts))
        if not prev or prev["ts"] >= ts:
            continue
        if s["rx"] < prev["rx_total"] or s["tx"] < prev["tx_total"]:   # vynulováno
            drx, dtx = s["rx"], s["tx"]
        else:
            drx, dtx = s["rx"] - prev["rx_total"], s["tx"] - prev["tx_total"]
        if drx + dtx <= 0:
            continue
        dev = conn.execute("SELECT id FROM devices WHERE key=?", (mac,)).fetchone()
        conn.execute("INSERT INTO device_traffic(ts, mac, device_id, rx_bytes, tx_bytes, span) VALUES(?,?,?,?,?,?)",
                     (ts, mac, dev[0] if dev else None, drx, dtx, ts - prev["ts"]))
        n += 1
    return n


# ---------------------------------------------------------------- dotazy

def _midnight(ts: int | None = None) -> int:
    d = datetime.fromtimestamp(ts or time.time())
    return int(d.replace(hour=0, minute=0, second=0, microsecond=0).timestamp())


def _sum(conn, since: int) -> dict:
    r = conn.execute("SELECT COALESCE(SUM(delta_bytes),0) AS total, COALESCE(SUM(own_bytes),0) AS own "
                     "FROM lte_traffic WHERE ts>=?", (since,)).fetchone()
    return {"total": r["total"], "own": r["own"], "household": max(0, r["total"] - r["own"])}


def summary(conn, now: int | None = None) -> dict:
    now = now or int(time.time())
    last = conn.execute("SELECT * FROM lte_traffic ORDER BY ts DESC LIMIT 1").fetchone()
    has_devices = conn.execute("SELECT 1 FROM traffic_counters LIMIT 1").fetchone() is not None
    return {
        "today": _sum(conn, _midnight(now)),
        "week": _sum(conn, now - 7 * 86400),
        "month": _sum(conn, now - 30 * 86400),
        "last": dict(last) if last else None,
        "counting_since": conn.execute("SELECT MIN(ts) FROM lte_traffic").fetchone()[0],
        "has_devices": has_devices,
    }


def daily(conn, days: int = 30) -> list[dict]:
    since = _midnight() - (days - 1) * 86400
    rows = {r["d"]: dict(r) for r in conn.execute(
        "SELECT date(ts, 'unixepoch', 'localtime') AS d, SUM(delta_bytes) AS total, SUM(own_bytes) AS own "
        "FROM lte_traffic WHERE ts>=? GROUP BY d", (since,))}
    out = []
    for i in range(days):
        d = datetime.fromtimestamp(since + i * 86400 + 3600).strftime("%Y-%m-%d")
        r = rows.get(d, {})
        total, own = r.get("total") or 0, r.get("own") or 0
        out.append({"date": d, "total": total, "own": own, "household": max(0, total - own)})
    return out


def hourly(conn, hours: int = 24) -> list[dict]:
    end = (int(time.time()) // 3600 + 1) * 3600
    start = end - hours * 3600
    rows = {r["b"]: dict(r) for r in conn.execute(
        "SELECT (ts/3600)*3600 AS b, SUM(delta_bytes) AS total, SUM(own_bytes) AS own, MAX(span) AS span "
        "FROM lte_traffic WHERE ts>=? GROUP BY b", (start,))}
    return [{"ts": b, "total": (rows.get(b) or {}).get("total") or 0, "own": (rows.get(b) or {}).get("own") or 0}
            for b in range(start, end, 3600)]


def by_device(conn, since: int, limit: int = 50) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT t.mac, t.device_id, v.name, v.hostname, v.vendor, v.ip, v.is_self, "
        "SUM(t.rx_bytes) AS rx, SUM(t.tx_bytes) AS tx, SUM(t.rx_bytes + t.tx_bytes) AS total "
        "FROM device_traffic t LEFT JOIN devices v ON v.id = t.device_id WHERE t.ts>=? "
        "GROUP BY t.mac ORDER BY total DESC LIMIT ?", (since, limit))]


def now_by_device(conn, window: int = 150) -> list[dict]:
    """Kdo právě teď zatěžuje linku: průměr B/s za poslední měření."""
    last = conn.execute("SELECT MAX(ts) FROM device_traffic").fetchone()[0]
    if not last or last < time.time() - window:
        return []
    return [dict(r) for r in conn.execute(
        "SELECT t.mac, t.device_id, v.name, v.hostname, v.vendor, "
        "SUM(t.rx_bytes + t.tx_bytes) * 1.0 / MAX(SUM(t.span), 1) AS bps "
        "FROM device_traffic t LEFT JOIN devices v ON v.id = t.device_id "
        "WHERE t.ts >= ? AND t.span <= 300 GROUP BY t.mac ORDER BY bps DESC", (last - 60,))]


def device_usage(conn, device_id: int, now: int | None = None) -> dict:
    now = now or int(time.time())
    out = {}
    for key, since in (("day", now - 86400), ("week", now - 7 * 86400), ("month", now - 30 * 86400)):
        r = conn.execute("SELECT COALESCE(SUM(rx_bytes),0) AS rx, COALESCE(SUM(tx_bytes),0) AS tx "
                         "FROM device_traffic WHERE device_id=? AND ts>=?", (device_id, since)).fetchone()
        out[key] = {"rx": r["rx"], "tx": r["tx"], "total": r["rx"] + r["tx"]}
    return out


def fmt_bytes(n) -> str:
    """1536 -> '1,5 kB', 2.3e9 -> '2,30 GB' (desítková soustava jako u operátorů)."""
    if n is None:
        return "—"
    n = float(n)
    for unit, div, dec in (("GB", 1e9, 2), ("MB", 1e6, 1), ("kB", 1e3, 1)):
        if abs(n) >= div:
            return f"{n / div:.{dec}f} {unit}".replace(".", ",")
    return f"{int(n)} B"
