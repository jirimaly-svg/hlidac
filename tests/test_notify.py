"""Upozornění do mobilu: výběr, formát, odeslání (bez skutečné sítě), výpadky a spotřeba z měření."""
import json
import time

import pytest
from fastapi.testclient import TestClient

from hlidac import notify
from hlidac.store import add_alert


@pytest.fixture()
def svc(tmp_path):
    (tmp_path / "hlidac.toml").write_text('[dns]\nport=53530\n', encoding="utf-8")
    from hlidac.__main__ import Services
    return Services(str(tmp_path))


@pytest.fixture()
def sent(monkeypatch):
    out = []
    monkeypatch.setattr(notify, "_post", lambda url, data, headers, timeout=15: out.append(
        (url, json.loads(data.decode()), headers)))
    return out


def setup_ntfy(db, **extra):
    db.set_setting("notify_channel", "ntfy")
    db.set_setting("notify_ntfy_url", "https://ntfy.sh/hlidac-test123")
    for k, v in extra.items():
        db.set_setting(k, v)


def test_new_topic_is_random():
    a, b = notify.new_ntfy_url(), notify.new_ntfy_url()
    assert a != b and a.startswith("https://ntfy.sh/hlidac-") and len(a) > 30


def test_ntfy_payload_and_filtering(svc, sent):
    setup_ntfy(svc.db)
    svc.notifier.mark_current()
    with svc.db.session() as conn:
        add_alert(conn, "new_domain", "high", "Nová doména evil.example", detail={"category": "malware"})
        add_alert(conn, "new_domain", "warn", "Nová doména neznama.example")        # ostatní domény: vypnuto
        add_alert(conn, "new_device", "warn", "Nové zařízení v síti (192.168.1.50)", detail={"vendor": "Google, Inc."})
    assert svc.notifier.process() == 2
    url, payload, _ = sent[0]
    assert url == "https://ntfy.sh/" and payload["topic"] == "hlidac-test123" and payload["priority"] == 5
    assert "evil.example" in payload["message"] and "Kategorie: malware" in payload["message"]
    assert "Google, Inc." in sent[1][1]["message"]
    assert svc.notifier.process() == 0                                                # nic nového


def test_old_alerts_not_sent_and_short_mode(svc, sent):
    with svc.db.session() as conn:
        add_alert(conn, "new_device", "warn", "Staré zařízení")
    setup_ntfy(svc.db, notify_detail="short")
    svc.notifier.mark_current()
    with svc.db.session() as conn:
        add_alert(conn, "new_device", "warn", "Nové zařízení v síti (192.168.1.77)")
    assert svc.notifier.process() == 1
    msg = sent[0][1]["message"]
    assert "Nové zařízení v síti" in msg and "192.168.1.77" not in msg and sent[0][1]["title"] == "Hlídač"


def test_batch_summary_and_retry(svc, sent, monkeypatch):
    setup_ntfy(svc.db)
    svc.notifier.mark_current()
    with svc.db.session() as conn:
        for i in range(8):
            add_alert(conn, "new_device", "warn", f"Nové zařízení v síti (192.168.1.{i})")
    assert svc.notifier.process() == 1 and sent[0][1]["title"] == "Hlídač: 8 upozornění"
    # chyba odeslání: nic se neztratí, zkusí se znovu později
    with svc.db.session() as conn:
        add_alert(conn, "new_device", "warn", "Další")
    def boom(*a, **k):
        raise OSError("bez internetu")
    monkeypatch.setattr(notify, "_post", boom)
    assert svc.notifier.process() == 0 and "bez internetu" in svc.notifier.last_error
    monkeypatch.setattr(notify, "_post", lambda url, data, headers, timeout=15: sent.append((url, json.loads(data), headers)))
    svc.notifier._retry_after = 0
    assert svc.notifier.process() == 1 and "Další" in sent[-1][1]["message"]


def test_telegram_payload(svc, sent):
    svc.db.set_setting("notify_channel", "telegram")
    svc.db.set_setting("notify_tg_token", "123:ABC")
    svc.db.set_setting("notify_tg_chat", "42")
    notify.send(notify.load_settings(svc.db), "T", "zpráva")
    url, payload, _ = sent[0]
    assert url == "https://api.telegram.org/bot123:ABC/sendMessage" and payload["chat_id"] == "42"


def test_outage_alert_after_recovery_and_data_usage(svc):
    st = notify.load_settings(svc.db)
    st.data_daily_mb = 1
    mon = svc.lte
    t = int(time.time()) - 600
    with svc.db.session() as conn:
        for i, v in enumerate(["OK", "VÝPADEK", "VÝPADEK", "BEZ SÍTĚ", "VÝPADEK", "VÝPADEK", "OK"]):
            notify.check_measure(conn, mon, t + i * 60, v, st)
        alerts = conn.execute("SELECT type, title FROM alerts").fetchall()
        assert [a["type"] for a in alerts] == ["lte_outage"] and "Výpadek internetu 5 min" in alerts[0]["title"]
        from hlidac import traffic
        traffic.record_lte(conn, t, 1_000_000_000)
        traffic.record_lte(conn, t + 60, 1_002_000_000)
        notify.check_measure(conn, mon, t + 60, "OK", st)
        notify.check_measure(conn, mon, t + 120, "OK", st)        # jen jednou za den
        assert conn.execute("SELECT COUNT(*) FROM alerts WHERE type='data_usage'").fetchone()[0] == 1
    # krátký výpadek pod limitem se nehlásí
    st.outage_min = 3
    with svc.db.session() as conn:
        for i, v in enumerate(["VÝPADEK", "OK"]):
            notify.check_measure(conn, mon, t + 300 + i * 60, v, st)
        assert conn.execute("SELECT COUNT(*) FROM alerts WHERE type='lte_outage'").fetchone()[0] == 1


def test_settings_page_and_routes(svc, sent, monkeypatch):
    from hlidac.web.app import create_app
    client = TestClient(create_app(svc))
    client.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    assert "Upozornění do mobilu" in client.get("/mobil").text        # do 1.22.0 v Nastavení
    r = client.post("/settings/notify", data={"channel": "ntfy", "new_device": "1", "malware": "1", "outage_min": "3",
                                              "gui_password": "tajneheslo"})
    assert "uloženo" in r.text
    st = notify.load_settings(svc.db)
    assert st.ready and st.ntfy_url.startswith("https://ntfy.sh/hlidac-") and st.ntfy_url not in r.text
    shown = client.post("/settings/notify/show-topic", data={"gui_password": "tajneheslo"})
    assert st.ntfy_url in shown.text and shown.headers["cache-control"] == "no-store"
    r = client.post("/settings/notify/test")
    assert "odesláno" in r.text and sent[-1][1]["title"] == "Hlídač: zkušební upozornění"
    client.post("/settings/notify", data={"channel": "telegram", "tg_token": "999999:SECRETsecretSECRETsecretSECRETsecret", "tg_chat": "7",
                                          "gui_password": "tajneheslo"})
    r = client.get("/mobil")
    assert "SECRETsecret" not in r.text and "token bota uložen" in r.text
    assert "SECRETsecret" not in client.get("/settings").text
    monkeypatch.setattr(notify, "telegram_chat_id", lambda token: "12345")
    r = client.post("/settings/notify/telegram-chat", data={"gui_password": "tajneheslo"})
    assert "Chat nalezen (12345)" in r.text and notify.load_settings(svc.db).tg_chat == "12345"


def test_router_password_alert_goes_to_phone(svc, monkeypatch):
    """Na Linuxu běží Hlídač jako služba bez ikony - pozastavené čtení routeru se musí dozvědět z mobilu."""
    from hlidac import notify
    from hlidac.store import add_alert
    st = notify.load_settings(svc.db)
    assert notify.wanted({"type": "router_password", "severity": "warn"}, st) is True
    with svc.db.session() as conn:
        add_alert(conn, "router_password", "warn", "Router odmítl heslo – test")
    sent = []
    monkeypatch.setattr(notify, "send", lambda st, title, msg, severity="warn": sent.append((title, msg)))
    svc.db.set_setting("notify_channel", "ntfy")
    svc.db.set_setting("notify_ntfy_url", "https://ntfy.sh/hlidac-test")
    svc.notifier.process()
    assert any("Router odmítl heslo" in (t + m) for t, m in sent)


def test_router_password_alert_uses_known_severity():
    import inspect
    from hlidac import lte
    assert '"router_password", "warning"' not in inspect.getsource(lte)
