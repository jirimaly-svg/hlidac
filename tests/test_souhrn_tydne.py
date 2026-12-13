"""Týdenní souhrn do mobilu a stránky Týdenní souhrny / Trendy."""
import time
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from hlidac import notify, summary


@pytest.fixture()
def svc(tmp_path):
    (tmp_path / "hlidac.toml").write_text('[dns]\nport=53530\n', encoding="utf-8")
    from hlidac.__main__ import Services
    return Services(str(tmp_path))


def ts(s):
    return datetime.strptime(s, "%Y-%m-%d %H:%M").timestamp()


def fill_week(svc, start):
    with svc.db.session() as conn:
        conn.execute("INSERT INTO devices(id, key, name, mac, first_seen, last_seen, known) "
                     "VALUES(1,'aa:00','Notebook','aa:00',?,?,1)", (start, start))
        conn.execute("INSERT INTO devices(id, key, name, mac, first_seen, last_seen, known) "
                     "VALUES(2,'aa:01','Televize','aa:01',?,?,0)", (start + 3600, start + 3600))
        conn.execute("INSERT INTO device_traffic(ts, mac, device_id, rx_bytes, tx_bytes, span) VALUES(?,?,?,?,?,3600)",
                     (start + 7200, "aa:00", 1, 20_000_000_000, 1_000_000_000))
        conn.execute("INSERT INTO device_traffic(ts, mac, device_id, rx_bytes, tx_bytes, span) VALUES(?,?,?,?,?,3600)",
                     (start + 7200, "aa:01", 2, 5_000_000_000, 100_000_000))
        conn.execute("INSERT INTO lte_traffic(ts, total_bytes, delta_bytes, own_bytes) VALUES(?,?,?,?)",
                     (start + 7200, 0, 30_000_000_000, 0))
        day = time.strftime("%Y-%m-%d", time.localtime(start + 7200))
        conn.execute("INSERT INTO stats_domains_daily(day, device_id, etld1, category, queries) VALUES(?,2,'samsungacr.com','telemetry',12400)", (day,))
        conn.execute("INSERT INTO stats_hourly(bucket, device_id, category, queries) VALUES(?,2,'telemetry',12400)", (start + 7200,))
        conn.execute("INSERT INTO stats_hourly(bucket, device_id, category, queries) VALUES(?,1,'other',5000)", (start + 7200,))
        for i in range(3):
            conn.execute("INSERT INTO lte_measurements(ts, latency_ms, verdict, source) VALUES(?,?,?,?)",
                         (start + 10000 + i * 60, None, "VÝPADEK", "hlidac"))
        conn.execute("INSERT INTO lte_measurements(ts, latency_ms, verdict, source) VALUES(?,48,'OK','hlidac')", (start + 20000,))
        conn.execute("INSERT INTO alerts(ts, type, severity, title) VALUES(?, 'new_device', 'warn', 'x')", (start + 3700,))


def test_week_summary_text(svc):
    start, end = summary.week_bounds(ts("2026-11-30 09:00"))          # pondělí -> minulý týden
    assert datetime.fromtimestamp(start).strftime("%a %d.%m. %H:%M") == "Mon 23.11. 00:00"
    fill_week(svc, start)
    with svc.db.session() as conn:
        w = summary.week(conn, start, end)
    assert w["outages"] == 1 and w["new_devices"] == 2 and w["new_unknown"] == 1 and w["alerts"] == 1
    t = summary.text(w)
    assert "1 výpadek (3 min)" in t and "Notebook 21,00 GB" in t and "Data z LTE: 30,00 GB" in t
    assert "Televize 12400×" in t and "Nová zařízení: 2 (neznámá: 1)" in t and "48 ms" in t
    short = summary.text(w, short=True)
    assert "Notebook" not in short and "Televize" not in short          # stručný režim bez jmen


def test_sent_once_monday_after_8(svc):
    sent = []
    send = lambda t, m: sent.append((t, m))
    assert not summary.maybe_send(svc.db, send, False, ts("2026-11-30 07:59"))   # pondělí před 8:00
    assert summary.maybe_send(svc.db, send, False, ts("2026-11-30 08:01"))
    assert not summary.maybe_send(svc.db, send, False, ts("2026-11-30 09:00"))   # podruhé ne
    assert not summary.maybe_send(svc.db, send, False, ts("2026-12-03 12:00"))
    assert summary.maybe_send(svc.db, send, False, ts("2026-12-09 10:00"))       # další týden (PC v pondělí vypnuté)
    assert len(sent) == 2 and "23.11.–29.11.2026" in sent[0][0]


def test_failed_send_is_retried(svc):
    def boom(t, m):
        raise OSError("síť")
    with pytest.raises(OSError):
        summary.maybe_send(svc.db, boom, False, ts("2026-11-30 08:30"))
    assert summary.due(svc.db, ts("2026-11-30 09:00"))                  # značka se nezapsala


def test_notifier_weekly_respects_settings(svc, monkeypatch):
    sent = []
    monkeypatch.setattr(notify, "send", lambda st, title, msg, severity="warn": sent.append(title))
    svc.db.set_setting("notify_channel", "ntfy")
    svc.db.set_setting("notify_ntfy_url", "https://ntfy.sh/hlidac-test")
    svc.db.set_setting("notify_weekly", "0")
    assert not svc.notifier.weekly(ts("2026-11-30 08:30"))
    svc.db.set_setting("notify_weekly", "1")
    assert svc.notifier.weekly(ts("2026-11-30 08:30")) and sent and "týden" in sent[0]
    # chyba sítě: bez pádu, další pokus až za 30 min
    monkeypatch.setattr(notify, "send", lambda *a, **k: (_ for _ in ()).throw(OSError("síť")))
    svc.db.set_setting(summary.SENT_KEY, "")
    assert not svc.notifier.weekly(ts("2026-11-30 08:30"))
    assert svc.notifier._weekly_retry > time.time() + 1700


def test_pages_render(svc):
    start, _ = summary.week_bounds(weeks_back=1)
    fill_week(svc, start)
    from hlidac.web.app import create_app
    c = TestClient(create_app(svc))
    c.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    page = c.get("/souhrny").text
    assert "Tento týden" in page and "Notebook" in page and "Televize" in page
    tr = c.get("/trendy?days=30")
    assert tr.status_code == 200 and "trend-data" in tr.text and "telemetry" in tr.text
    assert 'aria-current="page"><span>Trendy</span>' in tr.text
    settings = c.get("/mobil").text                     # do 1.22.0 v Nastavení
    assert 'name="weekly"' in settings
    c.post("/settings/notify", data={"channel": "", "detail": "full"})
    assert svc.db.get_setting("notify_weekly") == "0"


def test_plural():
    assert [summary._plural(n, "výpadek", "výpadky", "výpadků") for n in (1, 2, 4, 5, 11)] == \
        ["1 výpadek", "2 výpadky", "4 výpadky", "5 výpadků", "11 výpadků"]
