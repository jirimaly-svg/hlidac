"""Porovnání připojení: zůstat na LTE, nebo přejít na Starlink – podle vlastních měření Hlídače.

Počítá se jen z dat, která Hlídač už má (měření LTE, výpadky, spotřeba). Hodnoty Starlinku jsou
orientační (veřejné ceníky a průměrná měření v Česku k datu níže) – nic se kvůli tomu nestahuje,
ceny jdou upravit v Nastavení stránky. Výsledek je podklad k rozhodnutí, ne doporučení k nákupu."""
from __future__ import annotations

import time

from . import traffic

SET_LTE_PRICE = "compare_lte_price"        # Kč/měsíc, zadá uživatel
SET_SL_PRICE = "compare_starlink_price"    # Kč/měsíc, výchozí tarif Rezidenční 100 Mb/s

# Orientační údaje Starlinku pro Česko (zdroje: ceník starlink.com/cz ověřený 27. 10. 2026 podle
# drohnen.de; typické rychlosti satspeedcheck.com 2026). Rychlost se liší místem a časem.
STARLINK = {
    "tariffs": [("Rezidenční 100 Mb/s", 745, 100), ("Rezidenční 200 Mb/s", 1010, 200), ("Rezidenční Max", 1545, 300)],
    "typical_down": 168, "typical_up": 19, "typical_ping": 37,
    "as_of": "27. 10. 2026",
    "hardware": "pronájem 0 Kč (podle adresy)",
}
EVENING = range(18, 24)
MIN_DAYS = 14               # méně dat = jen orientační výsledek


def _median(vals):
    v = sorted(x for x in vals if x is not None)
    if not v:
        return None
    n = len(v)
    return v[n // 2] if n % 2 else (v[n // 2 - 1] + v[n // 2]) / 2


def _pct(vals, p):
    v = sorted(x for x in vals if x is not None)
    if not v:
        return None
    return v[min(len(v) - 1, int(len(v) * p))]


def hours_for(gb: float, mbps: float | None) -> float | None:
    return None if not mbps else gb * 8000 / mbps / 3600


def compare(conn, lte_price: float | None = None, sl_price: float | None = None, now: int | None = None) -> dict:
    now = now or int(time.time())
    since = now - 30 * 86400
    rows = conn.execute(
        "SELECT ts, latency_ms, loss_pct, download_mbps, snr, rsrp, verdict, "
        "CAST(strftime('%H', ts, 'unixepoch', 'localtime') AS INTEGER) AS h "
        "FROM lte_measurements WHERE ts>=? AND verdict != 'BEZ SÍTĚ' ORDER BY ts", (since,)).fetchall()
    out: dict = {"samples": len(rows), "starlink": STARLINK, "lte_price": lte_price,
                 "sl_price": sl_price or STARLINK["tariffs"][0][1]}
    if not rows:
        out["verdict"] = None
        return out
    days = max(1.0, (rows[-1]["ts"] - rows[0]["ts"]) / 86400)
    out["days"] = round(days, 1)
    dl = [r["download_mbps"] for r in rows]
    ev = [r["download_mbps"] for r in rows if r["h"] in EVENING]
    loss = [r["loss_pct"] for r in rows if r["loss_pct"] is not None]
    lte = {
        "down": _median(dl), "down_worst": _pct(dl, 0.1), "down_evening": _median(ev),
        "latency": _median([r["latency_ms"] for r in rows]),
        "loss_avg": round(sum(loss) / len(loss), 1) if loss else None,
        "with_loss_pct": round(100 * sum(1 for x in loss if x > 0) / len(loss), 1) if loss else None,
        "snr": _median([r["snr"] for r in rows]), "rsrp": _median([r["rsrp"] for r in rows]),
    }
    # výpadky: po sobě jdoucí měření VÝPADEK (mezera do 3 min) = jeden výpadek; přepočet na 30 dní
    episodes, last, minutes = 0, None, 0.0
    for r in rows:
        if r["verdict"] != "VÝPADEK":
            continue
        if last is None or r["ts"] - last > 180:
            episodes += 1
            minutes += 1
        else:
            minutes += (r["ts"] - last) / 60
        last = r["ts"]
    scale = 30 / days
    lte["outages_month"] = round(episodes * scale)
    lte["outage_min_month"] = round(minutes * scale)
    used = traffic.summary(conn, now)["month"]["household"]     # bez testů rychlosti Hlídače
    lte["gb_month"] = round(used / 1e9 * scale) if used else None
    for gb in (10, 100):
        lte[f"h{gb}"] = hours_for(gb, lte["down"])
        out[f"sl_h{gb}"] = hours_for(gb, STARLINK["typical_down"])
    out["lte"] = lte

    reasons, pro_lte, hints = [], [], []
    if lte["down"] is not None and lte["down"] < 20:
        reasons.append(f"Rychlost {lte['down']:.1f} Mbit/s – stažení 100 GB (hra, záloha) trvá "
                       f"{lte['h100']:.0f} h, na Starlinku asi {out['sl_h100']:.0f} h.")
    elif lte["down"] is not None:
        pro_lte.append(f"Rychlost {lte['down']:.0f} Mbit/s běžnému provozu stačí.")
    if lte["down_evening"] and lte["down"] and lte["down_evening"] < 0.6 * lte["down"]:
        reasons.append(f"Večer (18–24 h) rychlost klesá na {lte['down_evening']:.1f} Mbit/s – přetížený vysílač.")
    if lte["loss_avg"] is not None and lte["loss_avg"] >= 1:
        reasons.append(f"Ztráta paketů {lte['loss_avg']} % (v {lte['with_loss_pct']} % měření) – znát při "
                       "videohovorech a hrách.")
    elif lte["loss_avg"] is not None:
        pro_lte.append(f"Ztráta paketů jen {lte['loss_avg']} %.")
    if lte["outage_min_month"] > 60:
        reasons.append(f"Výpadky asi {lte['outage_min_month']} min měsíčně ({lte['outages_month']}×).")
    else:
        pro_lte.append(f"Výpadky jen asi {lte['outage_min_month']} min měsíčně ({lte['outages_month']}×).")
    if lte["latency"] is not None and lte["latency"] <= 60:
        pro_lte.append(f"Odezva {lte['latency']:.0f} ms je srovnatelná se Starlinkem (~{STARLINK['typical_ping']} ms).")
    if (lte["snr"] is not None and lte["snr"] < 5) or (lte["rsrp"] is not None and lte["rsrp"] < -100):
        hints.append("Signál LTE je slabý – levnější první krok je vnější anténa nebo lepší místo pro router; "
                     "Hlídač pak ukáže, jestli se rychlost zlepšila.")
    if lte_price is not None:
        diff = out["sl_price"] - lte_price
        (reasons if diff <= 0 else pro_lte).append(
            f"Starlink {'ušetří' if diff <= 0 else 'stojí navíc'} {abs(diff):.0f} Kč měsíčně "
            f"({abs(diff) * 12:.0f} Kč ročně).")
    out.update(reasons=reasons, pro_lte=pro_lte, hints=hints)
    out["verdict"] = ("starlink" if len(reasons) >= 2 else "zalezi" if len(reasons) == 1 else "lte")
    out["preliminary"] = days < MIN_DAYS
    return out
