"""Varování před mrazem (od 1.43.0, návrh rady 23. 12. 2026).

Dvě cesty, obě jen když má uživatel zapnuté upozornění na zahradu (``garden_enabled`` = "1") a jen v období
března až listopadu:

1. **Z předpovědi** (odpoledne a večer): nejnižší předpovídaná teplota nejbližší noci (22:00–08:00) je
   nejvýš ``FORECAST_LIMIT`` (2 °C – předpověď platí pro 2 m a přízemní mráz bývá o 2–3 °C nižší).
   Jednou za noc; znovu jen když se předpověď zhorší aspoň o ``WORSE`` stupně.
2. **Ze stanice** (v noci): venkovní teplota z vlastní meteostanice je nejvýš ``LIVE_LIMIT`` (1 °C).
   Jednou za noc. Tohle upozornění projde i nočním klidem (``notify.QUIET_EXCEPT``).

Stav (kterou noc už se varovalo) je v ``settings.frost_state``. Chyba nikdy nic neshodí.
"""
from __future__ import annotations

import json
import logging
import time
from datetime import datetime, timedelta

log = logging.getLogger(__name__)

FORECAST_LIMIT = 2.0
LIVE_LIMIT = 1.0
WORSE = 3.0
MONTHS = range(3, 12)
STATE_KEY = "frost_state"


def _night_of(dt: datetime) -> str:
    """Noc se pojmenuje podle večera, kdy začíná (po půlnoci patří k předchozímu dni)."""
    return (dt - timedelta(hours=8)).strftime("%Y-%m-%d") if dt.hour < 8 else dt.strftime("%Y-%m-%d")


def forecast_min(db, now: float) -> tuple[float, int] | None:
    """(nejnižší předpovídaná teplota, čas) v noci 22:00–08:00 během následujících 24 hodin."""
    with db.session() as conn:
        rows = conn.execute("SELECT ts, temp_c FROM weather_forecast WHERE ts > ? AND ts <= ? AND temp_c IS NOT NULL",
                            (int(now), int(now) + 24 * 3600)).fetchall()
    night = [(t, ts) for ts, t in rows if (datetime.fromtimestamp(ts - 3600).hour >= 22
                                           or datetime.fromtimestamp(ts - 3600).hour < 8)]
    return min(night) if night else None


def _state(db) -> dict:
    try:
        st = json.loads(db.get_setting(STATE_KEY) or "{}")
    except ValueError:
        st = {}
    return st if isinstance(st, dict) else {}


def check(db, now: float | None = None) -> list[str]:
    """Vyhodnotí obě cesty a případně založí upozornění. Vrací seznam druhů (forecast | live)."""
    from .store import add_alert
    now = now or time.time()
    dt = datetime.fromtimestamp(now)
    if db.get_setting("garden_enabled") != "1" or dt.month not in MONTHS:
        return []
    night = _night_of(dt)
    st = _state(db)
    done: list[str] = []

    fm = forecast_min(db, now)
    if fm is not None and fm[0] <= FORECAST_LIMIT:
        prev = st.get("forecast") if st.get("forecast_night") == night else None
        if prev is None or fm[0] <= float(prev) - WORSE:
            when = datetime.fromtimestamp(fm[1] - 3600).strftime("%H:%M")
            word = "mráz" if fm[0] <= 0 else "přízemní mrazík"
            with db.session() as conn:
                add_alert(conn, "frost", "warn",
                          f"V noci hrozí {word}: předpověď {fm[0]:.0f} °C kolem {when}",
                          detail={"předpověď": f"{fm[0]:.1f} °C", "kdy": when,
                                  "poznámka": "Předpověď platí pro 2 m nad zemí, u země bývá o 2–3 °C chladněji. "
                                              "Zakryj citlivé sazenice (rajčata, papriky, okurky, bazalku)."}, ts=int(now))
            st["forecast"], st["forecast_night"] = fm[0], night
            done.append("forecast")

    if dt.hour >= 22 or dt.hour < 7:
        from . import ecowitt
        s = ecowitt.status(db, now)
        temp = (s.get("last") or {}).get("temp_c")
        if s.get("fresh") and temp is not None and temp <= LIVE_LIMIT and st.get("live_night") != night:
            with db.session() as conn:
                add_alert(conn, "frost", "warn", f"Venku je teď {temp:.1f} °C, mráz hrozí",
                          detail={"stanice": f"{temp:.1f} °C",
                                  "poznámka": "U země bývá chladněji než na stanici. Zakryj citlivé sazenice."},
                          ts=int(now))
            st["live_night"] = night
            done.append("live")

    if done:
        db.set_setting(STATE_KEY, json.dumps(st))
    return done
