"""Mobilní buňka LTE: z bloku LTE_NET_STATUS routeru vybere pásmo, kanál, PCI, Cell ID…, pozná přepnutí
mezi buňkami (tabulka lte_cells) a možné přepnutí podle skoku RSRP.

Čistá logika bez přihlašování k routeru a bez hesel: read_cell dostane už přihlášeného klienta.
Oddělené z lte.py; lte.py tato jména dál re-exportuje (lte.cell_summary, lte.record_cell…)."""
from __future__ import annotations

import json
import re

# Knihovna routeru čte z LTE_NET_STATUS jen signál. Celý blok může obsahovat i pásmo, kanál, PCI
# nebo Cell ID – názvy se liší podle firmwaru (rfInfoBand, rfInfoPci, rfInfoCellId…). Porovnává se
# celý název bez předpony, ne jeho část (jinak by „tac“ chytilo i „attachStatus“).
CELL_PREFIX = re.compile(r"^(rfinfo|lte|serving|cur)_?", re.I)
CELL_ID_NAMES = {"band", "channel", "earfcn", "dlearfcn", "arfcn", "pci", "physcellid", "cellid",
                 "enbid", "eci", "tac"}
CELL_EXTRA_NAMES = {"bandwidth", "dlbandwidth", "ulbandwidth", "rat"}
CELL_STRONG = {"pci", "physcellid", "cellid", "enbid", "eci", "tac"}  # rozliší buňky na stejném kmitočtu
CELL_EMPTY = {"", "0", "-1", "n/a", "na", "65535", "4294967295", "fffffff", "ffffffff"}
CELL_RETRY = 24 * 3600   # router bez údajů o buňce se zkusí znovu jednou denně
CELL_ERRORS = 5          # tolik chyb čtení v řadě, než se čtení buňky odloží na den
CELL_GAP = 600           # delší mezera v měření = nový řádek (aby „od–do“ nepřekrylo dobu bez dat)


def _cell_name(k: str) -> str:
    return CELL_PREFIX.sub("", k).replace("_", "").lower()


def cell_fields(values) -> tuple[dict, list[str]]:
    """Z celého bloku LTE_NET_STATUS vybere údaje o buňce. Vrací (údaje, názvy všech polí).
    Hodnoty ostatních polí (SIM, SMS, čísla…) se nikdy nevracejí – jen jejich názvy."""
    if isinstance(values, list):
        values = next((v for v in values if isinstance(v, dict)), {})
    info: dict = {}
    names: list[str] = []
    for k, v in (values if isinstance(values, dict) else {}).items():
        if not isinstance(k, str) or isinstance(v, (dict, list)):
            continue
        names.append(k[:40])
        n = _cell_name(k)
        if n in CELL_ID_NAMES or n in CELL_EXTRA_NAMES:
            val = str(v).strip()
            if val.lower() not in CELL_EMPTY:
                info[k] = val[:40]
    return info, sorted(names)


def cell_id_fields(info: dict) -> list[str]:
    return sorted(k for k in info if _cell_name(k) in CELL_ID_NAMES)


def cell_key(info: dict) -> str:
    """Identita buňky: jen pole, která se při přepnutí mění (ne šířka pásma)."""
    return "|".join(f"{k}={info[k]}" for k in cell_id_fields(info))


def cell_strong(fields: list[str]) -> bool:
    """Pozná router i přepnutí mezi buňkami na stejném kmitočtu (má PCI, Cell ID apod.)?"""
    return any(_cell_name(f) in CELL_STRONG for f in fields)


# EARFCN (číslo kanálu) -> pásmo a kmitočet podle 3GPP TS 36.101: (pásmo, první EARFCN, poslední, F_DL_low MHz).
# Jen pásma používaná v Evropě; jiný kanál se ukáže jako číslo.
EARFCN_BANDS = [(1, 0, 599, 2110.0), (3, 1200, 1949, 1805.0), (7, 2750, 3449, 2620.0), (8, 3450, 3799, 925.0),
                (20, 6150, 6449, 791.0), (28, 9210, 9659, 758.0), (32, 9920, 10359, 1452.0),
                (38, 37750, 38249, 2570.0), (40, 38650, 39649, 2300.0)]
RSRP_JUMP_DB = 6       # skok mediánu RSRP, který může znamenat přepnutí na jiný vysílač
RSRP_JUMP_WINDOW = 3   # kolik měření před a po skoku se porovnává (jedno ujeté měření skok neudělá)


def earfcn_info(earfcn) -> dict | None:
    """{'band': 20, 'mhz': 816.0} pro známý kanál, jinak None."""
    try:
        n = int(str(earfcn).strip())
    except ValueError:
        return None
    for band, lo, hi, f_low in EARFCN_BANDS:
        if lo <= n <= hi:
            return {"band": band, "mhz": round(f_low + 0.1 * (n - lo), 1)}
    return None


def cell_summary(info: dict) -> str:
    """Čitelný popis buňky: 'pásmo 20 · 816 MHz (kanál 6400) · PCI 211'. Pásmo se bere z kanálu,
    protože pole Band u routerů TP-Link obsahuje interní kód modemu (145 = pásmo 20), ne číslo pásma."""
    by = {_cell_name(k): v for k, v in (info or {}).items()}
    parts = []
    ch = by.get("channel") or by.get("earfcn") or by.get("dlearfcn") or by.get("arfcn")
    e = earfcn_info(ch) if ch else None
    if e:
        parts.append(f"pásmo {e['band']} · {e['mhz']:g} MHz (kanál {ch})")
    elif ch:
        parts.append(f"kanál {ch}")
    elif by.get("band"):
        parts.append(f"pásmo (kód routeru {by['band']})")
    for name, label in (("pci", "PCI"), ("physcellid", "PCI"), ("cellid", "Cell ID"), ("eci", "Cell ID"),
                        ("enbid", "eNB"), ("tac", "TAC")):
        if by.get(name):
            parts.append(f"{label} {by[name]}")
    for name in ("bandwidth", "dlbandwidth"):
        if by.get(name):
            parts.append(f"šířka {by[name]}")
            break
    return " · ".join(parts)


def rsrp_jumps(rows) -> list[dict]:
    """Možná přepnutí podle skoku síly signálu. rows = [(ts, rsrp)] vzestupně podle času.
    Skok = medián RSRP_JUMP_WINDOW měření po se liší od mediánu stejného počtu před o ≥ RSRP_JUMP_DB
    a mezi nimi není mezera v měření. Jen nepřímá stopa – proto „možné“."""
    import statistics
    pts = [(int(t), float(r)) for t, r in rows if r is not None]
    w, out, i = RSRP_JUMP_WINDOW, [], RSRP_JUMP_WINDOW
    while i <= len(pts) - w:
        before, after = pts[i - w:i], pts[i:i + w]
        if after[0][0] - before[-1][0] <= CELL_GAP and after[-1][0] - before[0][0] <= CELL_GAP * 3:
            b = statistics.median(r for _, r in before)
            a = statistics.median(r for _, r in after)
            if abs(a - b) >= RSRP_JUMP_DB:
                out.append({"ts": after[0][0], "before": b, "after": a})
                i += w          # jeden skok = jedno hlášení
                continue
        i += 1
    return out


def read_cell(client) -> dict:
    """Celý blok LTE_NET_STATUS v rámci už přihlášeného klienta (žádné další přihlášení)."""
    act = client.ActItem
    _, values = client.req_act([act(act.GET, "LTE_NET_STATUS", "2,1,0,0,0,0")])
    info, names = cell_fields(values)
    return {"info": info, "key": cell_key(info), "fields": names}


def record_cell(conn, ts: int, cell: dict, expected: list[str] | None = None) -> bool:
    """Uloží buňku; nový řádek jen při změně (nebo po mezeře v měření). Vrací True při přepnutí.
    Když chybí pole identity, které router dřív vydával, nezapíše nic (neúplné čtení není přepnutí)."""
    if not cell.get("key"):
        return False
    if expected and set(expected) - set(cell_id_fields(cell.get("info") or {})):
        return False
    last = conn.execute("SELECT id, key, last_ts FROM lte_cells ORDER BY id DESC LIMIT 1").fetchone()
    if last and last["key"] == cell["key"] and ts - last["last_ts"] <= CELL_GAP:
        conn.execute("UPDATE lte_cells SET last_ts=? WHERE id=?", (ts, last["id"]))
        return False
    conn.execute("INSERT INTO lte_cells(first_ts, last_ts, key, info) VALUES(?,?,?,?)",
                 (ts, ts, cell["key"], json.dumps(cell["info"], ensure_ascii=False)))
    return last is not None and last["key"] != cell["key"]
