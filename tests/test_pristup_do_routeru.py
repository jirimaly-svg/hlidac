"""„Pustit mě do routeru“ (router pustí jen jedno přihlášení) a srozumitelnější nastavení Telegramu
(chat ID doplněné prohlížečem, Najít chat ID rovnou zapne Telegram, hlášky u rámečku upozornění)."""
import pytest
from fastapi.testclient import TestClient

from hlidac import lte, notify

TOKEN = "999999:SECRETsecretSECRETsecretSECRETsecret"


@pytest.fixture()
def svc(tmp_path):
    (tmp_path / "hlidac.toml").write_text('[dns]\nport=53531\n', encoding="utf-8")
    from hlidac.__main__ import Services
    return Services(str(tmp_path))


@pytest.fixture()
def client(svc):
    c = TestClient(create_app(svc))
    c.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    return c


def create_app(svc):
    from hlidac.web.app import create_app as real
    return real(svc)


class _Signal:
    model = None
    reads = 0

    def __init__(self, url, password, model=None):
        self.url, self.password = url, password

    def read(self, **kw):
        _Signal.reads += 1
        return {"rsrp": -96, "rsrq": -10, "snr": 5, "lte_total": None, "rx_speed": None, "tx_speed": None}

    def failed(self):
        pass


def _settings(svc):
    st = lte.load_settings(svc.db)
    st.password, st.router_url, st.speedtest_minutes, st.enabled = "heslo", "http://192.168.1.1", 0, True
    return st


@pytest.fixture()
def fake_router(monkeypatch):
    _Signal.reads = 0
    monkeypatch.setattr(lte, "RouterSignal", _Signal)
    monkeypatch.setattr(lte, "ping", lambda host, count=10: (42.0, 0, 3.0) if count == 10 else (2.0, 0, None))
    monkeypatch.setattr(lte, "dns_time", lambda server, timeout=3.0: 33)
    return _Signal


# ---------------------------------------------------------------- přestávka ve čtení routeru

def test_router_break_skips_login_but_measures_internet(svc, fake_router):
    st = _settings(svc)
    svc.lte.router_break()
    assert svc.lte.router_break_active
    res = svc.lte.measure(st)
    assert fake_router.reads == 0                       # k routeru se nepřihlásil
    assert res["latency_ms"] == 42.0 and res["verdict"] == "OK"
    assert svc.lte.last_error is None and svc.lte.last_router_error is None   # přestávka není chyba
    svc.lte.router_break_end()
    assert not svc.lte.router_break_active
    svc.lte.measure(st)
    assert fake_router.reads == 1


def test_router_break_ends_by_itself(svc, fake_router, monkeypatch):
    st = _settings(svc)
    svc.lte.router_break(seconds=300)
    monkeypatch.setattr(lte.time, "time", lambda: svc.lte.router_break_until + 1)
    assert not svc.lte.router_break_active
    svc.lte.measure(st)
    assert fake_router.reads == 1


def test_router_break_does_not_count_as_login_failure(svc, fake_router):
    """Přestávka nesmí zvyšovat počítadlo neúspěšných přihlášení (to by čtení odložilo o 15 min a víc)."""
    st = _settings(svc)
    svc.lte.router_break()
    for _ in range(3):
        svc.lte.measure(st)
    assert svc.lte._login_failures == 0 and svc.lte._login_next == 0.0


def test_router_break_buttons(svc, client):
    svc.db.set_setting("lte_enabled", "1")
    svc.db.set_setting("lte_router_password", "heslo")
    page = client.get("/router").text                                    # od 1.22.0 na stránce Router
    assert "Pustit mě do routeru (5 min)" in page and 'name="back" value="router"' in page
    assert "Pustit mě do routeru (5 min)" not in client.get("/connection").text
    r = client.post("/connection/router-break", data={"action": "start", "back": "router"})
    assert "nepřihlásí" in r.text and svc.lte.router_break_active
    assert "Číst router hned" in r.text
    assert "nepřihlásí" in client.get("/connection").text                # i na Signálu a odezvě je vidět přestávka
    r = client.post("/connection/router-break", data={"action": "end", "back": "router"})
    assert not svc.lte.router_break_active and "Pustit mě do routeru (5 min)" in r.text


@pytest.mark.parametrize("back,cil", [("router", "/router"), ("connection", "/connection"), ("home", "/connection"),
                                      ("", "/connection"), ("nesmysl", "/connection"),
                                      ("https://utocnik.example/", "/connection"), ("//utocnik.example", "/connection"),
                                      ("/router", "/connection")])
def test_router_break_back_jen_pevne_hodnoty(svc, client, back, cil):
    """back = jen pevný seznam hodnot, žádná volná adresa (nejde přesměrovat jinam)."""
    for action in ("start", "end"):
        r = client.post("/connection/router-break", data={"action": action, "back": back}, follow_redirects=False)
        assert r.status_code == 303
        assert r.headers["location"].split("?")[0] == cil, (back, r.headers["location"])


def test_router_break_button_hidden_without_router_password(svc, client):
    svc.db.set_setting("lte_enabled", "1")
    page = client.get("/router").text
    assert "Pustit mě do routeru (5 min)" not in page and 'action="/connection/router-break"' not in page
    assert 'id="do-routeru"' in page                                     # oddíl (a kotva) je i bez hesla
    assert 'action="/connection/router-break"' not in client.get("/connection").text
