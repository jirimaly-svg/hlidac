"""SMS z routeru: uložení, upozornění a přeposlání (bez skutečného routeru a sítě)."""
import json
import types
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from hlidac import notify, sms


def msg(i, text, unread=True, sender="Vodafone"):
    return types.SimpleNamespace(id=i, sender=sender, content=text, received_at=datetime(2026, 11, 20, 10, i),
                                 unread=unread)


class FakeClient:
    def __init__(self, msgs):
        self.msgs = msgs

    def get_sms(self):
        return self.msgs


@pytest.fixture()
def svc(tmp_path):
    (tmp_path / "hlidac.toml").write_text('[dns]\nport=53530\n', encoding="utf-8")
    from hlidac.__main__ import Services
    return Services(str(tmp_path))


@pytest.fixture()
def sent(monkeypatch):
    out = []
    monkeypatch.setattr(notify, "_post", lambda url, data, headers, timeout=15: out.append(json.loads(data)))
    return out


def test_key_matches_lte_monitor():
    import hashlib
    m = msg(1, "Data: 80 %")
    expected = hashlib.sha1(f"{m.sender}|{m.received_at}|{m.content}".encode()).hexdigest()[:16]
    assert sms.read(FakeClient([m]))[0]["key"] == expected


def test_first_sync_summary_then_new_messages_forwarded(svc, sent):
    svc.db.set_setting("notify_channel", "telegram")
    svc.db.set_setting("notify_tg_token", "1:A")
    svc.db.set_setting("notify_tg_chat", "5")
    svc.notifier.mark_current()
    old = [msg(i, f"stará {i}", unread=i < 3) for i in range(10)]
    with svc.db.session() as conn:
        assert sms.sync(conn, sms.read(FakeClient(old)), 1000) == 0
    assert svc.notifier.process() == 1
    assert "10 starších SMS (3 nepřečtených)" in sent[0]["text"]
    with svc.db.session() as conn:
        assert sms.sync(conn, sms.read(FakeClient(old)), 1060) == 0              # nic nového
        new = old + [msg(20, "Vyčerpali jste 100 % dat"), msg(21, "Kód 123456")]
        assert sms.sync(conn, sms.read(FakeClient(new)), 1120) == 2
        assert len(sms.inbox(conn, 50)) == 12
    # i když je zpráv víc, SMS se neslučují do souhrnu a jdou celé
    assert svc.notifier.process() == 2
    assert sent[1]["text"].startswith("SMS od Vodafone (20.11. 10:20)") and "Vyčerpali jste 100 % dat" in sent[1]["text"]
    assert "Kód 123456" in sent[2]["text"]


def test_short_mode_hides_text_and_no_duplicates_after_failure(svc, sent, monkeypatch):
    svc.db.set_setting("notify_channel", "ntfy")
    svc.db.set_setting("notify_ntfy_url", "https://ntfy.sh/hlidac-x")
    with svc.db.session() as conn:
        sms.sync(conn, [], 1)
        sms.sync(conn, sms.read(FakeClient([msg(0, "x")])), 2)                  # první s obsahem -> souhrn
    svc.notifier.mark_current()
    svc.db.set_setting("notify_detail", "short")
    with svc.db.session() as conn:
        sms.sync(conn, sms.read(FakeClient([msg(0, "x"), msg(1, "TAJNÝ KÓD 999"), msg(2, "druhá")])), 3)
    calls = {"n": 0}

    def flaky(url, data, headers, timeout=15):
        calls["n"] += 1
        if calls["n"] == 2:
            raise OSError("výpadek")
        sent.append(json.loads(data))
    monkeypatch.setattr(notify, "_post", flaky)
    svc.notifier.process()                     # 1. SMS odešla, 2. selhala
    svc.notifier._retry_after = 0
    svc.notifier.process()                     # pošle jen tu chybějící
    assert len(sent) == 2 and all("999" not in m["message"] for m in sent)
    assert all("Nová SMS z routeru" in m["message"] for m in sent)


def test_connection_page_shows_inbox(svc):
    with svc.db.session() as conn:
        sms.sync(conn, sms.read(FakeClient([msg(1, "Vítejte v síti Vodafone")])), 1)
    from hlidac.web.app import create_app
    client = TestClient(create_app(svc))
    client.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    r = client.get("/router")                                  # od 1.22.0 na stránce Router
    assert "SMS z routeru" in r.text and "Vítejte v síti Vodafone" in r.text
    assert "Vítejte v síti Vodafone" not in client.get("/connection").text
    assert client.get("/api/sms").json()[0]["sender"] == "Vodafone"
    assert 'href="/router#sms">SMS z routeru' in client.get("/kde").text      # od 1.25.0 ne v menu, ale v rejstříku
