"""Učení z počasí: vyřazení měření po výpadku, archiv a přesnost předpovědi, oprava podle
vlastní stanice, výhled kvality internetu a příjem dat ze stanice Ecowitt."""
import json
import socket
import time
import urllib.error
import urllib.parse
import urllib.request

import pytest
from fastapi.testclient import TestClient

from hlidac import ecowitt, forecast, weather
from hlidac.__main__ import Services
from hlidac.web import app as webapp

H = 3600
DAY = 86400
T0 = 1_780_000_000 - 1_780_000_000 % DAY

ECO_FORM = {"PASSKEY": "ABC123", "stationtype": "GW2000A_V3.1.1", "model": "GW2000A",
            "dateutc": "now", "tempf": "32.0", "humidity": "85", "baromrelin": "29.92",
            "windspeedmph": "6.2", "windgustmph": "12.4", "rainratein": "0.04",
            "hourlyrainin": "0.02", "totalrainin": "10.00"}


@pytest.fixture
def svc(tmp_path):
    return Services(str(tmp_path))


# ------------------------------------------------------------ vyřazení po výpadku / startu
def _m(ts, verdict="OK"):
    return {"ts": ts, "verdict": verdict}


def test_po_startu_se_nepocita_uvodni_rada_problemu():
    rows = [_m(T0 + i * 60, "POMALÉ") for i in range(5)] + [_m(T0 + 300 + i * 60) for i in range(5)]
    out = weather.settled(rows, T0)
    assert [m["ts"] for m in out] == [T0 + 300 + i * 60 for i in range(5)]


def test_po_vypadku_se_nepocita_a_dobre_mereni_okno_ukonci():
    rows = [_m(T0), _m(T0 + 60, "BEZ SÍTĚ"), _m(T0 + 120, "POMALÉ"), _m(T0 + 180), _m(T0 + 240, "POMALÉ")]
    out = weather.settled(rows, T0)
    # BEZ SÍTĚ a hned následující problém vypadnou; problém po prvním OK už se počítá
    assert [m["ts"] for m in out] == [T0, T0 + 180, T0 + 240]


def test_okno_po_startu_ma_strop():
    rows = [_m(T0 + i * 60, "POMALÉ") for i in range(20)]
    out = weather.settled(rows, T0)
    assert out[0]["ts"] == T0 + weather.SETTLE_SECONDS


# ------------------------------------------------------------ archiv a přesnost
def _fc_rows(now, hours, temp=5.0, precip=0.0, gust=20.0):
    start = now - now % H + H
    return [(start + i * H, temp, 80.0, precip, 0.0, 3, 10.0, gust, 10.0) for i in range(hours)]


def test_archiv_uklada_jen_vybrane_predstihy(svc):
    now = T0 + 600
    with svc.db.session() as conn:
        n = forecast.archive(conn, _fc_rows(now, 72), now)
        leads = [r[0] for r in conn.execute("SELECT lead_h FROM weather_forecast_archive ORDER BY lead_h")]
    assert n == len(forecast.LEADS) and leads == list(forecast.LEADS)


def test_stazeni_pocasi_archivuje(svc, monkeypatch):
    svc.db.set_setting("weather_lat", "49.37")
    svc.db.set_setting("weather_lon", "15.37")
    now = time.time()
    start = int(now) - int(now) % H - 24 * H
    times = [start + i * H for i in range(80)]
    data = {"hourly": {"time": times, "temperature_2m": [1.0] * 80, "relative_humidity_2m": [80] * 80,
                       "precipitation": [0.0] * 80, "snowfall": [0.0] * 80, "weather_code": [1] * 80,
                       "wind_speed_10m": [5.0] * 80, "wind_gusts_10m": [10.0] * 80}}
    monkeypatch.setattr(weather, "_get_json", lambda url, params, timeout=20: data)
    weather.fetch(svc.db, now)
    with svc.db.session() as conn:
        assert conn.execute("SELECT COUNT(*) FROM weather_forecast_archive").fetchone()[0] == len(forecast.LEADS)


def _station_hours(conn, start, hours, temp=0.0, precip=0.0, gust=10.0):
    for i in range(hours):
        conn.execute("INSERT INTO weather(ts, source, temp_c, precip_mm, gust_kmh) VALUES(?, 'ecowitt', ?, ?, ?)",
                     (start + i * H, temp, precip, gust))


def _archive_hours(conn, start, hours, lead, temp=2.0, precip=0.0, gust=20.0):
    for i in range(hours):
        conn.execute("INSERT INTO weather_forecast_archive(ts, lead_h, issued, temp_c, precip_mm, gust_kmh) "
                     "VALUES(?,?,?,?,?,?)", (start + i * H, lead, start + i * H - lead * H, temp, precip, gust))


def test_presnost_proti_stanici(svc):
    now = T0
    start = now - 20 * DAY
    with svc.db.session() as conn:
        _station_hours(conn, start, 20 * 24, temp=0.0, gust=10.0)
        _archive_hours(conn, start, 20 * 24, 24, temp=2.0, gust=20.0)
        acc = forecast.accuracy(conn, days=30, now=now)
    assert acc["source"] == "ecowitt"
    row = next(r for r in acc["leads"] if r["lead"] == 24)
    assert row["temp_bias"] == 2.0 and row["temp_mae"] == 2.0 and row["gust_bias"] == 10.0


def test_bez_stanice_srovnava_s_open_meteo(svc):
    with svc.db.session() as conn:
        conn.execute("INSERT INTO weather(ts, source, temp_c) VALUES(?, 'open-meteo', 1.0)", (T0 - H,))
        _archive_hours(conn, T0 - H, 1, 6, temp=1.5)
        acc = forecast.accuracy(conn, now=T0)
    assert acc["source"] == "open-meteo" and acc["pairs"] == 1


def test_uceni_a_oprava_predpovedi(svc):
    now = T0
    start = now - 30 * DAY
    with svc.db.session() as conn:
        _station_hours(conn, start, 30 * 24, temp=0.0, gust=10.0)
        _archive_hours(conn, start, 30 * 24, 24, temp=2.0, gust=20.0)
    model = forecast.learn(svc.db, now=now)
    assert model["ready"] and model["station_days"] >= forecast.MIN_STATION_DAYS
    assert all(v == 2.0 for v in model["temp"].values())
    rows = forecast.correct([{"ts": now + 20 * H, "temp_c": 5.0, "gust_kmh": 30.0, "precip_mm": 1.0}],
                            forecast.load_model(svc.db), now=now)
    assert rows[0]["corrected"] and rows[0]["temp_adj"] == 3.0 and rows[0]["gust_adj"] == 20.0


def test_bez_dost_dat_ze_stanice_se_neopravuje(svc):
    with svc.db.session() as conn:
        _station_hours(conn, T0 - 5 * DAY, 5 * 24)
        _archive_hours(conn, T0 - 5 * DAY, 5 * 24, 24, temp=2.0)
    model = forecast.learn(svc.db, now=T0)
    assert not model["ready"]
    rows = forecast.correct([{"ts": T0 + 5 * H, "temp_c": 5.0}], model, now=T0)
    assert rows[0]["temp_adj"] == 5.0 and not rows[0]["corrected"]


# ------------------------------------------------------------ výhled kvality internetu
def _effect(rain_verdict="zhorsuje"):
    rates = [0.1] * 24
    for h in range(18, 23):
        rates[h] = 0.3                       # večerní přetížení buňky
    return {"hourly_rate": rates, "baseline": {"n": 500, "days": 20},
            "rows": [{"key": "dest", "verdict": rain_verdict, "bad_pct": 40.0, "expected_pct": 10.0},
                     {"key": "vitr", "verdict": "bez_vlivu", "bad_pct": 10.0, "expected_pct": 10.0}]}


def test_vyhled_dest_zvysi_problemy_a_najde_nejlepsi_cas():
    now = T0
    rows = []
    for i in range(1, 49):
        ts = now + i * H
        rows.append({"ts": ts, "temp_c": 5.0, "gust_kmh": 10.0, "snow_cm": 0.0,
                     "precip_mm": (1.0 if i < 12 else 3.0) if 10 <= i < 14 else 0.0})
    o = forecast.outlook(rows, _effect(), now=now)
    assert o["ready"] and len(o["hours"]) == 48
    rainy = [h for h in o["hours"] if h["worse"]]
    assert rainy and all(h["pct"] >= 40 for h in rainy)        # 4× víc problémů za deště
    assert o["best"]["pct"] <= 10.0 + 1e-9
    assert any(b["tone"] == "bad" for b in o["blocks"])


def test_vyhled_bez_dat_neni_pripraveny():
    assert not forecast.outlook([], {"hourly_rate": [], "baseline": {"n": 0, "days": 0}, "rows": []})["ready"]


# ------------------------------------------------------------ Ecowitt
def test_ecowitt_prevod_jednotek():
    m = ecowitt.parse(ECO_FORM, received=T0)
    assert m["ts"] == T0 and m["temp_c"] == 0.0 and m["humidity"] == 85
    assert m["pressure_hpa"] == 1013.2 and m["gust_kmh"] == 20.0 and m["rain_total_mm"] == 254.0


def test_ecowitt_cas_ze_stanice_a_nesmysl():
    assert ecowitt.parse_time("2026-12-05 10:00:00", 1796464800 + 60) == 1796464800
    assert ecowitt.parse_time("1999-01-01 00:00:00", T0) == T0          # rozhozené hodiny stanice
    assert ecowitt.parse_time("blbost", T0) == T0


def _pending_fp(db):
    return json.loads(db.get_setting("ecowitt_pending"))["fp"]


def test_ecowitt_neznama_stanice_se_neuklada_dokud_neni_prijata(svc):
    assert ecowitt.handle(svc.db, ECO_FORM, "192.168.1.50", received=T0) == "pending"
    with svc.db.session() as conn:
        assert conn.execute("SELECT COUNT(*) FROM ecowitt_raw").fetchone()[0] == 0
    st = ecowitt.status(svc.db, now=T0)
    assert st["pending"]["ip"] == "192.168.1.50" and st["pending"]["model"] == "GW2000A" and not st["approved"]
    assert "passkey" not in st["pending"]                       # celý klíč do stránky nejde
    assert not ecowitt.approve(svc.db, "spatny-otisk")
    assert ecowitt.approve(svc.db, _pending_fp(svc.db))
    assert ecowitt.handle(svc.db, ECO_FORM, "192.168.1.50", received=T0 + 60) == "ok"
    other = dict(ECO_FORM, PASSKEY="JINA")
    assert ecowitt.handle(svc.db, other, "192.168.1.51", received=T0 + 120) == "ignored"
    with svc.db.session() as conn:
        assert conn.execute("SELECT COUNT(*) FROM ecowitt_raw").fetchone()[0] == 1
    assert ecowitt.status(svc.db, now=T0 + 130)["fresh"]


def test_ecowitt_schvaleni_jen_toho_co_uzivatel_videl(svc):
    ecowitt.handle(svc.db, ECO_FORM, "192.168.1.50", received=T0)
    seen = _pending_fp(svc.db)
    ecowitt.handle(svc.db, dict(ECO_FORM, PASSKEY="UTOCNIK"), "192.168.1.66", received=T0 + 1)
    assert not ecowitt.approve(svc.db, seen)                    # mezitím se přepsalo -> nic
    assert not svc.db.get_setting("ecowitt_passkey")


def test_ecowitt_stejny_klic_z_jine_ip_se_neulozi(svc):
    ecowitt.handle(svc.db, ECO_FORM, "192.168.1.50", received=T0)
    ecowitt.approve(svc.db, _pending_fp(svc.db))
    assert ecowitt.handle(svc.db, ECO_FORM, "192.168.1.77", received=T0 + 60) == "ignored"
    with svc.db.session() as conn:
        assert conn.execute("SELECT COUNT(*) FROM ecowitt_raw").fetchone()[0] == 0
    p = ecowitt.status(svc.db)["pending"]
    assert p["new_ip"] and p["ip"] == "192.168.1.77"


def test_ecowitt_omezeni_frekvence_a_zapisu(svc, monkeypatch):
    svc.db.set_setting("ecowitt_passkey", "ABC123")
    st = ecowitt.State()
    assert ecowitt.handle(svc.db, ECO_FORM, "192.168.1.50", received=T0, state=st) == "ok"
    assert ecowitt.handle(svc.db, ECO_FORM, "192.168.1.50", received=T0 + 2, state=st) == "rate"
    assert ecowitt.handle(svc.db, {"PASSKEY": "ABC123"}, "192.168.1.50", received=T0 + 60) == "bad"
    writes = []
    orig = svc.db.set_setting
    monkeypatch.setattr(svc.db, "set_setting", lambda k, v: (writes.append(k), orig(k, v)))
    for i in range(1000):
        ecowitt.handle(svc.db, dict(ECO_FORM, PASSKEY=f"K{i}"), "192.168.1.60", received=T0 + 100 + i * 0.01, state=st)
    assert writes.count("ecowitt_pending") <= 1


def test_ecowitt_nesmyslne_hodnoty():
    m = ecowitt.parse(dict(ECO_FORM, humidity="900", tempf="1e5", baromrelin="nan", windgustmph="-5"), received=T0)
    assert m["humidity"] is None and m["temp_c"] is None and m["pressure_hpa"] is None and m["gust_kmh"] is None


def test_srazky_z_pocitadla_mezera_a_vynulovani():
    mm = ecowitt.IN_TO_MM
    # vynulování uprostřed: 1,0 -> 1,2 -> 0,0 -> 0,3 palce = 0,2 + 0,3
    pts = [(0, 1.0 * mm), (300, 1.2 * mm), (600, 0.0), (900, 0.3 * mm)]
    assert ecowitt.rain_increment(pts) == pytest.approx(0.5 * mm, abs=0.02)
    # přes mezeru 5 h se nic nepočítá
    assert ecowitt.rain_increment([(0, 10.0), (5 * H, 30.0)]) == 0.0


def test_ecowitt_hodinove_souhrny_a_srazky_z_pocitadla(svc):
    svc.db.set_setting("ecowitt_passkey", "ABC123")
    total = 10.0
    for i in range(0, 3 * 60, 5):                     # 3 hodiny, každých 5 min
        ts = T0 + i * 60 + 30
        if i >= 60:
            total += 0.01                             # druhá a třetí hodina prší: 12 × 0.01 in = 3,05 mm/h
        form = dict(ECO_FORM, totalrainin=f"{total:.2f}", tempf="41.0" if i >= 60 else "32.0")
        assert ecowitt.handle(svc.db, form, "192.168.1.50", received=ts) == "ok"
    n = ecowitt.aggregate(svc.db, now=T0 + 3 * H + 60, hours_back=4)
    assert n == 3
    with svc.db.session() as conn:
        rows = [dict(r) for r in conn.execute("SELECT * FROM weather WHERE source='ecowitt' ORDER BY ts")]
    assert [r["ts"] for r in rows] == [T0 + H, T0 + 2 * H, T0 + 3 * H]
    assert rows[0]["precip_mm"] == 0.0 and rows[1]["precip_mm"] == pytest.approx(3.05, abs=0.01)
    assert rows[1]["temp_c"] == 5.0 and rows[0]["pressure_hpa"] == 1013.2
    # vlastní stanice má při vyhodnocení LTE přednost (stejná tabulka, source='ecowitt')
    assert "ecowitt" == weather.SOURCE_PRIORITY[0]


def test_trend_tlaku(svc):
    with svc.db.session() as conn:
        for i in range(0, 4 * 60, 10):
            conn.execute("INSERT INTO ecowitt_raw(ts, pressure_hpa) VALUES(?, ?)", (T0 + i * 60, 1015 - i / 60))
        t = ecowitt.pressure_trend(conn, now=T0 + 4 * H - 600)
    assert t["change"] <= -3 and t["tone"] == "bad"


def test_ecowitt_jen_z_mistni_site():
    assert ecowitt.is_lan("192.168.1.50") and ecowitt.is_lan("10.0.0.5") and ecowitt.is_lan("127.0.0.1")
    assert not ecowitt.is_lan("8.8.8.8") and not ecowitt.is_lan("nesmysl")
    assert ecowitt.is_lan("::ffff:192.168.1.5")


def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def test_ecowitt_skutecny_http_prijem(svc):
    p = _free_port()
    svc.db.set_setting("ecowitt_enabled", "1")
    svc.db.set_setting("ecowitt_port", str(p))
    rx = ecowitt.Receiver(svc.db, host="127.0.0.1")
    rx.apply()
    try:
        assert rx.running
        body = urllib.parse.urlencode(ECO_FORM).encode()
        with urllib.request.urlopen(f"http://127.0.0.1:{p}/data/report/", data=body, timeout=5) as r:
            assert r.status == 200
        assert json.loads(svc.db.get_setting("ecowitt_pending"))["passkey"] == "ABC123"
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(f"http://127.0.0.1:{p}/jinde", data=body, timeout=5)
        assert e.value.code == 404
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(f"http://127.0.0.1:{p}/data/report/", timeout=5)
        assert e.value.code == 405
        svc.db.set_setting("ecowitt_enabled", "0")
        rx.apply()
        assert not rx.running
    finally:
        rx.stop()


def test_ecowitt_obsazeny_port_hlasi_chybu(svc):
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen(1)
    try:
        svc.db.set_setting("ecowitt_enabled", "1")
        svc.db.set_setting("ecowitt_port", str(s.getsockname()[1]))
        rx = ecowitt.Receiver(svc.db, host="127.0.0.1")
        rx.apply()
        assert not rx.running and "nejde otevřít" in svc.db.get_setting("ecowitt_error")
    finally:
        s.close()


# ------------------------------------------------------------ stránka
def test_stranka_pocasi_s_novymi_panely(svc):
    c = TestClient(webapp.create_app(svc))
    c.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    page = c.get("/pocasi").text
    for text in ("Výhled internetu", "Přesnost předpovědi", "Vlastní meteostanice Ecowitt"):
        assert text in page
    r = c.post("/pocasi/ecowitt", data={"action": "save", "enabled": "1", "port": "80"}, follow_redirects=False)
    assert "Port" in urllib.parse.unquote(r.headers["location"])
    assert svc.db.get_setting("ecowitt_enabled") != "1"
    ecowitt.handle(svc.db, dict(ECO_FORM, PASSKEY="X"), "192.168.1.9")
    svc.db.set_setting("ecowitt_enabled", "1")
    page = c.get("/pocasi").text
    assert "Ozvala se stanice" in page and ">X<" not in page
    c.post("/pocasi/ecowitt", data={"action": "approve", "fp": "jiny"})
    assert not svc.db.get_setting("ecowitt_passkey")
    c.post("/pocasi/ecowitt", data={"action": "approve", "fp": _pending_fp(svc.db)})
    assert svc.db.get_setting("ecowitt_passkey") == "X" and svc.db.get_setting("ecowitt_ip") == "192.168.1.9"


def test_ecowitt_pomale_spojeni_se_zavre_a_strop_spojeni(svc, monkeypatch):
    monkeypatch.setattr(ecowitt, "REQUEST_TIMEOUT", 1)
    monkeypatch.setattr(ecowitt._Handler, "timeout", 1)
    p = _free_port()
    svc.db.set_setting("ecowitt_enabled", "1")
    svc.db.set_setting("ecowitt_port", str(p))
    rx = ecowitt.Receiver(svc.db, host="127.0.0.1")
    rx.apply()
    socks = []
    try:
        for _ in range(ecowitt.MAX_CONNECTIONS + 4):      # nic neposílají
            s = socket.create_connection(("127.0.0.1", p), timeout=5)
            socks.append(s)
        time.sleep(0.3)
        extra = socks[-1]
        extra.settimeout(3)
        assert extra.recv(10) == b""                       # nad strop: hned zavřeno
        first = socks[0]
        first.settimeout(4)
        t = time.time()
        assert first.recv(10) == b"" and time.time() - t < 3.5     # pomalé: zavřeno po timeoutu
        t = time.time()
        rx.stop()
        assert time.time() - t < 3
    finally:
        for s in socks:
            s.close()
        rx.stop()


def test_ecowitt_cizi_adresa_odmitnuta_pred_vlaknem(svc):
    srv = ecowitt._Server(("127.0.0.1", 0), ecowitt.Receiver(svc.db))
    try:
        assert not srv.verify_request(None, ("8.8.8.8", 1234))
        assert srv.verify_request(None, ("192.168.1.5", 1234))
    finally:
        srv.server_close()


def test_ecowitt_stop_nevisi_kdyz_vlakno_nenaskocilo(svc, monkeypatch):
    svc.db.set_setting("ecowitt_enabled", "1")
    svc.db.set_setting("ecowitt_port", str(_free_port()))
    rx = ecowitt.Receiver(svc.db, host="127.0.0.1")

    def boom(self):
        raise RuntimeError("can't start new thread")
    monkeypatch.setattr(ecowitt.threading.Thread, "start", boom)
    rx.apply()
    assert not rx.running and "nepodařilo" in svc.db.get_setting("ecowitt_error")
    t = time.time()
    rx.stop()
    assert time.time() - t < 1
