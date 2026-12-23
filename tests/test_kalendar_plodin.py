"""Kalendář plodin v data/garden.toml a záložní seznam při chybě souboru."""
from hlidac import garden


def test_toml_odpovida_zaloznimu_seznamu():
    loaded = garden.load_crops()
    assert loaded == garden._CROPS_FALLBACK


def test_chybny_soubor_pouzije_zaloznu(tmp_path):
    bad = tmp_path / "garden.toml"
    bad.write_text("[[crop]]\nid = \"x\"\n", encoding="utf-8")   # chybí povinná pole
    assert garden.load_crops(bad) == garden._CROPS_FALLBACK


def test_chybejici_soubor_pouzije_zaloznu(tmp_path):
    assert garden.load_crops(tmp_path / "neni.toml") == garden._CROPS_FALLBACK


def test_duplicitni_id_pouzije_zaloznu(tmp_path):
    f = tmp_path / "garden.toml"
    block = ('[[crop]]\nid = "a"\nname = "A"\naction = "výsev"\nearliest = [4, 1]\nlatest = [5, 1]\n'
             'soil_min_c = 5\nnight_min_c = 0\n')
    f.write_text(block + block, encoding="utf-8")
    assert garden.load_crops(f) == garden._CROPS_FALLBACK
