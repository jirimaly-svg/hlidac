"""Stránka Router (1.22.0): Pustit mě do routeru, nastavení měření s heslem k routeru (vcelku),
SMS, buňka LTE, síla Wi-Fi u zařízení a Zabezpečení routeru přestěhované z Připojení a Nastavení.
POST adresy beze změny, staré kotvy přesměrují, heslo ani tokeny se do žádné stránky nedostanou."""
import html as htmllib
import json
import re
import time
from html.parser import HTMLParser
from urllib.parse import unquote

import pytest
from fastapi.testclient import TestClient

from hlidac import lte
from hlidac.web import presun, rejstrik

HESLO = "Routerove-Heslo-7319"
TG = "123456789:AAtajnyTelegramTokenXYZ0123456789abcd"
GH = "github_pat_TajnyTokenGitHubu0123456789"
ODDILY = ("do-routeru", "nastaveni", "router", "sms", "bunka", "wifi-signal")
# pole formuláře Nastavení měření tak, jak byla na /connection do 1.21.0 (handler bere chybějící pole jako vypnutí)
POLE_MERENI = {"enabled", "router_url", "password", "clear_password", "interval", "speedtest_minutes", "speedtest_mb"}
# jediný povolený rozdíl oproti 1.21.0: štítek pro správce hesel (handler ho ignoruje)
STITEK = "router_login"


@pytest.fixture()
def svc(tmp_path):
    (tmp_path / "hlidac.toml").write_text('[dns]\nport=53536\n', encoding="utf-8")
    from hlidac.__main__ import Services
    return Services(str(tmp_path))


@pytest.fixture()
def client(svc):
    from hlidac.web.app import create_app
    c = TestClient(create_app(svc))
    c.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    return c


class _Formular(HTMLParser):
    """Pole jednoho formuláře (podle action) tak, jak by ho odeslal prohlížeč (jen zaškrtnutá políčka)."""

    def __init__(self, action):
        super().__init__()
        self.action, self.uvnitr, self.nazvy, self.data, self.atributy = action, False, set(), {}, {}

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "form" and a.get("action") == self.action:
            self.uvnitr = True
        elif self.uvnitr and tag == "input" and a.get("name"):
            self.nazvy.add(a["name"])
            self.atributy[a["name"]] = a
            if a.get("type") == "checkbox" and "checked" not in a:
                return
            self.data[a["name"]] = a.get("value", "")

    def handle_endtag(self, tag):
        if tag == "form":
            self.uvnitr = False


def _formular(html, action):
    p = _Formular(action)
    p.feed(html)
    return p


def _zapnout_mereni(svc):
    svc.db.set_setting("lte_enabled", "1")
    svc.db.set_setting("lte_router_password", HESLO)
    svc.db.set_setting("lte_interval", "120")
    svc.db.set_setting("lte_speedtest_minutes", "240")
    svc.db.set_setting("lte_speedtest_mb", "7")


def test_stranka_router_ma_vsechny_oddily_a_hlavicku(svc, client):
    _zapnout_mereni(svc)
    html = client.get("/router").text
    for kotva in ODDILY:
        assert f'id="{kotva}"' in html and f'href="#{kotva}"' in html, kotva      # oddíl + řádek obsahu
    assert 'class="page-head"' in html and "Přihlášení k routeru: <strong>nastavené</strong>" in html
    assert "Poslední čtení routeru" in html and "Zabezpečení: <strong>nezkontrolováno</strong>" in html
    assert "Pustit mě do routeru (5 min)" in html
    for action in ('/connection/router-break"', '/connection/settings"', '/connection/measure"',
                   '/settings/router-check"', '/settings/router-firmware"'):
        assert action in html, action                                             # POST adresy beze změny
    assert 'id="autorefresh"' not in html                                         # žádná automatická obnova


def test_stranka_router_bez_nastaveni(client):
    html = client.get("/router").text
    for kotva in ODDILY:
        assert f'id="{kotva}"' in html, kotva                                     # kotvy fungují i bez hesla
    assert "Přihlášení k routeru: <strong>nenastavené</strong>" in html
    assert "Poslední čtení routeru: <strong>za 7 dní žádné</strong>" in html


def test_hlavicka_zabezpeceni_a_posledni_cteni(svc, client):
    _zapnout_mereni(svc)
    svc.db.set_setting("router_config", json.dumps({"ts": int(time.time()), "wifi": [], "guest": [False],
                                                   "wps": True, "remote": False}))
    with svc.db.session() as conn:
        lte.save(conn, lte.now() - 120, {"latency_ms": 40.0, "loss_pct": 0, "jitter_ms": 3.0, "rsrp": -90.0})
    html = client.get("/router").text
    assert "Zabezpečení: <strong>2 v pořádku · 1 zkontroluj</strong>" in html     # host vypnuto, vzdálená ne / WPS
    m = re.search(r"Poslední čtení routeru: <strong>([^<]+)</strong>", html)
    assert m and "žádné" not in m.group(1)


def test_formular_mereni_je_vcelku_a_ulozeni_nic_nezmeni(svc, client):
    _zapnout_mereni(svc)
    f = _formular(client.get("/router").text, "/connection/settings")
    assert f.nazvy == POLE_MERENI | {STITEK}                                      # ani jedno pole neubylo
    heslo = f.atributy["password"]
    assert heslo["type"] == "password" and heslo["autocomplete"] == "new-password"
    assert "value" not in heslo and heslo["placeholder"].startswith("uloženo")
    assert "clear_password" not in f.data                                         # nezaškrtnuté
    r = client.post("/connection/settings", data=f.data, follow_redirects=False)  # jako prohlížeč: Uložit beze změn
    assert r.status_code == 303 and r.headers["location"].startswith("/router?msg=")
    assert r.headers["location"].endswith("#nastaveni")
    st = lte.load_settings(svc.db)
    assert (st.enabled, st.interval, st.speedtest_minutes, st.speedtest_mb, st.password) == (True, 120, 240, 7, HESLO)
    assert not any(k in client.get("/connection").text for k in ('action="/connection/settings"', 'id="nastaveni"'))


def test_zmena_adresy_routeru_smaze_heslo(svc, client):
    _zapnout_mereni(svc)
    data = _formular(client.get("/router").text, "/connection/settings").data
    r = client.post("/connection/settings", data=data | {"router_url": "http://192.168.8.1"}, follow_redirects=False)
    assert svc.db.get_setting("lte_router_password") == ""
    loc = unquote(r.headers["location"])
    assert loc.startswith("/router?msg=") and "zadej znovu heslo" in loc and loc.endswith("#nastaveni")
    assert "192.168.8.1" not in loc and HESLO not in loc
    page = client.get("/router").text
    assert "Přihlášení k routeru: <strong>nenastavené</strong>" in page


def test_post_presunutych_oddilu_vraci_na_router(svc, client):
    def post(url, **data):
        r = client.post(url, data=data, follow_redirects=False)
        assert r.status_code == 303, url
        return r.headers["location"]
    for loc, kotva in [(post("/connection/settings", enabled="1", router_url="http://192.168.1.1",
                             password=HESLO, interval="60"), "nastaveni"),
                       (post("/connection/measure"), "nastaveni"),
                       (post("/settings/router-check"), "router"),
                       (post("/settings/router-firmware", enabled="1", action="save"), "router"),
                       (post("/settings/router-firmware", action="save"), "router")]:
        assert re.fullmatch(rf"/router\?msg=[^#]+#{kotva}", loc), loc
        assert HESLO not in unquote(loc)                                          # hláška bez zadaných hodnot
    assert post("/connection/router-break", action="start", back="router").startswith("/router?msg=")
    assert post("/connection/router-break", action="end", back="nesmysl").startswith("/connection?msg=")


@pytest.mark.parametrize("back", ["//evil.example", "https://x", "home"])
def test_router_break_cizi_back_vede_na_connection(client, back):
    r = client.post("/connection/router-break", data={"action": "start", "back": back}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/connection?msg=")


def test_adresa_s_heslem_neni_v_hlavicce(svc, client):
    svc.db.set_setting("lte_router_url", "http://admin:Tajne99@192.168.1.1")
    html = client.get("/router").text
    head = html[html.index('<div class="page-head">'):html.index('id="do-routeru"')]
    assert "Router: <strong>192.168.1.1</strong>" in head and "Tajne99" not in head and "admin" not in head
    # jediný výskyt: hodnota pole router_url (formulář 1:1, uživatel ji tam sám zadal)
    pole = 'name="router_url" value="http://admin:Tajne99@192.168.1.1"'
    assert pole in html and html.replace(pole, "").count("Tajne99") == 0


def test_presunuto_jen_mistni_cesty():
    for cil in presun.PRESUNUTO.values():
        assert re.match(r"^/[a-z]", cil) and not cil.startswith("//"), cil


def test_stitek_pro_spravce_hesel(svc, client):
    _zapnout_mereni(svc)
    f = _formular(client.get("/router").text, "/connection/settings")
    a = f.atributy[STITEK]
    assert a["type"] == "text" and a["autocomplete"] == "username" and "readonly" in a
    assert a["value"] == "router" and a["value"] not in (HESLO, "tajneheslo")
    r = client.post("/connection/settings", data=f.data, follow_redirects=False)     # handler ho ignoruje
    assert r.status_code == 303 and lte.load_settings(svc.db).password == HESLO


def test_heslo_k_routeru_nesmi_byt_heslo_do_hlidace(svc, client):
    _zapnout_mereni(svc)
    pred = {k: svc.db.get_setting(k) for k in ("lte_enabled", "lte_router_url", "lte_router_password",
                                               "lte_interval", "lte_speedtest_minutes", "lte_speedtest_mb")}
    r = client.post("/connection/settings", data={"enabled": "", "router_url": "http://10.0.0.1",
                                                  "password": "tajneheslo", "interval": "300",
                                                  "speedtest_minutes": "0", "speedtest_mb": "1"},
                    follow_redirects=False)
    loc = r.headers["location"]
    assert r.status_code == 303 and loc.startswith("/router?msg=") and loc.endswith("#nastaveni")
    assert "tajneheslo" not in unquote(loc) and "stejné jako heslo do Hlídače" in unquote(loc)
    po = {k: svc.db.get_setting(k) for k in pred}
    assert po == pred                                                             # nic se neuložilo


def test_chybny_vstup_vraci_na_router(client):
    r = client.post("/connection/settings", data={"interval": "abc"}, follow_redirects=False,
                    headers={"referer": "http://testserver/router"})
    assert r.status_code == 303 and r.headers["location"].startswith("/router?msg=")
    r = client.post("/connection/settings", data={"interval": "abc"}, follow_redirects=False,
                    headers={"referer": "http://testserver/connection#nastaveni"})   # stará záložka
    assert r.headers["location"].startswith("/router?msg=") and r.headers["location"].endswith("#nastaveni")


def test_stare_stranky_odkazuji_a_maji_skript(client):
    for stara in ("/connection", "/settings"):
        html = client.get(stara).text
        assert 'href="/router"' in html and "Přesunuto" in html, stara
        m = re.search(r"var mapa = (\{.*?\}), kotva", html)
        assert m and json.loads(htmllib.unescape(m.group(1))) == presun.z_stranky(stara), stara
        for kotva in presun.z_stranky(stara):
            if presun.z_stranky(stara)[kotva] == "/router":
                assert f'id="{kotva}"' not in html, (stara, kotva)                 # id jen na jedné stránce
    assert presun.z_stranky("/connection") == {k: "/router" for k in ("do-routeru", "nastaveni", "sms", "wifi-signal")}
    assert presun.z_stranky("/settings")["router"] == "/router"


def test_get_router_routeru_necte(svc, client, monkeypatch):
    _zapnout_mereni(svc)

    def nesmi(*a, **k):
        raise AssertionError("GET /router nesmí číst router ani měřit")
    for name in ("measure", "reload", "check_config_now", "router_break", "router_break_end"):
        monkeypatch.setattr(svc.lte, name, nesmi)
    monkeypatch.setattr(lte, "RouterSignal", nesmi)
    assert client.get("/router").status_code == 200


def test_tajemstvi_nejsou_v_zadne_strance(svc, client):
    _zapnout_mereni(svc)
    svc.db.set_setting("notify_tg_token", TG)
    svc.db.set_setting("notify_tg_chat", "12345")
    svc.db.set_setting("notify_channel", "telegram")
    svc.db.set_setting("update_github_token", GH)
    svc.lte.router_auth_paused = True                       # i s hláškou „Router odmítl heslo“
    for path in ("/router", "/connection", "/settings", "/", "/kde", "/kde?q=heslo", "/domains?q=router"):
        html = client.get(path).text
        for tajne in (HESLO, TG, GH, TG.split(":")[1]):
            assert tajne not in html, (path, tajne[:6])


def test_menu_internet_a_router(client):
    html = client.get("/router").text
    menu = html[html.index('<aside class="side"'):html.index("</aside>")]
    skupina = menu[menu.index("Internet a router"):menu.index("Historie")]
    assert skupina.index('href="/connection#signal"') < skupina.index('href="/router"')
    assert 'href="/router" aria-current="page"' in skupina
    assert 'href="/connection#sms"' not in menu
    for href in re.findall(r'class="side-item[^"]*" href="([^"]+)"', menu):
        assert client.get(htmllib.unescape(href).split("#")[0]).status_code == 200, href


def test_rejstrik_vede_na_router():
    for nazev in ("Pustit mě do routeru", "Heslo k routeru", "Zabezpečení routeru (WPS, firmware)", "SMS z routeru",
                  "Buňka LTE", "Síla Wi-Fi u zařízení", "Router"):
        p = next(p for p in rejstrik.POLOZKY if p.nazev == nazev)
        assert p.url == "/router", nazev
    assert rejstrik.hledej("wps")[0].odkaz == "/router#router"
    assert rejstrik.hledej("Nastavení → Zabezpečení routeru")[0].odkaz == "/router#router"
    assert rejstrik.hledej("adresa routeru")[0].odkaz == "/router#nastaveni"
    assert rejstrik.hledej("router")[0].nazev == "Pustit mě do routeru"


def test_prehled_zadat_nove_heslo_vede_na_router(svc, client):
    _zapnout_mereni(svc)
    svc.lte.router_auth_paused = True
    assert 'href="/router#nastaveni"' in client.get("/").text
