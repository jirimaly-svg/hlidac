"""Výchozí kalendář plodin (data/garden.toml) a úpravy uživatele uložené v nastavení."""
import pytest
from fastapi.testclient import TestClient

from hlidac import garden
from hlidac.db import Database


@pytest.fixture
def db(tmp_path):
    d = Database(tmp_path / "h.db")
    d.init()
    return d


def by_id(db):
    return {c["id"]: c for c in garden.crops(db)}


def test_vychozi_kalendar_se_nacte():
    assert {"cibule", "brambory", "rajcata", "papriky", "okurky", "repa"} <= set(garden.CROPS_BY_ID)


@pytest.mark.parametrize("text", ["[[crop]]\nid = \"x\"\n", "tohle neni toml ["])
def test_chybny_nebo_chybejici_soubor_neshodi_program(tmp_path, text):
    bad = tmp_path / "garden.toml"
    bad.write_text(text, encoding="utf-8")
    assert garden.load_crops(bad) == [] and garden.load_crops(tmp_path / "neni.toml") == []


def test_uprava_se_ulozi_a_vychozi_zustane(db):
    garden.save_crop(db, "rajcata", "20. 5.", "10.6", "13,5", "−1")
    r = by_id(db)["rajcata"]
    assert (r["earliest"], r["latest"], r["soil_min_c"], r["night_min_c"], r["custom"]) == ((5, 20), (6, 10), 13.5, -1.0, True)
    assert garden.CROPS_BY_ID["rajcata"]["soil_min_c"] == 12.0 and not by_id(db)["papriky"]["custom"]
    garden.reset_crop(db, "rajcata")
    assert by_id(db)["rajcata"] == dict(garden.CROPS_BY_ID["rajcata"], custom=False)


@pytest.mark.parametrize("args", [
    ("neni", "1. 5.", "1. 6.", "10", "5"), ("rajcata", "31. 2.", "1. 6.", "10", "5"),
    ("rajcata", "1. 7.", "1. 6.", "10", "5"), ("rajcata", "květen", "1. 6.", "10", "5"),
    ("rajcata", "1. 5.", "1. 6.", "nan", "5"), ("rajcata", "1. 5.", "1. 6.", "10", "99"),
    ("rajcata", "1. 5.", "1. 6.", "", "5")])
def test_neplatny_vstup_nic_nezmeni(db, args):
    with pytest.raises(ValueError):
        garden.save_crop(db, *args)
    assert not any(c["custom"] for c in garden.crops(db))


@pytest.mark.parametrize("stored", ["nesmysl", "[]", '{"rajcata": 5}', '{"rajcata": {"soil_min_c": 1}}'])
def test_vadne_ulozene_hodnoty_plati_vychozi(db, stored):
    db.set_setting(garden.S_CROPS, stored)
    assert by_id(db)["rajcata"]["soil_min_c"] == 12.0


def test_doporuceni_pouzije_upravene_prahy(db, monkeypatch):
    from datetime import datetime
    monkeypatch.setattr(garden, "soil_temp", lambda conn, now: (11.0, "čidlo"))
    now = datetime(2027, 5, 20, 12).timestamp()

    def reason():
        return next(c for c in garden.evaluate(db, now, fresh=True)["crops"] if c["id"] == "rajcata")["reason"]
    assert reason() == "půda 11 °C, potřeba od 12 °C"
    garden.save_crop(db, "rajcata", "16. 5.", "15. 6.", "10", "10")
    assert "půda" not in reason()


def test_uprava_na_strance_pocasi(tmp_path):
    from hlidac.__main__ import Services
    from hlidac.web import app as webapp
    svc = Services(str(tmp_path))
    client = TestClient(webapp.create_app(svc))
    client.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    form = {"crop": "okurky", "earliest": "20. 5.", "latest": "30. 6.", "soil": "16,5", "night": "12"}
    client.post("/pocasi/plodina", data=form, follow_redirects=False)
    page = client.get("/pocasi").text
    assert "Upravit prahy plodin" in page and 'value="16,5"' in page and "(upraveno)" in page
    bad = client.post("/pocasi/plodina", data=dict(form, soil="x")).text
    assert "Neuloženo" in bad and 'value="16,5"' in bad
    client.post("/pocasi/plodina", data={"crop": "okurky", "action": "reset"}, follow_redirects=False)
    assert "(upraveno)" not in client.get("/pocasi").text
