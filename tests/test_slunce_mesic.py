"""Východ a západ slunce a úplňky se počítají místně a sedí na známé hodnoty."""
from datetime import date, datetime, timezone

from hlidac import astro

PRAHA = (50.0755, 14.4378)


def test_vychod_a_zapad_slunovrat_praha():
    s = astro.sun(date(2024, 6, 21), *PRAHA)
    rise = s["sunrise"].astimezone(timezone.utc)
    sset = s["sunset"].astimezone(timezone.utc)
    # Praha 21. 6. 2024: východ ~04:52 SELČ (02:52 UTC), západ ~21:14 SELČ (19:14 UTC)
    assert abs((rise - datetime(2024, 6, 21, 2, 52, tzinfo=timezone.utc)).total_seconds()) < 5 * 60
    assert abs((sset - datetime(2024, 6, 21, 19, 14, tzinfo=timezone.utc)).total_seconds()) < 5 * 60
    assert 16 * 3600 < s["day_length_s"] < 16.6 * 3600


def test_uplnek_znamy_datum():
    # úplněk 25. 1. 2024 v 17:54 UTC
    t = astro.next_full_moons(datetime(2024, 1, 20, tzinfo=timezone.utc), 1)[0].astimezone(timezone.utc)
    assert abs((t - datetime(2024, 1, 25, 17, 54, tzinfo=timezone.utc)).total_seconds()) < 30 * 60


def test_faze_pri_uplnku_a_novu():
    full = astro.moon(datetime(2024, 1, 25, 18, 0, tzinfo=timezone.utc))
    assert full["name"] == "úplněk" and full["illumination"] >= 98
    new = astro.moon(datetime(2024, 1, 11, 12, 0, tzinfo=timezone.utc))   # nov 11. 1. 2024 11:57 UTC
    assert new["name"] == "nov" and new["illumination"] <= 2


def test_polarni_den_bez_zapadu():
    s = astro.sun(date(2024, 6, 21), 78.2, 15.6)     # Svalbard
    assert s["sunset"] is None or s["sunrise"] is None
