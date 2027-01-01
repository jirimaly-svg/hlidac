"""Stránka Upozornění do mobilu (1.23.0): upozornění do mobilu (Telegram, ntfy, noční klid, souhrny,
prahy signálu), hlídání Hlídače zvenku (healthchecks) a hlídání webů přestěhované z Nastavení.
POST adresy beze změny, formuláře vcelku, staré kotvy přesměrují, tokeny se do žádné stránky nedostanou."""
import html as htmllib
import json
import re
from html.parser import HTMLParser
from urllib.parse import unquote

import pytest
from fastapi.testclient import TestClient

from hlidac import notify, weby
from hlidac.web import presun, rejstrik

PW = "tajneheslo"
TG = "123456789:AAtajnyTelegramTokenXYZ0123456789abcd"
NTFY = "https://ntfy.sh/hlidac-TajneTemaNtfy987654321"
HC = "https://hc-ping.com/0b1c2d3e-tajna-adresa-4f5a6b7c8d9e"
GH = "github_pat_TajnyTokenGitHubu0123456789"
ROUTER = "Routerove-Heslo-7319"
ODDILY = ("notify", "zvenku", "weby")
# pole formuláře /settings/notify tak, jak byla v Nastavení do 1.22.0 (handler bere chybějící
# zaškrtávací pole jako vypnutí – žádné nesmí ubýt ani se přesunout do jiného formuláře)
POLE_NOTIFY = {"channel", "ntfy_url", "tg_token", "tg_chat", "detail", "new_device", "malware", "domains",
               "router", "sms_fwd", "health", "upload", "activity", "sensors", "lte_degraded", "lte_rsrp_db",
               "lte_snr_db", "quiet", "quiet_from", "quiet_to", "weekly", "daily", "daily_hour", "daily_night",
               "info_digest",
               "outage_min", "data_daily_mb", "health_url", "gui_password"}


@pytest.fixture()
def svc(tmp_path):
    (tmp_path / "hlidac.toml").write_text('[dns]\nport=53537\n', encoding="utf-8")
    from hlidac.__main__ import Services
    return Services(str(tmp_path))


@pytest.fixture()
def client(svc):
    from hlidac.web.app import create_app
    c = TestClient(create_app(svc))
    c.post("/setup", data={"password": PW, "password2": PW})
    return c


class _Formular(HTMLParser):
    """Pole jednoho formuláře (podle action) a data, která by z něj odeslal prohlížeč (jen zaškrtnutá
    políčka a vybraný přepínač, obsah textarea)."""

    def __init__(self, action):
        super().__init__()
        self.action, self.uvnitr, self.nazvy, self.data, self.atributy = action, False, set(), {}, {}
        self.textarea = None
        self.bez_jmena = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "form" and a.get("action") == self.action:
            self.uvnitr = True
        elif self.uvnitr and tag == "input":
            if not a.get("name"):
                self.bez_jmena.append(a)
                return
            self.nazvy.add(a["name"])
            self.atributy.setdefault(a["name"], a)
            if a.get("type") in ("checkbox", "radio") and "checked" not in a:
                return
            self.data[a["name"]] = a.get("value", "")
        elif self.uvnitr and tag == "textarea":
            self.textarea = a["name"]
            self.nazvy.add(a["name"])
            self.data[a["name"]] = ""

    def handle_data(self, data):
        if self.textarea:
            self.data[self.textarea] += data

    def handle_endtag(self, tag):
        if tag == "form":
            self.uvnitr = False
        elif tag == "textarea":
            self.textarea = None


def _formular(html, action):
    p = _Formular(action)
    p.feed(html)
    return p


def _nastavit(svc, sms=True):
    """Upozornění přes Telegram se vším možným zapnutým, ntfy téma, hlídání zvenku a dva weby."""
    for k, v in {"notify_channel": "telegram", "notify_tg_token": TG, "notify_tg_chat": "4242",
                 "notify_ntfy_url": NTFY, "notify_detail": "short", "notify_new_device": "1",
                 "notify_malware": "1", "notify_domains": "0", "notify_router": "1",
                 "notify_sms": "1" if sms else "0", "notify_health": "1", "notify_weekly": "1",
                 "notify_upload": "0", "notify_activity": "1", "notify_daily": "1", "notify_daily_hour": "0",
                 "notify_daily_night": "0", "notify_info_digest": "1", "notify_sensors": "0", "notify_lte_degraded": "1",
                 "notify_lte_rsrp_db": "9", "notify_lte_snr_db": "5", "notify_quiet": "1",
                 "notify_quiet_from": "23:15", "notify_quiet_to": "06:45", "notify_outage_min": "7",
                 "notify_data_daily_mb": "1500", "health_ping_url": HC,
                 "update_github_token": GH, "lte_router_password": ROUTER}.items():
        svc.db.set_setting(k, v)
    weby.save_sites(svc.db, [{"url": "https://ssz.example.cz", "name": "Správa SSZ"},
                             {"url": "https://sw.example.cz", "name": "StockWatcher"}])


def _vse(svc):
    with svc.db.session() as conn:
        return {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM settings")}


def test_stranka_mobil_ma_vsechny_oddily_a_hlavicku(svc, client):
    _nastavit(svc)
    html = client.get("/mobil").text
    for kotva in ODDILY:
        assert f'id="{kotva}"' in html and f'href="#{kotva}"' in html, kotva      # oddíl + řádek obsahu
    assert 'class="page-head"' in html
    assert "Posílá se: <strong>Telegram</strong>" in html
    assert "Noční klid: <strong>23:15–06:45</strong>" in html
    assert "Naposledy odesláno: <strong>od spuštění nic</strong>" in html
    assert "Hlídání zvenku: <strong>zapnuté</strong>" in html and "Hlídané weby: <strong>2</strong>" in html
    for action in ('action="/settings/notify"', 'formaction="/settings/notify/test"',
                   'formaction="/settings/notify/telegram-chat"', 'formaction="/settings/notify/show-topic"',
                   'formaction="/settings/notify/new-topic"', 'action="/settings/weby"'):
        assert action in html, action                                              # POST adresy beze změny
    assert 'id="autorefresh"' not in html                                          # formulář s heslem


def test_stranka_mobil_bez_nastaveni(client):
    html = client.get("/mobil").text
    for kotva in ODDILY:
        assert f'id="{kotva}"' in html, kotva
    assert "Posílá se: <strong>nikam (vypnuto)</strong>" in html
    assert "Noční klid: <strong>vypnutý</strong>" in html and "Hlídání zvenku: <strong>vypnuté</strong>" in html
    assert "Hlídané weby: <strong>0</strong>" in html


def test_formular_upozorneni_je_vcelku_a_tajemstvi_jako_driv(svc, client):
    _nastavit(svc)
    f = _formular(client.get("/mobil").text, "/settings/notify")
    assert f.nazvy == POLE_NOTIFY                                                   # ani jedno pole neubylo
    tok = f.atributy["tg_token"]
    assert tok["type"] == "password" and tok["autocomplete"] == "new-password" and "value" not in tok
    assert tok["placeholder"] == "token bota uložen"
    assert f.atributy["ntfy_url"]["value"] == ""                                    # téma se do pole nevypisuje
    assert f.atributy["gui_password"]["type"] == "password"
    stitek = [a for a in f.bez_jmena if a.get("autocomplete") == "username"]       # skryté jméno pro správce hesel
    assert len(stitek) == 1 and stitek[0]["value"] == "hlidac" and "readonly" in stitek[0]


def test_ulozeni_tam_a_zpet_nic_nezmeni(svc, client):
    _nastavit(svc)
    pred = _vse(svc)
    st_pred = notify.load_settings(svc.db)
    f = _formular(client.get("/mobil").text, "/settings/notify")
    assert "gui_password" in f.data and f.data["gui_password"] == ""             # jako prohlížeč, bez hesla
    r = client.post("/settings/notify", data=f.data, follow_redirects=False)
    assert r.status_code == 303
    loc = unquote(r.headers["location"])
    assert loc == "/mobil?msg=Nastavení upozornění uloženo&at=notify#notify", loc
    assert notify.load_settings(svc.db) == st_pred
    assert _vse(svc) == pred                                                        # nic se nezměnilo
    # hlídání webů: textarea tak, jak ji stránka vykreslí
    w = _formular(client.get("/mobil").text, "/settings/weby")
    assert w.nazvy == {"sites"}
    r = client.post("/settings/weby", data=w.data, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/mobil?msg=")
    assert r.headers["location"].endswith("#weby")
    assert _vse(svc) == pred


def test_bez_sms_ulozeni_tam_a_zpet_nic_nezmeni(svc, client):
    _nastavit(svc, sms=False)
    pred = _vse(svc)
    f = _formular(client.get("/mobil").text, "/settings/notify")
    assert "sms_fwd" not in f.data
    r = client.post("/settings/notify", data=f.data, follow_redirects=False)
    assert "uloženo" in unquote(r.headers["location"]) and _vse(svc) == pred


def test_citliva_zmena_dal_chce_heslo(svc, client):
    _nastavit(svc)
    data = _formular(client.get("/mobil").text, "/settings/notify").data
    pred = _vse(svc)
    for zmena in ({"channel": "ntfy"}, {"tg_chat": "666"}, {"health_url": "https://hc-ping.com/cizi"},
                  {"tg_token": "999999:CIZIcizi-CIZIcizi_CIZIcizi-CIZIcizi"}):
        r = client.post("/settings/notify", data=data | zmena, follow_redirects=False)
        loc = unquote(r.headers["location"])
        assert loc.startswith("/mobil?msg=Nic se neuložilo") and loc.endswith("#notify"), zmena
        assert "CIZI" not in loc and "666" not in loc and "cizi" not in loc
        assert _vse(svc) == pred
    # heslo do Hlídače jako token bota se neuloží (správce hesel)
    r = client.post("/settings/notify", data=data | {"tg_token": PW, "gui_password": PW}, follow_redirects=False)
    assert PW not in unquote(r.headers["location"]) and svc.db.get_setting("notify_tg_token") == TG


def test_post_presunutych_oddilu_vraci_na_mobil(svc, client, monkeypatch):
    monkeypatch.setattr(notify, "telegram_chat_id", lambda token: None)

    def post(url, **data):
        r = client.post(url, data=data, follow_redirects=False)
        assert r.status_code == 303, url
        return r.headers["location"]
    for loc, kotva in [(post("/settings/notify", channel="", detail="full"), "notify"),
                       (post("/settings/notify/test"), "notify"),
                       (post("/settings/notify/telegram-chat", tg_token=TG, gui_password=PW), "notify"),
                       (post("/settings/notify/new-topic"), "notify"),
                       (post("/settings/notify/show-topic", gui_password="spatne"), "notify"),
                       (post("/settings/weby", sites="https://ssz.example.cz SSZ"), "weby")]:
        assert re.fullmatch(rf"/mobil\?msg=[^#]+#{kotva}", loc), loc
        assert TG not in unquote(loc) and PW not in unquote(loc)                  # hláška bez zadaných hodnot


def test_ukazat_tema_ntfy_chce_heslo_a_vede_zpet_na_mobil(svc, client):
    _nastavit(svc)
    r = client.post("/settings/notify/show-topic", data={"gui_password": ""}, follow_redirects=False)
    assert r.status_code == 303 and NTFY not in unquote(r.headers["location"])
    r = client.post("/settings/notify/show-topic", data={"gui_password": "spatne"})
    assert NTFY not in r.text
    r = client.post("/settings/notify/show-topic", data={"gui_password": PW})
    assert NTFY in r.text and r.headers["cache-control"] == "no-store"
    assert "href='/mobil#notify'" in r.text and "/settings#notify" not in r.text


def test_chybny_vstup_vraci_na_mobil(client):
    for ref, kotva in (("http://testserver/settings#notify", "#notify"),          # stará záložka
                       ("http://testserver/settings#weby", "#weby"),
                       ("http://testserver/mobil#notify", "#notify")):
        r = client.post("/settings/notify", data={"outage_min": "abc"}, follow_redirects=False,
                        headers={"referer": ref})
        assert r.status_code == 303
        assert r.headers["location"].startswith("/mobil?msg=") and r.headers["location"].endswith(kotva), ref


def test_presunuto_a_stara_stranka_odkazuje(client):
    assert presun.PRESUNUTO[("/settings", "notify")] == "/mobil"
    assert presun.PRESUNUTO[("/settings", "weby")] == "/mobil"
    for cil in presun.PRESUNUTO.values():
        assert re.match(r"^/[a-z]", cil) and not cil.startswith("//"), cil
    html = client.get("/settings").text
    assert 'href="/mobil"' in html and "Přesunuto" in html
    m = re.search(r"var mapa = (\{.*?\}), kotva", html)
    assert m and json.loads(htmllib.unescape(m.group(1))) == presun.z_stranky("/settings")
    for kotva in ("notify", "weby", "zvenku"):
        assert f'id="{kotva}"' not in html, kotva                                   # id jen na jedné stránce
    assert 'action="/settings/notify"' not in html and 'action="/settings/weby"' not in html
    mobil = client.get("/mobil").text
    for (stara, kotva), nova in presun.PRESUNUTO.items():
        if nova == "/mobil":
            assert f'id="{kotva}"' in mobil, kotva


def test_tajemstvi_nejsou_v_zadne_strance(svc, client):
    _nastavit(svc)
    tema = NTFY.rsplit("/", 1)[1]
    for path in ("/mobil", "/settings", "/", "/kde", "/kde?q=telegram", "/domains?q=ntfy", "/stav"):
        html = client.get(path).text
        for tajne in (TG, TG.split(":")[1], tema, tema[-12:], GH, ROUTER):
            assert tajne not in html, (path, tajne[:6])
        if path != "/mobil":
            assert HC not in html, path
    # adresa hlídání zvenku je jako dřív jen hodnotou svého pole (uživatel ji tam vložil a může ji opravit)
    html = client.get("/mobil").text
    pole = f'name="health_url" value="{HC}"'
    assert pole in html and html.replace(pole, "").count(HC.rsplit("/", 1)[1]) == 0
    assert "hc-ping.com" in client.get("/settings").text                           # Soukromí: jen jméno služby


def test_menu_ochrana(client):
    html = client.get("/mobil").text
    menu = html[html.index('<aside class="side"'):html.index("</aside>")]
    skupina = menu[menu.index("Ochrana"):menu.index("Domov")]
    assert skupina.index('href="/alerts"') < skupina.index('href="/mobil"') < skupina.index('href="/blokovani"')
    assert 'href="/mobil" aria-current="page"' in skupina
    assert "#notify" not in menu and "#weby" not in menu
    for href in re.findall(r'class="side-item[^"]*" href="([^"]+)"', menu):
        assert client.get(htmllib.unescape(href).split("#")[0]).status_code == 200, href


def test_rejstrik_vede_na_mobil(client):
    for nazev, kotva in (("Upozornění do mobilu", "notify"), ("Telegram", "notify"), ("ntfy", "notify"),
                         ("Noční klid", "notify"), ("Denní souhrn do mobilu", "notify"),
                         ("Hlídání Hlídače zvenku", "zvenku"), ("Hlídání webů", "weby")):
        p = next(p for p in rejstrik.POLOZKY if p.nazev == nazev)
        assert (p.url, p.kotva) == ("/mobil", kotva), nazev
    assert rejstrik.hledej("telegram")[0].odkaz == "/mobil#notify"
    assert rejstrik.hledej("healthchecks")[0].odkaz == "/mobil#zvenku"
    assert rejstrik.hledej("Nastavení → Upozornění")[0].odkaz == "/mobil#notify"      # starý text
    assert rejstrik.hledej("Nastavení → Hlídání webů")[0].odkaz == "/mobil#weby"
    assert rejstrik.hledej("nocni klid")[0].odkaz == "/mobil#notify"
    assert rejstrik.hledej("denni souhrn")[0].odkaz == "/mobil#notify"
    html = client.get("/mobil").text
    for kotva in ("notify", "zvenku", "weby"):
        assert f'id="{kotva}"' in html


def test_odkazy_jinde_vedou_na_mobil(client):
    from pathlib import Path
    sablona = (Path(presun.__file__).parent / "templates" / "router.html").read_text(encoding="utf-8")
    assert 'href="/mobil#notify"' in sablona and "/settings#notify" not in sablona   # SMS z routeru
    assert 'href="/mobil#notify"' in client.get("/souhrny").text


def test_zkusebni_verze_bez_hlidani_webu(svc):
    from hlidac.web.app import create_app
    svc.cfg.trial = True
    c = TestClient(create_app(svc))
    c.post("/setup", data={"password": PW, "password2": PW})
    html = c.get("/mobil").text
    assert 'id="notify"' in html and "po každém spuštění" in html
    assert 'id="weby"' not in html and "Hlídané weby" not in html                 # jako dřív v Nastavení


def test_mobil_se_neuklada_do_mezipameti(svc, client):
    _nastavit(svc)
    r = client.get("/mobil")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"   # ping URL, chat ID


def test_hlaska_z_webu_je_u_panelu_webu(client):
    r = client.post("/settings/weby", data={"sites": "https://ssz.example.cz SSZ"}, follow_redirects=False)
    loc = r.headers["location"]
    assert loc.startswith("/mobil?msg=") and loc.endswith("&at=weby#weby"), loc
    html = client.get(loc).text
    panel = html[html.index('id="weby"'):]
    assert "Hlídané weby uloženy (1)" in panel                                     # hláška u oddílu webů
    assert "Hlídané weby uloženy" not in html[:html.index('id="weby"')]           # ne nahoře ani u notify
    html = client.get("/mobil?msg=x&at=nesmysl").text                              # neznámé at = hláška nahoře
    assert '<div class="info-banner">x</div>' in html[:html.index('id="notify"')]


def test_zkusebni_verze_skryje_aktualizace_a_weby(svc):
    """Pojistka na přesunutý {% if not trial %} (do 1.23.0 v settings.html u #update, od 1.24.0
    na stránce /aktualizace: ve zkušební verzi vysvětlení místo formulářů)."""
    from hlidac.web.app import create_app
    svc.cfg.trial = True
    c = TestClient(create_app(svc))
    c.post("/setup", data={"password": PW, "password2": PW})
    nastaveni = c.get("/settings").text
    assert 'id="update"' not in nastaveni and 'id="oui"' in nastaveni
    assert 'id="backup"' in c.get("/zalohy").text                                  # zálohy i ve zkušební verzi
    assert 'action="/settings/update/' not in c.get("/aktualizace").text
    assert 'id="weby"' not in c.get("/mobil").text
    svc.cfg.trial = False
    c2 = TestClient(create_app(svc))
    c2.post("/login", data={"password": PW})
    assert 'id="update"' in c2.get("/aktualizace").text and 'id="weby"' in c2.get("/mobil").text
