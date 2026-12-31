"""Zpevnění přihlášení: strop těla požadavku, /api/docs pryč, hlavičky proxy se neberou."""
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from hlidac.web.app import LOGIN_BODY_MAX, LoginBodyLimit


def _klient():
    app = FastAPI()

    @app.post("/login")
    async def login(request: Request):
        return {"n": len(await request.body())}

    @app.post("/jine")
    async def jine(request: Request):
        return {"n": len(await request.body())}

    app.add_middleware(LoginBodyLimit)
    return TestClient(app)


def test_male_telo_projde_cele():
    assert _klient().post("/login", content=b"x" * 100).json() == {"n": 100}


def test_velke_telo_na_prihlaseni_se_odmitne():
    c = _klient()
    assert c.post("/login", content=b"x" * (LOGIN_BODY_MAX + 1)).status_code == 413
    # bez Content-Length (po částech) taky
    assert c.post("/login", content=iter([b"x" * 1024] * 100)).status_code == 413


def test_ostatni_cesty_bez_stropu():
    n = LOGIN_BODY_MAX * 2
    assert _klient().post("/jine", content=b"x" * n).json() == {"n": n}


def test_skript_aktualizace_a_webserver():
    koren = Path(__file__).resolve().parents[1]
    assert "\ncd /" in (koren / "scripts/linux/update.sh").read_text(encoding="utf-8")
    assert "proxy_headers=False" in (koren / "hlidac/webserver.py").read_text(encoding="utf-8")
    assert "docs_url=None" in (koren / "hlidac/web/app.py").read_text(encoding="utf-8")
