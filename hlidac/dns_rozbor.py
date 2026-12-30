"""Proč je DNS pomalé: rozbor odezvy DNS za 24 hodin (stránka Stav, A6).

Co měří ``dns_queries.latency_ms`` (zapisuje ``dns_sensor.py``, tady se jen čte):
  - dobu od přeposlání dotazu upstreamu (router 192.168.1.1 → DNS operátora přes LTE) po jeho odpověď,
    tedy hlavně cestu přes router a LTE; Hlídač nemá vlastní cache,
  - u SERVFAIL po vypršení času je to celé čekání (``dns.timeout`` na každý upstream, výchozí 3 s),
  - zablokované dotazy (rcode ``BLOCKED``) vyřizuje Hlídač sám a dobu nemají (NULL).
Chybí v ní jen práce Hlídače před přeposláním (rozhodnutí o blokování) a po něm.

Počítá se v hodinové údržbě (``health.hourly``), výsledek se ukládá do settings (``dns_rozbor``).
Levně i na Raspberry Pi 3B+: tři průchody 24 h přes index ``ix_q_ts`` s GROUP BY do košů po 10 ms
(z desítek tisíc dotazů zbudou řádky „doména/zařízení/hodina × kód × koš“), percentily se dopočítají z histogramů.
"""
from __future__ import annotations

import logging
from collections import defaultdict

log = logging.getLogger(__name__)

BUCKET_MS = 10                    # přesnost percentilů
CAP_MS = 30_000
MIN_DOMAIN_QUERIES = 5
TOP_DOMAINS = 10
TOP_SUFFIXES = 8
TOP_CLIENTS = 5
LOCAL_SUFFIXES = {"loc", "local", "lan", "home", "internal", "localdomain", "intranet", "corp", "arpa"}
GROUPS = ("NOERROR", "NXDOMAIN", "SERVFAIL", "timeout", "jiné")
GROUP_LABELS = {"NOERROR": "odpověď (NOERROR)", "NXDOMAIN": "neexistuje (NXDOMAIN)",
                "SERVFAIL": "chyba (SERVFAIL)", "timeout": "bez odpovědi (timeout)", "jiné": "jiné kódy",
                "BLOCKED": "zablokované (vyřizuje Hlídač)"}
SLOW_MS = 300                     # stejné číslo jako upozornění na stránce Stav (sysinfo.DNS_SLOW_P95_MS)


def _bucket_sql() -> str:
    return f"(MIN(q.latency_ms, {CAP_MS}) / {BUCKET_MS}) * {BUCKET_MS}"


def _group(rcode: str | None, lat: int, timeout_ms: int) -> str:
    if rcode == "SERVFAIL" and lat >= timeout_ms:
        return "timeout"
    return rcode if rcode in ("NOERROR", "NXDOMAIN", "SERVFAIL") else "jiné"


class Hist:
    """Histogram odezvy {ms koše: počet} s percentily."""
    __slots__ = ("h", "n")

    def __init__(self):
        self.h: dict[int, int] = defaultdict(int)
        self.n = 0

    def add(self, v: int, c: int) -> None:
        self.h[v] += c
        self.n += c

    def pct(self, p: float) -> int | None:
        if not self.n:
            return None
        off, acc = min(self.n - 1, int(self.n * p)), 0
        for v in sorted(self.h):
            acc += self.h[v]
            if acc > off:
                return v
        return None

    def summary(self) -> dict:
        return {"count": self.n, "p50": self.pct(0.5), "p95": self.pct(0.95), "p99": self.pct(0.99)}


def suffix(name: str) -> str:
    name = (name or "").rstrip(".").lower()
    return name.rsplit(".", 1)[-1] if "." in name else (name or "?")


def analyze(conn, since: int, timeout_s: float = 3.0, upstream_ms: int | None = None,
            upstream_src: str | None = None) -> dict:
    """Rozbor dotazů od ``since``. ``upstream_ms`` = medián přímého dotazu na router (bez Hlídače)."""
    timeout_ms = int(timeout_s * 1000 * 0.9)
    b = _bucket_sql()
    groups = {g: Hist() for g in GROUPS}
    answered = Hist()
    per_dom: dict[str, Hist] = defaultdict(Hist)
    dom_fail: dict[str, int] = defaultdict(int)
    suf: dict[str, Hist] = defaultdict(Hist)
    suf_all: dict[str, int] = defaultdict(int)
    suf_fail: dict[str, int] = defaultdict(int)
    qt: dict[str, Hist] = defaultdict(Hist)                       # podle typu dotazu (A, AAAA, HTTPS…)
    qt_fail: dict[str, int] = defaultdict(int)
    dom_fail_qt: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    blocked = 0
    for name, qtype, rcode, lat, c in conn.execute(
            f"SELECT d.name, q.qtype, q.rcode, {b} AS b, COUNT(*) FROM dns_queries q JOIN domains d ON d.id = q.domain_id "
            f"WHERE q.ts >= ? GROUP BY q.domain_id, q.qtype, q.rcode, b", (since,)):
        qtype = qtype or "?"
        s = suffix(name)
        suf_all[s] += c
        if lat is None:
            if rcode == "BLOCKED":
                blocked += c
            continue
        g = _group(rcode, lat, timeout_ms)
        groups[g].add(lat, c)
        per_dom[name].add(lat, c)
        suf[s].add(lat, c)
        qt[qtype].add(lat, c)
        if g in ("SERVFAIL", "timeout"):
            dom_fail[name] += c
            suf_fail[s] += c
            qt_fail[qtype] += c
            dom_fail_qt[name][qtype] += c
        else:
            answered.add(lat, c)
    measured = sum(h.n for h in groups.values())
    total = measured + blocked

    doms = [{"name": n, **h.summary(), "fail": dom_fail.get(n, 0), "fail_types": _types(dom_fail_qt.get(n))}
            for n, h in per_dom.items() if h.n >= MIN_DOMAIN_QUERIES]
    doms.sort(key=lambda d: (d["p95"] or 0, d["count"]), reverse=True)
    sufs = [{"suffix": s, "count": suf_all[s], **h.summary(), "fail": suf_fail.get(s, 0),
             "local": s in LOCAL_SUFFIXES} for s, h in suf.items()]
    # nahoru přípony, které nejvíc přispívají k pomalým dotazům: počet × p95, interní vždy
    sufs.sort(key=lambda x: (x["local"] and (x["p95"] or 0) >= SLOW_MS, (x["p95"] or 0) * x["count"]),
              reverse=True)

    clients: dict[str, Hist] = defaultdict(Hist)
    cl_fail: dict[str, int] = defaultdict(int)
    for ip, rcode, lat, c in conn.execute(
            f"SELECT q.client_ip, q.rcode, {b} AS b, COUNT(*) FROM dns_queries q "
            f"WHERE q.ts >= ? AND q.latency_ms IS NOT NULL GROUP BY q.client_ip, q.rcode, b", (since,)):
        clients[ip].add(lat, c)
        if _group(rcode, lat, timeout_ms) in ("SERVFAIL", "timeout"):
            cl_fail[ip] += c
    cls = sorted(({"ip": ip, **h.summary(), "fail": cl_fail.get(ip, 0)} for ip, h in clients.items()),
                 key=lambda x: x["count"], reverse=True)[:TOP_CLIENTS]

    hours: dict[int, Hist] = defaultdict(Hist)
    hr_to: dict[int, int] = defaultdict(int)
    for hour, rcode, lat, c in conn.execute(
            f"SELECT q.ts / 3600 AS h, q.rcode, {b} AS b, COUNT(*) FROM dns_queries q "
            f"WHERE q.ts >= ? AND q.latency_ms IS NOT NULL GROUP BY h, q.rcode, b", (since,)):
        hours[hour].add(lat, c)
        if _group(rcode, lat, timeout_ms) == "timeout":
            hr_to[hour] += c

    out = {
        "since": since, "timeout_ms": int(timeout_s * 1000), "total": total, "measured": measured,
        "blocked": blocked,
        "groups": {g: groups[g].summary() for g in GROUPS if groups[g].n},
        "all": _merge(groups).summary(),
        "answered": answered.summary(),
        "timeout_pct": _pct(groups["timeout"].n, measured),
        "error_pct": _pct(groups["SERVFAIL"].n + groups["timeout"].n, measured),
        "domains": doms[:TOP_DOMAINS],
        "suffixes": sufs[:TOP_SUFFIXES],
        "clients": cls,
        "hours": [{"ts": h * 3600, **hours[h].summary(), "timeouts": hr_to.get(h, 0),
                   "timeout_pct": _pct(hr_to.get(h, 0), hours[h].n)} for h in sorted(hours)],
        "qtypes": sorted(({"qtype": t, **h.summary(), "fail": qt_fail.get(t, 0)} for t, h in qt.items()),
                         key=lambda x: (x["fail"], x["count"]), reverse=True),
        "upstream_ms": upstream_ms, "upstream_src": upstream_src,
    }
    out["verdict"] = verdict(out)
    return out


def _types(d: dict | None) -> str:
    """„HTTPS 140, AAAA 8“ – u kterých typů dotazu doména selhala."""
    return ", ".join(f"{t} {n}" for t, n in sorted((d or {}).items(), key=lambda x: -x[1]))


def _merge(groups: dict) -> Hist:
    m = Hist()
    for h in groups.values():
        for v, c in h.h.items():
            m.add(v, c)
    return m


def _pct(a: int, n: int) -> float | None:
    return round(a * 100 / n, 1) if n else None


def verdict(r: dict) -> list[dict]:
    """Věty vyhodnocení: {"jiste": bool, "text": ...}. Jisté = přímo z čísel; podezření = výklad."""
    out: list[dict] = []
    allp = r.get("all") or {}
    if not r.get("measured"):
        return [{"jiste": True, "text": "Za posledních 24 hodin nejsou žádné přeposlané dotazy."}]
    if (allp.get("p95") or 0) <= SLOW_MS:
        out.append({"jiste": True, "text": f"DNS je rychlé: 95 % dotazů do {allp.get('p95')} ms."})
    to = r["groups"].get("timeout") or {}
    if to.get("count"):
        share = r.get("timeout_pct") or 0
        tail = " – to samo táhne 95. percentil k sekundám" if share >= 5 else ""
        out.append({"jiste": True, "text": f"{share} % dotazů ({to['count']}) skončilo bez odpovědi routeru "
                                            f"do {r['timeout_ms'] // 1000} s (Hlídač pak vrací SERVFAIL){tail}."})
    fails = sum(x["fail"] for x in r.get("qtypes") or [])
    worst = (r.get("qtypes") or [None])[0]
    if worst and fails >= 5 and worst["fail"] * 2 >= fails:
        out.append({"jiste": True, "text": f"Většina chyb a výpadků ({worst['fail']} z {fails}) je u dotazů typu "
                                            f"{worst['qtype']} ({worst['fail']} z {worst['count']} těchto dotazů)."})
        out.append({"jiste": False, "text": f"Podezření: router dotazy typu {worst['qtype']} nevyřizuje spolehlivě – "
                                             "nejde o pomalé LTE obecně, ale o tenhle jeden druh dotazu."})
    loc = [s for s in r.get("suffixes") or [] if s["local"] and ((s["p95"] or 0) >= SLOW_MS or s["fail"])]
    for s in loc[:2]:
        out.append({"jiste": True, "text": f"Interní jména .{s['suffix']}: {s['count']} dotazů, 95 % do {s['p95']} ms, "
                                            f"{s['fail']} bez odpovědi nebo s chybou."})
        out.append({"jiste": False, "text": f"Podezření: router neumí .{s['suffix']} vyřídit sám a posílá je přes LTE "
                                             "do internetu, kde neexistují. Pomohlo by je v Hlídači zablokovat nebo "
                                             "zařízení, které se na ně ptá, přenastavit."})
    ok = r["groups"].get("NOERROR") or {}
    up = r.get("upstream_ms")
    if ok.get("count"):
        if (ok.get("p50") or 0) <= 50 and (ok.get("p95") or 0) > SLOW_MS:
            out.append({"jiste": True, "text": f"Většina odpovědí je rychlá (medián {ok['p50']} ms), pomalý je jen "
                                                f"konec (95 % do {ok['p95']} ms)."})
            out.append({"jiste": False, "text": "Podezření: pomalé jsou dotazy, které router nemá v paměti a ptá "
                                                 "se na ně přes LTE."})
        if up is not None:
            # Porovnává se medián s mediánem (přímé měření routeru je typický dotaz, ne pomalý konec).
            # Měřená doba je jen čekání na odpověď routeru – práce Hlídače v ní není, takže rozdíl
            # proti přímému dotazu dělá router nebo LTE (dotazy, které router nemá v paměti).
            typ = (f"Typický dotaz přes Hlídač trvá {ok['p50']} ms, přímý dotaz na router bez Hlídače "
                   f"{up} ms ({r.get('upstream_src')}).")
            if (ok.get("p50") or 0) <= up + 50:
                out.append({"jiste": True, "text": f"{typ} Měřená doba je jen čekání na router, práce Hlídače "
                                                    "v ní není – Hlídač sám nezdržuje."})
            else:
                out.append({"jiste": True, "text": f"{typ} Měřená doba je jen čekání na router, takže rozdíl "
                                                    "dělá router nebo LTE, ne Hlídač."})
        elif (ok.get("p95") or 0) > SLOW_MS:
            out.append({"jiste": False, "text": "Jestli zdržuje Hlídač, nebo LTE, nejde potvrdit: chybí přímé měření "
                                                 "odezvy routeru (zapni měření LTE)."})
    top = (r.get("clients") or [None])[0]
    if top and r["measured"] and top["count"] / r["measured"] >= 0.5 and (top["p95"] or 0) > SLOW_MS:
        out.append({"jiste": True, "text": f"Polovinu a víc dotazů posílá jedno zařízení ({top['ip']}), 95 % jeho "
                                            f"dotazů do {top['p95']} ms."})
    if r.get("blocked"):
        out.append({"jiste": True, "text": f"Zablokované dotazy ({r['blocked']}) vyřizuje Hlídač sám bez čekání "
                                            "na router; jejich dobu neměří."})
    return out
