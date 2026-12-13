"""Kontext k upozornění na odesílání dat, denní souhrn do mobilu a info upozornění jen v souhrnu."""
import json
import time
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from hlidac import notify, outbound, summary

MB = 1_000_000
H = 3600
NOW = 1_800_000_000 - (1_800_000_000 % H) + 600     # 10 min po celé hodině
MAC = "11:11:11:11:11:11"


@pytest.fixture()
def svc(tmp_path):
    (tmp_path / "hlidac.toml").write_text('[dns]\nport=53530\n', encoding="utf-8")
    from hlidac.__main__ import Services
    return Services(str(tmp_path))


def ts(s):
    return datetime.strptime(s, "%Y-%m-%d %H:%M").timestamp()


def add_dev(conn, mac=MAC, known=1, name="Televize", first=NOW - 40 * 86400):
    return conn.execute("INSERT INTO devices(key, mac, name, ip, first_seen, last_seen, known) VALUES(?,?,?,?,?,?,?)",
                        (mac, mac, name, "192.168.1.9", first, NOW, known)).lastrowid


def add_query(conn, did, domain, etld1, category, t):
    row = conn.execute("SELECT id FROM domains WHERE name=?", (domain,)).fetchone()
    dom = row[0] if row else conn.execute(
        "INSERT INTO domains(name, etld1, category, first_seen, last_seen) VALUES(?,?,?,?,?)",
        (domain, etld1, category, t, t)).lastrowid
    conn.execute("INSERT INTO dns_queries(ts, device_id, client_ip, domain_id, qtype) VALUES(?,?,?,?,'A')",
                 (t, did, "192.168.1.9", dom))


def unknown_upload(conn, with_dns=True):
    conn.execute("INSERT INTO settings(key, value) VALUES(?, 'rx')", (outbound.SETTING_FIELD,))
    did = add_dev(conn, known=0)
    last = NOW - (NOW % H) - H
    conn.execute("INSERT INTO device_traffic(ts, mac, device_id, rx_bytes, tx_bytes, span) VALUES(?,?,?,?,?,300)",
                 (last + 1200, MAC, did, MB, 150 * MB))
    if with_dns:
        for i in range(5):
            add_query(conn, did, "cdn.upload.example.com", "example.com", "cdn", last + 100 + i)
        for i in range(3):
            add_query(conn, did, "t.samsungacr.com", "samsungacr.com", "telemetry", last + 200 + i)
        add_query(conn, did, "x.old.net", "old.net", "other", last - 50)           # mimo hodinu
        add_query(conn, did, "y.new.net", "new.net", "other", last + H + 5)         # mimo hodinu
    return did, last


# ---------------------------------------------------------------- kontext k odesílání

def test_upload_alert_has_top_domains(svc):
    with svc.db.session() as c:
        did, last = unknown_upload(c)
        assert outbound.check(c, NOW) == 1
        a = c.execute("SELECT * FROM alerts WHERE type='upload'").fetchone()
        d = json.loads(a["detail"])
    assert d["dns"] is True and d["dns_queries"] == 8 and d["bytes"] == 150 * MB     # původní klíče zůstaly
    assert [(t["domain"], t["category"], t["queries"]) for t in d["top"]] == [
        ("example.com", "cdn", 5), ("samsungacr.com", "telemetry", 3)]


def test_upload_alert_without_dns_says_so(svc):
    with svc.db.session() as c:
        unknown_upload(c, with_dns=False)
        assert outbound.check(c, NOW) == 1
        d = json.loads(c.execute("SELECT detail FROM alerts WHERE type='upload'").fetchone()[0])
    assert d["dns"] is False and d["top"] == []
    full = notify.NotifySettings(channel="ntfy", ntfy_url="x", ntfy_token="", tg_token="", tg_chat="", detail="full",
                                 new_device=True, malware=True, domains=False, router=True, sms=True, health=True,
                                 outage_min=3, data_daily_mb=0)
    a = {"type": "upload", "severity": "high", "ts": NOW, "title": "T", "detail": json.dumps(d)}
    assert "nepoužívá Hlídač jako DNS" in notify.format_alert(a, full)[1]


def test_upload_text_full_and_short(svc):
    with svc.db.session() as c:
        unknown_upload(c)
        outbound.check(c, NOW)
        a = dict(c.execute("SELECT * FROM alerts WHERE type='upload'").fetchone())
    kw = dict(channel="ntfy", ntfy_url="x", ntfy_token="", tg_token="", tg_chat="", new_device=True, malware=True,
              domains=False, router=True, sms=True, health=True, outage_min=3, data_daily_mb=0)
    msg = notify.format_alert(a, notify.NotifySettings(detail="full", **kw))[1]
    assert "example.com (CDN, 5×), samsungacr.com (Telemetrie, 3×)" in msg
    short = notify.format_alert(a, notify.NotifySettings(detail="short", **kw))[1]
    assert "example.com" not in short and "samsungacr" not in short            # stručný režim bez domén
    old = dict(a, detail=json.dumps({"bytes": 1}))                              # starší upozornění bez kontextu
    assert "ptalo" not in notify.format_alert(old, notify.NotifySettings(detail="full", **kw))[1]


def test_gui_shows_context(svc):
    from hlidac.web.app import create_app
    cl = TestClient(create_app(svc))
    cl.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    with svc.db.session() as c:
        did, _ = unknown_upload(c)
        outbound.check(c, int(time.time()))             # hodina "teď" - alert se vytvoří s ts = nyní
        n = c.execute("SELECT COUNT(*) FROM alerts WHERE type='upload'").fetchone()[0]
        if not n:                                       # bez dat v aktuální hodině: ručně stejný detail
            d = outbound.hour_context(c, did, NOW - (NOW % H) - H)
            c.execute("INSERT INTO alerts(ts, device_id, type, severity, title, detail) VALUES(?,?,?,?,?,?)",
                      (int(time.time()), did, "upload", "high", "Neznámé zařízení odeslalo ven", json.dumps(d)))
    page = cl.get("/alerts?all=1").text
    assert "V té hodině se ptalo hlavně na" in page and "example.com" in page
    assert "example.com" in cl.get(f"/devices/{did}").text


# ---------------------------------------------------------------- denní souhrn

def fill_day(svc, day_ts):
    with svc.db.session() as c:
        c.execute("INSERT INTO settings(key, value) VALUES(?, 'rx')", (outbound.SETTING_FIELD,))
        a = add_dev(c, "aa:00", 1, "Notebook", day_ts - 99 * 86400)
        b = add_dev(c, "aa:01", 0, "Cizí telefon", day_ts + 3600)
        c.execute("UPDATE devices SET first_seen=? WHERE id=?", (day_ts + 3600, b))
        for mac, did, rx, tx in (("aa:00", a, 8_000 * MB, 500 * MB), ("aa:01", b, 100 * MB, 20 * MB)):
            c.execute("INSERT INTO device_traffic(ts, mac, device_id, rx_bytes, tx_bytes, span) VALUES(?,?,?,?,?,300)",
                      (day_ts + 7200, mac, did, rx, tx))
        c.execute("INSERT INTO lte_traffic(ts, total_bytes, delta_bytes, own_bytes) VALUES(?,0,?,0)",
                  (day_ts + 7200, 9_000 * MB))
        for i in range(4):
            add_query(c, a, "r.netflix.com", "netflix.com", "streaming", day_ts + 7000 + i)
        add_query(c, a, "x.github.com", "github.com", "other", day_ts + 7100)
        for i in range(3):
            c.execute("INSERT INTO lte_measurements(ts, latency_ms, verdict, source) VALUES(?,NULL,'VÝPADEK','hlidac')",
                      (day_ts + 10000 + i * 60,))
        c.execute("INSERT INTO alerts(ts, type, severity, title) VALUES(?,'upload','warn','Nepřečtené')", (day_ts + 8000,))
        c.execute("INSERT INTO alerts(ts, type, severity, title, acknowledged) VALUES(?,'upload','high','Přečtené',1)",
                  (day_ts + 8100,))
        c.execute("INSERT INTO alerts(ts, type, severity, title) VALUES(?,'device_silent','info','Ztichlo')", (day_ts + 8200,))


def test_day_summary_content(svc):
    day_ts = ts("2026-12-04 00:00")
    fill_day(svc, day_ts)
    start, end = summary.day_bounds(ts("2026-12-04 20:00"))
    assert datetime.fromtimestamp(start).strftime("%H:%M") == "00:00"
    with svc.db.session() as c:
        w = summary.day(c, start, end, info_digest=True)
    assert w["data"] == 9_000 * MB and w["sent"] == 520 * MB
    assert w["top"][0]["who"] == "Notebook" and w["top"][0]["domains"] == ["netflix.com", "github.com"]
    assert w["new_devices"] == ["Cizí telefon"] and w["new_unknown"] == 1
    assert w["outages"] == 1 and w["unread"] == 1 and w["unread_high"] == 0 and w["digest"] == ["Ztichlo"]
    t = summary.day_text(w)
    assert "Data z LTE dnes: 9,00 GB (odesláno 520,0 MB)" in t and "• Notebook 8,50 GB – netflix.com, github.com" in t
    assert "Nová zařízení: 1 (neznámá: 1) – Cizí telefon" in t and "1 výpadek (3 min)" in t
    assert "Nepřečtená důležitá upozornění: 1" in t and "• Ztichlo" in t
    short = summary.day_text(w, short=True)
    assert "Notebook" not in short and "netflix" not in short and "Cizí" not in short and "Ztichlo" not in short
    assert len(t.splitlines()) <= 12


def test_day_sent_once_and_not_backfilled(svc):
    sent = []
    send = lambda t, m: sent.append((t, m))
    assert not summary.maybe_send_daily(svc.db, send, False, hour=20, ts=ts("2026-12-04 19:59"))   # ještě ne
    assert summary.maybe_send_daily(svc.db, send, False, hour=20, ts=ts("2026-12-04 20:01"))
    assert not summary.maybe_send_daily(svc.db, send, False, hour=20, ts=ts("2026-12-04 20:30"))   # restart: ne dvakrát
    assert not summary.maybe_send_daily(svc.db, send, False, hour=20, ts=ts("2026-12-04 23:59"))
    # Hlídač dva dny neběžel: přijde jen dnešní, ne zmeškané
    assert summary.maybe_send_daily(svc.db, send, False, hour=20, ts=ts("2026-12-07 21:00"))
    assert not summary.maybe_send_daily(svc.db, send, False, hour=20, ts=ts("2026-12-07 22:00"))
    assert len(sent) == 2 and sent[1][0] == "Hlídač: dnes 07.12."
    assert svc.db.get_setting(summary.DAILY_SENT_KEY) == "2026-12-07"


def test_day_failed_send_is_retried(svc):
    def boom(t, m):
        raise OSError("síť")
    with pytest.raises(OSError):
        summary.maybe_send_daily(svc.db, boom, False, hour=20, ts=ts("2026-12-04 20:05"))
    assert summary.daily_due(svc.db, ts("2026-12-04 20:40"), 20)


def channel(svc, **extra):
    svc.db.set_setting("notify_channel", "ntfy")
    svc.db.set_setting("notify_ntfy_url", "https://ntfy.sh/hlidac-test")
    for k, v in extra.items():
        svc.db.set_setting(k, v)


def test_notifier_daily_off_by_default_and_respects_settings(svc, monkeypatch):
    sent = []
    monkeypatch.setattr(notify, "send", lambda st, title, msg, severity="warn": sent.append((title, msg)))
    channel(svc)
    assert notify.load_settings(svc.db).daily is False and notify.load_settings(svc.db).daily_hour == 20
    assert not svc.notifier.daily(ts("2026-12-04 21:00")) and not sent             # výchozí vypnuto
    svc.db.set_setting("notify_daily", "1")
    svc.db.set_setting("notify_daily_hour", "22")
    assert not svc.notifier.daily(ts("2026-12-04 21:00"))                           # před nastavenou hodinou
    assert svc.notifier.daily(ts("2026-12-04 22:00")) and sent and sent[0][0].startswith("Hlídač: dnes")
    monkeypatch.setattr(notify, "send", lambda *a, **k: (_ for _ in ()).throw(OSError("síť")))
    svc.db.set_setting(summary.DAILY_SENT_KEY, "")
    assert not svc.notifier.daily(ts("2026-12-04 22:30"))
    assert svc.notifier._daily_retry > time.time() + 1700


def test_daily_settings_form_and_no_backfill_on_enable(svc):
    from hlidac.web.app import create_app
    cl = TestClient(create_app(svc))
    cl.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    s = cl.get("/mobil").text                           # do 1.22.0 v Nastavení
    assert 'name="daily"' in s and 'name="daily_hour"' in s and 'name="info_digest"' in s
    cl.post("/settings/notify", data={"channel": "", "detail": "full", "daily": "1", "daily_hour": "0",
                                      "info_digest": "1"})
    assert svc.db.get_setting("notify_daily") == "1" and svc.db.get_setting("notify_daily_hour") == "0"
    assert svc.db.get_setting("notify_info_digest") == "1"
    assert svc.db.get_setting(summary.DAILY_SENT_KEY) == datetime.now().strftime("%Y-%m-%d")   # dnes už ne
    cl.post("/settings/notify", data={"channel": "", "detail": "full", "daily_hour": "99"})
    assert svc.db.get_setting("notify_daily") == "0" and svc.db.get_setting("notify_daily_hour") == "23"


# ---------------------------------------------------------------- info jen v souhrnu

def settings(**kw):
    base = dict(channel="ntfy", ntfy_url="x", ntfy_token="", tg_token="", tg_chat="", detail="full",
                new_device=True, malware=True, domains=True, router=True, sms=True, health=True,
                outage_min=3, data_daily_mb=0)
    return notify.NotifySettings(**base | kw)


def test_info_digest_wanted():
    info_silent = {"type": "device_silent", "severity": "info"}
    info_domain = {"type": "new_domain", "severity": "info"}
    assert notify.wanted(info_silent, settings()) and notify.wanted(info_domain, settings())     # dosud beze změny
    on = settings(daily=True, info_digest=True)
    assert not notify.wanted(info_silent, on) and not notify.wanted(info_domain, on)
    assert notify.wanted({"type": "sms", "severity": "info"}, on)                 # SMS vždy
    assert notify.wanted({"type": "upload", "severity": "high"}, on)              # důležité vždy
    assert notify.wanted({"type": "night_activity", "severity": "warn"}, on)
    assert notify.wanted(info_silent, settings(daily=False, info_digest=True))    # bez souhrnu by se info ztratilo


def test_info_digest_process_and_summary(svc, monkeypatch):
    sent = []
    monkeypatch.setattr(notify, "send", lambda st, title, msg, severity="warn": sent.append((title, msg)))
    channel(svc, notify_daily="1", notify_info_digest="1", notify_last_id="0")
    with svc.db.session() as c:
        c.execute("INSERT INTO alerts(ts, type, severity, title) VALUES(?,'device_silent','info','Ztichlo')", (NOW,))
        c.execute("INSERT INTO alerts(ts, type, severity, title) VALUES(?,'upload','high','Důležité')", (NOW,))
    assert svc.notifier.process() == 1 and "Důležité" in sent[0][1]
    assert not any("Ztichlo" in m for _, m in sent)
    with svc.db.session() as c:
        w = summary.day(c, NOW - 3600, NOW + 3600, info_digest=True)
        assert w["digest"] == ["Ztichlo"]
        assert summary.day(c, NOW - 3600, NOW + 3600)["digest"] == []             # bez volby se nepřidává
