"""Televizní signál DVB-T2 (tv.py, fáze 5h): rozbor výstupu tuneru, odeslání jako čidlo,
vliv počasí na stránce Počasí a instalační skript samostatné služby."""
import os
import socket
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from hlidac import sensors, tv, weather
from hlidac.__main__ import Services
from hlidac.web import app as webapp

ROOT = Path(__file__).resolve().parents[1]
H, DAY = 3600, 86400
posix = pytest.mark.skipif(os.name != "posix", reason="falešný dvbv5-zap je skript se shebangem")

ZAP_DBM = """using demux 'dvb0.demux0'
reading channels from file '/tmp/x/kanaly.conf'
tuning to 474000000 Hz
       (0x00) Signal= -60.00dBm
Lock   (0x1f) Signal= -52.00dBm C/N= 28.40dB UCB= 10 postBER= 0
Lock   (0x1f) Signal= -51.00dBm C/N= 28.60dB UCB= 12 postBER= 0
Lock   (0x1f) Quality= Good Signal= -51,00dBm C/N= 28.50dB UCB= 12 postBER= 0
"""


@pytest.fixture
def svc(tmp_path):
    return Services(str(tmp_path))


# ------------------------------------------------------------------ tuner a výstup dvbv5-zap
def test_kanaly_uhf():
    assert tv.channel_freq(21) == 474_000_000 and tv.channel_freq(48) == 690_000_000
    conf = tv.channel_conf(34)
    assert "[K34]" in conf and "DVBT2" in conf and "FREQUENCY = 578000000" in conf


def test_rozbor_dbm_cn_ucb_kvalita():
    r = tv.parse_zap(ZAP_DBM)
    assert r == {"lock": 1, "signal_dbm": -51.0, "cn_db": 28.5, "quality": 3, "ucb": 2}


def test_rozbor_procenta_a_bez_zamku():
    assert tv.parse_zap("Lock (0x1f) Signal= 75.30% C/N= 22.10dB")["signal_pct"] == 75.3
    assert tv.parse_zap("       (0x00) Signal= -80.00dBm\n       (0x00) Signal= -81.00dBm") == {"lock": 0}
    assert tv.parse_zap("ERROR    command BANDWIDTH_HZ not found") == {"lock": 0}
    # zámek většinu měření nedržel = nenaladěno (obraz by se rozpadal)
    flaky = "Lock (0x1f) C/N= 9.0dB\n (0x01) Signal= -80dBm\n (0x01) Signal= -80dBm\n (0x01) Signal= -80dBm"
    assert tv.parse_zap(flaky)["lock"] == 0
    assert tv.parse_zap(flaky, any_lock=True)["lock"] == 1          # při hledání stačí jakýkoli zámek
    # pomalé ladění před prvním zámkem se nepočítá jako ztráta
    tuning = "\n".join(["       (0x00) Signal= -60.00dBm"] * 5 + ["Lock (0x1f) Signal= -52dBm C/N= 28.0dB"] * 3)
    assert tv.parse_zap(tuning) == {"lock": 1, "signal_dbm": -52.0, "cn_db": 28.0}
    assert tv.parse_zap("Lock (0x1f) Signal= 75.29% C/N= 45.10%")["cn_pct"] == 45.1


def _fake_zap(tmp_path, body: str):
    fake = tmp_path / "dvbv5-zap"
    fake.write_text(f"#!{sys.executable}\nimport os, sys, time, pathlib\n{body}\n", encoding="utf-8")
    fake.chmod(0o755)
    return str(fake)


@posix
def test_mereni_spusti_dvbv5_zap_se_spravnym_kanalem(tmp_path):
    log = tmp_path / "args.txt"
    zap = _fake_zap(tmp_path, f"pathlib.Path({str(log)!r}).write_text(' '.join(sys.argv[1:]) + '\\n' + "
                              f"os.environ.get('LC_ALL', '') + '\\n' + "
                              f"pathlib.Path(sys.argv[sys.argv.index('-c') + 1]).read_text())\n"
                              f"sys.stderr.write({ZAP_DBM!r})")
    r = tv.measure(21, adapter=1, seconds=2, zap=zap)
    assert r["lock"] == 1 and r["cn_db"] == 28.5
    args = log.read_text()
    assert "-a 1" in args and "K21" in args and "FREQUENCY = 474000000" in args
    assert " -m" not in args and " -r" not in args            # vysílání se nečte, jen stav přijímače
    assert "\nC\n" in args                                    # LC_ALL=C: anglický výstup, desetinná tečka


@posix
def test_vyprseni_casu_neshodi_mereni(tmp_path, monkeypatch):
    zap = _fake_zap(tmp_path, f"sys.stderr.write({ZAP_DBM!r}); sys.stderr.flush(); time.sleep(30)")
    monkeypatch.setattr(tv, "subprocess", type("S", (), {**vars(tv.subprocess), "run": lambda *a, **k: (
        _ for _ in ()).throw(tv.subprocess.TimeoutExpired(a[0], 1, output=None, stderr=ZAP_DBM.encode()))}))
    r = tv.measure(21, zap=zap)
    assert r["lock"] == 1 and r["cn_db"] == 28.5


def test_chybi_nastroj_nebo_tuner(monkeypatch):
    monkeypatch.setattr(tv.shutil, "which", lambda name: None)
    r = tv.measure(21)
    assert r["lock"] == 0 and "dvb-tools" in r["error"]
    r = tv.measure(21, zap="/neexistuje/dvbv5-zap")
    assert r["lock"] == 0 and r["error"]
    with pytest.raises(RuntimeError):
        tv.scan(first=21, last=22)


def test_chyba_jednoho_kanalu_nezastavi_ostatni(monkeypatch):
    def measure(ch, *a, **k):
        if ch == 21:
            raise ValueError("rozbitý ovladač")
        return {"lock": 1, "cn_db": 30.0}
    sent = []
    monkeypatch.setattr(tv, "measure", measure)
    monkeypatch.setattr(tv, "send", lambda url, token, ch, vals: sent.append(ch) or "ok")
    cfg = {"channels": [21, 34], "adapter": 0, "seconds": 8, "url": "x", "token": "t" * 20}
    assert tv.run(cfg, log=lambda *_: None) == 1 and sent == [34]


def test_prazdne_hledani_nesmaze_ulozene_kanaly(tmp_path, monkeypatch):
    path = str(tmp_path / "tv.json")
    tv.main(["scan", "--config", path, "--kanaly", "21,34"])
    monkeypatch.setattr(tv, "scan", lambda adapter: [])
    assert tv.main(["scan", "--config", path]) == 1
    assert tv.load_config(path)["channels"] == [21, 34]


def test_konfigurace_vytvori_token_jen_pro_vlastnika(tmp_path):
    path = tmp_path / "tv" / "tv.json"
    cfg = tv.load_config(str(path))
    assert len(cfg["token"]) >= 16 and cfg["url"] == tv.DEFAULT_URL and cfg["channels"] == []
    if os.name == "posix":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
    cfg["channels"] = ["21", 34, "x", 999]
    tv.save_config(str(path), cfg)
    again = tv.load_config(str(path))
    assert again["token"] == cfg["token"] and again["channels"] == [21, 34]
    again.update(adapter="x", seconds=999)
    tv.save_config(str(path), again)
    fixed = tv.load_config(str(path))
    assert fixed["adapter"] == 0 and fixed["seconds"] == 60


def test_prikaz_scan_s_rucnimi_kanaly_a_show(tmp_path, capsys):
    path = str(tmp_path / "tv.json")
    assert tv.main(["scan", "--config", path, "--kanaly", "40, 21"]) == 0
    assert tv.load_config(path)["channels"] == [21, 40]
    tv.main(["show", "--config", path])
    out = capsys.readouterr().out
    assert "token" not in out and "21" in out


# ------------------------------------------------------------------ do Hlídače jako čidlo
def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def test_odeslani_do_prijmu_cidel(svc, tmp_path):
    p = _free_port()
    svc.db.set_setting("sensors_enabled", "1")
    svc.db.set_setting("sensors_port", str(p))
    hub = sensors.Hub(svc.db, host="127.0.0.1")
    hub.apply()
    try:
        cfg = tv.load_config(str(tmp_path / "tv.json"))
        url = f"http://127.0.0.1:{p}/cidla"
        vals = {"lock": 1, "signal_dbm": -51.0, "cn_db": 28.5, "ucb": 2, "quality": 3, "error": "x"}
        assert tv.send(url, cfg["token"], 21, vals) == "pending"             # čeká na přijetí v GUI
        with svc.db.session() as conn:
            sid = conn.execute("SELECT id FROM sensors WHERE key='tv-k21'").fetchone()[0]
        assert sensors.approve(svc.db, sid, "MUX 21")
        hub.state.last.clear()
        assert tv.send(url, cfg["token"], 21, vals) == "ok"
        with svc.db.session() as conn:
            got = {r["metric"]: r["value"] for r in conn.execute(
                "SELECT metric, value FROM sensor_readings WHERE sensor_id=?", (sid,))}
        assert got == {"lock": 1, "signal_dbm": -51.0, "cn_db": 28.5, "ucb": 2, "quality": 3}
        assert tv.send(url, "cizi-token-1234567890", 21, vals) == "HTTP 403"    # podvržená data ne
    finally:
        hub.stop()
    assert tv.send(f"http://127.0.0.1:{_free_port()}/cidla", "t" * 20, 21, {"lock": 0}).startswith("nedostupné")


def test_televizni_cidlo_jen_z_tohoto_pocitace(svc):
    """Jména tv-k21… jsou předvídatelná: cizí zařízení v síti si je nesmí zabrat dřív než služba."""
    m = {"sensor": "tv-k21", "token": "cizi-token-1234567890", "values": {"lock": 1}}
    assert sensors.handle(svc.db, m, "192.168.1.50") == "ignored"
    with svc.db.session() as conn:
        assert conn.execute("SELECT COUNT(*) FROM sensors").fetchone()[0] == 0
    assert sensors.handle(svc.db, dict(m, sensor="tv-k22"), "::ffff:127.0.0.1") == "pending"
    assert sensors.handle(svc.db, dict(m, sensor="ul-1"), "192.168.1.50") == "pending"   # ostatní čidla dál z LAN


def test_hranice_upozorneni_lock_a_cn(svc):
    db = svc.db
    tok = "tv-token-abcdefghijk"
    assert sensors.handle(db, {"sensor": "tv-k21", "token": tok, "values": {"lock": 1, "cn_db": 25}}, "127.0.0.1",
                          received=1_780_000_000) == "pending"
    with db.session() as conn:
        sid = conn.execute("SELECT id FROM sensors WHERE key='tv-k21'").fetchone()[0]
    sensors.approve(db, sid, "MUX 21")
    sensors.update(db, sid, "MUX 21", "lock 1\ncn_db 15", 60, "")
    sensors.handle(db, {"sensor": "tv-k21", "token": tok, "values": {"lock": 0}}, "127.0.0.1",
                   received=1_780_000_100)
    assert sensors.check(db, now=1_780_000_200) == 1
    with db.session() as conn:
        title = conn.execute("SELECT title FROM alerts WHERE type='sensor_range'").fetchone()[0]
    assert "MUX 21" in title and "naladěno" in title


# ------------------------------------------------------------------ počasí
def _tv_data(conn, now):
    """Klidné hodiny C/N 30 dB, sněžení C/N 24 dB a polovina měření bez naladění; 6 dní."""
    cur = conn.execute("INSERT INTO sensors(key, name, token_hash, status, ip, first_seen, last_seen) "
                       "VALUES('tv-k21', 'MUX 21', 'x', 'ok', '127.0.0.1', ?, ?)", (now - 10 * DAY, now))
    sid = cur.lastrowid
    for d in range(6):
        for h in range(12):
            hour = now - (d + 1) * DAY + h * H
            snow = h >= 6
            conn.execute("INSERT INTO weather(ts, source, temp_c, precip_mm, snow_cm, gust_kmh) VALUES(?,?,?,?,?,?)",
                         (hour, "open-meteo", -1.0 if snow else 5.0, 0.5 if snow else 0.0, 0.5 if snow else 0.0,
                          10.0))
            for q in range(4):
                ts = hour - H + 600 + q * 900
                lock = 0 if snow and q % 2 else 1
                conn.execute("INSERT INTO sensor_readings(sensor_id, ts, metric, value) VALUES(?,?,?,?)",
                             (sid, ts, "lock", lock))
                if lock:
                    conn.execute("INSERT INTO sensor_readings(sensor_id, ts, metric, value) VALUES(?,?,?,?)",
                                 (sid, ts, "cn_db", 24.0 if snow else 30.0))
    return sid


def test_vliv_pocasi_na_televizi(svc):
    now = int(time.time()) // H * H
    with svc.db.session() as conn:
        assert weather.tv_effect(conn, now=now) == []                         # bez tuneru nic
        _tv_data(conn, now)
        res = weather.tv_effect(conn, now=now)
    assert len(res) == 1 and res[0]["name"] == "MUX 21"
    assert res[0]["baseline"]["cn"] == 30.0 and res[0]["baseline"]["loss_pct"] == 0.0
    rows = {r["key"]: r for r in res[0]["rows"]}
    assert "dest_trasa" not in rows                                            # trasa k LTE s TV nesouvisí
    assert rows["snih"]["cn_diff"] == -6.0 and rows["snih"]["loss_pct"] == 50.0
    assert rows["snih"]["verdict"] == "vypadava"
    assert rows["vitr"]["verdict"] == "malo_dat"


def test_stranka_pocasi_ukaze_televizi(svc):
    c = TestClient(webapp.create_app(svc))
    c.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    assert "Počasí a televizní signál" not in c.get("/pocasi").text
    with svc.db.session() as conn:
        _tv_data(conn, int(time.time()) // H * H)
    page = c.get("/pocasi").text
    assert "Počasí a televizní signál" in page and "MUX 21" in page and "multiplex vypadává častěji" in page


# ------------------------------------------------------------------ instalace samostatné služby
def test_instalacni_skript_tv():
    script = (ROOT / "scripts" / "linux" / "tv-install.sh").read_text(encoding="utf-8")
    if os.name == "posix":
        subprocess.run(["bash", "-n", str(ROOT / "scripts" / "linux" / "tv-install.sh")], check=True)
    assert "SupplementaryGroups=video" in script and "User=$TV_USER" in script
    assert "hlidac.service" not in script.replace("After=hlidac.service", "")   # službu Hlídače nemění
    assert "PrivateDevices" not in script                                        # tuner potřebuje /dev/dvb
    assert "cd / &&" in script and "-I -m hlidac.tv" in script and "-I -c" in script   # ne kód ze ZIPu
    assert "ExecCondition=" in script and "IPAddressAllow=localhost" in script and "--user-group" in script
    assert "systemctl stop hlidac-tv.timer" in script and "get_throttled" in script
    uninstall = (ROOT / "scripts" / "linux" / "uninstall.sh").read_text(encoding="utf-8")
    assert "hlidac-tv.timer" in uninstall and "/var/lib/hlidac-tv" in uninstall
    main_install = (ROOT / "scripts" / "linux" / "install.sh").read_text(encoding="utf-8")
    assert "dvb-tools" not in main_install                                       # nic do povinných balíků
