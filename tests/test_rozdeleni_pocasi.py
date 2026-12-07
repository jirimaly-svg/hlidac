"""Počasí je rozdělené na tři moduly: základ (weather), trasa k vysílači (weather_path), hlubší rozbor
(weather_deep). Hodinová údržba musí dál volat trasu i rozbor a moduly se musí dát načíst v libovolném pořadí."""
import subprocess
import sys

from hlidac import weather, weather_deep, weather_path


def test_moduly_jdou_nacist_v_libovolnem_poradi():
    for first in ("hlidac.weather_path", "hlidac.weather_deep", "hlidac.weather"):
        subprocess.run([sys.executable, "-c", f"import {first}; import hlidac.weather_path, hlidac.weather_deep"],
                       check=True)


def test_udrzba_vola_trasu_i_rozbor(monkeypatch):
    calls = []

    class DB:
        def __init__(self):
            self.s = {"weather_enabled": "1"}

        def get_setting(self, k):
            return self.s.get(k)

        def set_setting(self, k, v):
            self.s[k] = v

    monkeypatch.setattr(weather, "enabled", lambda db: True)
    monkeypatch.setattr(weather, "fetch", lambda db, now: calls.append("fetch") or 1)
    monkeypatch.setattr(weather_deep, "deep_due", lambda db, now: True)
    monkeypatch.setattr(weather_deep, "deep_cached", lambda db, now, force=False: calls.append(("deep", force)))
    assert weather.hourly_update(DB(), now=10_000_000) == 1
    assert calls == ["fetch", ("deep", True)]


def test_trasa_a_rozbor_uz_nejsou_ve_weather():
    for name in ("tower", "fetch_path", "path_status", "deep", "deep_cached"):
        assert not hasattr(weather, name), name
    assert callable(weather_path.fetch_path) and callable(weather_deep.deep_cached)
