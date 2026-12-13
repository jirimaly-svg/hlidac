"""Rejstřík „Kde co najdu“ (1.19.0): každá položka vede na existující stránku a oddíl,
hledání v hlavičce ukazuje i funkce, /kde je v menu a Stav ukazuje velikost databáze."""
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from hlidac.web import rejstrik

TEMPLATES = Path(__file__).resolve().parents[1] / "hlidac" / "web" / "templates"

# Oddíly, které stránka vykreslí jen s daty (měření LTE, počítadlo dat routeru). Pro ně se
# ověří, že kotva je v šabloně stránky; „Pustit mě do routeru“ se ověří i vykreslením se zapnutým měřením.
JEN_S_DATY = {("/connection", "signal"): "connection.html", ("/connection", "vypadky"): "connection.html",
              ("/connection", "data"): "connection.html", ("/connection", "priciny"): "connection.html",
              ("/pocasi", "televize"): "pocasi.html", ("/pocasi", "rozbor"): "pocasi.html"}
# „do-routeru“ je od 1.22.0 na /router vždy; televize jen s měřením tuneru, rozbor jen se zapnutým počasím (1.25.0)


@pytest.fixture()
def svc(tmp_path):
    (tmp_path / "hlidac.toml").write_text('[dns]\nport=53532\n', encoding="utf-8")
    from hlidac.__main__ import Services
    return Services(str(tmp_path))


@pytest.fixture()
def client(svc):
    from hlidac.web.app import create_app
    c = TestClient(create_app(svc))
    c.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    return c


def test_kazda_polozka_vede_na_stranku_a_oddil(client):
    stranky = {}
    for p in rejstrik.POLOZKY:
        if p.url not in stranky:
            r = client.get(p.url)
            assert r.status_code == 200, p.odkaz
            stranky[p.url] = r.text
        if not p.kotva:
            continue
        if (p.url.split("?")[0], p.kotva) in JEN_S_DATY:
            src = (TEMPLATES / JEN_S_DATY[(p.url, p.kotva)]).read_text(encoding="utf-8")
            assert f'id="{p.kotva}"' in src, p.odkaz
        else:
            assert f'id="{p.kotva}"' in stranky[p.url], p.odkaz


def test_pustit_me_do_routeru_ma_kotvu(svc, client):
    svc.db.set_setting("lte_enabled", "1")
    svc.db.set_setting("lte_router_password", "nejake-heslo")
    html = client.get("/router").text                     # od 1.22.0 na stránce Router
    assert 'id="do-routeru"' in html and "Pustit mě do routeru" in html
    assert "nejake-heslo" not in html


def test_rejstrik_je_uplny_a_bez_duplicit():
    nazvy = [p.nazev for p in rejstrik.POLOZKY]
    assert len(nazvy) == len(set(nazvy))
    assert all(p.skupina in rejstrik.SKUPINY for p in rejstrik.POLOZKY)
    for hledane in ["Pustit mě do routeru", "Heslo k routeru", "Velikost databáze", "Zablokované dotazy za 24 h",
                    "Telegram", "ntfy", "Token GitHubu", "Vrátit předchozí verzi", "Kontrola po aktualizaci",
                    "Kopie záloh na flashku", "Obnova ze zálohy", "Proč je DNS pomalé", "Mapa srážek",
                    "Wake-on-LAN (probuzení počítače)", "Změna hesla do Hlídače", "Databáze výrobců zařízení"]:
        assert hledane in nazvy, hledane


def test_hledani_bez_diakritiky_a_podle_starych_textu():
    assert rejstrik.hledej("router")[0].nazev == "Pustit mě do routeru"
    assert any(p.kotva == "backup" for p in rejstrik.hledej("zaloha"))
    assert rejstrik.hledej("Nastavení → Zálohy")[0].odkaz == "/zalohy#backup"          # 1.24.0
    assert rejstrik.hledej("Nastavení → Hlídání webů")[0].odkaz == "/mobil#weby"      # 1.23.0
    assert rejstrik.hledej("telegram")[0].odkaz == "/mobil#notify"
    assert rejstrik.hledej("") == [] and rejstrik.hledej("x") == []
    assert rejstrik.hledej("google.com") == []


def test_hledani_v_hlavicce_ukaze_funkce(client):
    html = client.get("/domains?q=router").text
    assert "Funkce Hlídače" in html and "Pustit mě do routeru" in html and 'href="/router#do-routeru"' in html
    assert "Funkce Hlídače" not in client.get("/domains?q=google.com").text
    assert "Funkce Hlídače" not in client.get("/domains").text


def test_stranka_kde_a_menu(client):
    html = client.get("/kde").text
    for s in rejstrik.SKUPINY:
        assert s in html
    assert 'href="/zalohy#backup"' in html and "Nastavení → Zálohy" in html
    assert 'href="/kde"' in client.get("/").text          # položka v menu
    html = client.get("/kde?q=zaloha").text
    assert "Nalezeno" in html and "Obnova ze zálohy" in html


def test_stav_ukazuje_databazi_z_mezipameti(svc, client):
    html = client.get("/stav").text
    assert 'id="databaze"' in html and "Uchovává" in html and f"{svc.cfg.retention_days} dní" in html
    # druhé načtení už nepočítá dotazy znovu
    pocet = []
    puvodni = svc.db.connect

    def connect():
        conn = puvodni()
        conn.set_trace_callback(lambda sql: pocet.append(sql) if "COUNT(*) FROM dns_queries" in sql else None)
        return conn
    svc.db.connect = connect
    client.get("/stav")
    assert pocet == []
