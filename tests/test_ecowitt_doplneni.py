"""Hodina se stanicí, která má jen některá pole, nesmí přebít ostatní zdroje; hodina jen s tlakem se nezapisuje."""
from hlidac import ecowitt, weather


def _row(ts, source, **kw):
    base = {"ts": ts, "source": source, "temp_c": None, "humidity": None, "precip_mm": None,
            "wind_kmh": None, "gust_kmh": None, "pressure_hpa": None, "snow_cm": None, "code": None}
    base.update(kw)
    return base


def test_chybejici_pole_stanice_se_doplni_z_open_meteo():
    rows = [_row(100, "open-meteo", temp_c=5.0, precip_mm=1.2, wind_kmh=10.0),
            _row(100, "ecowitt", pressure_hpa=950.0)]
    merged = weather._merge_by_ts(rows)[100]
    assert merged["source"] == "ecowitt"                  # stanice zůstává hlavním zdrojem
    assert merged["pressure_hpa"] == 950.0
    assert merged["temp_c"] == 5.0 and merged["precip_mm"] == 1.2 and merged["wind_kmh"] == 10.0


def test_hodnota_stanice_se_nepřepisuje():
    rows = [_row(200, "open-meteo", temp_c=5.0), _row(200, "ecowitt", temp_c=12.5)]
    assert weather._merge_by_ts(rows)[200]["temp_c"] == 12.5


def test_neznamy_zdroj_se_ignoruje():
    assert weather._merge_by_ts([_row(300, "jiny", temp_c=1.0)]) == {}


def test_absolutni_tlak_se_nebere_jako_relativni():
    m = ecowitt.parse({"tempf": "50", "baromabsin": "29.50"})
    assert m["pressure_hpa"] is None
    m2 = ecowitt.parse({"tempf": "50", "baromrelin": "29.92"})
    assert m2["pressure_hpa"] == 1013.2


def test_formular_s_jen_vnitrni_teplotou_nebo_kanalem_se_prijme():
    assert ecowitt._has_measurement({"tempinf": "72"})
    assert ecowitt._has_measurement({"temp2f": "68"})
    assert not ecowitt._has_measurement({"PASSKEY": "x", "model": "GW2000A"})


def test_vnitrni_cidlo_a_kanaly_jsou_v_posledním_měření():
    m = ecowitt.parse({"PASSKEY": "x", "tempinf": "59.5", "humidityin": "61", "temp2f": "35.6", "humidity2": "90",
                       "baromrelin": "29.98"})
    assert m["indoor"] == {"temp_c": 15.3, "humidity": 61.0}
    assert m["kanaly"] == {"2": {"temp_c": 2.0, "humidity": 90.0}}


def test_srazky_nevyhrate_stanice_se_nepreprsi_nulou():
    rows = [_row(400, "open-meteo", precip_mm=1.8), _row(400, "ecowitt", precip_mm=0.0, temp_c=-2.0)]
    merged = weather._merge_by_ts(rows)[400]
    assert merged["precip_mm"] == 1.8
    assert merged["temp_c"] == -2.0
