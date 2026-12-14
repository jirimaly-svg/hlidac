"""Neobvyklý tok dat ven a samo-ověření směru Rx/Tx z vlastního testu rychlosti."""
import pytest
from fastapi.testclient import TestClient

from hlidac import notify, outbound

OWN = "aa:bb:cc:00:00:01"
MB = 1_000_000
H = 3600
NOW = 1_800_000_000 - (1_800_000_000 % H) + 600     # 10 min po celé hodině


@pytest.fixture()
def svc(tmp_path):
    (tmp_path / "hlidac.toml").write_text('[dns]\nport=53530\n', encoding="utf-8")
    from hlidac.__main__ import Services
    return Services(str(tmp_path))


def dev(conn, mac, known=1, is_self=0):
    cur = conn.execute("INSERT INTO devices(key, mac, ip, first_seen, last_seen, known, is_self) "
                       "VALUES(?,?,?,?,?,?,?)", (mac, mac, "192.168.1.9", NOW - 40 * 86400, NOW, known, is_self))
    return cur.lastrowid


def put(conn, ts, mac, did, rx, tx, span=300):
    conn.execute("INSERT INTO device_traffic(ts, mac, device_id, rx_bytes, tx_bytes, span) VALUES(?,?,?,?,?,?)",
                 (ts, mac, did, rx, tx, span))


# ---------------------------------------------------------------- směr

def test_direction_needs_two_agreeing_tests(svc):
    with svc.db.session() as c:
        put(c, 1000, OWN, None, 10.4 * MB, 0.3 * MB)
        assert outbound.calibrate(c, 1000, OWN.upper(), 10 * MB) is None   # první pozorování nerozhoduje
        assert outbound.download_field(c) is None and outbound.upload_field(c) is None
        put(c, 2000, OWN, None, 10.1 * MB, 0.2 * MB)
        assert outbound.calibrate(c, 2000, OWN, 10 * MB) == "rx"
        assert outbound.download_field(c) == "rx" and outbound.upload_field(c) == "tx"


def test_direction_ignores_noise_and_resets_on_conflict(svc):
    with svc.db.session() as c:
        put(c, 1000, OWN, None, 2 * MB, 0.1 * MB)        # test se do počítadla nepromítl celý
        put(c, 2000, OWN, None, 12 * MB, 9 * MB)         # zároveň se odesílalo - nerozhoduje
        assert outbound.calibrate(c, 1000, OWN, 10 * MB) is None
        assert outbound.calibrate(c, 2000, OWN, 10 * MB) is None
        assert outbound.calibrate(c, 3000, OWN, 10 * MB) is None   # počítač v tabulce není
        assert outbound.calibrate(c, 2000, OWN, 0) is None
        for i, ts in enumerate((4000, 5000)):
            put(c, ts, OWN, None, 0.2 * MB, 10.5 * MB)
            outbound.calibrate(c, ts, OWN, 10 * MB)
        assert outbound.download_field(c) == "tx"
        put(c, 6000, OWN, None, 10.5 * MB, 0.2 * MB)     # opačné pozorování -> směr už není jistý
        outbound.calibrate(c, 6000, OWN, 10 * MB)
        assert outbound.download_field(c) is None


def test_measure_calibrates_from_own_speedtest(svc, monkeypatch):
    """Celá cesta v měření: test rychlosti stáhne 10 MB, v příštím přírůstku se pozná směr."""
    import time
    from hlidac import lte
    monkeypatch.setattr(lte, "ping", lambda host, count=10: (40.0, 0, 5.0))
    monkeypatch.setattr(lte, "dns_time", lambda server, timeout=3.0: 30)
    monkeypatch.setattr(lte, "download_mbps", lambda mb: 8.0)
    rx = [0]

    class FakeSignal:
        url, password, model = "http://192.168.1.1", "x", "Fake"

        def read(self, with_clients=False, config_state=None, with_cell=False):
            out = {"rsrp": -92, "rsrq": -12, "snr": 4.0, "lte_total": 1000 + rx[0], "clients": [],
                   "stats": {OWN: {"rx": rx[0], "tx": rx[0] // 50}}}
            rx[0] += 10_200_000            # stažený test se v počítadle objeví při dalším čtení
            return out
    svc.db.set_setting("lte_router_password", "x")
    st = lte.load_settings(svc.db)
    st.speedtest_minutes = 1
    svc.lte._signal = FakeSignal()
    svc.lte._own_mac = OWN
    for _ in range(3):
        svc.lte._last_speedtest = 0
        svc.lte.measure(st)
        time.sleep(1.05)
    with svc.db.session() as c:
        assert outbound.download_field(c) == "rx"


# ---------------------------------------------------------------- vyhodnocení

def calibrated(c, field="rx"):
    c.execute("INSERT INTO settings(key, value) VALUES(?, ?)", (outbound.SETTING_FIELD, field))


def history(c, mac, did, up_per_hour, days=20):
    """Pravidelná historie odesílání (tx = odesílání, když stahování = rx)."""
    start = NOW - (NOW % H) - H - days * 86400
    for h in range(0, days * 24, 3):
        put(c, start + h * H + 300, mac, did, 5 * MB, up_per_hour, span=300)


def test_unusual_upload_alert(svc):
    with svc.db.session() as c:
        calibrated(c)
        did = dev(c, "11:11:11:11:11:11")
        history(c, "11:11:11:11:11:11", did, 20 * MB)
        last = NOW - (NOW % H) - H
        put(c, last + 1200, "11:11:11:11:11:11", did, 3 * MB, 250 * MB)
        put(c, last + 2400, "11:11:11:11:11:11", did, 3 * MB, 250 * MB)
        assert outbound.check(c, NOW) == 1
        a = c.execute("SELECT * FROM alerts WHERE type='upload'").fetchone()
        assert a["severity"] == "warn" and a["device_id"] == did and "500,0 MB" in a["title"] and "20,0 MB" in a["title"]
        assert outbound.check(c, NOW) == 0                      # stejná hodina se nevyhodnocuje dvakrát
        put(c, last + H + 1200, "11:11:11:11:11:11", did, 3 * MB, 900 * MB)
        assert outbound.check(c, NOW + H) == 0                  # jedno upozornění za 20 h


@pytest.mark.parametrize("case", ["normal", "short_history", "uncalibrated", "small", "long_span", "self"])
def test_no_alert(svc, case):
    with svc.db.session() as c:
        if case != "uncalibrated":
            calibrated(c)
        mac = "22:22:22:22:22:22"
        did = dev(c, mac, is_self=int(case == "self"))
        history(c, mac, did, 200 * MB, days=5 if case == "short_history" else 20)
        last = NOW - (NOW % H) - H
        up = {"normal": 550 * MB, "small": 250 * MB}.get(case, 2000 * MB)
        put(c, last + 1800, mac, did, 1 * MB, up, span=4 * H if case == "long_span" else 300)
        if case == "small":
            c.execute("DELETE FROM device_traffic WHERE ts < ?", (last,))
            history(c, mac, did, 1 * MB)
        assert outbound.check(c, NOW) == 0


def test_direction_used_tx_as_download(svc):
    """Když je stahování = tx, odesílání se čte z rx - velké stahování nesmí budit."""
    with svc.db.session() as c:
        calibrated(c, "tx")
        mac = "33:33:33:33:33:33"
        did = dev(c, mac)
        history(c, mac, did, 1 * MB)
        last = NOW - (NOW % H) - H
        put(c, last + 1800, mac, did, 2 * MB, 4000 * MB)       # tx = stahování filmu
        assert outbound.check(c, NOW) == 0


def test_unknown_device_upload_is_high(svc):
    with svc.db.session() as c:
        calibrated(c)
        mac = "44:44:44:44:44:44"
        did = dev(c, mac, known=0)
        last = NOW - (NOW % H) - H
        put(c, last + 1800, mac, did, 1 * MB, 120 * MB)
        assert outbound.check(c, NOW) == 1
        a = c.execute("SELECT * FROM alerts WHERE type='upload'").fetchone()
        assert a["severity"] == "high" and "Neznámé zařízení" in a["title"]


def test_notify_wanted_and_short_text():
    st = notify.NotifySettings(channel="ntfy", ntfy_url="x", ntfy_token="", tg_token="", tg_chat="", detail="short",
                               new_device=True, malware=True, domains=False, router=True, sms=True, health=True,
                               outage_min=3, data_daily_mb=0, upload=False)
    assert not notify.wanted({"type": "upload", "severity": "warn"}, st)
    assert notify.wanted({"type": "upload", "severity": "high"}, st)
    title, msg = notify.format_alert({"type": "upload", "severity": "warn", "ts": NOW, "title": "Tajný název"}, st)
    assert "Neobvyklé odesílání" in msg and "Tajný" not in msg


def test_home_and_settings(svc):
    from hlidac.web.app import create_app
    cl = TestClient(create_app(svc))
    cl.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    import time
    with svc.db.session() as c:
        did = dev(c, "55:55:55:55:55:55")
        c.execute("INSERT INTO alerts(ts, device_id, type, severity, title) VALUES(?,?,?,?,?)",
                  (int(time.time()) - 600, did, "upload", "warn", "Neobvykle mnoho odeslaných dat: 1 GB"))
    page = cl.get("/").text
    assert "Neobvyklý tok dat ven" in page
    s = cl.get("/mobil").text                           # do 1.22.0 v Nastavení
    assert 'name="upload"' in s
    cl.post("/settings/notify", data={"channel": "", "detail": "full", "outage_min": "3"})
    assert svc.db.get_setting("notify_upload") == "0"
    conn_page = cl.get("/connection").text
    assert "pozná sám z vlastního testu rychlosti" in conn_page or "Rx" not in conn_page
