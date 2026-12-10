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
    page = client.get("/connection").text
    assert "Pustit mě do routeru (5 min)" in page
    r = client.post("/connection/router-break", data={"action": "start"})
    assert "nepřihlásí" in r.text and svc.lte.router_break_active
    assert "Číst router hned" in r.text
    r = client.post("/connection/router-break", data={"action": "end"})
    assert not svc.lte.router_break_active and "Pustit mě do routeru" in r.text


def test_router_break_button_hidden_without_router_password(svc, client):
    svc.db.set_setting("lte_enabled", "1")
    assert "Pustit mě do routeru" not in client.get("/connection").text


# ---------------------------------------------------------------- Telegram

def test_chat_id_filled_by_browser_is_rejected(svc, client):
    """Edge doplnil do chat ID uložené jméno „haha“ - Telegram pak hlásil jen „odmítl chat ID“."""
    r = client.post("/settings/notify", data={"channel": "telegram", "tg_token": TOKEN, "tg_chat": "haha",
                                              "gui_password": "tajneheslo"})
    assert "chat ID musí být číslo" in r.text
    st = notify.load_settings(svc.db)
    assert st.channel == "" and st.tg_chat == "" and st.tg_token == ""   # nic se neuložilo


@pytest.mark.parametrize("chat", ["123456789", "-1001234567890", "@muj_kanal"])
def test_valid_chat_ids_are_saved(svc, client, chat):
    client.post("/settings/notify", data={"channel": "telegram", "tg_token": TOKEN, "tg_chat": chat,
                                          "gui_password": "tajneheslo"})
    st = notify.load_settings(svc.db)
    assert st.channel == "telegram" and st.tg_chat == chat and st.ready


def test_find_chat_turns_telegram_on(svc, client, monkeypatch):
    monkeypatch.setattr(notify, "telegram_chat_id", lambda token: "12345")
    assert notify.load_settings(svc.db).channel == ""
    r = client.post("/settings/notify/telegram-chat", data={"tg_token": TOKEN, "gui_password": "tajneheslo"})
    st = notify.load_settings(svc.db)
    assert st.channel == "telegram" and st.tg_chat == "12345" and st.ready
    assert "Telegram zapnuta" in r.text and "Poslat zkušební upozornění" in r.text


def test_find_chat_still_needs_password(svc, client, monkeypatch):
    monkeypatch.setattr(notify, "telegram_chat_id", lambda token: "12345")
    r = client.post("/settings/notify/telegram-chat", data={"tg_token": TOKEN, "gui_password": "spatne"})
    st = notify.load_settings(svc.db)
    assert st.channel == "" and st.tg_chat == "" and "Nesprávné heslo" in r.text


def test_find_chat_not_found_mentions_manual_way(svc, client, monkeypatch):
    monkeypatch.setattr(notify, "telegram_chat_id", lambda token: None)
    r = client.post("/settings/notify/telegram-chat", data={"tg_token": TOKEN, "gui_password": "tajneheslo"})
    assert "@userinfobot" in r.text


def test_notify_message_shown_at_notify_panel(client):
    """Hláška z upozornění se ukáže v jejich rámečku, ne nahoře na stránce (tam ji nebylo vidět)."""
    r = client.post("/settings/notify/telegram-chat", data={"tg_token": TOKEN, "gui_password": ""})
    html = r.text
    banner = html.find("Chat se nehledal")
    assert banner > html.find("<h2>Upozornění do mobilu</h2>") > 0
    assert html.count("Chat se nehledal") == 1


def test_password_managers_get_their_own_username_field(client):
    html = client.get("/settings").text
    assert 'autocomplete="username"' in html
    chat = html[html.find('name="tg_chat"'):]
    assert 'autocomplete="off"' in chat[:400]


def test_after_break_router_config_is_checked_right_away(svc, fake_router, monkeypatch):
    """Uživatel v routeru nejspíš něco měnil: po přestávce se nastavení routeru porovná hned."""
    svc.lte._config_now = False
    svc.lte.router_break()
    svc.lte.router_break_end()
    assert svc.lte._config_now is True
    svc.lte._config_now = False
    svc.lte.router_break(seconds=300)
    end = svc.lte.router_break_until
    monkeypatch.setattr(lte.time, "time", lambda: end + 1)
    seen = []
    real = _Signal.read
    monkeypatch.setattr(_Signal, "read", lambda self, **kw: seen.append(kw.get("config_state") is not None) or real(self, **kw))
    svc.lte.measure(_settings(svc))
    assert seen == [True] and svc.lte.router_break_until == 0.0


def test_break_does_not_cancel_wrong_password_pause(svc, fake_router):
    st = _settings(svc)
    svc.db.set_setting("lte_auth_paused", lte.auth_pause_key(st.router_url, st.password))
    svc.lte.router_break()
    svc.lte.router_break_end()
    svc.lte.measure(st)
    assert fake_router.reads == 0 and svc.lte.router_auth_paused


def test_break_does_not_mark_devices_gone(svc, fake_router, monkeypatch):
    from hlidac import wifi
    calls = []
    monkeypatch.setattr(wifi, "sync", lambda *a, **kw: calls.append(1) or [])
    svc.lte.router_break()
    svc.lte.measure(_settings(svc))
    assert calls == []


def test_find_chat_keeps_working_ntfy(svc, client, monkeypatch):
    svc.db.set_setting("notify_channel", "ntfy")
    svc.db.set_setting("notify_ntfy_url", "https://ntfy.sh/hlidac-test")
    monkeypatch.setattr(notify, "telegram_chat_id", lambda token: "12345")
    r = client.post("/settings/notify/telegram-chat", data={"tg_token": TOKEN, "gui_password": "tajneheslo"})
    st = notify.load_settings(svc.db)
    assert st.channel == "ntfy" and st.tg_chat == "12345" and "přes ntfy" in r.text


def test_stored_bad_chat_id_page_still_loads(svc, client):
    svc.db.set_setting("notify_tg_chat", "haha")
    assert client.get("/settings").status_code == 200
    r = client.post("/settings/notify", data={"channel": "telegram", "tg_chat": "haha", "gui_password": "tajneheslo"})
    assert r.status_code == 200 and "chat ID musí být číslo" in r.text


def test_login_page_has_username_for_password_managers(client):
    client.post("/logout")
    assert 'autocomplete="username"' in client.get("/login").text
