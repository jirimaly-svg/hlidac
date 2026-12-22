"""Upozornění na zahradu a včelín (od 1.39.0).

Z ``garden.evaluate`` sestaví jedno souhrnné upozornění jen s tím, co je NOVÉ, a odešle ho přes
``notify.py``. Zapíná se nastavením ``garden_enabled`` = "1" (výchozí vypnuto, přepínač na stránce
Počasí). Nejvýš jedna zpráva denně, nejdřív od ``SEND_FROM_HOUR`` a mimo noční klid.

Co se neopakuje (stav jako JSON v ``settings`` pod ``garden_state``, schéma se nemění):
- připomínka jednou za sezónu a rok,
- plodina jen při přechodu z „nelze“ na „lze“ a nejvýš jednou za ``CROP_REPEAT_DAYS``,
- okno pro včely jen nové nebo změněné (posun hodin, z orientačního spolehlivé).
"""
from __future__ import annotations

import json
import logging
import time
from datetime import datetime

from . import garden, notify

log = logging.getLogger(__name__)

SEND_FROM_HOUR = 8
CROP_REPEAT_DAYS = 7
SETTING_ENABLED = "garden_enabled"
SETTING_SENT_DAY = "garden_sent_day"
SETTING_STATE = "garden_state"
DISCLAIMER = "Jde o předpověď, ne jistotu. Rozhodnutí o zásahu je na vás."
GROUND_NOTE = "Předpověď platí pro 2 m nad zemí, přízemní mrazík může přijít i při kladné teplotě."


def _day_cs(day: str) -> str:
    d = datetime.strptime(day, "%Y-%m-%d")
    return f"{d.day}. {d.month}."


def _load_state(db) -> dict:
    try:
        st = json.loads(db.get_setting(SETTING_STATE) or "{}")
    except ValueError:
        st = {}
    if not isinstance(st, dict):
        st = {}
    for k in ("rem", "crop", "bee"):
        if not isinstance(st.get(k), dict):
            st[k] = {}
    return st


def build(ev: dict, state: dict, now: float) -> tuple[list[str], dict]:
    """Nové řádky upozornění a nový stav. Čistá funkce (nic neukládá, nic neposílá)."""
    today = datetime.fromtimestamp(now)
    state = json.loads(json.dumps(state))          # kopie
    for k in ("rem", "crop", "bee"):
        state.setdefault(k, {})
    lines: list[str] = []

    for w in ev.get("windows", []):
        sig = f"{w['from_h']}-{w['to_h']}-{int(w['fresh'])}"
        if state["bee"].get(w["day"]) == sig:
            continue
        state["bee"][w["day"]] = sig
        tag = "" if w["fresh"] else " (orientačně, předpověď je dál než 48 h)"
        lines.append(f"Včely: {w['weekday']} {_day_cs(w['day'])} od {w['from_h']} do {w['to_h']} h, "
                     f"až {w['tmax']:.0f} °C, vítr do {w['wind_max']:.0f} km/h{tag}.")
    state["bee"] = {d: s for d, s in state["bee"].items() if d >= today.strftime("%Y-%m-%d")}

    crop_lines = []
    if ev.get("fresh"):
        for c in ev.get("crops", []):
            prev = state["crop"].get(c["id"]) or {}
            if c["ok"] and not prev.get("ok") and now - float(prev.get("sent") or 0) >= CROP_REPEAT_DAYS * 86400:
                src = f" ({ev.get('soil_source')})" if ev.get("soil_source") else ""
                crop_lines.append(
                    f"{c['name']}: {c['action']} je podle předpovědi možná od {_day_cs(c['day'])} "
                    f"(noci od {c['night_min']:.0f} °C, půda {c['soil']:.0f} °C{src}).")
                prev = {"ok": True, "sent": int(now)}
            else:
                prev = {"ok": bool(c["ok"]), "sent": prev.get("sent", 0)}
            state["crop"][c["id"]] = prev
        in_season = {c["id"] for c in ev.get("crops", [])}
        for cid, prev in state["crop"].items():      # mimo sezónu = znovu „nelze“ (příští rok se ohlásí)
            if cid not in in_season and isinstance(prev, dict):
                prev["ok"] = False
    if crop_lines:
        lines += crop_lines + [GROUND_NOTE]

    for rid, text in ev.get("reminders", []):
        key = f"{rid}:{today.year}"
        if state["rem"].get(key):
            continue
        state["rem"][key] = int(now)
        lines.append(f"Připomínka: {text}")
    return lines, state


def daily(db, now: float | None = None) -> bool:
    """Z hodinové údržby: odešle nové doporučení, nejvýš jednou denně. Vrací True, když odešlo."""
    now = now or time.time()
    if db.get_setting(SETTING_ENABLED) != "1":
        return False
    today = datetime.fromtimestamp(now)
    day = today.strftime("%Y-%m-%d")
    if today.hour < SEND_FROM_HOUR or db.get_setting(SETTING_SENT_DAY) == day:
        return False
    st = notify.load_settings(db)
    if not st.ready or notify.in_quiet(st, now):
        return False                       # kanál není nastavený nebo je noční klid – zkusí se příště
    ev = garden.evaluate(db, now)
    lines, state = build(ev, _load_state(db), now)
    if not lines:
        if ev["fresh"]:                    # čerstvá předpověď a nic nového = dnešek vyřízen
            db.set_setting(SETTING_STATE, json.dumps(state))
            db.set_setting(SETTING_SENT_DAY, day)
        return False
    try:
        notify.send(st, "Zahrada a včelín", "\n".join(lines + [DISCLAIMER]), severity="info")
    except Exception as exc:
        log.warning("Upozornění na zahradu se neodeslalo: %s", notify.describe_error(exc, st.channel))
        return False                       # stav se neukládá, příští hodinu nový pokus
    db.set_setting(SETTING_STATE, json.dumps(state))
    db.set_setting(SETTING_SENT_DAY, day)
    return True
