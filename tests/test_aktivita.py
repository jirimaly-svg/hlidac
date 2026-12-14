"""Neobvyklá aktivita zařízení: provoz v noci a zařízení, která přestala komunikovat."""
import json
import time as _time
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from hlidac import activity, notify

H = 3600
DAY = 86400
# ráno po noci, kterou vyhodnocujeme: 6:00 místního času
MORNING = datetime(2026, 11, 20, 6, 0)
NOW = int(MORNING.timestamp())


@pytest.fixture()
def svc(tmp_path):
    (tmp_path / "hlidac.toml").write_text('[dns]\nport=53530\n', encoding="utf-8")
    from hlidac.__main__ import Services
    return Services(str(tmp_path))


def dev(conn, mac, known=1, is_self=0, first_seen=NOW - 60 * DAY, last_seen=NOW):
    cur = conn.execute("INSERT INTO devices(key, mac, ip, name, first_seen, last_seen, known, is_self) "
                       "VALUES(?,?,?,?,?,?,?,?)", (mac, mac, "192.168.1.9", f"zarizeni-{mac[-2:]}",
                                                   first_seen, last_seen, known, is_self))
    return cur.lastrowid


def domain(conn, name):
    r = conn.execute("SELECT id FROM domains WHERE name=?", (name,)).fetchone()
    if r:
        return r[0]
    return conn.execute("INSERT INTO domains(name, etld1, category, first_seen, last_seen) VALUES(?,?,?,?,?)",
                        (name, name, "unknown", NOW - 90 * DAY, NOW)).lastrowid


def queries(conn, did, ts, n, name="example.com"):
    dom = domain(conn, name)
    conn.executemany("INSERT INTO dns_queries(ts, device_id, client_ip, domain_id, qtype) VALUES(?,?,?,?,?)",
                     [(ts + i % 600, did, "192.168.1.9", dom, "A") for i in range(n)])


def night_stats(conn, did, nights, per_night):
    """Souhrny předchozích nocí ve stats_hourly (jak je sečte údržba)."""
    for i in range(1, nights + 1):
        s, _ = activity.night_bounds((MORNING - timedelta(days=i)).date())
        conn.execute("INSERT INTO stats_hourly(bucket, device_id, category, queries) VALUES(?,?,?,?)",
                     ((s // H) * H + H, did, "unknown", per_night))


def tonight_start():
    return activity.night_bounds(MORNING.date())[0]


# ---------------------------------------------------------------- noc

def test_night_activity_alert(svc):
    with svc.db.session() as c:
        tv = dev(c, "aa:00:00:00:00:01")
        night_stats(c, tv, 20, 40)                       # obvykle nejvýš 40 dotazů za noc
        queries(c, tv, tonight_start() + H, 300, "telemetrie.example")
        queries(c, tv, tonight_start() + 2 * H, 100, "jina.example")
        assert activity.check_night(c, NOW) == 1
        a = c.execute("SELECT * FROM alerts WHERE type='night_activity'").fetchone()
        assert a["device_id"] == tv and a["severity"] == "warn"
        assert "400 DNS dotazů" in a["title"] and "nejvýš 40" in a["title"]
        d = json.loads(a["detail"])
        assert d["top"][0] == {"domain": "telemetrie.example", "queries": 300}
        assert activity.check_night(c, NOW + 600) == 0      # stejná noc jen jednou


@pytest.mark.parametrize("case", ["short_history", "usual", "unknown", "few", "self"])
def test_night_no_alert(svc, case):
    with svc.db.session() as c:
        tv = dev(c, "aa:00:00:00:00:02", known=0 if case == "unknown" else 1,
                 is_self=1 if case == "self" else 0)
        night_stats(c, tv, 10 if case == "short_history" else 20, 200 if case == "usual" else 40)
        queries(c, tv, tonight_start() + H, 100 if case == "few" else 400)
        assert activity.check_night(c, NOW) == 0


def test_night_new_device_history_counts_only_its_nights(svc):
    with svc.db.session() as c:
        old = dev(c, "aa:00:00:00:00:03")
        night_stats(c, old, 20, 10)                        # Hlídač běžel 20 nocí
        new = dev(c, "aa:00:00:00:00:04", first_seen=NOW - 5 * DAY)
        queries(c, new, tonight_start() + H, 400)
        assert activity.check_night(c, NOW) == 0           # nové zařízení má jen 5 nocí historie


def test_night_waits_until_morning(svc):
    early = int(datetime(2026, 11, 20, 4, 30).timestamp())
    with svc.db.session() as c:
        tv = dev(c, "aa:00:00:00:00:05")
        night_stats(c, tv, 20, 10)
        queries(c, tv, tonight_start() + H, 400)
        assert activity.check_night(c, early) == 0
        assert c.execute("SELECT value FROM settings WHERE key=?", (activity.SETTING_NIGHT,)).fetchone() is None
        assert activity.check_night(c, NOW) == 1


def test_night_bounds_local_time():
    s, e = activity.night_bounds(MORNING.date())
    assert datetime.fromtimestamp(s).hour == 0 and datetime.fromtimestamp(e).hour == 5
    assert e - s == 5 * H
    # změna času (poslední neděle v říjnu): noc trvá podle hodin na zdi, ne pevně 5 h
    s2, e2 = activity.night_bounds(datetime(2026, 10, 25).date())
    assert datetime.fromtimestamp(s2).hour == 0 and datetime.fromtimestamp(e2).hour == 5


# ---------------------------------------------------------------- ztichlá zařízení

def regular(conn, did, days=14, until=NOW - 30 * H):
    for i in range(days):
        conn.execute("INSERT INTO stats_hourly(bucket, device_id, category, queries) VALUES(?,?,?,?)",
                     (((until - i * DAY) // H) * H, did, "unknown", 50))


def running(conn, other):
    """Hlídač běžel celých posledních 24 h (dotazy od jiného zařízení každou hodinu)."""
    for h in range(24):
        queries(conn, other, NOW - h * H - 60, 1)


def test_silent_device_alert_once(svc):
    with svc.db.session() as c:
        other = dev(c, "aa:00:00:00:00:10")
        running(c, other)
        cam = dev(c, "aa:00:00:00:00:11", last_seen=NOW - 30 * H)
        regular(c, cam)
        queries(c, cam, NOW - 30 * H, 1)
        assert activity.check_silent(c, NOW) == 1
        a = c.execute("SELECT * FROM alerts WHERE type='device_silent'").fetchone()
        assert a["device_id"] == cam and a["severity"] == "info" and "před 30 h" in a["title"]
        assert activity.check_silent(c, NOW + H) == 0      # stejné ztichnutí podruhé nehlásit
        # zařízení se ozvalo a znovu zmlklo -> nové upozornění
        c.execute("UPDATE devices SET last_seen=? WHERE id=?", (NOW + 2 * H, cam))
        running(c, other)
        assert activity.check_silent(c, NOW + 27 * H) == 0   # Hlídač mezitím „neběžel“
        for h in range(24):
            queries(c, other, NOW + 28 * H - h * H - 60, 1)
        assert activity.check_silent(c, NOW + 28 * H) == 1


@pytest.mark.parametrize("case", ["not_running", "irregular", "recent", "unknown"])
def test_silent_no_alert(svc, case):
    with svc.db.session() as c:
        other = dev(c, "aa:00:00:00:00:20")
        if case != "not_running":
            running(c, other)
        last = NOW - 2 * H if case == "recent" else NOW - 30 * H
        d = dev(c, "aa:00:00:00:00:21", known=0 if case == "unknown" else 1, last_seen=last)
        regular(c, d, days=5 if case == "irregular" else 14)
        assert activity.check_silent(c, NOW) == 0


def test_many_silent_at_once_is_one_alert(svc):
    with svc.db.session() as c:
        other = dev(c, "aa:00:00:00:00:30")
        running(c, other)
        for i in range(5):
            d = dev(c, f"aa:00:00:00:00:3{i + 1}", last_seen=NOW - 30 * H)
            regular(c, d)
        assert activity.check_silent(c, NOW) == 1
        a = c.execute("SELECT * FROM alerts WHERE type='device_silent'").fetchone()
        assert a["device_id"] is None and "5 zařízení" in a["title"] and a["severity"] == "warn"
        assert activity.check_silent(c, NOW + H) == 0


# ---------------------------------------------------------------- upozornění a stránky

def _st(**kw):
    base = dict(channel="ntfy", ntfy_url="x", ntfy_token="", tg_token="", tg_chat="", detail="full",
                new_device=True, malware=True, domains=False, router=True, sms=True, health=True,
                outage_min=3, data_daily_mb=0)
    return notify.NotifySettings(**(base | kw))


def test_notify_wanted_and_text():
    night = {"type": "night_activity", "severity": "warn", "ts": NOW, "title": "Neobvyklá aktivita v noci",
             "detail": json.dumps({"top": [{"domain": "tajna.example", "queries": 300}]})}
    assert notify.wanted(night, _st())
    assert notify.wanted({"type": "device_silent", "severity": "info"}, _st())
    assert not notify.wanted(night, _st(activity=False))
    _, msg = notify.format_alert(night, _st())
    assert "tajna.example (300)" in msg
    _, short = notify.format_alert(night, _st(detail="short"))
    assert "Aktivita v noci" in short and "tajna" not in short


def test_home_and_settings(svc):
    from hlidac.web.app import create_app
    cl = TestClient(create_app(svc))
    cl.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    t = int(_time.time())
    with svc.db.session() as c:
        did = dev(c, "aa:00:00:00:00:40")
        c.execute("INSERT INTO alerts(ts, device_id, type, severity, title) VALUES(?,?,?,?,?)",
                  (t - 600, did, "night_activity", "warn", "Neobvyklá aktivita v noci: 400 DNS dotazů"))
        c.execute("INSERT INTO alerts(ts, device_id, type, severity, title) VALUES(?,?,?,?,?)",
                  (t - 300, did, "device_silent", "info", "Zařízení přestalo komunikovat: naposledy před 30 h"))
    page = cl.get("/").text
    assert "Neobvyklá aktivita v noci" in page and "Zařízení přestalo komunikovat" in page
    assert 'name="activity"' in cl.get("/mobil").text          # do 1.22.0 v Nastavení
    cl.post("/settings/notify", data={"channel": "", "detail": "full", "outage_min": "3"})
    assert svc.db.get_setting("notify_activity") == "0"
    cl.post("/settings/notify", data={"channel": "", "detail": "full", "outage_min": "3", "activity": "1"})
    assert svc.db.get_setting("notify_activity") == "1"


def test_notifier_loop_runs_activity(svc, monkeypatch):
    calls = []
    monkeypatch.setattr(activity, "check", lambda conn, ts=None: calls.append(1) or 0)
    n = svc.notifier
    monkeypatch.setattr(n._stop, "wait", lambda t: bool(calls))
    monkeypatch.setattr(n, "process", lambda: 0)
    monkeypatch.setattr(n, "weekly", lambda ts=None: False)
    n._run()
    assert calls
