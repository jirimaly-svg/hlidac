"""Bezpečnostní audit 22. 12. 2026: cizí adresy nezamknou přihlášení, hlavičky, token mimo log."""
import logging

from hlidac.web import app as webapp


def test_chyby_z_cizich_adres_nezamknou_uzivatele(monkeypatch):
    lim = webapp.LoginLimiter()
    for i in range(webapp.LOGIN_MAX_TOTAL + 5):
        lim.failed(f"10.0.0.{i % 200 + 1}")          # mnoho adres, každá pod svým limitem
    assert lim.wait_seconds("192.168.1.50") == 0     # vlastní počítač uživatele zablokovaný není
    assert lim.slow_seconds() == webapp.LOGIN_SLOW_S # jen zpomalení


def test_jedna_adresa_se_porad_blokuje():
    lim = webapp.LoginLimiter()
    for _ in range(webapp.LOGIN_MAX_PER_CLIENT):
        lim.failed("10.0.0.9")
    assert lim.wait_seconds("10.0.0.9") > 0
    assert lim.slow_seconds() == 0


def test_bezpecnostni_hlavicky():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from hlidac.webserver import mark_app
    a = FastAPI()
    mark_app(a)

    @a.get("/x")
    def x():
        return {"ok": 1}
    r = TestClient(a).get("/x")
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    assert r.headers["X-Frame-Options"] == "DENY"


def test_token_telegramu_nejde_do_logu(caplog):
    from hlidac import notify
    exc = Exception("https://api.telegram.org/bot123456:TAJNYTOKEN/sendMessage failed")
    with caplog.at_level(logging.WARNING):
        logging.getLogger("hlidac.notify").warning("Upozornění nejde odeslat: %s",
                                                    notify.describe_error(exc, "telegram"))
    assert "TAJNYTOKEN" not in caplog.text


def test_pri_zpomaleni_ceka_nejvys_jeden_pokus(monkeypatch):
    lim = webapp.LoginLimiter()
    monkeypatch.setattr(webapp, "LOGIN_SLOW_S", 0)          # v testu nespat
    for i in range(webapp.LOGIN_MAX_TOTAL):
        lim.failed(f"10.0.1.{i + 1}")
    monkeypatch.setattr(lim, "slow_seconds", lambda: 1)
    monkeypatch.setattr(webapp.time, "sleep", lambda s: None)
    assert lim.gate() is True                 # první pokus drží zámek
    assert lim.gate() is False                # souběžný druhý hned odmítnut (429), nečeká ve vlákně
    lim.done()
    assert lim.gate() is True
    lim.done()
