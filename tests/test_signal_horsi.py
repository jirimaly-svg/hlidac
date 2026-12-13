"""Upozornění „signál LTE horší než obvykle“ (signal_horsi.py, typ lte_degraded)."""
import json
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from hlidac import notify, signal_horsi
from hlidac.notify import NotifySettings

H = 3600
DAY = datetime(2026, 11, 20)          # den, kdy se hodnotí (místní čas)


def at(hour: int, minute: int = 0, day: datetime = DAY) -> int:
    return int((day + timedelta(hours=hour, minutes=minute)).timestamp())


@pytest.fixture()
def svc(tmp_path):
    (tmp_path / "hlidac.toml").write_text('[dns]\nport=53530\n', encoding="utf-8")
    from hlidac.__main__ import Services
    return Services(str(tmp_path))


def fill(conn, start: int, rsrp=-95.0, snr=10.0, n=10, verdict="OK"):
    """n měření rovnoměrně v hodině od start."""
    for i in range(n):
        conn.execute("INSERT OR REPLACE INTO lte_measurements(ts, rsrp, snr, verdict, source) "
                     "VALUES(?,?,?,?,'hlidac')", (start + i * 360, rsrp, snr, verdict))


def history(conn, days=14, hours=range(10, 20), rsrp=-95.0, snr=10.0):
    for d in range(1, days + 1):
        day = DAY - timedelta(days=d)
        for h in hours:
            fill(conn, at(h, day=day), rsrp, snr)


def run(conn, hour_end: int):
    """Kontrola chvíli po celé hodině (vyhodnotí hodinu před ní)."""
    return signal_horsi.check(conn, at(hour_end, 1))


def alerts(conn):
    return [dict(r) for r in conn.execute("SELECT * FROM alerts WHERE type='lte_degraded' ORDER BY id")]


def test_two_bad_hours_in_a_row_alert(svc):
    with svc.db.session() as c:
        history(c)
        fill(c, at(13), rsrp=-105)
        fill(c, at(14), rsrp=-106)
        assert run(c, 14) == 0                       # jedna hodina = výkyv
        assert run(c, 15) == 1
        a = alerts(c)
    assert len(a) == 1 and a[0]["severity"] == "warn"
    assert "RSRP o 11 dB" in a[0]["title"] and "SNR" not in a[0]["title"]
    d = json.loads(a[0]["detail"])
    assert "−106 dBm" in d["teď (medián hodiny)"] and "−95 dBm" in d["obvykle v 14–15 h"]


def test_too_little_history_nothing(svc):
    with svc.db.session() as c:
        history(c, days=6)                           # méně než 7 dní
        fill(c, at(13), rsrp=-115)
        fill(c, at(14), rsrp=-115)
        run(c, 14)
        assert run(c, 15) == 0 and not alerts(c)


def test_too_few_measurements_in_hour_nothing(svc):
    with svc.db.session() as c:
        history(c)
        fill(c, at(13), rsrp=-115, n=3)
        fill(c, at(14), rsrp=-115, n=3)
        run(c, 14)
        assert run(c, 15) == 0


def test_threshold_is_strict_and_snr_alone(svc):
    with svc.db.session() as c:
        history(c)
        fill(c, at(13), rsrp=-101, snr=5)            # přesně 6 dB RSRP = ještě ne; SNR o 5 > 4
        fill(c, at(14), rsrp=-101, snr=5)
        run(c, 14)
        assert run(c, 15) == 1
        t = alerts(c)[0]["title"]
    assert "SNR o 5 dB" in t and "RSRP" not in t


def test_custom_threshold(svc):
    svc.db.set_setting("notify_lte_rsrp_db", "12")
    with svc.db.session() as c:
        history(c)
        fill(c, at(13), rsrp=-105)
        fill(c, at(14), rsrp=-105)
        run(c, 14)
        assert run(c, 15) == 0


def test_hysteresis_broken_by_good_hour_or_gap(svc):
    with svc.db.session() as c:
        history(c)
        fill(c, at(12), rsrp=-110)
        fill(c, at(13), rsrp=-95)                    # dobrá hodina mezi
        fill(c, at(14), rsrp=-110)
        assert run(c, 13) == 0 and run(c, 14) == 0 and run(c, 15) == 0
        # mezera: Hlídač v 17:00 nekontroloval -> řada se nepočítá
        fill(c, at(16), rsrp=-110)
        fill(c, at(17), rsrp=-110)
        assert run(c, 17) == 0                        # hodina 16–17
        assert run(c, 19) == 0                        # 18–19 bez dat, a 17:00 vynechaná
        assert not alerts(c)


def test_once_per_hour(svc):
    with svc.db.session() as c:
        history(c)
        fill(c, at(13), rsrp=-110)
        run(c, 14)
        assert signal_horsi.check(c, at(14, 30)) == 0      # stejná hodina znovu: řada se nezvedne
        assert json.loads(c.execute("SELECT value FROM settings WHERE key='lte_degraded_streak'")
                          .fetchone()[0])["n"] == 1


def test_at_most_once_per_24h(svc):
    with svc.db.session() as c:
        history(c, hours=range(0, 24))
        for h in range(13, 24):
            fill(c, at(h), rsrp=-110)
        for h in range(14, 24):
            run(c, h + 1)
        assert len(alerts(c)) == 1
    # druhý den ve stejnou dobu (24 h a víc po prvním upozornění) zase může
    nxt = DAY + timedelta(days=1)
    with svc.db.session() as c:
        for h in range(0, 16):
            fill(c, at(h, day=nxt), rsrp=-110)
        for h in range(0, 15):
            signal_horsi.check(c, at(h + 1, 1, day=nxt))
        assert len(alerts(c)) == 1
        signal_horsi.check(c, at(16, 1, day=nxt))
        assert len(alerts(c)) == 2


def test_outage_hour_not_reported(svc):
    with svc.db.session() as c:
        history(c)
        fill(c, at(13), rsrp=-110)
        fill(c, at(14), rsrp=-110)
        c.execute("INSERT OR REPLACE INTO lte_measurements(ts, rsrp, snr, verdict, source) "
                  "VALUES(?,?,?,?,'hlidac')", (at(14, 50), None, None, "VÝPADEK"))
        run(c, 14)
        assert run(c, 15) == 0 and not alerts(c)


def test_context_weather_and_cell(svc):
    svc.db.set_setting("weather_enabled", "1")
    with svc.db.session() as c:
        history(c)
        fill(c, at(13), rsrp=-110)
        fill(c, at(14), rsrp=-110)
        c.execute("INSERT INTO weather(ts, source, temp_c, precip_mm, gust_kmh) VALUES(?,?,?,?,?)",
                  (at(15), "open-meteo", 5.0, 3.0, 20.0))
        c.execute("INSERT INTO lte_cells(first_ts, last_ts, key, info) VALUES(?,?,?,?)",
                  (at(2), at(11), "pci=1", json.dumps({"rfInfoPci": "1"})))
        c.execute("INSERT INTO lte_cells(first_ts, last_ts, key, info) VALUES(?,?,?,?)",
                  (at(11), at(15), "pci=2", json.dumps({"rfInfoChannel": "6400", "rfInfoPci": "2"})))
        run(c, 14)
        run(c, 15)
        d = json.loads(alerts(c)[0]["detail"])
    assert d["počasí"] == "teď: silný déšť"
    assert "přepnul na jinou buňku" in d["buňka"] and "pásmo 20" in d["buňka"] and "před 4 h" in d["buňka"]


def test_context_calm_weather_and_no_weather(svc):
    svc.db.set_setting("weather_enabled", "1")
    with svc.db.session() as c:
        history(c)
        fill(c, at(13), rsrp=-110)
        fill(c, at(14), rsrp=-110)
        c.execute("INSERT INTO weather(ts, source, temp_c, precip_mm, gust_kmh) VALUES(?,?,?,?,?)",
                  (at(15), "open-meteo", 5.0, 0.0, 10.0))
        run(c, 14)
        run(c, 15)
        d = json.loads(alerts(c)[0]["detail"])
    assert "klidné" in d["počasí"] and "buňka" not in d
    svc.db.set_setting("weather_enabled", "0")
    with svc.db.session() as c:
        assert signal_horsi.weather_context(c, at(15)) == ""


def test_notify_wanted_titles_and_format():
    st = NotifySettings(channel="ntfy", ntfy_url="https://ntfy.sh/x-test", ntfy_token="", tg_token="",
                        tg_chat="", detail="full", new_device=True, malware=True, domains=False, router=True,
                        sms=True, health=True, outage_min=3, data_daily_mb=0)
    a = {"type": "lte_degraded", "severity": "warn", "ts": at(15), "title": "Signál LTE je 2 h horší než obvykle",
         "detail": json.dumps({"počasí": "teď: déšť"})}
    assert st.lte_degraded and notify.wanted(a, st)
    st.lte_degraded = False
    assert not notify.wanted(a, st)
    assert notify.SHORT_TITLES["lte_degraded"] == "Signál LTE horší než obvykle"
    title, body = notify.format_alert(a, st)
    assert "Signál LTE horší" in title and "Počasí: teď: déšť" in body


def test_settings_default_on_and_form(svc):
    assert notify.load_settings(svc.db).lte_degraded is True
    from hlidac.web.app import create_app
    cl = TestClient(create_app(svc))
    cl.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    page = cl.get("/mobil").text                        # do 1.22.0 v Nastavení
    assert 'name="lte_degraded"' in page and 'name="lte_rsrp_db"' in page
    cl.post("/settings/notify", data={"channel": "", "detail": "full", "outage_min": "3"})
    assert svc.db.get_setting("notify_lte_degraded") == "0"
    cl.post("/settings/notify", data={"channel": "", "detail": "full", "outage_min": "3", "lte_degraded": "1",
                                      "lte_rsrp_db": "8", "lte_snr_db": "99"})
    st = notify.load_settings(svc.db)
    assert st.lte_degraded and st.lte_rsrp_db == 8 and st.lte_snr_db == 40


def test_notifier_loop_runs_signal_check(svc, monkeypatch):
    calls = []
    monkeypatch.setattr(signal_horsi, "check", lambda conn, ts=None: calls.append(1) or 0)
    n = svc.notifier
    monkeypatch.setattr(n._stop, "wait", lambda t: bool(calls))
    monkeypatch.setattr(n, "process", lambda: 0)
    monkeypatch.setattr(n, "weekly", lambda ts=None: False)
    n._run()
    assert calls
