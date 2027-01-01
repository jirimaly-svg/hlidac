"""Tiché selhání se ohlásí: DNS celé domácnosti zmlkne, chyba odesílání přežije jen do úspěchu,
hlavní stránka hlásí zálohu, předpověď a router, a denní souhrn umí noční výhled."""
import json
import time
from datetime import datetime

import pytest

from hlidac import activity, home, notify, summary
from hlidac.store import add_alert

H = 3600
DAY = 86400
# půlnoc místního času; všechna ts níž jsou celé hodiny od ní
T0 = int(datetime(2026, 11, 20, 0, 0).timestamp())


@pytest.fixture()
def svc(tmp_path):
    (tmp_path / "hlidac.toml").write_text('[dns]\nport=53530\n', encoding="utf-8")
    from hlidac.__main__ import Services
    return Services(str(tmp_path))


def dev(conn, mac, is_self=0):
    return conn.execute("INSERT INTO devices(key, mac, ip, name, first_seen, last_seen, known, is_self) "
                        "VALUES(?,?,?,?,?,?,?,?)", (mac, mac, "192.168.1.9", mac, T0 - 60 * DAY, T0, 1, is_self)).lastrowid


def domain(conn):
    r = conn.execute("SELECT id FROM domains WHERE name='example.com'").fetchone()
    if r:
        return r[0]
    return conn.execute("INSERT INTO domains(name, etld1, category, first_seen, last_seen) "
                        "VALUES('example.com','example.com','unknown',?,?)", (T0 - 90 * DAY, T0)).lastrowid


def queries(conn, did, ts, n=3):
    dom = domain(conn)
    conn.executemany("INSERT INTO dns_queries(ts, device_id, client_ip, domain_id, qtype) VALUES(?,?,?,?,?)",
                     [(ts + i, did, "192.168.1.9", dom, "A") for i in range(n)])


def usual_week(conn, devices, until, per_hour=40):
    """Hodinové souhrny za 8 dní před `until` pro každé zařízení (jak je sečte údržba)."""
    for k in range(1, 8 * 24 + 1):
        b = until - k * H
        for did in devices:
            conn.execute("INSERT INTO stats_hourly(bucket, device_id, category, queries) VALUES(?,?,?,?)",
                         (b, did, "unknown", per_hour))


def run_checks(svc, start_h, end_h, step=H):
    """Hlídač běží: kontrola jednou za hodinu od start_h (včetně) do end_h (vč.). Vrací hodiny, kdy přišlo upozornění."""
    fired = []
    with svc.db.session() as c:
        for h in range(start_h, end_h + 1, step):
            if activity.check_dns_quiet(c, h + 30):
                fired.append((h - T0) // H)
    return fired


def quiet_alerts(svc):
    with svc.db.session() as c:
        return c.execute("SELECT ts, title FROM alerts WHERE type='dns_quiet' ORDER BY ts").fetchall()


# ---------------------------------------------------------------- 1) ticho celé domácnosti

def test_household_silence_fires_once_after_six_hours(svc):
    with svc.db.session() as c:
        a, b, me = dev(c, "aa:01"), dev(c, "aa:02"), dev(c, "00:ff", is_self=1)
        usual_week(c, [a, b], T0)                      # předtím se ptala celá domácnost
        queries(c, a, T0 + H + 1800)                   # poslední dotaz od zařízení: 1,5 h po startu
    fired = run_checks(svc, T0, T0 + 14 * H)
    # okno 6 h bez dotazu začne 1,5 h po startu -> první upozornění 8 h po startu, právě jednou
    assert fired == [8]
    assert len(quiet_alerts(svc)) == 1
    with svc.db.session() as c:
        row = c.execute("SELECT severity, title FROM alerts WHERE type='dns_quiet'").fetchone()
    assert row["severity"] == "warn" and "6 h" in row["title"]


def test_silence_counts_from_service_start(svc):
    """Žádný dotaz nikdy; Hlídač startuje v T0. Dřív než 6 h po startu nic, pak jednou."""
    with svc.db.session() as c:
        a, b = dev(c, "aa:01"), dev(c, "aa:02")
        usual_week(c, [a, b], T0)
    fired = run_checks(svc, T0, T0 + 9 * H)
    assert fired == [6]


def test_self_and_localhost_queries_do_not_count(svc):
    """Dotazy Raspberry (is_self) nejsou provoz domácnosti: ticho se přesto hlásí."""
    with svc.db.session() as c:
        a, b, me = dev(c, "aa:01"), dev(c, "aa:02"), dev(c, "00:ff", is_self=1)
        usual_week(c, [a, b], T0)
        queries(c, me, T0 + H, n=50)
    assert run_checks(svc, T0, T0 + 9 * H) == [6]


def test_no_alert_without_regular_household_dns(svc):
    """Když DNS dřív nepoužívala domácnost (jedno zařízení, málo dotazů), ticho nic neznamená."""
    with svc.db.session() as c:
        a = dev(c, "aa:01")
        usual_week(c, [a], T0, per_hour=5)             # jedno zařízení, nízký počet
    assert run_checks(svc, T0, T0 + 12 * H) == []
    assert quiet_alerts(svc) == []


def test_restart_after_gap_waits_six_hours_again(svc):
    """Hlídač běžel 3 h, pak neběžel 5 h: nové okno ticha se počítá od nového startu."""
    with svc.db.session() as c:
        a, b = dev(c, "aa:01"), dev(c, "aa:02")
        usual_week(c, [a, b], T0)
    assert run_checks(svc, T0, T0 + 3 * H) == []
    # mezera: žádná kontrola 4–8 h; po návratu je start až v T0+8h, takže ticho se počítá od něj:
    # 6 h po novém startu je T0+14h, ne dřív
    assert run_checks(svc, T0 + 8 * H, T0 + 14 * H) == [14]
    assert len(quiet_alerts(svc)) == 1


def test_one_alert_per_episode_and_rearm_after_traffic(svc):
    with svc.db.session() as c:
        a, b = dev(c, "aa:01"), dev(c, "aa:02")
        usual_week(c, [a, b], T0)
    assert run_checks(svc, T0, T0 + 7 * H) == [6]      # první ticho
    with svc.db.session() as c:
        queries(c, a, T0 + 7 * H + 600)               # provoz se vrátí
    # po návratu se ticho počítá znovu: další upozornění až 6 h po novém tichu
    assert run_checks(svc, T0 + 8 * H, T0 + 20 * H) == [14]
    assert len(quiet_alerts(svc)) == 2


def test_household_silence_respects_notify_activity_toggle():
    st = notify.NotifySettings(channel="ntfy", ntfy_url="", ntfy_token="", tg_token="", tg_chat="", detail="full",
                               new_device=True, malware=True, domains=False, router=True, sms=True, health=True,
                               outage_min=3, data_daily_mb=0, activity=False)
    assert notify.wanted({"type": "dns_quiet", "severity": "warn"}, st) is False
    st.activity = True
    assert notify.wanted({"type": "dns_quiet", "severity": "warn"}, st) is True


# ---------------------------------------------------------------- 2) chyba odesílání

@pytest.fixture()
def sent(monkeypatch):
    out = []
    monkeypatch.setattr(notify, "_post", lambda url, data, headers, timeout=15: out.append(json.loads(data.decode())))
    return out


def setup_ntfy(db):
    db.set_setting("notify_channel", "ntfy")
    db.set_setting("notify_ntfy_url", "https://ntfy.sh/hlidac-test123")


def test_send_error_survives_empty_pass_and_clears_only_on_success(svc, sent, monkeypatch):
    setup_ntfy(svc.db)
    svc.notifier.mark_current()
    with svc.db.session() as conn:
        add_alert(conn, "new_device", "warn", "Nové zařízení v síti (192.168.1.77)")

    def boom(*a, **k):
        raise OSError("bez internetu")
    monkeypatch.setattr(notify, "_post", boom)
    assert svc.notifier.process() == 0 and svc.notifier.last_error
    # průchod, ve kterém je nová upozornění, ale nic z nich se neodešle (vypnutý typ): chyba zůstává
    svc.db.set_setting("notify_new_device", "0")
    svc.notifier._retry_after = 0
    assert svc.notifier.process() == 0
    assert "bez internetu" in svc.notifier.last_error
    # skutečně odeslaná zpráva chybu smaže
    svc.db.set_setting("notify_new_device", "1")
    with svc.db.session() as conn:
        add_alert(conn, "new_device", "warn", "Nové zařízení v síti (192.168.1.78)")
    monkeypatch.setattr(notify, "_post", lambda url, data, headers, timeout=15: sent.append(json.loads(data.decode())))
    svc.notifier._retry_after = 0
    assert svc.notifier.process() == 1
    assert svc.notifier.last_error is None


def test_daily_summary_error_is_recorded(svc, monkeypatch):
    setup_ntfy(svc.db)
    svc.db.set_setting("notify_daily", "1")
    svc.db.set_setting("notify_daily_hour", "0")

    def boom(*a, **k):
        raise OSError("bez internetu")
    monkeypatch.setattr(notify, "_post", boom)
    svc.notifier.daily(ts=T0 + 20 * H)
    assert svc.notifier.last_error and "bez internetu" in svc.notifier.last_error


def test_daily_night_option_defaults_off(svc):
    assert notify.DEFAULTS["notify_daily_night"] == "0"
    assert notify.load_settings(svc.db).daily_night is False
    svc.db.set_setting("notify_daily_night", "1")
    assert notify.load_settings(svc.db).daily_night is True


# ---------------------------------------------------------------- 3) hlavní stránka

def build(svc, now=None):
    with svc.db.session() as conn:
        return home.build(conn, svc, now)


def keys(h):
    return {i["key"] for i in h["issues"]}


def test_home_warns_when_telegram_send_fails(svc):
    svc.db.set_setting("notify_channel", "telegram")
    svc.notifier.last_error = "16.05. 10:00: Telegram není dostupný – je počítač připojený k internetu?"
    h = build(svc)
    issue = next(i for i in h["issues"] if i["key"] == "notify")
    assert "Telegram" in issue["title"] and "není dostupný" in issue["text"]
    assert "bot" not in issue["text"].lower()
    svc.notifier.last_error = None                       # po úspěšném odeslání zmizí
    assert "notify" not in keys(build(svc))


def test_home_silent_when_notifications_off(svc):
    svc.notifier.last_error = "chyba"
    assert "notify" not in keys(build(svc))              # žádný kanál = nic se neposílá, nic nehlásí


def test_home_warns_when_last_backup_failed(svc):
    svc.db.set_setting("backup_error", "database is locked")
    svc.db.set_setting("backup_last", str(int(time.time()) - 2 * DAY))
    h = build(svc)
    issue = next(i for i in h["issues"] if i["key"] == "backup")
    assert issue["title"] == "Poslední záloha selhala" and "database is locked" not in issue["text"]
    svc.db.set_setting("backup_error", "")
    assert "backup" not in keys(build(svc))


def test_home_warns_on_stale_forecast_only_when_weather_on(svc):
    now = int(time.time())
    svc.db.set_setting("weather_fetched", str(now - 5 * H))
    assert "weather" not in keys(build(svc, now))        # počasí vypnuté = žádné varování
    svc.db.set_setting("weather_enabled", "1")
    assert "weather" in keys(build(svc, now))
    svc.db.set_setting("weather_fetched", str(now - 600))
    assert "weather" not in keys(build(svc, now))


def test_home_warns_when_router_cannot_be_read(svc):
    svc.db.set_setting("lte_enabled", "1")
    svc.lte.last_router_error = "tajne"
    now = int(time.time())
    with svc.db.session() as c:
        for ts in (now - 2, now - 1, now):
            c.execute("INSERT INTO lte_measurements(ts, rsrp, snr, latency_ms, verdict, source) "
                      "VALUES(?,?,?,?,?,?)", (ts, None, None, 40.0, "OK", "hlidac"))
    h = build(svc, now)
    issue = next(i for i in h["issues"] if i["key"] == "router_read")
    assert "tajne" not in issue["text"]
    svc.db.set_setting("lte_enabled", "0")
    assert "router_read" not in keys(build(svc, now))


# ---------------------------------------------------------------- 4) noční výhled v denním souhrnu

def forecast(conn, start, temps, precip=0.0, wind=12.0, fetched=None):
    fetched = fetched or int(start)
    for k, t in enumerate(temps):
        conn.execute("INSERT INTO weather_forecast(ts, temp_c, precip_mm, snow_cm, wind_kmh, fetched) "
                     "VALUES(?,?,?,?,?,?)", (int(start) + k * H, t, precip, 0.0, wind, fetched))


EVENING = datetime(2026, 12, 4, 20, 1).timestamp()
NIGHT_TEMPS = [3, 2, 1.5, 1, 0.5, 0.5, 0.5, 0.7, 1.0, 1.2, 1.8, 2.5]    # 21:00–08:00


def send_summary(svc, night, ts=EVENING):
    out = []
    summary.maybe_send_daily(svc.db, lambda t, m: out.append(m), short=False, hour=20, night=night, ts=ts)
    return out[0] if out else ""


def test_night_outlook_lists_minimum_wind_and_frost(svc):
    with svc.db.session() as c:
        forecast(c, datetime(2026, 12, 4, 21).timestamp(), NIGHT_TEMPS, fetched=int(EVENING) - 600)
    text = send_summary(svc, night=True)
    assert "Noc do 8:00: nejníž 0,5 °C, bez srážek, vítr až 12 km/h, ráno možná námraza na autě" in text


def test_night_outlook_off_by_default(svc):
    with svc.db.session() as c:
        forecast(c, datetime(2026, 12, 4, 21).timestamp(), NIGHT_TEMPS, fetched=int(EVENING) - 600)
    assert "Noc do 8:00" not in send_summary(svc, night=False)


def test_night_outlook_says_forecast_missing_when_stale(svc):
    with svc.db.session() as c:
        forecast(c, datetime(2026, 12, 4, 21).timestamp(), NIGHT_TEMPS, fetched=int(EVENING) - 4 * H)
    assert "Noc do 8:00: předpověď chybí" in send_summary(svc, night=True)


def test_night_outlook_says_forecast_missing_when_absent(svc):
    assert "Noc do 8:00: předpověď chybí" in send_summary(svc, night=True)


def test_night_outlook_no_frost_line_when_wet(svc):
    with svc.db.session() as c:
        forecast(c, datetime(2026, 12, 4, 21).timestamp(), NIGHT_TEMPS, precip=1.0,
                 fetched=int(EVENING) - 600)
    text = send_summary(svc, night=True)
    assert "srážky 12,0 mm" in text and "námraza" not in text


# ---------------------------------------------------------------- doplnění podle poradce

def test_describe_error_hides_text_of_unknown_exceptions():
    exc = ValueError("https://api.telegram.org/bot123456:SECRETTOKEN/sendMessage?x=heslo")
    out = notify.describe_error(exc, "telegram")
    assert out == "neočekávaná chyba (ValueError)"
    assert "SECRETTOKEN" not in out and "heslo" not in out


def test_describe_error_keeps_os_error_text_and_scrubs_token():
    out = notify.describe_error(OSError("bez internetu bot123:ABCDEF"), "telegram")
    assert "bez internetu" in out and "ABCDEF" not in out


def test_household_silence_needs_five_of_seven_days(svc):
    """Ticho v čase, kdy se domácnost obvykle neptá (jen 4 z 7 dní), se nehlásí."""
    def usual_days(c, devices, days):
        for k in days:
            for j in range(6):
                for did in devices:
                    c.execute("INSERT INTO stats_hourly(bucket, device_id, category, queries) VALUES(?,?,?,?)",
                              (T0 - k * DAY + j * H, did, "unknown", 40))
    with svc.db.session() as c:
        a, b = dev(c, "aa:01"), dev(c, "aa:02")
        usual_days(c, [a, b], [1, 2, 3, 4])
    assert run_checks(svc, T0, T0 + 7 * H) == []
    with svc.db.session() as c:
        usual_days(c, [a, b], [5])
    svc.db.set_setting(activity.SETTING_DNS_ON, "")
    assert run_checks(svc, T0 + 8 * H, T0 + 9 * H) == [8]   # s pátým dnem už ano (okno od T0+2H, ne starší)


def test_check_keeps_other_checks_when_one_raises(svc, monkeypatch):
    with svc.db.session() as c:
        a, b = dev(c, "aa:01"), dev(c, "aa:02")
        usual_week(c, [a, b], T0)

    def boom(*a, **k):
        raise RuntimeError("rozbitá kontrola")
    monkeypatch.setattr(activity, "check_night", boom)
    total = 0
    with svc.db.session() as c:
        for h in range(T0, T0 + 6 * H + 1, H):          # Hlídač běží od T0, kontrola každou hodinu
            total += activity.check(c, h)
    assert total == 1                                    # ticho se i tak ohlásí
    assert len(quiet_alerts(svc)) == 1


def test_night_outlook_error_does_not_stop_summary(svc, monkeypatch):
    def boom(*a, **k):
        raise ValueError("divný řádek")
    monkeypatch.setattr(summary, "night_outlook", boom)
    out = send_summary(svc, night=True)
    assert "Noc do 8:00: výhled se nepodařilo spočítat" in out
    assert "Nepřečtená důležitá upozornění" in out          # zbytek souhrnu přišel
    assert svc.notifier.last_error is None                   # není to chyba odesílání


def test_home_dns_quiet_follows_flag_and_hides_on_traffic(svc):
    svc.db.set_setting("activity_dns_quiet_on", "1")
    h = build(svc)
    issue = next(i for i in h["issues"] if i["key"] == "dns_quiet")
    assert "Zařízení" not in issue["text"] and "jestli Hlídač běží" not in issue["text"]
    with svc.db.session() as c:
        did = dev(c, "aa:09")
        queries(c, did, int(time.time()) - 60)
    assert "dns_quiet" not in keys(build(svc))               # po novém provozu hned pryč
    svc.db.set_setting("activity_dns_quiet_on", "")
    assert "dns_quiet" not in keys(build(svc))


def test_home_router_warns_only_after_three_empty_reads(svc):
    svc.db.set_setting("lte_enabled", "1")
    svc.lte.last_router_error = "nečte se"
    now = int(time.time())
    with svc.db.session() as c:
        for ts, rsrp in ((now - 200, None), (now - 100, -95.0), (now, None)):
            c.execute("INSERT INTO lte_measurements(ts, rsrp, snr, latency_ms, verdict, source) "
                      "VALUES(?,?,?,?,?,?)", (ts, rsrp, None if rsrp is None else 10.0, 40.0, "OK", "hlidac"))
    assert "router_read" not in keys(build(svc, now))         # jedno čtení bylo v pořádku
    with svc.db.session() as c:
        for ts in (now + 1, now + 2, now + 3):
            c.execute("INSERT INTO lte_measurements(ts, rsrp, snr, latency_ms, verdict, source) "
                      "VALUES(?,?,?,?,?,?)", (ts, None, None, 40.0, "OK", "hlidac"))
    assert "router_read" in keys(build(svc, now + 3))


def test_stale_forecast_not_shown_during_internet_outage(svc):
    now = int(time.time())
    svc.db.set_setting("weather_enabled", "1")
    svc.db.set_setting("weather_fetched", str(now - 5 * H))
    svc.db.set_setting("lte_enabled", "1")
    measure(svc, now, "VÝPADEK")
    h = build(svc, now)
    assert "internet" in keys(h) and "weather" not in keys(h)
    measure(svc, now + 1, "OK")
    assert "weather" in keys(build(svc, now + 1))


def measure(svc, ts, verdict):
    with svc.db.session() as conn:
        conn.execute("INSERT INTO lte_measurements(ts, rsrp, snr, latency_ms, verdict, source) VALUES(?,?,?,?,?,?)",
                     (ts, -90.0, 12.0, 40.0, verdict, "hlidac"))


@pytest.fixture()
def client(svc):
    from fastapi.testclient import TestClient
    from hlidac.web.app import create_app
    c = TestClient(create_app(svc))
    c.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    return c


def test_ntfy_address_with_at_is_refused(svc, client):
    r = client.post("/settings/notify", data={"channel": "ntfy", "ntfy_url": "https://uzivatel:heslo@ntfy.sh/tema",
                                              "detail": "full"}, follow_redirects=False)
    from urllib.parse import unquote
    assert "Nic se neuložilo" in unquote(r.headers["location"])
    assert svc.db.get_setting("notify_ntfy_url") in (None, "")


def test_successful_test_message_clears_last_error(svc, client, monkeypatch):
    svc.db.set_setting("notify_channel", "ntfy")
    svc.db.set_setting("notify_ntfy_url", "https://ntfy.sh/hlidac-test123")
    svc.notifier.last_error = "01.01. 08:00: bez internetu"
    monkeypatch.setattr(notify, "send", lambda *a, **k: None)
    client.post("/settings/notify/test", follow_redirects=False)
    assert svc.notifier.last_error is None


def test_failed_test_message_keeps_last_error(svc, client, monkeypatch):
    svc.db.set_setting("notify_channel", "ntfy")
    svc.db.set_setting("notify_ntfy_url", "https://ntfy.sh/hlidac-test123")
    svc.notifier.last_error = "stará chyba"

    def boom(*a, **k):
        raise OSError("bez internetu")
    monkeypatch.setattr(notify, "send", boom)
    client.post("/settings/notify/test", follow_redirects=False)
    assert svc.notifier.last_error == "stará chyba"
