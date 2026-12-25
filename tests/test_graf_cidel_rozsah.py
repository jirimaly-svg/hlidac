"""Graf čidel má nejmenší rozsah osy, aby skok o rozlišení čidla (vlhkost 60 ↔ 61 %) nevypadal jako velký výkyv."""
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "hlidac" / "web" / "static" / "app.js"


def test_draw_sensor_ma_minimalni_rozsah_vlhkosti_a_teploty():
    js = APP.read_text(encoding="utf-8")
    start = js.index("function drawSensor")
    body = js[start:js.index("\nfunction ", start + 10)]
    assert "MIN_SPAN" in body and "humidity: 10" in body and "temp_c: 2" in body
    assert "suggestedMin" in body and "suggestedMax" in body


def test_draw_sensor_deli_meteostanici_na_grafy_po_skupinach():
    """Vítr, srážky a slunce mají vlastní graf; čidla bez těchto veličin (váha úlu) zůstávají v jednom."""
    js = APP.read_text(encoding="utf-8")
    start = js.index("function drawSensor")
    body = js[start:js.index("\nfunction ", start + 10)]
    for text in ("Teplota a vlhkost", "Vítr", "Srážky", "Sluneční záření a UV", "isWeather", "groups.length < 2"):
        assert text in body
    # nárazy a vítr mají stejnou jednotku, tak sdílejí osu
    assert "axisOf" in body
