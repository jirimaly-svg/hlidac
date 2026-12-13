"""Stránky Zálohy (/zalohy) a Aktualizace (/aktualizace) a oddíl Stav Hlídače na /stav (1.24.0).

Oddíly se přestěhovaly z Nastavení vcelku: stejná id, stejné POST adresy (/settings/backup/…,
/settings/update/…, /settings/scan), stejná pole a ověření hesla. Aktualizace je pojistka pro návrat
na předchozí verzi – šablona nesmí používat nic kromě base.html a musí se vykreslit v každém stavu."""
import html as htmllib
import io
import json
import re
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote

import pytest
from fastapi.testclient import TestClient

from hlidac import backup, update
from hlidac.web import kontext, presun, rejstrik

PW = "tajneheslo"
GH = "github_pat_TajnyTokenGitHubu0123456789abcdef"
ROUTER = "Routerove-Heslo-7319"
TG = "123456789:AAtajnyTelegramTokenXYZ0123456789abcd"
SABLONY = Path(presun.__file__).parent / "templates"

# pole formulářů tak, jak byla v Nastavení do 1.23.0 (jen <input> s name; tlačítka „Smazat“/„Vypnout“
# posílají name="clear" jako <button>)
POLE = {
    "/settings/backup/now": set(),
    "/settings/backup/download": {"name", "password", "plain"},
    "/settings/backup/verify": set(),
    "/settings/backup/copy": {"directory", "password"},
    "/settings/backup/restore": {"file", "gui_password", "backup_password"},
    "/settings/update/check": set(),
    "/settings/update/run": set(),
    "/settings/update/rollback": set(),
    "/settings/update/token": {"token"},
}


@pytest.fixture()
def svc(tmp_path):
    (tmp_path / "hlidac.toml").write_text('[dns]\nport=53538\n', encoding="utf-8")
    from hlidac.__main__ import Services
    return Services(str(tmp_path))


@pytest.fixture()
def client(svc):
    from hlidac.web.app import create_app
    c = TestClient(create_app(svc))
    c.post("/setup", data={"password": PW, "password2": PW})
    return c


@pytest.fixture()
def linux(monkeypatch, tmp_path):
    """Instalace na Linuxu (aktualizace tlačítkem jde), stav aktualizace v dočasném souboru."""
    monkeypatch.setattr(update, "can_update", lambda home: True)
    monkeypatch.setattr(update, "STATE_FILE", tmp_path / "upd-stav.json")
    monkeypatch.setattr(update, "LOG_FILE", tmp_path / "upd-log.txt")
    monkeypatch.setattr(update, "previous_release", lambda app_dir=None: None)
    return tmp_path


class _Formular(HTMLParser):
    def __init__(self, action):
        super().__init__()
        self.action, self.uvnitr, self.nazvy, self.data, self.atributy, self.tlacitka = action, False, set(), {}, {}, set()
        self.pocet = 0

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "form" and a.get("action") == self.action:
            self.uvnitr = True
            self.pocet += 1
        elif self.uvnitr and tag == "input" and a.get("name"):
            self.nazvy.add(a["name"])
            self.atributy.setdefault(a["name"], a)
            if a.get("type") in ("checkbox", "radio") and "checked" not in a:
                return
            if a.get("type") != "file":
                self.data[a["name"]] = a.get("value", "")
        elif self.uvnitr and tag == "button" and a.get("name"):
            self.tlacitka.add(a["name"])

    def handle_endtag(self, tag):
        if tag == "form":
            self.uvnitr = False


def _formular(html, action):
    p = _Formular(action)
    p.feed(html)
    return p


def _vse(svc):
    with svc.db.session() as conn:
        return {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM settings")}


def _tajemstvi(svc):
    for k, v in {"update_github_token": GH, "lte_router_password": ROUTER, "notify_tg_token": TG,
                 "notify_channel": "telegram", "notify_tg_chat": "4242"}.items():
        svc.db.set_setting(k, v)


# ------------------------------------------------------------ stránky a oddíly

def test_zalohy_ma_oddily_hlavicku_a_formulare(svc, client):
    svc.backup_if_due(force=True)
    html = client.get("/zalohy").text
    for kotva in ("backup", "kopie", "obnova"):
        assert f'id="{kotva}"' in html and f'href="#{kotva}"' in html, kotva
    assert 'class="page-head"' in html
    for fakt in ("Poslední záloha: <strong>", "Mimo kartu: <strong>nikdy</strong>",
                 "Staženo přes web: <strong>nikdy</strong>",
                 "Kopie na flashku: <strong>vypnutá</strong>", "Záloh: <strong>1</strong>"):
        assert fakt in html, fakt
    for action, pole in POLE.items():
        if action.startswith("/settings/backup/"):
            f = _formular(html, action)
            assert f.pocet >= 1 and f.nazvy == pole, (action, f.nazvy)
    assert 'id="autorefresh"' not in html


def test_zalohy_bez_zaloh(client):
    html = client.get("/zalohy").text
    assert 'id="backup"' in html and "Zatím žádná záloha" in html
    assert "Poslední záloha: <strong>zatím žádná</strong>" in html and "Záloh: <strong>0</strong>" in html


def test_tajemstvi_formularu_zaloh_jako_driv(svc, client):
    svc.backup_if_due(force=True)
    html = client.get("/zalohy").text
    d = _formular(html, "/settings/backup/download").atributy
    assert d["password"]["type"] == "password" and "value" not in d["password"]
    assert d["password"]["autocomplete"] == "current-password"
    k = _formular(html, "/settings/backup/copy").atributy
    assert k["password"]["type"] == "password" and "value" not in k["password"]
    o = _formular(html, "/settings/backup/restore").atributy
    assert o["gui_password"]["type"] == "password" and "value" not in o["gui_password"]
    assert o["backup_password"]["type"] == "password" and o["backup_password"]["autocomplete"] == "off"


def test_kopie_ukaze_stav_v_hlavicce(svc, client):
    svc.db.set_setting(backup.S_COPY_DIR, "/media/hlidac-zaloha")
    svc.db.set_setting(backup.S_COPY_ERROR, "flashka není připojená")
    assert "Kopie na flashku: <strong>neproběhla</strong>" in client.get("/zalohy").text
    svc.db.set_setting(backup.S_COPY_ERROR, "")
    assert "Kopie na flashku: <strong>zatím žádná</strong>" in client.get("/zalohy").text


def test_aktualizace_ma_oddil_a_odkazy(svc, client, linux):
    svc.db.set_setting("update_github_token", GH)
    html = client.get("/aktualizace").text
    assert 'id="update"' in html and 'href="/zmeny"' in html and 'href="/overit"' in html
    for action, pole in POLE.items():
        if action.startswith("/settings/update/") and action != "/settings/update/rollback":
            f = _formular(html, action)
            assert f.pocet == 1 and f.nazvy == pole, (action, f.nazvy)
    t = _formular(html, "/settings/update/token")
    tok = t.atributy["token"]
    assert tok["type"] == "password" and tok["autocomplete"] == "new-password" and "value" not in tok
    assert tok["placeholder"] == "token GitHubu uložen – vlož nový pro změnu"
    assert t.tlacitka == {"clear"}


def test_sablona_aktualizace_nepouziva_nic_noveho():
    """Pojistka: když se rozbije společné makro, stránka s návratem na předchozí verzi musí fungovat."""
    s = (SABLONY / "aktualizace.html").read_text(encoding="utf-8")
    kod = re.sub(r"\{#.*?#\}", "", s, flags=re.S)                     # bez komentářů
    znacky = re.findall(r"\{%-?\s*(\w+)", kod)
    assert znacky[0] == "extends" and '{% extends "base.html" %}' in kod
    assert set(znacky) <= {"extends", "block", "endblock", "if", "elif", "else", "endif"}, set(znacky)
    for zakazane in ("_macros", "import", "include", "page_head", "presun_skript", "macro", "m."):
        assert zakazane not in kod, zakazane
    assert 'action="/settings/update/rollback"' in kod


STAVY = [None,
         {"state": "running", "message": "běží", "ts": 1_700_000_000},
         {"state": "ok", "message": "Aktualizace dokončena", "ts": 1_700_000_000},
         {"state": "failed", "message": "Aktualizace selhala, vráceno", "ts": 1_700_000_000}]


@pytest.mark.parametrize("token", [False, True])
@pytest.mark.parametrize("previous", [None, "20261205-100000-bbb"])
@pytest.mark.parametrize("stav", range(len(STAVY)))
@pytest.mark.parametrize("pending", [False, True])
def test_aktualizace_se_vykresli_ve_vsech_stavech(svc, client, linux, monkeypatch, token, previous, stav, pending):
    if token:
        svc.db.set_setting("update_github_token", GH)
        svc.db.set_setting("update_latest", json.dumps({"sha": "abcdef1", "message": "Nová funkce",
                                                         "date": "2026-11-28T05:00:00Z", "branch": "stabilni"}))
        svc.db.set_setting("update_checked", "1700000000")
    monkeypatch.setattr(update, "previous_release", lambda app_dir=None: previous)
    if STAVY[stav]:
        update.STATE_FILE.write_text(json.dumps(STAVY[stav]), encoding="utf-8")
        update.LOG_FILE.write_text("log aktualizace", encoding="utf-8")
    if pending:
        (svc.cfg.home / "aktualizace").mkdir(exist_ok=True)
        (svc.cfg.home / "aktualizace" / "pozadavek").write_text("x")
        monkeypatch.setattr(update, "pending", lambda home: True)
    r = client.get("/aktualizace")
    assert r.status_code == 200 and 'id="update"' in r.text
    assert r.headers["cache-control"] == "no-store"
    bezi = pending or (STAVY[stav] or {}).get("state") == "running"
    rollback = 'action="/settings/update/rollback"' in r.text
    assert rollback == bool(previous and not bezi)                    # tlačítko jako dřív v Nastavení
    if rollback:
        assert "Vrátit předchozí verzi" in r.text
    assert ("Aktualizace běží" in r.text) == bezi
    assert ('action="/settings/update/run"' in r.text) == (token and not bezi)
    assert 'action="/settings/update/token"' in r.text
    if STAVY[stav] and STAVY[stav]["state"] == "failed":
        assert "Aktualizace selhala, vráceno" in r.text and "log aktualizace" in r.text
    assert GH not in r.text


def test_aktualizace_bez_linuxu(svc, client):
    html = client.get("/aktualizace").text
    assert 'id="update"' in html and "sudo bash scripts/linux/install.sh" in html
    assert 'action="/settings/update/token"' in html and 'action="/settings/update/rollback"' not in html


def test_aktualizace_ve_zkusebni_verzi(svc):
    from hlidac.web.app import create_app
    svc.cfg.trial = True
    c = TestClient(create_app(svc))
    c.post("/setup", data={"password": PW, "password2": PW})
    r = c.get("/aktualizace")
    assert r.status_code == 200 and "Zkušební verze se z webu neaktualizuje" in r.text
    assert 'action="/settings/update/' not in r.text and 'name="token"' not in r.text
    menu = r.text[r.text.index('<aside class="side"'):r.text.index("</aside>")]
    assert 'href="/aktualizace" aria-current="page"' in menu and 'href="/zalohy"' in menu   # v menu vždy


# ------------------------------------------------------------ uložení tam a zpět, přesměrování

def test_ulozeni_tam_a_zpet_nic_nezmeni(svc, client, linux):
    svc.db.set_setting("update_github_token", GH)
    svc.db.set_setting(backup.S_COPY_DIR, "/media/hlidac-zaloha")
    svc.db.set_setting(backup.S_COPY_KEY, "abcd")
    svc.db.set_setting(backup.S_COPY_ERROR, "")
    pred = _vse(svc)
    # token: prázdné pole (jako prohlížeč) = nic se neuloží
    t = _formular(client.get("/aktualizace").text, "/settings/update/token")
    r = client.post("/settings/update/token", data=t.data, follow_redirects=False)
    assert r.status_code == 303 and re.fullmatch(r"/aktualizace\?msg=[^#]+#update", r.headers["location"])
    assert _vse(svc) == pred
    # kopie do adresáře: adresář z pole, bez hesla = nic se nezmění
    k = _formular(client.get("/zalohy").text, "/settings/backup/copy")
    assert k.data["directory"] == "/media/hlidac-zaloha" and k.data["password"] == ""
    r = client.post("/settings/backup/copy", data=k.data, follow_redirects=False)
    loc = r.headers["location"]
    assert r.status_code == 303 and re.fullmatch(r"/zalohy\?msg=[^#]+#backup", loc), loc
    assert "Kopie nenastavena" in unquote(loc)
    assert _vse(svc) == pred


def test_post_presunutych_oddilu_vraci_na_nove_stranky(svc, client, linux):
    svc.backup_if_due(force=True)
    name = backup.list_backups(svc.cfg.home)[0]["name"]

    def post(url, files=None, **data):
        r = client.post(url, data=data, files=files, follow_redirects=False)
        assert r.status_code == 303, url
        return r.headers["location"]
    zalohy = [post("/settings/backup/now"), post("/settings/backup/verify"),
              post("/settings/backup/download", name=name, password="spatne"),
              post("/settings/backup/copy", directory="relativni"),
              post("/settings/backup/copy", clear="1"),
              post("/settings/backup/restore", files={"file": ("x.db.gz", io.BytesIO(b"x"), "application/gzip")},
                   gui_password="spatne"),
              post("/settings/backup/cancel-restore")]
    for loc in zalohy:
        assert re.fullmatch(r"/zalohy\?msg=[^#]+#backup", loc), loc
        assert PW not in unquote(loc) and "spatne" not in unquote(loc)
    aktualizace = [post("/settings/update/token", token="spatny"), post("/settings/update/token", clear="1"),
                   post("/settings/update/check"), post("/settings/update/run"),
                   post("/settings/update/rollback")]
    for loc in aktualizace:
        assert re.fullmatch(r"/aktualizace\?msg=[^#]+#update", loc), loc
    loc = post("/settings/scan")
    assert re.fullmatch(r"/stav\?msg=[^#]+#stav-hlidace", loc), loc
    assert "Sken sítě spuštěn" in client.get(loc).text


def test_token_se_neukaze_v_hlasce(svc, client, monkeypatch):
    monkeypatch.setattr(update, "check_latest", lambda token, timeout=15: (_ for _ in ()).throw(RuntimeError("nedostupné")))
    r = client.post("/settings/update/token", data={"token": GH}, follow_redirects=False)
    assert r.headers["location"].startswith("/aktualizace?msg=") and GH not in unquote(r.headers["location"])
    assert svc.db.get_setting("update_github_token") == GH


def test_chybny_vstup_ze_stare_kotvy_vede_na_novou_stranku(client):
    for ref, cil in (("http://testserver/settings#update", "/aktualizace?msg="),
                     ("http://testserver/settings#backup", "/zalohy?msg="),
                     ("http://testserver/settings#stav-hlidace", "/stav?msg=")):
        r = client.post("/settings/notify", data={"outage_min": "abc"}, follow_redirects=False,
                        headers={"referer": ref})
        assert r.status_code == 303 and r.headers["location"].startswith(cil), ref


# ------------------------------------------------------------ Přesunuto, Nastavení, Stav

def test_presunuto_a_stara_stranka_odkazuje(client):
    for kotva, nova in (("backup", "/zalohy"), ("kopie", "/zalohy"), ("obnova", "/zalohy"),
                        ("update", "/aktualizace"), ("stav-hlidace", "/stav")):
        assert presun.PRESUNUTO[("/settings", kotva)] == nova
    for cil in presun.PRESUNUTO.values():
        assert re.match(r"^/[a-z]", cil) and not cil.startswith("//"), cil
    html = client.get("/settings").text
    for odkaz in ('href="/zalohy"', 'href="/aktualizace"', 'href="/stav#stav-hlidace"'):
        assert odkaz in html, odkaz
    m = re.search(r"var mapa = (\{.*?\}), kotva", html)
    assert m and json.loads(htmllib.unescape(m.group(1))) == presun.z_stranky("/settings")
    for kotva in ("update", "backup", "kopie", "obnova", "stav-hlidace"):
        assert f'id="{kotva}"' not in html, kotva                                   # id jen na jedné stránce
    assert "/settings/backup/" not in html and "/settings/update/" not in html and "/settings/scan" not in html
    for (stara, kotva), nova in presun.PRESUNUTO.items():
        assert f'id="{kotva}"' in client.get(nova).text, (kotva, nova)


def test_nastaveni_obsahuje_jen_zbytek(client):
    html = client.get("/settings").text
    for co in ("Soukromí", 'id="heslo"', 'id="oui"', 'id="presunuto"', 'action="/settings/password"'):
        assert co in html, co
    assert "<h2>Stav</h2>" not in html


def test_stav_ma_oddil_stav_hlidace_a_radek_zaloh(svc, client):
    html = client.get("/stav").text
    assert 'id="stav-hlidace"' in html and 'id="zalohy"' in html
    assert html.index('id="stav-hlidace"') < html.index('id="pocitac"')               # nahoře
    sekce = html[html.index('id="stav-hlidace"'):html.index('id="pocitac"')]
    for co in ("Verze", "DNS senzor", "Přeposílá na", "Zpracováno dotazů", "Sken sítě", "Databáze", "Doba učení"):
        assert co in sekce, co
    z = html[html.index('id="zalohy"'):]
    z = z[:z.index("</section>")]
    assert 'href="/zalohy"' in z and "mimo kartu" in z and "nikdy" in z
    assert "/settings/backup/" not in z


def test_radek_zaloh_ze_stejne_funkce(svc, client, monkeypatch):
    volano = []
    puvodni = kontext.Kontext.zalohy

    def sleduj(self):
        volano.append(1)
        return puvodni(self)
    monkeypatch.setattr(kontext.Kontext, "zalohy", sleduj)
    client.get("/stav")
    client.get("/zalohy")
    assert len(volano) == 2


def test_tajemstvi_nejsou_v_zadne_strance(svc, client, linux):
    _tajemstvi(svc)
    svc.backup_if_due(force=True)
    for path in ("/zalohy", "/aktualizace", "/stav", "/settings", "/", "/kde", "/kde?q=token",
                 "/domains?q=github"):
        r = client.get(path)
        assert r.status_code == 200, path
        for tajne in (GH, GH[-16:], ROUTER, TG, TG.split(":")[1], PW):
            assert tajne not in r.text, (path, tajne[:6])


def test_nove_stranky_se_neukladaji_do_mezipameti(client):
    for path in ("/zalohy", "/aktualizace"):
        r = client.get(path)
        assert r.status_code == 200 and r.headers["cache-control"] == "no-store", path


def test_menu_system(client):
    html = client.get("/zalohy").text
    menu = html[html.index('<aside class="side"'):html.index("</aside>")]
    skupina = menu[menu.index(">Systém<"):]
    for href in ('href="/aktualizace"', 'href="/zalohy"'):
        assert href in skupina, href
    assert "#update" not in menu and "#backup" not in menu
    assert 'href="/zalohy" aria-current="page"' in menu
    assert 'href="/aktualizace" aria-current="page"' in client.get("/aktualizace").text
    for href in re.findall(r'class="side-item[^"]*" href="([^"]+)"', menu):
        assert client.get(htmllib.unescape(href).split("#")[0]).status_code == 200, href


def test_rejstrik_vede_na_nove_stranky(client):
    for nazev, odkaz in (("Zálohy", "/zalohy#backup"), ("Stažení zálohy", "/zalohy#backup"),
                         ("Ověření zálohy", "/zalohy#backup"), ("Kopie záloh na flashku", "/zalohy#kopie"),
                         ("Obnova ze zálohy", "/zalohy#obnova"), ("Aktualizace Hlídače", "/aktualizace#update"),
                         ("Token GitHubu", "/aktualizace#update"), ("Vrátit předchozí verzi", "/aktualizace#update"),
                         ("Kontrola po aktualizaci", "/overit"), ("Sken sítě", "/stav#stav-hlidace"),
                         ("Stav Hlídače", "/stav#stav-hlidace")):
        p = next(p for p in rejstrik.POLOZKY if p.nazev == nazev)
        assert p.odkaz == odkaz, nazev
    assert rejstrik.hledej("Nastavení → Aktualizace")[0].odkaz == "/aktualizace#update"   # starý text (i update.py)
    assert rejstrik.hledej("Nastavení → Zálohy")[0].odkaz == "/zalohy#backup"
    assert rejstrik.hledej("flashka")[0].odkaz == "/zalohy#kopie"
    assert rejstrik.hledej("rollback")[0].odkaz == "/aktualizace#update"
    for p in rejstrik.POLOZKY:
        if p.url in ("/zalohy", "/aktualizace", "/stav") and p.kotva:
            assert f'id="{p.kotva}"' in client.get(p.url).text, p.nazev


def test_texty_vedou_na_nove_stranky(client):
    from hlidac import overeni, sysinfo
    for soubor in ("zmeny.html", "overit.html", "stav.html"):
        s = (SABLONY / soubor).read_text(encoding="utf-8")
        assert "/settings#update" not in s and "/settings#backup" not in s, soubor
    assert 'href="/aktualizace"' in client.get("/zmeny").text
    zdroje = [Path(m.__file__).read_text(encoding="utf-8") for m in (backup, sysinfo, overeni)]
    assert not any("Nastavení → Zálohy" in z or "Nastavení → Aktualizace" in z for z in zdroje)
    assert any("Záloha nebyla mimo kartu" in i and "Systém → Zálohy" in i
               for i in sysinfo.issues({"backups": {}}, 1_700_000_000))


def test_stav_dvakrat_pocita_dotazy_nejvys_jednou(svc, client):
    seen = []
    puvodni = svc.db.connect

    def connect():
        conn = puvodni()
        conn.set_trace_callback(lambda sql: seen.append(sql) if "dns_queries" in sql and "COUNT(" in sql else None)
        return conn
    svc.db.connect = connect
    for _ in range(2):
        assert client.get("/stav").status_code == 200
    celkem = [s for s in seen if s.strip().endswith("FROM dns_queries")]
    assert len(celkem) <= 1, seen


def test_stazeni_pres_web_v_hlavicce_zaloh(svc, client):
    svc.backup_if_due(force=True)
    name = backup.list_backups(svc.cfg.home)[0]["name"]
    assert client.post("/settings/backup/download", data={"name": name, "password": PW}).status_code == 200
    html = client.get("/zalohy").text
    assert "Staženo přes web: <strong>nikdy</strong>" not in html and "Staženo přes web: <strong>" in html
    assert "Mimo kartu: <strong>nikdy</strong>" not in html


# ------------------------------------------------------------ pojistka návratu na předchozí verzi

@pytest.fixture()
def s_predchozi(linux, monkeypatch):
    monkeypatch.setattr(update, "previous_release", lambda app_dir=None: "20261205-100000-bbb")
    return linux


def test_nouzova_stranka_kdyz_se_aktualizace_nevykresli(svc, client, s_predchozi, monkeypatch, caplog):
    def rozbite(self):
        raise RuntimeError("tajne-" + GH)
    monkeypatch.setattr(kontext.Kontext, "aktualizace", rozbite)
    r = client.get("/aktualizace")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    assert 'action=\'/settings/update/rollback\'' in r.text and "Vrátit předchozí verzi" in r.text
    assert "sudo hlidac-vratit" in r.text and GH not in r.text
    assert GH not in caplog.text and "RuntimeError" in caplog.text            # do logu jen typ výjimky
    # tlačítko z nouzové stránky funguje (stejný POST jako v šabloně, bez polí)
    (svc.cfg.home / "aktualizace").mkdir(exist_ok=True)
    r = client.post("/settings/update/rollback", follow_redirects=False)
    assert r.status_code == 303 and "Návrat na předchozí verzi spuštěn" in unquote(r.headers["location"])


def test_nouzova_stranka_kdyz_selze_sablona(svc, client, s_predchozi, monkeypatch):
    from starlette.templating import Jinja2Templates
    puvodni = Jinja2Templates.TemplateResponse

    def rozbite(self, request, name, *a, **kw):
        if name == "aktualizace.html":
            raise ValueError("rozbité makro")
        return puvodni(self, request, name, *a, **kw)
    monkeypatch.setattr(Jinja2Templates, "TemplateResponse", rozbite)
    r = client.get("/aktualizace")
    assert r.status_code == 200 and "/settings/update/rollback" in r.text
    assert r.headers["cache-control"] == "no-store"


def test_nouzova_stranka_bez_predchozi_verze(svc, client, linux, monkeypatch):
    monkeypatch.setattr(kontext.Kontext, "aktualizace", lambda self: 1 / 0)
    monkeypatch.setattr(update, "previous_release", lambda app_dir=None: (_ for _ in ()).throw(OSError()))
    r = client.get("/aktualizace")
    assert r.status_code == 200 and "rollback" not in r.text and "sudo hlidac-vratit" in r.text


def test_poskozena_data_aktualizace_nevadi(svc, client, s_predchozi):
    svc.db.set_setting("update_github_token", GH)
    for latest in ('{"sha":"x"}', "[1, 2]", "nesmysl", '{"date": 5}'):
        svc.db.set_setting("update_latest", latest)
        svc.db.set_setting("update_checked", "abc")
        update.STATE_FILE.write_text("[1, 2, 3]", encoding="utf-8")       # poškozený stavový soubor
        r = client.get("/aktualizace")
        assert r.status_code == 200 and 'id="update"' in r.text, latest
        assert "Stránku Aktualizace se nepodařilo" not in r.text                 # normální stránka
        assert 'action="/settings/update/rollback"' in r.text and "Vrátit předchozí verzi" in r.text
        assert client.get("/settings").status_code == 200
    u = kontext.pro(svc).aktualizace()
    assert u["latest"] is None and u["checked"] is None and u["state"] is None


def test_nastaveni_nezavisi_na_aktualizacich(svc, client, monkeypatch):
    monkeypatch.setattr(kontext.Kontext, "aktualizace", lambda self: 1 / 0)
    assert client.get("/settings").status_code == 200
    assert "kontrolou nové verze na GitHubu" not in client.get("/settings").text
    svc.db.set_setting("update_github_token", GH)
    html = client.get("/settings").text
    assert "kontrolou nové verze na GitHubu" in html and GH not in html       # Soukromí: jen že token je
