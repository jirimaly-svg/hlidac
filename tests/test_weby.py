"""Hlídání vlastních webů: zadání adres, kontrola, upozornění při výpadku a obnovení, výpadek internetu."""
import json

import pytest
from fastapi.testclient import TestClient

from hlidac import notify, weby


@pytest.fixture()
def svc(tmp_path):
    (tmp_path / "hlidac.toml").write_text('[dns]\nport=53535\n', encoding="utf-8")
    from hlidac.__main__ import Services
    return Services(str(tmp_path))


def test_parse_sites():
    sites, errors = weby.parse_sites("ssz.example.cz Správa SSZ\nhttps://a.cz\n\nftp://x.cz\nhttps://u:p@b.cz\nhttps://a.cz")
    assert sites == [{"url": "https://ssz.example.cz", "name": "Správa SSZ"}, {"url": "https://a.cz", "name": "a.cz"}]
    assert len(errors) == 2
    many, err = weby.parse_sites("\n".join(f"https://w{i}.cz" for i in range(15)))
    assert len(many) == weby.MAX_SITES and err


def _alerts(svc):
    with svc.db.session() as conn:
        return [(r["type"], r["title"]) for r in conn.execute("SELECT type, title FROM alerts ORDER BY id")]


def test_down_after_two_fails_then_up(svc, monkeypatch):
    weby.save_sites(svc.db, [{"url": "https://ssz.cz", "name": "Správa SSZ"}])
    results = iter([(False, "chyba 502", 100), (False, "chyba 502", 100), (False, "chyba 502", 90), (True, "OK (200)", 80)])
    monkeypatch.setattr(weby, "check", lambda url: next(results))
    m = weby.WebMonitor(svc.db, internet_ok=lambda: True)
    m.round(now=1000)
    assert _alerts(svc) == []                                     # jeden neúspěch nebudí
    m.round(now=1300)
    assert _alerts(svc) == [("web_down", "Web Správa SSZ neběží: chyba 502")]
    m.round(now=1600)
    assert len(_alerts(svc)) == 1                                 # neopakuje se
    m.round(now=1000 + 3600)
    assert _alerts(svc)[-1] == ("web_up", "Web Správa SSZ zase běží (výpadek 60 min)")
    assert weby.load_state(svc.db)["https://ssz.cz"]["ok"] is True


def test_internet_down_is_not_web_down(svc, monkeypatch):
    weby.save_sites(svc.db, [{"url": "https://ssz.cz", "name": "SSZ"}])
    monkeypatch.setattr(weby, "check", lambda url: (False, "nejde se připojit", None))
    m = weby.WebMonitor(svc.db, internet_ok=lambda: False)
    for t in (1000, 1300, 1600):
        m.round(now=t)
    assert _alerts(svc) == [] and weby.load_state(svc.db) == {}


def test_no_sites_no_requests(svc, monkeypatch):
    monkeypatch.setattr(weby, "check", lambda url: pytest.fail("bez adres se nic neposílá"))
    weby.WebMonitor(svc.db, internet_ok=lambda: True).round(now=1)


def test_check_classifies(monkeypatch):
    import urllib.error

    class Resp:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

    monkeypatch.setattr(weby.urllib.request, "urlopen", lambda req, timeout: Resp())
    assert weby.check("https://a.cz")[0] is True

    def http(code):
        def f(req, timeout):
            raise urllib.error.HTTPError(req.full_url, code, "x", {}, None)
        return f
    monkeypatch.setattr(weby.urllib.request, "urlopen", http(401))
    assert weby.check("https://a.cz")[0] is True                 # přihlašovací stránka = web běží
    monkeypatch.setattr(weby.urllib.request, "urlopen", http(503))
    assert weby.check("https://a.cz")[:2] == (False, "chyba 503")
    monkeypatch.setattr(weby.urllib.request, "urlopen", http(404))
    assert weby.check("https://a.cz")[0] is False

    def down(req, timeout):
        raise urllib.error.URLError(OSError("refused"))
    monkeypatch.setattr(weby.urllib.request, "urlopen", down)
    assert weby.check("https://a.cz")[:2] == (False, "nejde se připojit")


def test_alerts_go_to_phone():
    st = notify.NotifySettings(**{**{f: None for f in notify.NotifySettings.__dataclass_fields__},
                                  "daily": False, "info_digest": False})
    assert notify.wanted({"type": "web_down", "severity": "warn"}, st)
    assert notify.wanted({"type": "web_up", "severity": "info"}, st)


def test_settings_page(svc):
    from hlidac.web.app import create_app
    c = TestClient(create_app(svc))
    c.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    r = c.post("/settings/weby", data={"sites": "ssz.example.cz Správa SSZ\nftp://zle"})
    assert "Hlídané weby uloženy (1)" in r.text and "přeskočeno" in r.text
    assert json.loads(svc.db.get_setting("web_monitor"))[0]["name"] == "Správa SSZ"
    assert "zatím nezkontrolováno" in c.get("/mobil").text     # do 1.22.0 v Nastavení
    svc.db.set_setting("web_monitor_state", json.dumps({"https://ssz.example.cz": {
        "checked": 1, "ok": False, "result": "chyba 502", "down_since": 1, "alerted": True}}))
    assert "Web Správa SSZ neběží" in c.get("/stav").text
    c.post("/settings/weby", data={"sites": ""})
    assert weby.load_sites(svc.db) == [] and weby.load_state(svc.db) == {}
