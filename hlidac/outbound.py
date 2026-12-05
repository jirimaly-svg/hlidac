"""Neobvyklý tok dat ven: zařízení najednou odesílá mnohem víc než kdy dřív.

Router (Archer MR600) hlásí u každého zařízení počítadla `totalBytesRx` / `totalBytesTx`, ale
z dokumentace není jisté, z čí strany se směr počítá (Rx routeru = odesílání zařízení?).
Proto se směr **ověří sám** z vlastního testu rychlosti Hlídače: test stáhne známé množství dat
do tohoto počítače, takže u jeho MAC adresy v příštím přírůstku jedno počítadlo naroste
zhruba o velikost testu a druhé skoro vůbec. Po dvou shodných pozorováních (a žádném
opačném) se směr uloží do nastavení `traffic_download_field` ("rx" nebo "tx").

Dokud směr ověřený není, upozornění na odesílání se nevytváří - radši nic než falešný poplach
o stahování filmu.

Vyhodnocení jednou za hodinu (za poslední celou hodinu):
  - známé zařízení s historií aspoň MIN_HISTORY_DAYS: odesláno víc než UPLOAD_FACTOR × nejvíc
    za hodinu v posledních BASELINE_DAYS dnech a zároveň aspoň UPLOAD_MIN_BYTES,
  - neznámé (neschválené) zařízení: odesláno aspoň UNKNOWN_MIN_BYTES - cizí zařízení v síti,
    které posílá data ven, je přesně to, co má Hlídač hlásit hned.
K upozornění se přidá, na které domény se zařízení v té hodině ptalo nejvíc (hour_context).
Jedno upozornění na zařízení za DEDUP_HOURS hodin.
"""
from __future__ import annotations

import json
import logging
import time

from .db import now
from .wifi import norm_mac

log = logging.getLogger(__name__)

SETTING_FIELD = "traffic_download_field"     # "rx" | "tx" | "" (neověřeno)
SETTING_VOTES = "traffic_direction_votes"    # posledních pár pozorování, JSON ["rx", "tx", ...]
SETTING_CHECKED = "outbound_checked_hour"    # poslední vyhodnocená hodina (začátek, unix)

VOTES_NEEDED = 2
VOTES_KEEP = 5
CAL_MAIN = 0.7          # stažené počítadlo naroste aspoň o 70 % velikosti testu
CAL_OTHER = 0.35        # druhé nanejvýš o 35 % (potvrzení TCP jsou jednotky procent)

BASELINE_DAYS = 28
MIN_HISTORY_DAYS = 14
UPLOAD_FACTOR = 3
UPLOAD_MIN_BYTES = 300_000_000      # 300 MB za hodinu - pod tím nemá smysl budit
UNKNOWN_MIN_BYTES = 100_000_000     # neznámé zařízení: 100 MB za hodinu ven
DEDUP_HOURS = 20
TOP_DOMAINS = 3                     # kolik domén z té hodiny přidat k upozornění
MAX_SPAN = 2 * 3600                 # přírůstek za delší dobu (Hlídač neběžel) se do hodin nepočítá


def _get(conn, key: str) -> str:
    r = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return (r[0] if r else "") or ""


def _set(conn, key: str, value: str) -> None:
    conn.execute("INSERT INTO settings(key, value) VALUES(?, ?) "
                 "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))


def download_field(conn) -> str | None:
    """Které počítadlo routeru je stahování do zařízení: "rx", "tx", nebo None (zatím neověřeno)."""
    v = _get(conn, SETTING_FIELD)
    return v if v in ("rx", "tx") else None


def upload_field(conn) -> str | None:
    d = download_field(conn)
    return {"rx": "tx", "tx": "rx"}.get(d) if d else None


# ---------------------------------------------------------------- ověření směru

def calibrate(conn, ts: int, own_mac: str | None, test_bytes: int) -> str | None:
    """Volá se po uložení přírůstků zařízení v měření, do kterého spadá vlastní test rychlosti
    (`test_bytes` stažených do tohoto počítače). Vrací nově ověřený směr, jinak None."""
    if not own_mac or test_bytes <= 0:
        return None
    row = conn.execute("SELECT rx_bytes, tx_bytes FROM device_traffic WHERE ts=? AND mac=?",
                       (ts, norm_mac(own_mac))).fetchone()
    if not row:
        return None          # tento počítač router v tabulce provozu nemá (třeba kabel bez statistik)
    rx, tx = row["rx_bytes"], row["tx_bytes"]
    vote = None
    if rx >= CAL_MAIN * test_bytes and tx <= CAL_OTHER * rx:
        vote = "rx"
    elif tx >= CAL_MAIN * test_bytes and rx <= CAL_OTHER * tx:
        vote = "tx"
    if vote is None:
        return None          # v tu chvíli šlo přes počítač i něco jiného - nerozhodne
    try:
        votes = [v for v in json.loads(_get(conn, SETTING_VOTES) or "[]") if v in ("rx", "tx")]
    except ValueError:
        votes = []
    votes = (votes + [vote])[-VOTES_KEEP:]
    _set(conn, SETTING_VOTES, json.dumps(votes))
    old = download_field(conn)
    decided = votes[0] if len(votes) >= VOTES_NEEDED and len(set(votes)) == 1 else None
    if decided and decided != old:
        _set(conn, SETTING_FIELD, decided)
        log.info("Směr provozu v routeru ověřen: stahování = %s", decided)
        return decided
    if not decided and old and vote != old:
        # opačné pozorování: dokud se to znovu neustálí, směr nebrat jako jistý
        _set(conn, SETTING_FIELD, "")
        log.warning("Směr provozu v routeru se rozchází s dřívějším ověřením - čekám na další testy")
    return None


# ---------------------------------------------------------------- vyhodnocení

def _hourly_upload(conn, col: str, device_id: int, start: int, end: int) -> dict[int, int]:
    return {r[0]: r[1] for r in conn.execute(
        f"SELECT ((ts - 1) / 3600) * 3600 AS h, SUM({col}) FROM device_traffic "   # noqa: S608 - col je rx/tx
        "WHERE device_id=? AND ts>? AND ts<=? AND span<=? GROUP BY h", (device_id, start, end, MAX_SPAN))}


def hour_context(conn, device_id: int, hour: int, limit: int = TOP_DOMAINS) -> dict:
    """Na které domény (eTLD+1 a kategorie) se zařízení ptalo v hodině [hour, hour+3600) nejvíc.
    Jen čte z dns_queries. `dns` je False, když z té hodiny nejsou žádné dotazy zařízení
    (nepoužívá Hlídač jako DNS, má vlastní DNS / VPN, nebo už jsou dotazy smazané)."""
    rows = conn.execute(
        "SELECT m.etld1, m.category, COUNT(*) AS n FROM dns_queries q JOIN domains m ON m.id = q.domain_id "
        "WHERE q.device_id=? AND q.ts>=? AND q.ts<? GROUP BY m.etld1, m.category",
        (device_id, hour, hour + 3600)).fetchall()
    total = sum(r["n"] for r in rows)
    best: dict[str, dict] = {}
    for r in rows:              # jedna doména může mít víc kategorií (ads.x.com / x.com) - vyhraje ta častější
        cur = best.setdefault(r["etld1"], {"domain": r["etld1"], "category": r["category"], "queries": 0, "_max": 0})
        cur["queries"] += r["n"]
        if r["n"] > cur["_max"]:
            cur["_max"], cur["category"] = r["n"], r["category"]
    top = sorted(best.values(), key=lambda t: (-t["queries"], t["domain"]))[:limit]
    return {"dns": total > 0, "dns_queries": total,
            "top": [{k: v for k, v in t.items() if k != "_max"} for t in top]}


def check(conn, ts: int | None = None) -> int:
    """Vyhodnotí poslední celou hodinu (jen jednou). Vrací počet vytvořených upozornění."""
    from .store import add_alert, device_label
    from .traffic import fmt_bytes
    ts = ts or now()
    hour = (ts // 3600) * 3600 - 3600               # začátek poslední celé hodiny
    if _get(conn, SETTING_CHECKED) == str(hour):
        return 0
    _set(conn, SETTING_CHECKED, str(hour))
    col = {"rx": "rx_bytes", "tx": "tx_bytes"}.get(upload_field(conn) or "")
    if not col:
        return 0
    created = 0
    # přírůstek s časem ts patří k období před ts -> hodina [hour, hour+3600) = ts v (hour, hour+3600]
    rows = conn.execute(
        f"SELECT t.device_id, SUM(t.{col}) AS up FROM device_traffic t "        # noqa: S608
        "JOIN devices d ON d.id = t.device_id "
        "WHERE t.ts>? AND t.ts<=? AND t.span<=? AND d.is_self=0 GROUP BY t.device_id",
        (hour, hour + 3600, MAX_SPAN)).fetchall()
    for r in rows:
        up = r["up"] or 0
        if up < UNKNOWN_MIN_BYTES:
            continue
        dev = conn.execute("SELECT * FROM devices WHERE id=?", (r["device_id"],)).fetchone()
        if conn.execute("SELECT 1 FROM alerts WHERE type='upload' AND device_id=? AND ts>=? LIMIT 1",
                        (dev["id"], ts - DEDUP_HOURS * 3600)).fetchone():
            continue
        span = f"{time.strftime('%H:%M', time.localtime(hour))}–{time.strftime('%H:%M', time.localtime(hour + 3600))}"
        detail = {"bytes": up, "hour": hour} | hour_context(conn, dev["id"], hour)
        if not dev["known"]:
            add_alert(conn, "upload", "high",
                      f"Neznámé zařízení odeslalo ven {fmt_bytes(up)} ({span})",
                      device_id=dev["id"], detail=detail | {"unknown": True}, ts=ts)
            created += 1
            continue
        first = conn.execute("SELECT MIN(ts) FROM device_traffic WHERE device_id=?", (dev["id"],)).fetchone()[0]
        if not first or first > hour - MIN_HISTORY_DAYS * 86400 or up < UPLOAD_MIN_BYTES:
            continue
        base = _hourly_upload(conn, col, dev["id"], hour - BASELINE_DAYS * 86400, hour)
        usual = max(base.values(), default=0)
        if up <= UPLOAD_FACTOR * usual:
            continue
        add_alert(conn, "upload", "warn",
                  f"Neobvykle mnoho odeslaných dat: {fmt_bytes(up)} za hodinu ({span}), "
                  f"dřív nejvýš {fmt_bytes(usual)}",
                  device_id=dev["id"], detail=detail | {"usual_max": usual, "who": device_label(dev)}, ts=ts)
        created += 1
    return created
