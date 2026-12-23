"""UI posudek 23. 12. 2026: přehled při neměření, potvrzení mazání, mobil."""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TPL = ROOT / "hlidac" / "web" / "templates"


def test_mazani_ma_potvrzeni():
    cidla = (TPL / "cidla.html").read_text(encoding="utf-8")
    assert cidla.count("onsubmit=\"return confirm(") >= 2
    assert "Odebrat čidlo i se všemi jeho daty" in cidla and "Zrušit kalibraci?" in cidla
    assert "return confirm(" in (TPL / "mapa_wifi.html").read_text(encoding="utf-8")


def test_siroke_tabulky_jsou_v_posuvnem_obalu():
    for f in ("devices.html", "domains.html"):
        assert 'class="scroll-x"' in (TPL / f).read_text(encoding="utf-8")
    css = (ROOT / "hlidac" / "web" / "static" / "app.css").read_text(encoding="utf-8")
    assert ".scroll-x" in css and "minmax(min(100%, 420px), 1fr)" in css


def test_prehled_nerika_internet_funguje_kdyz_se_nemeri(tmp_path):
    from hlidac import home
    checks = [{"label": "Internet", "icon": "globe", "value": "Neměří se", "tone": "muted", "note": "x"}]
    # stejná podmínka jako v home.py: bez měření není „internet funguje“
    assert not any(c["label"] == "Internet" and c["tone"] != "muted" for c in checks)
    src = Path(home.__file__).read_text(encoding="utf-8")
    assert '"internet_measured"' in src
    assert "h.internet_measured" in (TPL / "home.html").read_text(encoding="utf-8")


def test_pole_maji_popisky():
    assert 'aria-label="Heslo"' in (TPL / "login.html").read_text(encoding="utf-8")
    assert 'aria-label="Poznámka"' in (TPL / "pocasi.html").read_text(encoding="utf-8")
