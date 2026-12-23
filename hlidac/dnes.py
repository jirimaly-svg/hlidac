"""„Dnes doma“ na hlavní stránce (rada 23. 12. 2026): krátké řádky o tom, co je dnes venku a na zahradě.

Jen čtení dat, která Hlídač už má (meteostanice, předpověď, kalendář plodin). Každý řádek smí chybět;
chyba jedné části nezastaví ostatní ani hlavní stránku. Nic se tu neukládá.
"""
from __future__ import annotations

import json
import logging
import time
from datetime import datetime

log = logging.getLogger(__name__)

MAX_PLODIN = 4


def _settings(db, *keys) -> dict:
    """Několik nastavení jedním dotazem (hlavní stránka hlídá počet dotazů do databáze)."""
    with db.session() as conn:
        return dict(conn.execute(f"SELECT key, value FROM settings WHERE key IN ({','.join('?' * len(keys))})", keys).fetchall())


def _json(text):
    try:
        v = json.loads(text or "null")
    except ValueError:
        return None
    return v if isinstance(v, dict) else None


def _outside(db, now: float, st: dict) -> dict | None:
    from . import ecowitt
    last = _json(st.get("ecowitt_last")) or {}
    if now - last.get("ts", 0) <= ecowitt.STALE and last.get("temp_c") is not None:
        return {"icon": "weather", "label": "Venku teď", "text": f"{last['temp_c']:.1f} °C"
                + (f", vlhkost {last['humidity']:.0f} %" if last.get("humidity") is not None else ""),
                "href": "/pocasi", "tone": "warn" if last["temp_c"] <= 1 else "ok"}
    from . import weather
    cur = _json(st.get("weather_current"))
    if cur:
        cur["desc"] = weather.describe(cur.get("weather_code"))
    if cur and cur.get("temp_c") is not None:
        return {"icon": "weather", "label": "Venku teď", "text": f"{cur['temp_c']:.1f} °C, {cur.get('desc') or ''}".strip(", "),
                "href": "/pocasi", "tone": "ok"}
    return None


def _night(db, now: float, st: dict) -> dict | None:
    from . import frost
    fm = frost.forecast_min(db, now)
    if fm is None:
        return None
    t = fm[0]
    if t <= 0:
        return {"icon": "weather", "label": "V noci", "text": f"mráz, předpověď {t:.0f} °C – zakryj citlivé sazenice",
                "href": "/pocasi", "tone": "bad"}
    if t <= frost.FORECAST_LIMIT:
        return {"icon": "weather", "label": "V noci", "text": f"přízemní mrazík možný, předpověď {t:.0f} °C",
                "href": "/pocasi", "tone": "warn"}
    return {"icon": "weather", "label": "V noci", "text": f"nejnižší předpověď {t:.0f} °C", "href": "/pocasi", "tone": "ok"}


def _garden(db, now: float, st: dict) -> list[dict]:
    if st.get("garden_enabled") != "1":
        return []
    from . import garden
    ev = garden.evaluate(db, now)
    out = []
    ready = [c["name"] for c in ev.get("crops", []) if c.get("ok")]
    if ready:
        more = f" a další ({len(ready) - MAX_PLODIN})" if len(ready) > MAX_PLODIN else ""
        out.append({"icon": "weather", "label": "Zahrada", "text": "lze sázet: " + ", ".join(ready[:MAX_PLODIN]) + more,
                    "href": "/pocasi#zahrada", "tone": "ok"})
    today = datetime.fromtimestamp(now).strftime("%Y-%m-%d")
    for w in ev.get("windows", []):
        if w["day"] >= today:
            out.append({"icon": "weather", "label": "Včely", "text": f"{w['weekday']} {w['from_h']}–{w['to_h']} h: vhodné na prohlídku",
                        "href": "/pocasi#zahrada", "tone": "ok"})
            break
    return out


def build(db, now: float | None = None) -> list[dict]:
    now = now or time.time()
    lines: list[dict] = []
    st = _settings(db, "ecowitt_last", "weather_current", "garden_enabled")
    for part in (_outside, _night):
        try:
            r = part(db, now, st)
            if r:
                lines.append(r)
        except Exception:
            log.exception("Dnes doma: %s selhalo", part.__name__)
    try:
        lines += _garden(db, now, st)
    except Exception:
        log.exception("Dnes doma: zahrada selhala")
    return lines
