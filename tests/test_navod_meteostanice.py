from pathlib import Path

NAVOD = Path(__file__).resolve().parents[1] / "docs" / "PRECHOD_NA_RASPBERRY.md"


def test_navod_varuje_pred_ws90_shelly():
    """WS90 „powered by Shelly“ vysílá přes Bluetooth/Zigbee a s bránou Ecowitt nefunguje."""
    text = NAVOD.read_text(encoding="utf-8")
    assert "Prodává se i se značkou Shelly" not in text
    assert "powered by Shelly“ nekupovat" in text
    assert "868 MHz" in text
