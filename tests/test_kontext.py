"""Sdílené údaje stránek (1.20.0): jedna mezipaměť počtů, stejné číslo „zablokováno za 24 h“
na Stavu i v Nastavení, pomocník přesměrování po odeslání formuláře a hlavička stránky."""
import time

import pytest
from fastapi.testclient import TestClient

from hlidac.web import kontext, presun


@pytest.fixture()
def svc(tmp_path):
    (tmp_path / "hlidac.toml").write_text('[dns]\nport=53533\n', encoding="utf-8")
    from hlidac.__main__ import Services
    return Services(str(tmp_path))


@pytest.fixture()
def client(svc):
    from hlidac.web.app import create_app
    c = TestClient(create_app(svc))
    c.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    return c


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
    """Seznam SQL příkazů nad dns_queries, které počítají řádky (COUNT)."""
    seen = []
    puvodni = svc.db.connect

    def connect():
        conn = puvodni()
        conn.set_trace_callback(lambda sql: seen.append(sql) if "dns_queries" in sql and "COUNT(" in sql else None)
        return conn
    svc.db.connect = connect
    return seen


def test_dve_nacteni_nastaveni_a_stavu_pocitaji_kazdy_udaj_jen_jednou(svc, client):
    _blocked(svc, "ads.example.com", 3)
    seen = _sleduj_dotazy(svc)
    for _ in range(2):
        assert client.get("/settings").status_code == 200
        assert client.get("/stav").status_code == 200
    celkem = [s for s in seen if "FROM dns_queries\"" in s or s.strip().endswith("FROM dns_queries")]
    blokovane = [s for s in seen if "rcode='BLOCKED'" in s and "GROUP BY" not in s]
    top = [s for s in seen if "GROUP BY" in s]
    # nejvýš jeden COUNT celé tabulky, jeden COUNT zablokovaných a jeden seznam nejčastěji blokovaných
    assert len(celkem) <= 1 and len(blokovane) <= 1 and len(top) <= 1, seen
    assert len(celkem) == 1 and len(blokovane) == 1 and len(top) == 1, seen     # (a počítalo se opravdu)
    assert len(seen) <= 3, seen


def test_stav_a_nastaveni_ukazuji_stejne_cislo_zablokovanych(svc, client):
    _blocked(svc, "ads.example.com", 7)
    from hlidac import blocking
    svc.db.set_setting(blocking.SET_CATEGORIES, "ads")     # řádek s počtem se v Nastavení ukáže jen se zapnutým blokováním
    svc.blocker.reload(svc.db)
    n = kontext.pro(svc).blokovano_24h()
    assert n == 7
    assert "zablokováno za 24 h: 7" in client.get("/stav").text
    assert "za 24 h zablokováno 7 dotazů" in client.get("/blokovani").text   # do 1.20.0 v Nastavení
    _blocked(svc, "ads.example.com", 5)            # nové dotazy se projeví až po 5 min
    assert kontext.pro(svc).blokovano_24h() == 7
    kontext.pro(svc).forget("blokovani")
    assert kontext.pro(svc).blokovano_24h() == 12


def test_vyjimka_zmizi_ze_seznamu_nejcasteji_blokovanych_hned(svc, client):
    _blocked(svc, "ads.example.com", 4)
    _blocked(svc, "jina.example.com", 2)
    k = kontext.pro(svc)
    assert [t["name"] for t in k.blokovani_pocty()["top"]] == ["ads.example.com", "jina.example.com"]
    r = client.post("/settings/blocking/allow", data={"domain": "ads.example.com"})
    assert "ads.example.com se už nebude blokovat" in r.text
    assert [t["name"] for t in k.blokovani_pocty()["top"]] == ["jina.example.com"]
    assert k.blokovano_24h() == 6                    # počet za 24 h zůstává (dotazy se staly)


def test_kontext_patri_k_jedne_instanci(svc, tmp_path):
    assert kontext.pro(svc) is kontext.pro(svc)
    st = kontext.pro(svc).db_stats()
    assert set(st) >= {"queries", "domains", "size_mb", "retention_days", "ts"}
    assert st["retention_days"] == svc.cfg.retention_days


def test_presmerovani_po_odeslani_formulare():
    assert ("/settings", "oui") not in presun.PRESUNUTO         # databáze výrobců zůstává v Nastavení
    r = presun.zpet("/settings", "oui", "Hotovo: a b")
    assert r.status_code == 303
    assert r.headers["location"] == "/settings?msg=Hotovo%3A%20a%20b#oui"
    # 1.24.0: Zálohy na /zalohy
    r = presun.zpet("/settings", "backup", "Záloha vytvořena: a b")
    assert r.headers["location"] == "/zalohy?msg=Z%C3%A1loha%20vytvo%C5%99ena%3A%20a%20b#backup"
    # 1.23.0: Upozornění do mobilu na /mobil – parametr at a kotva zůstávají
    assert presun.zpet("/settings", "notify", "x", at="notify").headers["location"] == "/mobil?msg=x&at=notify#notify"
    assert presun.zpet("/settings").headers["location"] == "/settings"


def test_presunuty_oddil_presmeruje_na_novou_stranku(monkeypatch):
    monkeypatch.setitem(presun.PRESUNUTO, ("/settings", "oui"), "/vyrobci")
    assert presun.zpet("/settings", "oui", "ok").headers["location"] == "/vyrobci?msg=ok#oui"
    assert presun.zpet("/settings", "heslo", "ok").headers["location"] == "/settings?msg=ok#heslo"
    assert presun.zpet("/settings", "update", "ok").headers["location"] == "/aktualizace?msg=ok#update"   # 1.24.0


def test_post_vraci_stejne_adresy_jako_driv(client):
    r = client.post("/settings/backup/verify", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/zalohy?msg=") \
        and r.headers["location"].endswith("#backup")                # 1.24.0: oddíl na /zalohy
    r = client.post("/settings/blocking/allow", data={"domain": "nesmysl"}, follow_redirects=False)
    assert r.headers["location"].startswith("/blokovani?msg=") and r.headers["location"].endswith("#blokovani")
    r = client.post("/settings/notify/test", follow_redirects=False)
    assert r.headers["location"].startswith("/mobil?msg=")              # 1.23.0: oddíl na /mobil
    assert r.headers["location"].endswith("&at=notify#notify")


def test_hlavicka_stranky_na_kde(client):
    html = client.get("/kde").text
    assert 'class="page-head"' in html and "Na stránce:" in html
    for kotva in ('aktualizace-a-zalohy', 'blokovani', 'system'):
        assert f'href="#{kotva}"' in html and f'id="{kotva}"' in html
