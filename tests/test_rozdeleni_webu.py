"""Web je rozdělený do modulů podle stránek: všechny cesty se musí zaregistrovat a nic se neztratit."""
import pytest
from fastapi.routing import APIRoute


@pytest.fixture()
def svc(tmp_path):
    (tmp_path / "hlidac.toml").write_text('[dns]\nport=53530\n', encoding="utf-8")
    from hlidac.__main__ import Services
    return Services(str(tmp_path))


def test_vsechny_cesty_jsou_zaregistrovane(svc):
    from hlidac.web import app as webapp
    app = webapp.create_app(svc)
    paths = {(m, r.path) for r in app.routes if isinstance(r, APIRoute) for m in r.methods}
    for expected in [("GET", "/"), ("GET", "/login"), ("POST", "/setup"), ("GET", "/devices"),
                     ("GET", "/settings"), ("POST", "/settings/lists/update"), ("GET", "/connection"),
                     ("GET", "/pocasi"), ("GET", "/cidla"), ("GET", "/api/status"), ("GET", "/api/lte/series"),
                     ("GET", "/blokovani"), ("GET", "/router"), ("GET", "/mobil"), ("GET", "/zalohy"),
                     ("GET", "/aktualizace")]:
        assert expected in paths, expected
    assert len(paths) == 126         # + /api/hub/weather/daily (1.49.0) + + 3× záloha na PC (1.46.0) + + prahy plodin (1.41.0) + zahrada a deník (1.39.0) + 78 před rozdělením + /stav + router-break + /zmeny + wake + weby + 3× blokování + 2× porovnání + 8× mapa Wi-Fi + 2× zálohy (ověření, kopie) + /overit + /kde (1.19.0) + /blokovani (1.21.0) + /router (1.22.0) + /mobil (1.23.0) + /zalohy a /aktualizace (1.24.0) + 10× /api/hub a 3× /settings/hub (1.31.0) + export čidel do CSV (1.32.0)


def test_zadna_cesta_neni_dvakrat(svc):
    from hlidac.web import app as webapp
    app = webapp.create_app(svc)
    seen = [(m, r.path) for r in app.routes if isinstance(r, APIRoute) for m in r.methods]
    assert len(seen) == len(set(seen))


def test_soubor_pomlcka_v_koreni_neni():
    from pathlib import Path
    assert not (Path(__file__).resolve().parents[1] / "-").exists()
