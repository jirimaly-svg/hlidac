"""Pole, která posílá brána GW2000 s venkovní jednotkou WS69 (7v1) a teploměry WH31 (kanály 1–8)."""
import pytest

from hlidac import ecowitt

# Typické odeslání protokolem Ecowitt (imperiální jednotky). Názvy polí ověřit na skutečné bráně.
WS69 = {
    "PASSKEY": "ABCDEF0123456789", "stationtype": "GW2000A_V3.1.0", "model": "GW2000A",
    "dateutc": "now", "tempinf": "72.5", "humidityin": "45", "baromrelin": "29.92", "baromabsin": "29.50",
    "tempf": "50.0", "humidity": "70", "winddir": "180", "windspeedmph": "5.0", "windgustmph": "10.0",
    "solarradiation": "250.5", "uv": "3", "rainratein": "0.100", "hourlyrainin": "0.050",
    "totalrainin": "10.00", "wh65batt": "0",
    "temp1f": "68.0", "humidity1": "50", "batt1": "0",
    "temp2f": "32.0", "humidity2": "80", "batt2": "1",
}


def _by_key(form):
    return {s["key"]: s for s in ecowitt.extra_sensors(form)}


def test_ws69_zakladni_pole_se_prevedou():
    m = ecowitt.parse(WS69, received=1_780_000_000)
    assert m["temp_c"] == 10.0 and m["humidity"] == 70
    assert m["wind_kmh"] == 8.0 and m["gust_kmh"] == 16.1
    assert m["rain_rate_mm"] == 2.54 and m["rain_total_mm"] == 254.0
    assert m["pressure_hpa"] == 1013.2


def test_wh31_kanaly_a_venkovni_jednotka_jako_cidla():
    s = _by_key(WS69)
    assert s["ecowitt-venku"]["values"]["temp_c"] == 10.0
    assert s["ecowitt-venku"]["values"]["battery_low"] == 0          # wh65batt (WS69 je v bráně jako WH65)
    assert s["ecowitt-teplota-1"]["values"] == {"temp_c": 20.0, "humidity": 50, "battery_low": 0}
    assert s["ecowitt-teplota-2"]["values"] == {"temp_c": 0.0, "humidity": 80, "battery_low": 1}
    assert "ecowitt-teplota-3" not in s                              # nepřipojený kanál se nezakládá


@pytest.mark.xfail(strict=True, reason="ZNÁMÁ MEZERA: směr větru, UV a sluneční záření z WS69 se nikam neukládají")
def test_ws69_smer_vetru_uv_a_svetlo_se_ukladaji():
    venku = _by_key(WS69)["ecowitt-venku"]["values"]
    assert venku.get("uv") == 3
    assert venku.get("solar_wm2") == 250.5
    assert venku.get("wind_dir") == 180
