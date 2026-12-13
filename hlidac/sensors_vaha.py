"""Včelí váha nad vrstvou vlastních čidel: přepočet surové hodnoty na kg, kalibrace (tára, známé
závaží), poznámky u úlů a denní přehled vah. Oddělené ze ``sensors.py``; ``sensors`` tato jména dál
re-exportuje, takže volající (web, souhrn, testy) se nemění."""
from __future__ import annotations

import json
import time


def weight(raw: float, cal: dict | None) -> float | None:
    """Kilogramy ze surové hodnoty převodníku: (raw - offset) / scale. None = nekalibrováno."""
    if not cal or not cal.get("scale") or cal.get("offset") is None:
        return None
    return round((raw - cal["offset"]) / cal["scale"], 3)


# ------------------------------------------------------------------ kalibrace (včelí váha)
CAL_SAMPLES = 3          # tára a závaží z mediánu posledních měření (instalační režim posílá po 30 s)
CAL_MAX_AGE = 15 * 60    # starší měření se pro kalibraci nepoužijí (podložka se mezitím mohla změnit)


def _recent_raw(conn, sensor_id: int, now: int) -> float | None:
    rows = [r[0] for r in conn.execute(
        "SELECT value FROM sensor_readings WHERE sensor_id=? AND metric='raw' AND ts>=? ORDER BY ts DESC LIMIT ?",
        (sensor_id, now - CAL_MAX_AGE, CAL_SAMPLES))]
    if not rows:
        return None
    rows.sort()
    return rows[len(rows) // 2]


def _recompute(conn, sensor_id: int, cal: dict | None) -> int:
    """Historie weight_kg znovu ze surových hodnot (po změně kalibrace)."""
    conn.execute("DELETE FROM sensor_readings WHERE sensor_id=? AND metric='weight_kg'", (sensor_id,))
    if not cal:
        return 0
    rows = conn.execute("SELECT ts, value FROM sensor_readings WHERE sensor_id=? AND metric='raw'",
                        (sensor_id,)).fetchall()
    conn.executemany("INSERT INTO sensor_readings(sensor_id, ts, metric, value) VALUES(?, ?, 'weight_kg', ?)",
                     [(sensor_id, r["ts"], weight(r["value"], cal)) for r in rows])
    return len(rows)


def calibrate(db, sensor_id: int, action: str, known_kg: str = "", now: float | None = None) -> str:
    """Tára (prázdná podložka), známé závaží (kg na podložce), nebo zrušení. Vrací zprávu pro uživatele."""
    # až při volání: sensors importuje tento modul, import nahoře by dělal cyklus při načítání
    from .sensors import _js
    now = int(now or time.time())
    with db.session() as conn:
        row = conn.execute("SELECT calibration, last_values FROM sensors WHERE id=? AND status='ok'",
                           (sensor_id,)).fetchone()
        if row is None:
            return "Čidlo nenalezeno."
        cal = _js(row["calibration"], {})
        if action == "reset":
            conn.execute("UPDATE sensors SET calibration=NULL WHERE id=?", (sensor_id,))
            _recompute(conn, sensor_id, None)
            return "Kalibrace zrušena, ukazuje se jen surová hodnota."
        raw = _recent_raw(conn, sensor_id, now)
        if raw is None:
            return "Za posledních 15 minut nepřišlo žádné měření – počkej na další (po zapnutí uzlu chodí po 30 s)."
        if action == "tare":
            cal = {"offset": raw, "scale": cal.get("scale"), "tared": now}
            msg = "Tára uložena (prázdná podložka = 0 kg)."
            if not cal["scale"]:
                msg += " Teď polož známé závaží, počkej na další měření a zadej jeho hmotnost."
        elif action == "known":
            try:
                kg = float(known_kg.replace(",", "."))
            except ValueError:
                return "Zadej hmotnost závaží v kg, např. 10 nebo 12,5."
            if cal.get("offset") is None:
                return "Nejdřív ulož táru (prázdná podložka)."
            if not 0.5 <= kg <= 500:
                return "Hmotnost závaží musí být 0,5–500 kg."
            diff = raw - cal["offset"]
            if abs(diff) < 100:
                return "Hodnota se od táry skoro neliší – leží závaží opravdu na podložce a přišlo už nové měření?"
            cal = {"offset": cal["offset"], "scale": diff / kg, "tared": cal.get("tared"), "known_kg": kg,
                   "calibrated": now}
            msg = f"Kalibrace uložena: {kg:g} kg. Váha teď ukazuje kilogramy."
        else:
            return "Neznámá akce."
        conn.execute("UPDATE sensors SET calibration=? WHERE id=?", (json.dumps(cal), sensor_id))
        if cal.get("scale"):
            n = _recompute(conn, sensor_id, cal)
            if action == "tare" and n:
                msg += f" Přepočteno {n} měření."
            # poslední hodnoty na stránce hned v kg
            values = _js(row["last_values"], {})
            if "raw" in values:
                values = {"weight_kg": weight(values["raw"], cal), **{k: v for k, v in values.items() if k != "weight_kg"}}
                conn.execute("UPDATE sensors SET last_values=? WHERE id=?", (json.dumps(values), sensor_id))
        return msg


# ------------------------------------------------------------------ poznámky a denní přehled úlů
NOTE_MAX = 200
QUICK_NOTES = ("prohlídka", "vytáčení medu", "krmení", "nástavek přidán", "nástavek odebrán", "léčení")


def add_note(db, sensor_id: int, text: str, now: float | None = None) -> bool:
    text = " ".join((text or "").split())[:NOTE_MAX]
    if not text:
        return False
    with db.session() as conn:
        if conn.execute("SELECT 1 FROM sensors WHERE id=? AND status='ok'", (sensor_id,)).fetchone() is None:
            return False
        conn.execute("INSERT INTO sensor_notes(sensor_id, ts, text) VALUES(?, ?, ?)",
                     (sensor_id, int(now or time.time()), text))
    return True


def delete_note(db, note_id: int) -> None:
    with db.session() as conn:
        conn.execute("DELETE FROM sensor_notes WHERE id=?", (note_id,))


def notes(conn, sensor_id: int, limit: int = 5) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT id, ts, text FROM sensor_notes WHERE sensor_id=? ORDER BY ts DESC, id DESC LIMIT ?", (sensor_id, limit))]


def hives_day(conn, end: int, hours: int = 24) -> list[dict]:
    """Váhy (čidla s weight_kg) za posledních ``hours``: poslední hmotnost, změna proti stavu před
    ``hours`` hodinami a poznámky z té doby (vytáčení, krmení vysvětlí skok). Jen čte."""
    start = end - hours * 3600
    out = []
    for s in conn.execute("SELECT id, key, name FROM sensors WHERE status='ok' ORDER BY COALESCE(name, key)"):
        last = conn.execute("SELECT ts, value FROM sensor_readings WHERE sensor_id=? AND metric='weight_kg' "
                            "AND ts<=? ORDER BY ts DESC LIMIT 1", (s["id"], end)).fetchone()
        if last is None or last["ts"] < start:
            continue
        before = conn.execute("SELECT value FROM sensor_readings WHERE sensor_id=? AND metric='weight_kg' "
                              "AND ts<=? ORDER BY ts DESC LIMIT 1", (s["id"], start)).fetchone()
        if before is None:      # váha běží kratší dobu: od prvního měření v okně
            before = conn.execute("SELECT value FROM sensor_readings WHERE sensor_id=? AND metric='weight_kg' "
                                  "AND ts>=? ORDER BY ts LIMIT 1", (s["id"], start)).fetchone()
        n = [r["text"] for r in conn.execute(
            "SELECT text FROM sensor_notes WHERE sensor_id=? AND ts>? AND ts<=? ORDER BY ts", (s["id"], start, end))]
        out.append({"name": s["name"] or s["key"], "kg": last["value"],
                    "delta": round(last["value"] - before["value"], 2), "notes": n})
    return out

