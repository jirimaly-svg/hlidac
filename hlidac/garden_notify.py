"""Denní upozornění na zahradu a včelín (od 1.39.0).

Sestaví jedno souhrnné upozornění z předpovědi (``garden.py``) a odešle ho přes ``notify.py``.
Zapíná se nastavením ``garden_enabled`` = "1" (výchozí je vypnuto). Odešle se nejvýš jednou za den,
nejdřív od ``SEND_FROM_HOUR`` a mimo noční klid. Když není co říct, nic se neodešle.

Každé upozornění říká, že jde o předpověď, a u včel ještě, že rozhodnutí je na včelaři.
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta

from . import garden, notify, weather

log = logging.getLogger(__name__)

SEND_FROM_HOUR = 8          # nejdřív v tuto hodinu (místní čas)
SOWING_HORIZON_DAYS = 7     # výsevy jen v tomto výhledu, dál je předpověď moc nejistá
SETTING_ENABLED = "garden_enabled"
SETTING_SENT_DAY = "garden_sent_day"


def _day_cs(day: str) -> str:
    d = datetime.strptime(day, "%Y-%m-%d")
    return f"{d.day}. {d.month}."


def text(db, now: float) -> tuple[str, str] | None:
    """(nadpis, text) upozornění, nebo None, když není co říct nebo chybí předpověď."""
    with db.session() as conn:
        rows = weather.forecast_rows(conn)
    if not rows:
        return None
    today = datetime.fromtimestamp(now)
    lines = []
    for w in garden.bee_windows(rows, now):
        tag = "" if w["fresh"] else " (orientačně, předpověď je dál než 48 h)"
        lines.append(
            f"Včely: {w['weekday']} {_day_cs(w['day'])} od {w['from_h']} do {w['to_h']} h, "
            f"až {w['tmax']:.0f} °C, vítr do {w['wind_max']:.0f} km/h{tag}.")
    horizon = (today + timedelta(days=SOWING_HORIZON_DAYS)).strftime("%Y-%m-%d")
    for crop in garden.CROPS:
        hit = garden.sowing_ready(rows, crop, today)
        if hit and hit["day"] <= horizon:
            lines.append(
                f"{crop.capitalize()}: noční minimum {hit['night_min']:.0f} °C, "
                f"výsev nebo výsadba je podle předpovědi možná od {_day_cs(hit['day'])}.")
    for r in garden.reminders(today):
        lines.append(f"Připomínka: {r}")
    if not lines:
        return None
    lines.append("Jde o předpověď, ne jistotu. Rozhodnutí o zásahu je na vás.")
    return "Zahrada a včelín", "\n".join(lines)


def daily(db, now: float | None = None) -> bool:
    """Z údržby: odešle dnešní upozornění, pokud je zapnuto a ještě nebylo. Vrací True, když odešlo."""
    now = now or time.time()
    if db.get_setting(SETTING_ENABLED) != "1":
        return False
    today = datetime.fromtimestamp(now)
    day = today.strftime("%Y-%m-%d")
    if today.hour < SEND_FROM_HOUR or db.get_setting(SETTING_SENT_DAY) == day:
        return False
    st = notify.load_settings(db)
    if st.channel not in ("ntfy", "telegram") or notify.in_quiet(st, now):
        return False          # kanál není nastaven nebo je noční klid - zkusí se příště
    msg = text(db, now)
    db.set_setting(SETTING_SENT_DAY, day)     # dnešek je vyřízen, i když není co poslat
    if msg is None:
        return False
    try:
        notify.send(st, msg[0], msg[1], severity="info")
    except Exception as exc:
        log.warning("Upozornění na zahradu se neodeslalo: %s", notify.describe_error(exc, st.channel))
        db.set_setting(SETTING_SENT_DAY, "")  # příští údržbová hodina to zkusí znovu
        return False
    return True
