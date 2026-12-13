"""Dlouhodobé vytížení Raspberry Pi (vytizeni.py, krok 4 plánu): měření, retence, souhrn a vyhodnocení."""
import time

import pytest
from fastapi.testclient import TestClient

from hlidac import store, sysinfo, vytizeni
from hlidac.db import SCHEMA_VERSION, Database

MEMINFO = """MemTotal:         948304 kB
MemFree:           61220 kB
MemAvailable:     412000 kB
Buffers:           20000 kB
Cached:           300000 kB
SwapCached:         1024 kB
SwapTotal:        102396 kB
SwapFree:          70000 kB
"""
STAT1 = "cpu  100 0 100 700 100 0 0 0 0 0\ncpu0 25 0 25 175 25 0 0 0 0 0\nintr 1 2 3\n"
STAT2 = "cpu  200 0 150 1000 150 0 0 0 50 0\n"     # +150 práce, +350 nečinnost (guest se nepočítá)


@pytest.fixture()
def db(tmp_path):
    d = Database(tmp_path / "h.db")
    d.init()
    return d


def test_parsovani_meminfo(tmp_path):
    p = tmp_path / "meminfo"
    p.write_text(MEMINFO)
    m = vytizeni.read_meminfo(p)
    assert m == {"mem_total_kb": 948304, "mem_avail_kb": 412000, "swap_total_kb": 102396, "swap_used_kb": 32396}
    p.write_text("MemTotal: 1000 kB\n")                 # starý systém bez MemAvailable
    assert vytizeni.read_meminfo(p) is None
    p.write_text("MemTotal: 1000 kB\nMemAvailable: 500 kB\n")    # bez swapu
    assert vytizeni.read_meminfo(p)["swap_used_kb"] is None


def test_procesor_z_delty(tmp_path):
    p = tmp_path / "stat"
    p.write_text(STAT1)
    a = vytizeni.read_cpu_times(p)
    assert a == (1000, 800)
    p.write_text(STAT2)
    b = vytizeni.read_cpu_times(p)
    assert vytizeni.cpu_percent(a, b) == 30.0
    assert vytizeni.cpu_percent(None, b) is None
    assert vytizeni.cpu_percent(b, a) is None           # restart systému: čítače od nuly
    assert vytizeni.cpu_percent(a, a) is None
    p.write_text("nesmysl\n")
    assert vytizeni.read_cpu_times(p) is None


def test_chybejici_soubory_nespadnou(tmp_path, monkeypatch):
    assert vytizeni.read_meminfo(tmp_path / "chybi") is None
    assert vytizeni.read_cpu_times(tmp_path / "chybi") is None
    monkeypatch.setattr(vytizeni.sysinfo, "temperature", lambda: None)
    monkeypatch.setattr(vytizeni.sysinfo, "throttled", lambda: None)
    monkeypatch.setattr(vytizeni.os, "getloadavg", lambda: (_ for _ in ()).throw(OSError()))
    s = vytizeni.Sampler(stat=tmp_path / "chybi", meminfo=tmp_path / "chybi")
    out = s.sample(1000)
    assert out["ts"] == 1000 and all(out[k] is None for k in out if k != "ts")


def test_zaznam_jeden_radek_a_procesor_od_druheho(tmp_path, db):
    (tmp_path / "meminfo").write_text(MEMINFO)
    (tmp_path / "stat").write_text(STAT1)
    s = vytizeni.Sampler(stat=tmp_path / "stat", meminfo=tmp_path / "meminfo")
    power = {"throttled_now": False, "temp_limit_now": True}
    first = s.record(db, 1000, power=power, temp=55.5)
    assert first["cpu_pct"] is None and first["throttled"] == 1
    (tmp_path / "stat").write_text(STAT2)
    s.record(db, 1300, power={"throttled_now": False, "temp_limit_now": False}, temp=56.0)
    with db.session() as conn:
        rows = conn.execute("SELECT * FROM system_load ORDER BY ts").fetchall()
    assert len(rows) == 2
    assert rows[1]["cpu_pct"] == 30.0 and rows[1]["throttled"] == 0 and rows[1]["mem_avail_kb"] == 412000
    assert rows[1]["swap_used_kb"] == 32396 and rows[1]["temp_c"] == 56.0


def test_throttled_flag():
    assert vytizeni.throttled_flag(None) is None
    assert vytizeni.throttled_flag({"throttled_now": True}) == 1
    assert vytizeni.throttled_flag({"throttled_now": False, "temp_limit_now": False}) == 0


def test_retence_30_dni(db):
    t = int(time.time())
    with db.session() as conn:
        for age_days in (0, 29, 31, 60):
            conn.execute("INSERT INTO system_load(ts, mem_avail_kb) VALUES(?, 1)", (t - age_days * 86400,))
    store.apply_retention(db, 30)
    with db.session() as conn:
        n = conn.execute("SELECT COUNT(*) FROM system_load").fetchone()[0]
    assert n == 2


def test_schema_verze_a_tabulka_v_stare_db(tmp_path):
    import sqlite3
    path = tmp_path / "stara.db"
    d = Database(path)
    d.init()
    with d.session() as conn:      # simulace DB ze starší verze: bez tabulky, user_version 10
        conn.execute("DROP TABLE system_load")
        conn.execute("PRAGMA user_version=10")
    d.init()
    c = sqlite3.connect(path)
    assert c.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION >= 11
    assert c.execute("SELECT COUNT(*) FROM sqlite_master WHERE name='system_load'").fetchone()[0] == 1
    c.close()


def _rows(n, avail=400_000, swap=0, cpu=10.0, load=0.5, temp=50.0, thr=0, start=0):
    return [{"ts": start + i * 300, "mem_total_kb": 948_304, "mem_avail_kb": avail, "swap_used_kb": swap,
             "load1": load, "cpu_pct": cpu, "temp_c": temp, "throttled": thr} for i in range(n)]


def test_vyhodnoceni_pamet_stací():
    s = vytizeni.summarize(_rows(100))
    assert s["mem_avail"]["p50"] == 400_000 and s["swap_time_pct"] == 0.0
    texts = [v["text"] for v in s["verdicts"]]
    assert "Paměť stačí." in texts and "Procesor stačí." in texts
    assert all(v["ok"] for v in s["verdicts"])


def test_vyhodnoceni_malo_pameti_swap():
    rows = _rows(70) + _rows(30, swap=vytizeni.SWAP_ACTIVE_KB + 1, start=70 * 300)
    s = vytizeni.summarize(rows)
    assert s["swap_time_pct"] == 30.0
    bad = [v for v in s["verdicts"] if not v["ok"]]
    assert bad and "Paměti je málo" in bad[0]["text"] and "30 % času" in bad[0]["text"] and "zram" in bad[0]["text"]


def test_vyhodnoceni_malo_volne_pameti():
    rows = _rows(90) + _rows(10, avail=vytizeni.MEM_LOW_KB - 1024, start=90 * 300)
    s = vytizeni.summarize(rows)
    assert s["mem_avail"]["p5"] < vytizeni.MEM_LOW_KB
    assert any("Paměti je málo" in v["text"] for v in s["verdicts"])


def test_vyhodnoceni_procesor_teplota_zpomaleni():
    rows = _rows(50, cpu=95.0, temp=78.0) + _rows(50, start=50 * 300)
    rows[0]["throttled"] = rows[1]["throttled"] = 1          # stejná hodina
    rows[20]["throttled"] = 1                                 # jiná hodina (20 × 5 min)
    s = vytizeni.summarize(rows)
    assert s["throttled_hours"] == 2
    texts = " ".join(v["text"] for v in s["verdicts"])
    assert "Procesor je hodně vytížený" in texts and "Teplota bývá vysoká" in texts and "zpomalený v 2 h" in texts


def test_vyhodnoceni_malo_mereni_a_prazdne():
    s = vytizeni.summarize(_rows(vytizeni.MIN_SAMPLES - 1))
    assert len(s["verdicts"]) == 1 and "málo měření" in s["verdicts"][0]["text"]
    e = vytizeni.summarize([])
    assert e["samples"] == 0 and e["mem_avail"]["p50"] is None and e["throttled_hours"] == 0


def test_mimo_raspberry_bez_udaju():
    rows = _rows(20)
    for r in rows:
        r.update(mem_avail_kb=None, swap_used_kb=None, temp_c=None, throttled=None, cpu_pct=None, load1=None)
    s = vytizeni.summarize(rows)
    assert s["verdicts"] == [] and s["throttled_known"] is False


def test_health_tick_zapisuje_kazdych_5_minut(tmp_path, db):
    from hlidac.health import HealthMonitor

    class Dns:
        running = False
        address = None
    h = HealthMonitor(db, Dns())
    calls = []
    h.load_sampler.record = lambda d, t: calls.append(t)
    h.check_power = lambda t: None
    h.check_os = lambda t: None
    h._check_dns = lambda t: True
    for t in (1000, 1060, 1299, 1300, 1600):
        h.tick(t)
    assert calls == [1000, 1300, 1600]
    trial = HealthMonitor(db, Dns(), trial=True)
    trial.load_sampler.record = lambda d, t: calls.append(("trial", t))
    trial._check_dns = lambda t: True
    trial.tick(5000)
    assert ("trial", 5000) not in calls


def test_stranka_stav_ukaze_sekci(tmp_path):
    (tmp_path / "hlidac.toml").write_text('[dns]\nport=53532\n', encoding="utf-8")
    from hlidac.__main__ import Services
    from hlidac.web.app import create_app
    sysinfo.clear_cache()
    svc = Services(str(tmp_path))
    c = TestClient(create_app(svc))
    c.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    r = c.get("/stav")
    assert r.status_code == 200 and "Vytížení Raspberry Pi (7 dní)" in r.text and "Zatím bez měření" in r.text
    now = int(time.time())
    with svc.db.session() as conn:
        for row in _rows(30, start=now - 30 * 300):
            conn.execute("INSERT INTO system_load(ts, mem_total_kb, mem_avail_kb, swap_used_kb, load1, cpu_pct, "
                         "temp_c, throttled) VALUES(:ts,:mem_total_kb,:mem_avail_kb,:swap_used_kb,:load1,:cpu_pct,"
                         ":temp_c,:throttled)", row)
    sysinfo.clear_cache()
    r = c.get("/stav")
    assert "Paměť stačí." in r.text and "30 měření" in r.text
