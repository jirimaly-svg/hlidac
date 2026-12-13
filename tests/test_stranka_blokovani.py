"""Stránka Blokování (1.21.0): oddíly blokování a seznamů domén přestěhované z Nastavení se stejnými id,
POST adresy beze změny, staré kotvy přesměrují, Přehled ukazuje stejné číslo z mezipaměti."""
import html as htmllib
import json
import re
import time

import pytest
from fastapi.testclient import TestClient

from hlidac import blocking
from hlidac.web import kontext, presun, rejstrik


@pytest.fixture()
def svc(tmp_path):
    (tmp_path / "hlidac.toml").write_text('[dns]\nport=53534\n', encoding="utf-8")
    from hlidac.__main__ import Services
    return Services(str(tmp_path))


@pytest.fixture()
def client(svc):
    from hlidac.web.app import create_app
    c = TestClient(create_app(svc))
    c.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    return c


def _zapnout(svc):
    svc.db.set_setting(blocking.SET_CATEGORIES, "ads")
    svc.blocker.reload(svc.db)


def _blocked(svc, name, n):
    now = int(time.time())
    with svc.db.session() as conn:
        conn.execute("INSERT OR IGNORE INTO domains(name, etld1, first_seen, last_seen) VALUES(?,?,?,?)",
                     (name, name, now, now))
        d = conn.execute("SELECT id FROM domains WHERE name=?", (name,)).fetchone()[0]
        for _ in range(n):
            conn.execute("INSERT INTO dns_queries(ts, client_ip, domain_id, qtype, rcode, latency_ms) "
                         "VALUES(?,?,?,?,?,NULL)", (now - 60, "192.168.1.5", d, "A", "BLOCKED"))


def _sleduj_dotazy(svc):
    seen = []
    puvodni = svc.db.connect

    def connect():
        conn = puvodni()
        conn.set_trace_callback(lambda sql: seen.append(sql) if "dns_queries" in sql and "COUNT(" in sql else None)
        return conn
    svc.db.connect = connect
    return seen


def test_stranka_blokovani_ma_oddily_a_hlavicku(svc, client):
    _zapnout(svc)
    r = client.get("/blokovani")
    assert r.status_code == 200
    html = r.text
    for kotva in ("blokovani", "lists"):
        assert f'id="{kotva}"' in html and f'href="#{kotva}"' in html          # oddíl + řádek obsahu
    assert 'class="page-head"' in html and "Blokuje" in html and "Zablokováno za 24 h" in html
    assert "Seznamy staženy" in html and "Jak to funguje</summary>" in html
    assert 'href="/domains?category=privacy"' in html                         # které domény jsou sledovací
    for action in ('/settings/blocking"', '/settings/blocking/pause"', '/settings/lists/update"'):
        assert 'action="' + action in html                                      # POST adresy beze změny


def test_stav_v_hlavicce_vypnuto_a_pozastaveno(svc, client):
    assert "Stav: <strong>Vypnuto</strong>" in client.get("/blokovani").text
    _zapnout(svc)
    client.post("/settings/blocking/pause", data={"minutes": "30"})
    assert "Stav: <strong>Pozastaveno do" in client.get("/blokovani").text


def test_post_blokovani_vraci_na_novou_stranku(svc, client):
    def post(url, **data):
        r = client.post(url, data=data, follow_redirects=False)
        assert r.status_code == 303, url
        return r.headers["location"]
    assert post("/settings/blocking", categories=["ads"]).startswith("/blokovani?msg=")
    assert post("/settings/blocking", categories=["ads"]).endswith("#blokovani")
    assert re.fullmatch(r"/blokovani\?msg=[^#]+#blokovani", post("/settings/blocking/pause", minutes="30"))
    assert re.fullmatch(r"/blokovani\?msg=[^#]+#blokovani", post("/settings/blocking/pause", minutes="0"))
    assert re.fullmatch(r"/blokovani\?msg=[^#]+#blokovani", post("/settings/blocking/allow", domain="a.example.cz"))
    assert re.fullmatch(r"/blokovani\?msg=[^#]+#blokovani", post("/settings/blocking/allow", domain="nesmysl"))


def test_seznamy_vraci_na_blokovani(svc, client, monkeypatch):
    from hlidac.web import settings_routes
    gate = __import__("threading").Event()
    monkeypatch.setattr(settings_routes, "update_source", lambda db, sid: (0, None))
    monkeypatch.setattr(settings_routes, "recategorize_all", lambda db, cat: (gate.wait(5), 0)[1])
    with svc.db.session() as conn:
        sid = conn.execute("SELECT id FROM list_sources ORDER BY id").fetchone()[0]
    r = client.post("/settings/lists/update", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/blokovani#lists"
    # během běžící úlohy: hláška u seznamů; databáze výrobců zůstává v Nastavení
    for url in ("/settings/lists/update", f"/settings/lists/{sid}/toggle"):
        loc = client.post(url, follow_redirects=False).headers["location"]
        assert loc.startswith("/blokovani?msg=") and loc.endswith("#lists"), loc
    loc = client.post("/settings/oui/update", follow_redirects=False).headers["location"]
    assert loc.startswith("/settings?msg=") and loc.endswith("#oui"), loc
    assert "Stahuji seznamy" in client.get("/blokovani").text                 # průběh je vidět u seznamů
    gate.set()


def test_chybny_vstup_podle_referer(client):
    r = client.post("/settings/blocking/pause", data={"minutes": "abc"}, follow_redirects=False,
                    headers={"referer": "http://testserver/settings#blokovani"})     # stará záložka
    assert r.status_code == 303
    assert r.headers["location"].startswith("/blokovani?msg=") and r.headers["location"].endswith("#blokovani")
    r = client.post("/settings/blocking/pause", data={"minutes": "abc"}, follow_redirects=False,
                    headers={"referer": "http://testserver/blokovani"})
    assert r.headers["location"].startswith("/blokovani?msg=")
    r = client.post("/settings/blocking/pause", data={"minutes": "abc"}, follow_redirects=False,
                    headers={"referer": "http://testserver/settings#oui"})           # nepřesunutý oddíl
    assert r.headers["location"].startswith("/settings?msg=") and r.headers["location"].endswith("#oui")


def test_nastaveni_odkazuje_na_blokovani_a_ma_skript(client):
    html = client.get("/settings").text
    assert 'href="/blokovani"' in html and "Přesunuto" in html
    assert 'id="blokovani"' not in html and 'id="lists"' not in html           # id jen na jedné stránce
    m = re.search(r"var mapa = (\{.*?\}), kotva", html)
    assert m, "skript s mapou přesunutých oddílů"
    assert json.loads(htmllib.unescape(m.group(1))) == presun.z_stranky("/settings")
    assert presun.z_stranky("/settings") == {"blokovani": "/blokovani", "lists": "/blokovani",
                                             "router": "/router",                  # + Zabezpečení routeru (1.22.0)
                                             "notify": "/mobil", "weby": "/mobil",  # + Upozornění do mobilu (1.23.0)
                                             "backup": "/zalohy", "kopie": "/zalohy", "obnova": "/zalohy",
                                             "update": "/aktualizace", "stav-hlidace": "/stav"}   # + 1.24.0
    assert "location.replace(" in html


def test_presunuto_cilova_stranka_ma_stejne_id(client):
    assert presun.PRESUNUTO
    for (stara, kotva), nova in presun.PRESUNUTO.items():
        assert f'id="{kotva}"' in client.get(nova).text, (nova, kotva)
        assert f'href="{nova}"' in client.get(stara).text, stara
        assert presun.zpet(stara, kotva, "ok").headers["location"] == f"{nova}?msg=ok#{kotva}"


def test_prehled_ukazuje_stejne_cislo_a_nepocita_navic(svc, client):
    assert 'id="blokovano"' not in client.get("/").text                          # blokování vypnuté
    _zapnout(svc)
    _blocked(svc, "ads.example.com", 7)
    kontext.pro(svc).forget()
    seen = _sleduj_dotazy(svc)
    for _ in range(2):
        home = client.get("/").text
        blok = client.get("/blokovani").text
    assert "zablokováno za 24 h: <strong>7</strong>" in home and 'href="/blokovani"' in home
    assert "Zablokováno za 24 h: <strong>7</strong>" in blok
    blokovane = [s for s in seen if "rcode='BLOCKED'" in s and "GROUP BY" not in s]
    assert len(blokovane) == 1, seen                                            # jeden COUNT za obě stránky


def test_menu_skupina_ochrana_a_kazdy_odkaz_funguje(client):
    html = client.get("/").text
    menu = html[html.index('<aside class="side"'):html.index("</aside>")]
    assert "Ochrana" in menu
    ochrana = menu[menu.index("Ochrana"):menu.index("Domov")]     # od 1.25.0 za Ochranou skupina Domov
    assert 'href="/alerts"' in ochrana and 'href="/blokovani"' in ochrana
    historie = menu[menu.index("Historie"):menu.index("Systém")]
    assert 'href="/alerts"' not in historie                                     # Upozornění se přesunulo
    assert 'href="/domains?category=privacy"' not in menu                       # od 1.25.0 jen záložka na Doménách
    hrefs = re.findall(r'class="side-item[^"]*" href="([^"]+)"', menu)
    assert len(hrefs) > 10
    for href in hrefs:
        assert client.get(htmllib.unescape(href).split("#")[0]).status_code == 200, href


def test_domeny_prepinac_telemetrie(client):
    html = client.get("/domains?category=privacy").text
    assert 'href="/domains"' in html and 'href="/domains?category=privacy" aria-current="page"' in html
    assert 'href="/blokovani"' in html
    html = client.get("/domains").text
    assert 'href="/domains" aria-current="page"' in html and "Telemetrie a sledování" in html


def test_rejstrik_vede_na_blokovani():
    for p in rejstrik.POLOZKY:
        if p.skupina == "Blokování":
            assert p.url == "/blokovani", p.nazev
    assert rejstrik.hledej("Nastavení → Blokování")[0].odkaz == "/blokovani#blokovani"
    assert rejstrik.hledej("Nastavení → Seznamy")[0].odkaz == "/blokovani#lists"
