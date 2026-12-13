"""Proč měření nedopadlo dobře: plná linka doma, slabý signál, nebo síť operátora.

Vychází z dat, která Hlídač už má:
  - provoz domácnosti z počítadla LTE v routeru (lte_traffic): průměr za minutu před měřením
    a za minutu po něm (ping běží hned po přečtení počítadla) a okamžitá rychlost v okamžiku
    měření; vlastní testy rychlosti Hlídače se odečítají,
  - kapacitu linky z testů rychlosti (medián za 7 dní),
  - provoz jednotlivých zařízení (device_traffic) - kdo v tu chvíli stahoval.

Pravidla (první, které platí):
  VÝPADEK                     -> "výpadek" (žádná odpověď; domácí provoz ho nezpůsobí)
  provoz ≥ polovina kapacity  -> "doma"    (plná linka: fronty v routeru zvednou odezvu i ztrátu)
  SNR < 0 nebo RSRP < -110    -> "signál"
  jinak                       -> "operátor" (signál v pořádku, linka volná => přetížená buňka / síť)
Bez údaje o provozu (import z lte_monitor.py, Hlídač bez hesla k routeru) -> "neznámo"
místo "operátor", protože domácí provoz nejde vyloučit.
"""
from __future__ import annotations

import bisect
import time



def _median(vals):
    """Medián bez None; prázdný vstup = None. Sdílí ho i queries a porovnani."""
    vals = sorted(v for v in vals if v is not None)
    if not vals:
        return None
    m = len(vals) // 2
    return vals[m] if len(vals) % 2 else (vals[m - 1] + vals[m]) / 2

CAUSES = {
    "doma": ("Plná linka doma", "Někdo doma zrovna hodně stahoval nebo odesílal – fronta v routeru zvedne odezvu i ztrátu paketů."),
    "operátor": ("Síť operátora", "Signál v pořádku a linka doma volná – přetížená buňka nebo problém v síti operátora."),
    "signál": ("Slabý signál", "SNR pod 0 dB nebo RSRP pod −110 dBm – pomůže jiné umístění routeru nebo anténa."),
    "výpadek": ("Výpadek", "Internet vůbec neodpovídal – výpadek u operátora nebo v routeru."),
    "neznámo": ("Nezjištěno", "Chybí údaj o provozu domácnosti (import nebo měření bez hesla k routeru)."),
}
DEFAULT_CAPACITY = 10.0       # Mbit/s, když ještě není žádný test rychlosti
BUSY_FRACTION = 0.5           # provoz od poloviny kapacity = linka je plná
BUSY_MIN_MBPS = 2.0           # ... ale aspoň 2 Mbit/s (upload LTE bývá malý, plní se dřív)
MAX_SPAN = 600                # delší přírůstek = Hlídač neběžel, rychlost z něj nepočítat


def capacity_mbps(conn, now: int | None = None) -> float:
    now = now or int(time.time())
    vals = [r[0] for r in conn.execute(
        "SELECT download_mbps FROM lte_measurements WHERE download_mbps IS NOT NULL AND ts>=?",
        (now - 7 * 86400,))]
    m = _median(vals)
    return round(m, 1) if m else DEFAULT_CAPACITY


def busy_threshold(capacity: float) -> float:
    return max(BUSY_MIN_MBPS, BUSY_FRACTION * capacity)


class HomeLoad:
    """Provoz domácnosti (Mbit/s) kolem libovolného okamžiku – data se načtou jednou."""

    def __init__(self, conn, since: int, until: int | None = None):
        until = until or int(time.time()) + 3600
        rows = conn.execute(
            "SELECT ts, delta_bytes, span, own_bytes, rx_speed, tx_speed FROM lte_traffic "
            "WHERE ts BETWEEN ? AND ? ORDER BY ts", (since - MAX_SPAN, until + MAX_SPAN)).fetchall()
        self.ts = [r["ts"] for r in rows]
        self.rate: list[float | None] = []      # průměr za úsek končící v ts
        self.inst: list[float | None] = []      # okamžitá rychlost v ts
        for r in rows:
            d, span = r["delta_bytes"], r["span"]
            if d is None or not span or span > MAX_SPAN:
                self.rate.append(None)
            else:
                self.rate.append(max(0, d - (r["own_bytes"] or 0)) * 8 / span / 1e6)
            sp = [x for x in (r["rx_speed"], r["tx_speed"]) if x is not None]
            self.inst.append(sum(sp) * 8 / 1e6 if sp else None)

    def at(self, ts: int) -> float | None:
        """Nejvyšší z: průměr minuty před měřením, okamžitá rychlost, průměr minuty po něm."""
        i = bisect.bisect_left(self.ts, ts)
        vals = []
        if i < len(self.ts) and self.ts[i] - ts <= 5:      # záznam počítadla z tohoto měření
            vals += [self.rate[i], self.inst[i]]
            if i + 1 < len(self.ts) and self.ts[i + 1] - ts <= MAX_SPAN:
                vals.append(self.rate[i + 1])
        vals = [v for v in vals if v is not None]
        return round(max(vals), 2) if vals else None


def classify(m: dict, home_mbps: float | None, threshold: float) -> str | None:
    """Příčina jednoho měření (dict s verdict, snr, rsrp). None = měření v pořádku / mimo síť."""
    v = m.get("verdict")
    if v in ("OK", "BEZ SÍTĚ", None):
        return None
    if v == "VÝPADEK":
        return "výpadek"
    if home_mbps is not None and home_mbps >= threshold:
        return "doma"
    snr, rsrp = m.get("snr"), m.get("rsrp")
    if (snr is not None and snr < 0) or (rsrp is not None and rsrp < -110):
        return "signál"
    return "operátor" if home_mbps is not None else "neznámo"


def top_devices(conn, ts: int, limit: int = 3) -> list[dict]:
    """Kdo stahoval kolem měření (úsek před ním a po něm)."""
    rows = conn.execute(
        "SELECT t.mac, COALESCE(v.name, v.hostname, v.vendor, t.mac) AS label, "
        "SUM(t.rx_bytes + t.tx_bytes) * 8.0 / MAX(SUM(t.span), 1) / 1e6 AS mbps "
        "FROM device_traffic t LEFT JOIN devices v ON v.id = t.device_id "
        "WHERE t.ts BETWEEN ? AND ? AND t.span <= ? GROUP BY t.mac ORDER BY mbps DESC LIMIT ?",
        (ts - 5, ts + 150, MAX_SPAN, limit)).fetchall()
    return [{"label": r["label"], "mbps": round(r["mbps"], 2)} for r in rows if r["mbps"] >= 0.1]


def analyze(conn, hours: int = 24, limit: int = 25) -> dict:
    """Souhrn příčin za období a seznam posledních problémových měření s vysvětlením."""
    now = int(time.time())
    since = now - hours * 3600
    cap = capacity_mbps(conn, now)
    thr = busy_threshold(cap)
    load = HomeLoad(conn, since, now)
    rows = conn.execute(
        "SELECT ts, verdict, snr, rsrp, latency_ms, loss_pct, jitter_ms, download_mbps FROM lte_measurements "
        "WHERE ts>=? AND verdict NOT IN ('OK', 'BEZ SÍTĚ') ORDER BY ts DESC", (since,)).fetchall()
    counts = {k: 0 for k in CAUSES}
    items = []
    for r in rows:
        m = dict(r)
        home = load.at(m["ts"])
        c = classify(m, home, thr)
        if not c:
            continue
        counts[c] += 1
        if len(items) < limit:
            m.update(cause=c, home_mbps=home,
                     devices=top_devices(conn, m["ts"]) if c == "doma" else [])
            items.append(m)
    total = sum(counts.values())
    return {"capacity": cap, "threshold": round(thr, 1), "counts": counts, "total": total,
            "items": items, "labels": CAUSES, "hours": hours}


def home_series(conn, buckets: list[int], step: int) -> list[float | None]:
    """Průměrný provoz domácnosti (Mbit/s) po časových úsecích grafu."""
    if not buckets:
        return []
    rows = conn.execute(
        f"SELECT (ts/{step})*{step} AS b, SUM(MAX(0, delta_bytes - own_bytes)) AS bytes, SUM(span) AS secs "
        "FROM lte_traffic WHERE ts>=? AND delta_bytes IS NOT NULL AND span > 0 AND span <= ? GROUP BY b",
        (buckets[0], MAX_SPAN)).fetchall()
    by_b = {r["b"]: r for r in rows}
    out = []
    for b in buckets:
        r = by_b.get(b)
        out.append(round(r["bytes"] * 8 / r["secs"] / 1e6, 2) if r and r["secs"] else None)
    return out
