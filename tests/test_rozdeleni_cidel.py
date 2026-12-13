"""Včelí váha je oddělená ze sensors do sensors_vaha. Moduly se musí dát načíst v libovolném pořadí
a sensors dál nabízí stará jména (web, souhrn, testy je volají přes sensors.*)."""
import subprocess
import sys

from hlidac import sensors, sensors_vaha

NAMES = ("weight", "calibrate", "add_note", "delete_note", "notes", "hives_day", "_recent_raw", "_recompute",
         "CAL_SAMPLES", "CAL_MAX_AGE", "NOTE_MAX", "QUICK_NOTES")


def test_moduly_jdou_nacist_v_libovolnem_poradi():
    for first in ("hlidac.sensors_vaha", "hlidac.sensors", "hlidac.summary", "hlidac.web.connection_routes"):
        subprocess.run([sys.executable, "-c", f"import {first}; import hlidac.sensors, hlidac.sensors_vaha"],
                       check=True)


def test_reexporty_jsou_tytez_objekty():
    for name in NAMES:
        assert getattr(sensors, name) is getattr(sensors_vaha, name), name
    assert sensors.calibrate is sensors_vaha.calibrate


def test_vaha_je_definovana_v_novem_modulu():
    for name in ("weight", "calibrate", "add_note", "delete_note", "notes", "hives_day", "_recent_raw", "_recompute"):
        assert getattr(sensors_vaha, name).__module__ == "hlidac.sensors_vaha", name
