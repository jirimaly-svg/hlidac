"""Slunce a Měsíc pro polohu z nastavení počasí: východ a západ slunce, délka dne, fáze Měsíce, úplněk.

Počítá se místně, bez internetu a bez dalších knihoven. Slunce podle algoritmu NOAA (přesnost
řádově minuta), úplněk a nov podle Meeuse (Astronomical Algorithms, kap. 49, hlavní periodické členy;
přesnost řádově minuty). Časy se vracejí v místním čase systému (Raspberry Pi: Europe/Prague).
"""
from __future__ import annotations

import math
from datetime import date, datetime, timedelta, timezone

SYNODIC = 29.530588861
_J2000_NEW_MOON = 2451550.09766        # JDE nového měsíce k = 0 (6. 1. 2000)


def _jd(dt: datetime) -> float:
    return dt.timestamp() / 86400.0 + 2440587.5


def _from_jd(jd: float) -> datetime:
    return datetime.fromtimestamp((jd - 2440587.5) * 86400.0, tz=timezone.utc)


# ------------------------------------------------------------------ Slunce (NOAA)
def _sun_event(d: date, lat: float, lon: float, rising: bool, zenith: float = 90.833) -> datetime | None:
    """Východ/západ slunce v UTC pro den ``d``. None = slunce ten den nevyjde / nezapadne."""
    n = d.timetuple().tm_yday
    lng_hour = lon / 15.0
    t = n + ((6 if rising else 18) - lng_hour) / 24.0
    m = 0.9856 * t - 3.289
    l = (m + 1.916 * math.sin(math.radians(m)) + 0.020 * math.sin(math.radians(2 * m)) + 282.634) % 360
    ra = math.degrees(math.atan(0.91764 * math.tan(math.radians(l)))) % 360
    ra = (ra + (math.floor(l / 90) * 90 - math.floor(ra / 90) * 90)) / 15.0
    sin_dec = 0.39782 * math.sin(math.radians(l))
    cos_dec = math.cos(math.asin(sin_dec))
    cos_h = (math.cos(math.radians(zenith)) - sin_dec * math.sin(math.radians(lat))) / (cos_dec * math.cos(math.radians(lat)))
    if cos_h > 1 or cos_h < -1:
        return None
    h = (360 - math.degrees(math.acos(cos_h))) if rising else math.degrees(math.acos(cos_h))
    ut = (h / 15.0 + ra - 0.06571 * t - 6.622 - lng_hour) % 24
    return datetime(d.year, d.month, d.day, tzinfo=timezone.utc) + timedelta(hours=ut)


def sun(d: date, lat: float, lon: float) -> dict:
    rise, sset = _sun_event(d, lat, lon, True), _sun_event(d, lat, lon, False)
    loc = lambda x: x.astimezone() if x else None        # místní čas systému
    length = (sset - rise).total_seconds() if rise and sset else None
    if length is not None and length < 0:
        length += 86400
    return {"sunrise": loc(rise), "sunset": loc(sset), "day_length_s": length}


# ------------------------------------------------------------------ Měsíc (Meeus 49)
def _phase_jde(k: float) -> float:
    """JDE fáze pro k (celé = nov, +0,5 = úplněk)."""
    t = k / 1236.85
    jde = (_J2000_NEW_MOON + SYNODIC * k + 0.00015437 * t ** 2 - 0.000000150 * t ** 3
           + 0.00000000073 * t ** 4)
    e = 1 - 0.002516 * t - 0.0000074 * t ** 2
    r = math.radians
    m = r((2.5534 + 29.10535670 * k - 0.0000014 * t ** 2) % 360)
    mp = r((201.5643 + 385.81693528 * k + 0.0107582 * t ** 2) % 360)
    f = r((160.7108 + 390.67050284 * k - 0.0016118 * t ** 2) % 360)
    om = r((124.7746 - 1.56375588 * k + 0.0020672 * t ** 2) % 360)
    if abs(k - math.floor(k) - 0.5) < 1e-6:          # úplněk
        c = (-0.40614 * math.sin(mp) + 0.17302 * e * math.sin(m) + 0.01614 * math.sin(2 * mp)
             + 0.01043 * math.sin(2 * f) + 0.00734 * e * math.sin(mp - m) - 0.00515 * e * math.sin(mp + m)
             + 0.00209 * e * e * math.sin(2 * m) - 0.00111 * math.sin(mp - 2 * f) - 0.00057 * math.sin(mp + 2 * f)
             + 0.00056 * e * math.sin(2 * mp + m) - 0.00042 * math.sin(3 * mp) + 0.00042 * e * math.sin(m + 2 * f)
             + 0.00038 * e * math.sin(m - 2 * f) - 0.00024 * e * math.sin(2 * mp - m) - 0.00017 * math.sin(om))
    else:                                            # nov
        c = (-0.40720 * math.sin(mp) + 0.17241 * e * math.sin(m) + 0.01608 * math.sin(2 * mp)
             + 0.01039 * math.sin(2 * f) + 0.00739 * e * math.sin(mp - m) - 0.00514 * e * math.sin(mp + m)
             + 0.00208 * e * e * math.sin(2 * m) - 0.00111 * math.sin(mp - 2 * f) - 0.00057 * math.sin(mp + 2 * f)
             + 0.00056 * e * math.sin(2 * mp + m) - 0.00042 * math.sin(3 * mp) + 0.00042 * e * math.sin(m + 2 * f)
             + 0.00038 * e * math.sin(m - 2 * f) - 0.00024 * e * math.sin(2 * mp - m) - 0.00017 * math.sin(om))
    return jde + c


def _next_phase(after: datetime, half: float) -> datetime:
    k = math.floor((_jd(after) - _J2000_NEW_MOON) / SYNODIC) - 1 + half
    while True:
        t = _from_jd(_phase_jde(k))
        if t > after:
            return t
        k += 1


def next_full_moons(after: datetime, n: int = 3) -> list[datetime]:
    out, t = [], after
    for _ in range(n):
        t = _next_phase(t, 0.5)
        out.append(t.astimezone())
    return out


PHASE_NAMES = ((0.03, "nov"), (0.22, "dorůstající srpek"), (0.28, "první čtvrť"), (0.47, "dorůstající Měsíc"),
               (0.53, "úplněk"), (0.72, "couvající Měsíc"), (0.78, "poslední čtvrť"), (0.97, "couvající srpek"),
               (1.01, "nov"))


def moon(at: datetime) -> dict:
    """Stáří Měsíce (dny od novu), osvětlení (%) a název fáze."""
    prev_new = _next_phase(at - timedelta(days=SYNODIC + 1), 0.0)
    while True:
        nxt = _next_phase(prev_new, 0.0)
        if nxt > at:
            break
        prev_new = nxt
    age = (at - prev_new).total_seconds() / 86400
    frac = (age / ((nxt - prev_new).total_seconds() / 86400)) % 1
    illum = round(50 * (1 - math.cos(2 * math.pi * frac)))
    name = next(nm for lim, nm in PHASE_NAMES if frac < lim)
    return {"age_days": round(age, 1), "illumination": illum, "name": name}


def today(lat: float, lon: float, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    local_day = now.astimezone().date()
    return {"sun": sun(local_day, lat, lon), "sun_tomorrow": sun(local_day + timedelta(days=1), lat, lon),
            "moon": moon(now), "full_moons": next_full_moons(now, 3)}
