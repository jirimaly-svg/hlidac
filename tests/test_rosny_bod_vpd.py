"""Rosný bod a VPD z teploty a vlhkosti (ecowitt.py)."""
import pytest

from hlidac import ecowitt


def test_rosny_bod_odpovida_namerene_hodnote():
    # stránka Ecowitt: 2,5 °C a 92 % → rosný bod 1,3 °C
    assert ecowitt.dew_point_c(2.5, 92) == pytest.approx(1.3, abs=0.05)


def test_rosny_bod_pri_polovicni_vlhkosti():
    assert ecowitt.dew_point_c(20, 50) == pytest.approx(9.3, abs=0.1)


def test_rosny_bod_nikdy_neni_nad_teplotou():
    assert ecowitt.dew_point_c(15, 100) == pytest.approx(15.0, abs=0.05)


def test_vpd_odpovida_namerene_hodnote():
    # stránka Ecowitt: 2,5 °C a 92 % → 0,06 kPa
    assert ecowitt.vpd_kpa(2.5, 92) == pytest.approx(0.06, abs=0.005)


def test_vpd_pri_20_stupnich_a_50_procentech():
    assert ecowitt.vpd_kpa(20, 50) == pytest.approx(1.17, abs=0.02)


def test_chybejici_vstup_da_none():
    assert ecowitt.dew_point_c(None, 50) is None and ecowitt.vpd_kpa(20, None) is None
    assert ecowitt.dew_point_c(20, 0) is None and ecowitt.vpd_kpa(20, 120) is None


def test_status_prida_hodnoty_bez_zapisu_do_db():
    class DB:
        def get_setting(self, key):
            import json
            return json.dumps({"temp_c": 20, "humidity": 50}) if key == "ecowitt_last" else None
    last = ecowitt.status(DB())["last"]
    assert last["dew_point_c"] == pytest.approx(9.3, abs=0.1) and last["vpd_kpa"] == pytest.approx(1.17, abs=0.02)
