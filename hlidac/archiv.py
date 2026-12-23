"""Trvalý denní archiv (rada 23. 12. 2026, posudek poradce).

Podrobná data se mažou (čidla po 400 dnech, LTE po 2 letech, provoz po roce) a smazané údaje se už
nedají dopočítat. Proto se každý uplynulý den zapíše pár čísel (min / medián / max / průměr) do tabulky
``daily_archive``, která se nikdy nemaže. Slouží pro srovnání sezón a let (váhy úlů, signál LTE, data).

Zdroje: ``sensor`` (klíč „jméno čidla:veličina“), ``lte`` (signál, odezva, podíl horších měření, počet měření
s výpadkem), ``lte_traffic`` (data za den), ``power`` (výpadky proudu; výpadek přes půlnoc patří ke dni začátku)
a ``feedback`` (reakce na upozornění, trvalý součet podle typu).

Pravidla: běží z hodinové údržby PŘED mazáním; jde po dnech (den se přečte bez transakce a zapíše v krátké
transakci BEGIN IMMEDIATE, ať zápisy čidel a LTE nečekají); mezí dne jsou místní půlnoci z Pythonu, takže se
používá index na ``ts`` (i dny s 23 a 25 hodinami); posledních 8 uzavřených dnů se jednou denně přepočítá
(čidla smí doposílat data až 7 dní stará), ale přepis nikdy nesníží počet měření (``n``) už zapsaného dne.
"""
from __future__ import annotations

import logging
import statistics
import time
from datetime import date, datetime, timedelta

log = logging.getLogger(__name__)

DONE_KEY = "archiv_done"      # poslední den (RRRR-MM-DD), který už je zapsaný
PAUSE = 0.02                 # pauza mezi dny při dohánění (s)
RECOMPUTE_DAYS = 8            # tolik uzavřených dnů se přepočítá (pozdě doposlaná data)
LTE_METRICS = ("rsrp", "rsrq", "snr", "latency_ms", "loss_pct", "jitter_ms", "download_mbps")
NO_NETWORK = "BEZ SÍTĚ"       # místní závada, ne LTE: do podílu horších měření se nepočítá

UPSERT = ("INSERT INTO daily_archive(day, source, key, n, min, median, max, avg) VALUES(?,?,?,?,?,?,?,?) "
          "ON CONFLICT(source, key, day) DO UPDATE SET n=excluded.n, min=excluded.min, median=excluded.median, "
          "max=excluded.max, avg=excluded.avg WHERE excluded.n >= daily_archive.n")


def _row(day: str, source: str, key: str, values, n: int | None = None):
    vals = [float(v) for v in values if v is not None]
    if not vals:
        return None
    return (day, source, key, n if n is not None else len(vals), min(vals), statistics.median(vals), max(vals),
            sum(vals) / len(vals))


def _bounds(day: date) -> tuple[int, int]:
    """Místní půlnoc dne a další půlnoc (unix čas)."""
    start = datetime(day.year, day.month, day.day)
    end = datetime.combine(day + timedelta(days=1), datetime.min.time())
    return int(start.timestamp()), int(end.timestamp())


def _compute_day(conn, day: date) -> list[tuple]:
    """Řádky archivu za jeden den (jen čtení)."""
    a, b = _bounds(day)
    d = day.isoformat()
    out: list = []
    rows = conn.execute(
        "SELECT s.key, r.metric, r.value FROM sensor_readings r JOIN sensors s ON s.id = r.sensor_id "
        "WHERE r.ts >= ? AND r.ts < ? ORDER BY s.key, r.metric", (a, b)).fetchall()
    groups: dict = {}
    for skey, metric, value in rows:
        groups.setdefault(f"{skey}:{metric}", []).append(value)
    out += [_row(d, "sensor", k, v) for k, v in groups.items()]

    cols = ", ".join(LTE_METRICS)
    lte = conn.execute(f"SELECT verdict, {cols} FROM lte_measurements WHERE ts >= ? AND ts < ?", (a, b)).fetchall()
    if lte:
        for i, metric in enumerate(LTE_METRICS):
            out.append(_row(d, "lte", metric, [r[1 + i] for r in lte]))
        counted = [r for r in lte if r[0] != NO_NETWORK]
        if counted:
            bad = sum(1 for r in counted if r[0] != "OK")
            out.append(_row(d, "lte", "horsi_podil_pct", [100.0 * bad / len(counted)], n=len(counted)))
        out.append(_row(d, "lte", "mereni_vypadek", [float(sum(1 for r in lte if r[0] == "VÝPADEK"))], n=len(lte)))

    t = conn.execute("SELECT COUNT(*), SUM(delta_bytes), SUM(own_bytes) FROM lte_traffic "
                     "WHERE ts >= ? AND ts < ? AND delta_bytes IS NOT NULL", (a, b)).fetchone()
    if t and t[0]:
        out.append(_row(d, "lte_traffic", "bytes", [t[1]], n=t[0]))
        out.append(_row(d, "lte_traffic", "bytes_vlastni", [t[2]], n=t[0]))

    p = conn.execute("SELECT COUNT(*), SUM(end_ts - start_ts) FROM power_outages WHERE start_ts >= ? AND start_ts < ?",
                     (a, b)).fetchone()
    if p and p[0]:
        out.append(_row(d, "power", "minuty", [p[1] / 60.0], n=p[0]))
        out.append(_row(d, "power", "pocet", [float(p[0])], n=p[0]))
    return [r for r in out if r]


def _first_day(conn) -> date | None:
    firsts = []
    for sql in ("SELECT MIN(ts) FROM sensor_readings", "SELECT MIN(ts) FROM lte_measurements",
                "SELECT MIN(ts) FROM lte_traffic", "SELECT MIN(start_ts) FROM power_outages"):
        v = conn.execute(sql).fetchone()[0]
        if v:
            firsts.append(int(v))
    return datetime.fromtimestamp(min(firsts)).date() if firsts else None


def run(db, now: float | None = None, stop=None) -> int:
    """Zapíše uplynulé dny. Vrací počet zapsaných řádků. ``stop`` = threading.Event (přerušit při vypínání)."""
    from . import health
    now = now or time.time()
    if not health.clock_synced():
        return 0                  # hodiny Pi po výpadku proudu: čas z minulosti (nebo budoucnosti) by archiv pokazil
    yesterday = datetime.fromtimestamp(now).date() - timedelta(days=1)
    done = db.get_setting(DONE_KEY)
    if done and date.fromisoformat(done) >= yesterday:
        return 0
    with db.session() as conn:
        first = _first_day(conn)
    if done:
        start = min(date.fromisoformat(done) + timedelta(days=1), yesterday - timedelta(days=RECOMPUTE_DAYS - 1))
    elif first:
        start = first
    else:
        db.set_setting(DONE_KEY, yesterday.isoformat())
        return 0
    written = 0
    day = start
    while day <= yesterday:
        if stop is not None and stop.is_set():
            break
        try:
            with db.session() as conn:               # čtení dne bez zápisového zámku
                rows = _compute_day(conn, day)
            with db.session() as conn:               # krátký zápis: řádky dne i značka „hotovo“ v jedné transakci
                conn.execute("BEGIN IMMEDIATE")
                conn.executemany(UPSERT, rows)
                conn.execute("INSERT OR REPLACE INTO settings(key, value) VALUES(?, ?)", (DONE_KEY, max(
                    day.isoformat(), done or "")))
        except Exception:
            log.exception("Denní archiv: den %s selhal, zkusí se příště", day)
            break
        written += len(rows)
        day += timedelta(days=1)
        time.sleep(PAUSE)                             # mezi dny pustit ostatní zapisovatele
    if written:
        log.info("Denní archiv: zapsáno %d řádků (od %s)", written, start)
    return written


def series(db, source: str, key: str, days: int = 3650) -> list[dict]:
    """Denní řada z archivu (pro stránky a export)."""
    with db.session() as conn:
        rows = conn.execute(
            "SELECT day, n, min, median, max, avg FROM daily_archive WHERE source=? AND key=? "
            "AND day >= date('now', ?) ORDER BY day", (source, key, f"-{int(days)} days")).fetchall()
    return [dict(zip(("day", "n", "min", "median", "max", "avg"), r)) for r in rows]


def forget_sensor(conn, sensor_key: str) -> None:
    """Při odebrání čidla i s daty zmizí i jeho archiv (uživatel čeká, že je pryč všechno)."""
    prefix = f"{sensor_key}:"
    conn.execute("DELETE FROM daily_archive WHERE source='sensor' AND substr(key, 1, ?) = ?", (len(prefix), prefix))


def count_feedback(conn, alert_type: str, feedback: str) -> None:
    """Trvalý součet reakcí na upozornění podle typu (přečtená upozornění se po 30 dnech mažou)."""
    conn.execute(
        "INSERT INTO daily_archive(day, source, key, n, min, median, max, avg) VALUES(date('now','localtime'),"
        "'feedback',?,1,1,1,1,1) ON CONFLICT(source, key, day) DO UPDATE SET n=n+1",
        (f"{alert_type}:{feedback}",))
