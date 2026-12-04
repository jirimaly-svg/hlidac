"""Neobvyklá aktivita zařízení: provoz v noci a zařízení, která přestala komunikovat.

Obojí se počítá z DNS dotazů (dns_queries za posledních 30 dní, stats_hourly dlouhodobě),
takže to funguje už v režimu A. Do DNS cesty to nijak nezasahuje: běží v pravidelné kontrole
vlákna upozornění a jen čte.

Noční aktivita (jednou denně po NIGHT_EVAL_AFTER, za noc NIGHT_START–NIGHT_END místního času):
  - jen známé zařízení (neznámá hlásí už upozornění „nové zařízení“) s historií aspoň
    MIN_NIGHTS nocí, kdy Hlídač běžel,
  - dotazů v noci aspoň NIGHT_MIN_QUERIES a víc než NIGHT_FACTOR × nejvíc za jednu noc
    v posledních BASELINE_NIGHTS nocích. Radši nic než falešný poplach: měřítkem je maximum,
    ne průměr.

Zařízení přestalo komunikovat (jednou za hodinu):
  - známé zařízení, které posílalo dotazy aspoň REGULAR_DAYS z posledních REGULAR_WINDOW dní,
  - teď SILENT_HOURS hodin žádný dotaz a router/sken ho za tu dobu neviděl v síti,
  - Hlídač za tu dobu běžel (dotazy od ostatních aspoň v RUNNING_HOURS hodinách z SILENT_HOURS),
    jinak by po vypnutém PC „ztichlo“ všechno.
  Jedno upozornění na jedno ztichnutí; když zmlkne víc zařízení najednou (MAX_SILENT_EACH),
  přijde jedno souhrnné - nejspíš se změnilo nastavení DNS nebo sítě, ne zařízení.
"""
from __future__ import annotations

import json
import logging
from datetime import date, datetime, time as dtime, timedelta

from .db import now

log = logging.getLogger(__name__)

SETTING_NIGHT = "activity_night_checked"     # poslední vyhodnocená noc (datum rána, YYYY-MM-DD)
SETTING_SILENT = "activity_silent_checked"   # poslední vyhodnocená hodina (unix)
SETTING_SILENT_DONE = "activity_silent_alerted"  # {id zařízení: čas poslední aktivity, na kterou už upozornění bylo}

NIGHT_START = 0           # 0:00 místního času
NIGHT_END = 5             # do 5:00
NIGHT_EVAL_AFTER = dtime(5, 10)   # vyhodnotit až po skončení noci (souhrny hodin se dopíšou)
BASELINE_NIGHTS = 28
MIN_NIGHTS = 14
NIGHT_FACTOR = 3
NIGHT_MIN_QUERIES = 150
TOP_DOMAINS = 5

SILENT_HOURS = 24
RUNNING_HOURS = 20
REGULAR_WINDOW = 14
REGULAR_DAYS = 10
MAX_SILENT_EACH = 3


def _get(conn, key: str) -> str:
    r = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return (r[0] if r else "") or ""


def _set(conn, key: str, value: str) -> None:
    conn.execute("INSERT INTO settings(key, value) VALUES(?, ?) "
                 "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))


def night_bounds(morning: date) -> tuple[int, int]:
    """Noc končící ráno dne `morning`: (začátek, konec) v unix sekundách, místní čas (i přes změnu času)."""
    start = datetime.combine(morning, dtime(NIGHT_START)).timestamp()
    end = datetime.combine(morning, dtime(NIGHT_END)).timestamp()
    return int(start), int(end)


# ---------------------------------------------------------------- noc

def _baseline(conn, morning: date) -> tuple[list[tuple[int, int]], dict[int, dict[int, int]]]:
    """Předchozí noci, kdy Hlídač běžel, a dotazy každého zařízení v nich (ze stats_hourly)."""
    nights: list[tuple[int, int]] = []
    per_dev: dict[int, dict[int, int]] = {}
    for i in range(1, BASELINE_NIGHTS + 1):
        s, e = night_bounds(morning - timedelta(days=i))
        rows = conn.execute("SELECT device_id, SUM(queries) FROM stats_hourly "
                            "WHERE bucket>=? AND bucket<? AND device_id>0 GROUP BY device_id", (s, e)).fetchall()
        if not rows:
            continue                     # Hlídač tu noc neběžel (nebo nikdo nic) - do měřítka nepočítat
        nights.append((s, e))
        for r in rows:
            per_dev.setdefault(r[0], {})[s] = r[1] or 0
    return nights, per_dev


def check_night(conn, ts: int | None = None) -> int:
    """Vyhodnotí uplynulou noc (jen jednou za den). Vrací počet vytvořených upozornění."""
    from .store import add_alert, device_label
    ts = ts or now()
    local = datetime.fromtimestamp(ts)
    if local.time() < NIGHT_EVAL_AFTER:
        return 0
    morning = local.date()
    if _get(conn, SETTING_NIGHT) == morning.isoformat():
        return 0
    _set(conn, SETTING_NIGHT, morning.isoformat())
    start, end = night_bounds(morning)
    tonight = conn.execute(
        "SELECT q.device_id, COUNT(*) AS n FROM dns_queries q JOIN devices d ON d.id = q.device_id "
        "WHERE q.ts>=? AND q.ts<? AND d.is_self=0 AND d.known=1 GROUP BY q.device_id HAVING n>=?",
        (start, end, NIGHT_MIN_QUERIES)).fetchall()
    if not tonight:
        return 0
    nights, per_dev = _baseline(conn, morning)
    created = 0
    for r in tonight:
        dev = conn.execute("SELECT * FROM devices WHERE id=?", (r["device_id"],)).fetchone()
        # noci, kdy už zařízení v síti bylo (dřívější noci by měřítko uměle snížily)
        valid = [s for s, e in nights if e > dev["first_seen"]]
        if len(valid) < MIN_NIGHTS:
            continue
        seen = per_dev.get(dev["id"], {})
        usual = max((seen.get(s, 0) for s in valid), default=0)
        n = r["n"]
        if n <= NIGHT_FACTOR * usual:
            continue
        top = [{"domain": t[0], "queries": t[1]} for t in conn.execute(
            "SELECT m.etld1, COUNT(*) AS c FROM dns_queries q JOIN domains m ON m.id = q.domain_id "
            "WHERE q.device_id=? AND q.ts>=? AND q.ts<? GROUP BY m.etld1 ORDER BY c DESC LIMIT ?",
            (dev["id"], start, end, TOP_DOMAINS))]
        span = f"{NIGHT_START}:00–{NIGHT_END}:00"
        add_alert(conn, "night_activity", "warn",
                  f"Neobvyklá aktivita v noci: {n} DNS dotazů ({span}), dřív nejvýš {usual} za noc",
                  device_id=dev["id"],
                  detail={"queries": n, "usual_max": usual, "night_start": start, "night_end": end,
                          "nights": len(valid), "top": top, "who": device_label(dev)}, ts=ts)
        created += 1
    return created


# ---------------------------------------------------------------- ztichlá zařízení

def _active_days(conn, device_id: int, start: int, end: int) -> int:
    return conn.execute(
        "SELECT COUNT(DISTINCT date(bucket, 'unixepoch', 'localtime')) FROM stats_hourly "
        "WHERE device_id=? AND bucket>=? AND bucket<? AND queries>0", (device_id, start, end)).fetchone()[0]


def check_silent(conn, ts: int | None = None) -> int:
    """Jednou za hodinu: známá zařízení, která pravidelně komunikovala a teď zmlkla."""
    from .store import add_alert, device_label
    ts = ts or now()
    hour = (ts // 3600) * 3600
    if _get(conn, SETTING_SILENT) == str(hour):
        return 0
    _set(conn, SETTING_SILENT, str(hour))
    since = ts - SILENT_HOURS * 3600
    running = conn.execute("SELECT COUNT(DISTINCT ts/3600) FROM dns_queries WHERE ts>=?", (since,)).fetchone()[0]
    if running < RUNNING_HOURS:
        return 0                          # Hlídač neběžel celou dobu - ticho nic neznamená
    win_start = since - REGULAR_WINDOW * 86400
    try:
        done = json.loads(_get(conn, SETTING_SILENT_DONE) or "{}")
    except ValueError:
        done = {}
    silent = []
    for dev in conn.execute("SELECT * FROM devices WHERE known=1 AND is_self=0 AND last_seen<? "
                            "AND first_seen<?", (since, win_start)).fetchall():
        last_q = conn.execute("SELECT MAX(ts) FROM dns_queries WHERE device_id=?", (dev["id"],)).fetchone()[0]
        last = max(last_q or 0, dev["last_seen"] or 0)
        if last >= since or last == 0:
            continue
        if _active_days(conn, dev["id"], win_start, since) < REGULAR_DAYS:
            continue                      # nekomunikuje pravidelně (notebook, host) - ticho je normální
        if done.get(str(dev["id"])) == last:
            continue                      # na toto ztichnutí už upozornění bylo
        silent.append((dev, last))
    if not silent:
        return 0
    for dev, last in silent:
        done[str(dev["id"])] = last
    _set(conn, SETTING_SILENT_DONE, json.dumps(done))
    if len(silent) > MAX_SILENT_EACH:
        names = [device_label(d) for d, _ in silent]
        add_alert(conn, "device_silent", "warn",
                  f"Přestalo komunikovat {len(silent)} zařízení najednou - zkontroluj síť a nastavení DNS v routeru",
                  detail={"ids": [d["id"] for d, _ in silent], "who": names}, ts=ts)
        return 1
    for dev, last in silent:
        hours = (ts - last) // 3600
        add_alert(conn, "device_silent", "info",
                  f"Zařízení přestalo komunikovat: naposledy před {hours} h",
                  device_id=dev["id"], detail={"last": last, "who": device_label(dev)}, ts=ts)
    return len(silent)


def check(conn, ts: int | None = None) -> int:
    """Obě kontroly; každá se sama hlídá, aby proběhla jen jednou (noc / hodina)."""
    return check_night(conn, ts) + check_silent(conn, ts)
