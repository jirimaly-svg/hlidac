"""Noční klid upozornění do mobilu: v klidu jen výjimky, ráno jedna souhrnná zpráva (stav v DB)."""
import json
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from hlidac import notify
from hlidac.store import add_alert


def t(h, m=0, day=20):
    return datetime(2026, 11, day, h, m).timestamp()


@pytest.fixture()
def svc(tmp_path):
    (tmp_path / "hlidac.toml").write_text('[dns]\nport=53530\n', encoding="utf-8")
    from hlidac.__main__ import Services
    return Services(str(tmp_path))


@pytest.fixture()
def sent(monkeypatch):
    out = []
    monkeypatch.setattr(notify, "_post", lambda url, data, headers, timeout=15: out.append(json.loads(data.decode())))
    return out


def setup(db, quiet="1", frm="22:00", to="07:00"):
    db.set_setting("notify_channel", "ntfy")
    db.set_setting("notify_ntfy_url", "https://ntfy.sh/hlidac-test123")
    db.set_setting("notify_quiet", quiet)
    db.set_setting("notify_quiet_from", frm)
    db.set_setting("notify_quiet_to", to)


def alert(db, type_, sev="warn", title="x"):
    with db.session() as c:
        add_alert(c, type_, sev, title)


def pending(db):
    return json.loads(db.get_setting(notify.QUIET_PENDING_KEY) or "{}").get("counts", {})


def test_in_quiet_across_midnight_and_edges(svc):
    setup(svc.db)
    st = notify.load_settings(svc.db)
    assert notify.in_quiet(st, t(22, 0)) and notify.in_quiet(st, t(23, 59)) and notify.in_quiet(st, t(0, 30))
    assert notify.in_quiet(st, t(6, 59)) and not notify.in_quiet(st, t(7, 0)) and not notify.in_quiet(st, t(21, 59))
    setup(svc.db, frm="13:00", to="14:30")           # úsek bez půlnoci
    st = notify.load_settings(svc.db)
    assert notify.in_quiet(st, t(13, 0)) and notify.in_quiet(st, t(14, 29)) and not notify.in_quiet(st, t(14, 30))
    setup(svc.db, frm="22:00", to="22:00")           # stejný začátek a konec = žádný klid
    assert not notify.in_quiet(notify.load_settings(svc.db), t(22, 0))


def test_default_off_and_bad_values(svc):
    st = notify.load_settings(svc.db)
    assert st.quiet is False and (st.quiet_from, st.quiet_to) == ("22:00", "07:00")
    assert not notify.in_quiet(st, t(23))
    svc.db.set_setting("notify_quiet_from", "25:99")
    svc.db.set_setting("notify_quiet_to", "6:5")
    st = notify.load_settings(svc.db)
    assert (st.quiet_from, st.quiet_to) == ("22:00", "06:05")


def test_quiet_holds_and_exceptions_go(svc, sent):
    setup(svc.db)
    svc.notifier.mark_current()
    alert(svc.db, "night_activity")                          # počká
    alert(svc.db, "lte_degraded")                            # počká
    alert(svc.db, "health", "warn", "Raspberry Pi je přehřáté")   # počká (není vážné)
    alert(svc.db, "lte_outage", title="Výpadek internetu 12 min")
    alert(svc.db, "new_device", title="Nové zařízení v síti")
    alert(svc.db, "upload", title="Neobvyklé odesílání")
    alert(svc.db, "new_domain", "high", "Nová doména evil.example")   # malware
    alert(svc.db, "health", "high", "DNS senzor neběží")
    assert svc.notifier.process(ts=t(2)) == 5
    texts = " ".join(p["message"] for p in sent)
    assert "Výpadek" in texts and "evil.example" in texts and "DNS senzor" in texts
    assert "přehřáté" not in texts
    assert pending(svc.db) == {"night_activity": 1, "lte_degraded": 1, "health": 1}
    assert svc.notifier.quiet_summary(ts=t(3)) is False       # v noci souhrn nechodí
    with svc.db.session() as c:                              # v Hlídači zůstalo všechno
        assert c.execute("SELECT COUNT(*) FROM alerts").fetchone()[0] == 8


def test_sms_go_at_night(svc, sent):
    setup(svc.db)
    svc.db.set_setting("notify_sms", "1")
    svc.notifier.mark_current()
    with svc.db.session() as c:
        add_alert(c, "sms", "info", "SMS", detail={"sender": "Banka", "content": "Kód 1234"})
    assert svc.notifier.process(ts=t(23)) == 1 and not pending(svc.db)


def test_morning_summary_once(svc, sent):
    setup(svc.db)
    svc.notifier.mark_current()
    for _ in range(3):
        alert(svc.db, "night_activity")
    alert(svc.db, "lte_degraded")
    svc.notifier.process(ts=t(1))
    assert not sent
    assert svc.notifier.quiet_summary(ts=t(7, 0)) is True
    assert len(sent) == 1 and sent[0]["title"] == "Hlídač: během noci"
    msg = sent[0]["message"]
    assert msg.startswith("Během noci: 4 upozornění")
    assert "3× Aktivita v noci" in msg and "1× Signál LTE horší než obvykle" in msg
    assert svc.notifier.quiet_summary(ts=t(7, 1)) is False and len(sent) == 1   # jen jednou
    # ve dne se posílá normálně, nic se nezapočítává
    alert(svc.db, "night_activity")
    assert svc.notifier.process(ts=t(9)) == 1 and not pending(svc.db)


def test_restart_at_night_keeps_summary(svc, sent, tmp_path):
    setup(svc.db)
    svc.notifier.mark_current()
    alert(svc.db, "device_silent", "warn")
    alert(svc.db, "night_activity")
    svc.notifier.process(ts=t(23))
    # restart Hlídače: nový Notifier nad stejnou databází (stav je v settings, ne v paměti)
    from hlidac.notify import Notifier
    n2 = Notifier(svc.db)
    alert(svc.db, "night_activity")
    n2.process(ts=t(4))
    assert not sent
    assert n2.quiet_summary(ts=t(7, 5)) is True
    assert "Během noci: 3 upozornění" in sent[0]["message"] and "2× Aktivita v noci" in sent[0]["message"]


def test_failed_send_no_double_count_and_retry(svc, sent, monkeypatch):
    setup(svc.db)
    svc.notifier.mark_current()
    alert(svc.db, "night_activity")
    alert(svc.db, "lte_outage", title="Výpadek internetu")
    calls = {"n": 0}

    def boom(*a, **k):
        calls["n"] += 1
        raise OSError("síť")
    monkeypatch.setattr(notify, "_post", boom)
    assert svc.notifier.process(ts=t(2)) == 0                 # výjimku se nepodařilo poslat
    svc.notifier._retry_after = 0
    svc.notifier.process(ts=t(2, 10))                         # stejné řádky znovu
    assert pending(svc.db) == {"night_activity": 1}           # nezapočítáno dvakrát
    assert svc.notifier.quiet_summary(ts=t(7, 0)) is False    # chyba sítě -> zkusí za 5 min
    assert pending(svc.db) == {"night_activity": 1}
    monkeypatch.setattr(notify, "_post", lambda url, data, headers, timeout=15: sent.append(json.loads(data.decode())))
    assert svc.notifier.quiet_summary(ts=t(7, 2)) is False    # ještě čeká
    assert svc.notifier.quiet_summary(ts=t(7, 6)) is True and "1× Aktivita v noci" in sent[0]["message"]


def test_summary_caps_lines(svc, sent):
    setup(svc.db)
    svc.notifier.mark_current()
    for typ in ("night_activity", "device_silent", "lte_degraded", "web_down", "web_up", "sensor_silent",
                "sensor_battery"):
        alert(svc.db, typ)
    svc.db.set_setting("notify_sensors", "1")
    svc.notifier.process(ts=t(3))
    assert svc.notifier.quiet_summary(ts=t(8)) is True
    lines = sent[0]["message"].split("\n")
    assert len(lines) <= 8 and any(line.startswith("… a další (2)") for line in lines)


def test_quiet_off_sends_normally(svc, sent):
    setup(svc.db, quiet="0")
    svc.notifier.mark_current()
    alert(svc.db, "night_activity")
    assert svc.notifier.process(ts=t(2)) == 1 and not pending(svc.db)


def test_settings_form(svc):
    from hlidac.web.app import create_app
    cl = TestClient(create_app(svc))
    cl.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    page = cl.get("/mobil").text                        # do 1.22.0 v Nastavení
    assert 'name="quiet"' in page and 'name="quiet_from"' in page and 'value="22:00"' in page
    cl.post("/settings/notify", data={"channel": "", "detail": "full", "outage_min": "3", "quiet": "1",
                                      "quiet_from": "23:30", "quiet_to": "06:15"})
    st = notify.load_settings(svc.db)
    assert st.quiet and (st.quiet_from, st.quiet_to) == ("23:30", "06:15")
    cl.post("/settings/notify", data={"channel": "", "detail": "full", "outage_min": "3",
                                      "quiet_from": "nesmysl", "quiet_to": "06:15"})
    st = notify.load_settings(svc.db)
    assert not st.quiet and st.quiet_from == "23:30"


def test_notifier_loop_runs_quiet_summary(svc, monkeypatch):
    calls = []
    n = svc.notifier
    monkeypatch.setattr(n, "quiet_summary", lambda: calls.append(1) or False)
    monkeypatch.setattr(n._stop, "wait", lambda s: bool(calls))
    monkeypatch.setattr(n, "process", lambda: 0)
    monkeypatch.setattr(n, "weekly", lambda ts=None: False)
    n._run()
    assert calls
