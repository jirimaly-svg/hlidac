"""Úklid menu a jednotná hlavička (1.25.0): v menu jen stránky (žádné #kotvy), každá položka se
vykreslí (i ve zkušební verzi), oddíly stránek jsou v řádku „Na stránce“ a vedou na existující id,
Telemetrie je záložka na Doménách, odznaky zůstaly a hlavička nepřidala žádný dotaz do databáze."""
import html as htmllib
import re
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from hlidac import store

TEMPLATES = Path(__file__).resolve().parents[1] / "hlidac" / "web" / "templates"
PW = "tajneheslo"

MENU = [("Přehled", [("/", "Přehled")]),
        ("Síť", [("/devices", "Zařízení"), ("/sit", "Provoz sítě"), ("/domains", "Domény"),
                 ("/mapa-wifi", "Mapa Wi-Fi")]),
        ("Internet a router", [("/connection", "Připojení"), ("/router", "Router"),
                               ("/porovnani", "LTE, nebo Starlink?")]),
        ("Ochrana", [("/alerts", "Upozornění"), ("/mobil", "Upozornění do mobilu"), ("/blokovani", "Blokování")]),
        ("Domov", [("/pocasi", "Počasí"), ("/cidla", "Čidla")]),
        ("Historie", [("/souhrny", "Týdenní souhrny"), ("/trendy", "Trendy")]),
        ("Systém", [("/stav", "Stav systému"), ("/zalohy", "Zálohy"), ("/aktualizace", "Aktualizace"),
                    ("/zmeny", "Co je nového"), ("/settings", "Nastavení"), ("/kde", "Kde co najdu")])]

# Stránky s hlavičkou page_head a řádkem „Na stránce“.
S_HLAVICKOU = ["/connection", "/pocasi", "/stav", "/devices", "/domains?q=router", "/sit",     # /domains bez hledání nemá oddíly
               "/router", "/blokovani", "/mobil", "/zalohy", "/kde"]


def _svc(tmp_path, trial=False):
    (tmp_path / "hlidac.toml").write_text('[dns]\nport=53541\n', encoding="utf-8")
    from hlidac.__main__ import Services
    svc = Services(str(tmp_path))
    svc.cfg.trial = trial
    return svc


def _client(svc):
    from hlidac.web.app import create_app
    c = TestClient(create_app(svc))
    c.post("/setup", data={"password": PW, "password2": PW})
    return c


@pytest.fixture()
def svc(tmp_path):
    return _svc(tmp_path)


@pytest.fixture()
def client(svc):
    return _client(svc)


def _menu(html):
    return html[html.index('<aside class="side"'):html.index("</aside>")]


def _hrefs(menu):
    return [htmllib.unescape(h) for h in re.findall(r'class="side-item[^"]*" href="([^"]+)"', menu)]


def test_menu_presne_podle_planu_a_bez_kotev(client):
    menu = _menu(client.get("/").text)
    assert _hrefs(menu) == [href for _, polozky in MENU for href, _ in polozky]
    assert re.findall(r'<div class="side-head">([^<]+)</div>', menu) == [s for s, _ in MENU[1:]]
    for _, polozky in MENU:
        for href, label in polozky:
            assert f'href="{href}"' in menu and f"<span>{label}</span>" in menu, label
    for href in _hrefs(menu):
        assert "#" not in href, href
    assert "Telemetrie a sledování" not in menu and "Signál a odezva" not in menu
    assert "Výpadky" not in menu and "Spotřeba dat" not in menu and "Mapa srážek" not in menu


@pytest.mark.parametrize("trial", [False, True])
def test_kazda_polozka_menu_se_vykresli(tmp_path, trial):
    c = _client(_svc(tmp_path, trial))
    for href in _hrefs(_menu(c.get("/").text)):
        r = c.get(href)
        assert r.status_code == 200, href
        menu = _menu(r.text)                                       # i stránka sama má menu se zvýrazněním
        assert 'aria-current="page"' in menu, href
        if trial:
            assert "Zkušební verze" in r.text, href


def test_aktualizace_dal_bez_maker_a_s_novym_menu(client):
    s = re.sub(r"\{#.*?#\}", "", (TEMPLATES / "aktualizace.html").read_text(encoding="utf-8"), flags=re.S)
    assert "_macros" not in s and "page_head" not in s and "import" not in s
    assert "page_head" not in (TEMPLATES / "base.html").read_text(encoding="utf-8")
    r = client.get("/aktualizace")
    assert r.status_code == 200 and 'id="update"' in r.text
    assert 'href="/aktualizace" aria-current="page"' in _menu(r.text)


def test_telemetrie_je_zalozka_na_domenach(client):
    html = client.get("/domains").text
    assert 'href="/domains?category=privacy"' not in _menu(html)
    assert 'href="/domains?category=privacy">Telemetrie a sledování</a>' in html     # záložka na stránce
    html = client.get("/domains?category=privacy").text
    assert 'href="/domains?category=privacy" aria-current="page">Telemetrie a sledování' in html
    assert 'href="/domains" aria-current="page"><span>Domény</span>' in _menu(html)   # v menu svítí Domény
    assert 'href="/blokovani"' in html


def test_odznaky_v_menu_zustaly(svc, client):
    now = int(time.time())
    with svc.db.session() as conn:
        d = store.upsert_device(conn, "192.168.1.77", "aa:bb:cc:dd:ee:77", now)
        conn.execute("UPDATE devices SET known=0, is_self=0 WHERE id=?", (d,))
        store.add_alert(conn, "test", "info", "Zkušební upozornění")
    menu = _menu(client.get("/stav").text)
    assert '<span class="side-badge bad">1 neznámé</span>' in menu
    alerts = menu[menu.index('href="/alerts"'):]
    assert re.match(r'href="/alerts"><span>Upozornění</span><span class="side-badge ">1</span>', alerts), alerts[:120]


def _na_strance(html):
    m = re.search(r'<nav class="small" aria-label="Na stránce".*?</nav>', html, flags=re.S)
    assert m, "chybí řádek Na stránce"
    return re.findall(r'href="#([^"]+)"', m.group(0))


def _over_toc(c, path):
    r = c.get(path)
    assert r.status_code == 200, path
    kotvy = _na_strance(r.text)
    assert kotvy, path
    for k in kotvy:
        assert f'id="{k}"' in r.text, (path, k)
    return kotvy


def test_obsah_stranky_vede_na_existujici_oddily(svc, client):
    for path in S_HLAVICKOU:
        _over_toc(client, path)
    assert "signal" not in _over_toc(client, "/connection")         # bez měření oddíly s grafy nejsou
    # s daty: měření LTE a nastavená obec
    with svc.db.session() as conn:
        conn.execute("INSERT INTO lte_measurements(ts, rsrp, snr, latency_ms, verdict, source) "
                     "VALUES(?,?,?,?,?,?)", (int(time.time()) - 60, -90.0, 12.0, 40.0, "OK", "hlidac"))
    svc.db.set_setting("weather_lat", "49.37")
    svc.db.set_setting("weather_lon", "15.37")
    svc.db.set_setting("weather_place", "Kamenice")
    kotvy = _over_toc(client, "/connection")
    for k in ("signal", "priciny", "vypadky", "pocasi", "import"):
        assert k in kotvy, k
    kotvy = _over_toc(client, "/pocasi")
    for k in ("predpoved", "mapa", "vyhled", "stanice", "pocasi"):
        assert k in kotvy, k
    assert "Kamenice" in client.get("/pocasi").text


def test_oddily_jen_s_daty_jsou_v_sablone():
    """Oddíly, které stránka ukáže jen s daty – kotva musí být v šabloně a v řádku obsahu podmíněně."""
    conn = (TEMPLATES / "connection.html").read_text(encoding="utf-8")
    for k in ("data", "signal", "priciny", "vypadky", "import"):
        assert f'id="{k}"' in conn and f"('{k}'," in conn, k
    poc = (TEMPLATES / "pocasi.html").read_text(encoding="utf-8")
    for k in ("predpoved", "mapa", "historie", "vyhled", "presnost", "stanice", "televize", "rozbor"):
        assert f'id="{k}"' in poc and f"('{k}'," in poc, k
    dev = (TEMPLATES / "devices.html").read_text(encoding="utf-8")
    for k in ("pripojeno", "seznam", "historie"):
        assert f'id="{k}"' in dev and f"('{k}'," in dev, k


def test_rejstrik_vede_na_oddily_pripojeni_a_pocasi():
    from hlidac.web import rejstrik
    odkazy = {p.odkaz for p in rejstrik.POLOZKY}
    for o in ("/connection", "/connection#signal", "/connection#vypadky", "/connection#data", "/connection#priciny",
              "/connection#import", "/pocasi#predpoved", "/pocasi#mapa", "/pocasi#historie", "/pocasi#vyhled",
              "/pocasi#presnost", "/pocasi#stanice", "/pocasi#pocasi", "/pocasi#televize", "/pocasi#rozbor"):
        assert o in odkazy, o
    assert rejstrik.hledej("Signál a odezva")[0].url == "/connection"          # starý název v menu


# Počet SQL příkazů při druhém načtení (mezipaměť zahřátá) před úklidem menu (1.24.0) – hlavička
# stránky bere jen data, která stránka už má, takže nesmí přibýt ani jeden dotaz a žádný COUNT nad dns_queries.
PRED = {"/": (26, 3), "/connection": (39, 0), "/stav": (23, 0), "/pocasi": (40, 0), "/devices": (9, 2),   # /: +3 čidla a Dnes doma (1.43.1), /pocasi: +2 zahrada a deník (1.39.0), /stav: +1 výpadky proudu (1.26.0), /connection: +1 mapa LTE (1.35.0)
        "/domains": (6, 0), "/sit": (16, 6)}


def test_hlavicka_nepridala_dotazy_do_databaze(svc, client):
    seen = []
    puvodni = svc.db.connect

    def connect():
        conn = puvodni()
        conn.set_trace_callback(seen.append)
        return conn
    svc.db.connect = connect
    for path, (vse, pocty) in PRED.items():
        client.get(path)
        seen.clear()
        assert client.get(path).status_code == 200
        count_dns = [s for s in seen if "COUNT(" in s and "dns_queries" in s]
        assert len(count_dns) <= pocty, (path, count_dns)
        assert len(seen) <= vse, (path, len(seen))
