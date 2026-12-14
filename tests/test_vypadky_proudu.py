"""Výpadky proudu (1.26.0): značka „žiju“ + btime -> power_outages a jedno upozornění; navazující
výpadky (LTE, čidla, weby) se v okně po obnovení proudu nehlásí zvlášť, jen se připíšou k výpadku."""
import json

import pytest
from fastapi.testclient import TestClient

from hlidac import health, notify, sensors
from hlidac.__main__ import Services
from hlidac.web import app as webapp

T0 = 1_780_000_000
TOKEN = "tajny-token-ulu-1234"
IP = "192.168.1.60"


@pytest.fixture
def svc(tmp_path):
    return Services(str(tmp_path))


def alerts(db, type_=None):
    with db.session() as conn:
        q = "SELECT type, severity, title, detail FROM alerts" + (" WHERE type=?" if type_ else "") + " ORDER BY id"
        return [dict(r) for r in conn.execute(q, (type_,) if type_ else ())]


def outages(db):
    with db.session() as conn:
        return [tuple(r) for r in conn.execute("SELECT start_ts, end_ts, related FROM power_outages ORDER BY id")]


def vypadek_proudu(db, alive=1000, btime=1600, ts=1700):
    """Simuluje start po výpadku proudu: poslední „žiju“ = alive, systém nastartoval v btime, Hlídač v ts."""
    db.set_setting("alive_ts", str(alive))
    db.set_setting("clean_stop", "0")
    return health.check_startup_gap(db, ts, btime=btime, synced=True)


# ------------------------------------------------------------------ detekce
def test_vypadek_proudu_zapise_od_do_a_jedno_upozorneni(svc):
    db = svc.db
    assert vypadek_proudu(db) == 700
    assert outages(db) == [(1000, 1600, None)]
    a = alerts(db, "power_outage")
    assert len(a) == 1 and a[0]["severity"] == "warn"
    assert "Výpadek proudu" in a[0]["title"] and "10 min" in a[0]["title"]
    assert json.loads(a[0]["detail"])["délka"] == "10 min"
    assert not alerts(db, "health")                          # místo „Hlídač neběžel“
    assert db.get_setting("power_restored_ts") == "1700"


def test_radne_vypnuti_a_restart_systemu_neni_vypadek(svc):
    db = svc.db
    db.set_setting("alive_ts", "1000")
    db.set_setting("clean_stop", "1")
    assert health.check_startup_gap(db, 1700, btime=1600) == 700
    assert outages(db) == []
    assert not alerts(db, "power_outage")
    h = alerts(db, "health")
    assert len(h) == 1 and h[0]["severity"] == "info"        # chování jako dřív


def test_pad_hlidace_bez_restartu_systemu_neni_vypadek(svc):
    db = svc.db
    db.set_setting("alive_ts", "1000")
    db.set_setting("clean_stop", "0")
    assert health.check_startup_gap(db, 1700, btime=500) == 700    # systém běží od 500 < 1000
    assert outages(db) == []
    h = alerts(db, "health")
    assert len(h) == 1 and h[0]["severity"] == "warn"


def test_kratky_vypadek_pod_gap_alert_se_zapise(svc):
    db = svc.db
    assert vypadek_proudu(db, alive=1000, btime=1120, ts=1200) == 200
    assert outages(db) == [(1000, 1120, None)]
    assert "2 min" in alerts(db, "power_outage")[0]["title"]


def test_boot_time_cte_btime_ze_souboru(tmp_path):
    p = tmp_path / "stat"
    p.write_text("cpu  1 2 3\nintr 5\nbtime 1234\nprocesses 9\n")
    assert health.boot_time(p) == 1234
    assert health.boot_time(tmp_path / "chybi") is None


# ------------------------------------------------------------------ navazující výpadky
def test_power_related_v_okne_a_po_okne(svc):
    db = svc.db
    vypadek_proudu(db)                                       # obnoveno v 1700
    with db.session() as conn:
        assert health.power_related(conn, "Web neběží", "Web X neběží", 1700 + 100)
        assert not health.power_related(conn, "Web neběží", "pozdě", 1700 + health.POWER_GRACE + 1)
    assert json.loads(outages(db)[0][2]) == [{"druh": "Web neběží", "text": "Web X neběží"}]


def test_power_related_podle_zacatku_navazujiciho_vypadku(svc):
    db = svc.db
    vypadek_proudu(db)                                       # výpadek proudu 1000–1600, obnoveno 1700
    with db.session() as conn:
        assert health.power_related(conn, "Výpadek internetu", "LTE", 5000, since=1200)   # začal uvnitř výpadku
        assert not health.power_related(conn, "Výpadek internetu", "LTE", 5000, since=4000)
    assert len(json.loads(outages(db)[0][2])) == 1


def test_power_related_bez_vypadku_je_false(svc):
    with svc.db.session() as conn:
        assert not health.power_related(conn, "Čidlo nehlásí", "x", T0)


# ------------------------------------------------------------------ integrace: čidla a LTE
def accept(db, sensor="ul-1", t=T0):
    msg = {"sensor": sensor, "token": TOKEN, "values": {"weight_kg": 40.0}}
    assert sensors.handle(db, msg, IP, received=t) == "pending"
    with db.session() as conn:
        sid = conn.execute("SELECT id FROM sensors WHERE key=?", (sensor,)).fetchone()[0]
    assert sensors.approve(db, sid, "Úl 1")
    return sid


def _cidlo_mlci(db):
    """Čidlo naposledy hlásilo v T0+60; pak výpadek proudu do T0+3 h, obnoveno o minutu později."""
    accept(db)
    sensors.handle(db, {"sensor": "ul-1", "token": TOKEN, "values": {"weight_kg": 40.0}}, IP, received=T0 + 60)
    db.set_setting("alive_ts", str(T0 + 100))
    db.set_setting("clean_stop", "0")
    health.check_startup_gap(db, T0 + 3 * 3600 + 60, btime=T0 + 3 * 3600, synced=True)
    return T0 + 3 * 3600 + 60                                # čas obnovení


def test_cidlo_nehlasi_v_okne_po_vypadku_proudu(svc):
    db = svc.db
    restored = _cidlo_mlci(db)
    assert sensors.check(db, now=restored + 60) == 0          # v okně: nic se neozve
    assert not alerts(db, "sensor_silent")
    with db.session() as conn:
        related = json.loads(conn.execute("SELECT related FROM power_outages").fetchone()[0])
    assert related and related[0]["druh"] == "Čidlo nehlásí"
    assert sensors.check(db, now=restored + 120) == 0          # opakovaná kontrola: zapíše se jednou
    with db.session() as conn:
        assert len(json.loads(conn.execute("SELECT related FROM power_outages").fetchone()[0])) == 1
    # mlčí i po skončení okna: to už je jiná příčina, ohlásí se
    assert sensors.check(db, now=restored + health.POWER_GRACE + 600) == 1
    assert len(alerts(db, "sensor_silent")) == 1


def test_cidlo_ktere_se_po_vypadku_vzpamatuje_nehlasi_zase_posila(svc):
    db = svc.db
    restored = _cidlo_mlci(db)
    sensors.check(db, now=restored + 60)
    sensors.handle(db, {"sensor": "ul-1", "token": TOKEN, "values": {"weight_kg": 40.0}}, IP, received=restored + 300)
    sensors.check(db, now=restored + 360)
    assert not alerts(db, "sensor_silent") and not alerts(db, "sensor_back")


def test_cidlo_nehlasi_mimo_vypadek_proudu_se_ohlasi(svc):
    db = svc.db
    accept(db)
    sensors.handle(db, {"sensor": "ul-1", "token": TOKEN, "values": {"weight_kg": 40.0}}, IP, received=T0 + 60)
    assert sensors.check(db, now=T0 + 3 * 3600) == 1
    assert alerts(db, "sensor_silent")


def test_lte_vypadek_v_okne_po_vypadku_proudu_se_nehlasi(svc):
    db = svc.db
    vypadek_proudu(db, alive=T0, btime=T0 + 3600, ts=T0 + 3600 + 60)   # výpadek proudu do T0+1 h
    mon = svc.lte
    with db.session() as conn:
        notify.check_measure(conn, mon, T0 + 1800, "VÝPADEK")          # začátek výpadku LTE uvnitř výpadku proudu
        notify.check_measure(conn, mon, T0 + 3600 + 1200, "OK")        # obnovení internetu po 40 min
    assert not alerts(db, "lte_outage")
    with db.session() as conn:
        related = json.loads(conn.execute("SELECT related FROM power_outages").fetchone()[0])
    assert related[0]["druh"] == "Výpadek internetu"


def test_lte_vypadek_mimo_proud_se_hlasi(svc):
    db = svc.db
    mon = svc.lte
    with db.session() as conn:
        notify.check_measure(conn, mon, T0, "VÝPADEK")
        notify.check_measure(conn, mon, T0 + 600, "OK")
    assert len(alerts(db, "lte_outage")) == 1


# ------------------------------------------------------------------ mobil a stránka Stav
def test_upozorneni_o_vypadku_proudu_jde_do_mobilu(svc):
    st = notify.load_settings(svc.db)
    a = {"type": "power_outage", "severity": "warn", "ts": T0, "device": None, "title": "Výpadek proudu 10:00–10:10 (10 min)",
         "detail": json.dumps({"od": "10:00", "do": "10:10", "délka": "10 min"}, ensure_ascii=False)}
    assert notify.wanted(a, st)
    title, body = notify.format_alert(a, st)
    assert title == "Hlídač: Výpadek proudu" and "Od: 10:00" in body


def test_stranka_stav_ukaze_vypadky_proudu(svc):
    c = TestClient(webapp.create_app(svc))
    c.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    assert "Zatím žádný zaznamenaný výpadek proudu." in c.get("/stav").text
    vypadek_proudu(svc.db)
    text = c.get("/stav").text
    assert "Výpadky proudu" in text and "Zatím žádný" not in text


# ------------------------------------------------------------------ Raspberry Pi bez hodin s baterií
def test_vypadek_podle_boot_id_i_kdyz_hodiny_po_startu_jdou_pozadu(svc):
    """Po výpadku proudu RPi startuje se starším uloženým časem: btime < alive, a přesto jde o výpadek."""
    db = svc.db
    db.set_setting("alive_ts", "5000")
    db.set_setting("clean_stop", "0")
    db.set_setting("boot_id", "boot-a")
    health.check_startup_gap(db, 4000, btime=3990, boot="boot-b", synced=False)
    assert outages(db) == [] and db.get_setting("power_pending") == "5000"     # čeká na seřízení hodin
    with db.session() as conn:                                                  # mezitím navazující výpadek
        assert health.power_related(conn, "Čidlo nehlásí", "Čidlo Úl 1 nehlásí", 4100)
    assert not health.finish_power_outage(db, 4200, synced=False)
    assert health.finish_power_outage(db, 9000, btime=8000, synced=True)         # hodiny seřízené
    (start, end, related), = outages(db)
    assert (start, end) == (5000, 8000)
    assert json.loads(related) == [{"druh": "Čidlo nehlásí", "text": "Čidlo Úl 1 nehlásí"}]
    a = alerts(db, "power_outage")
    assert len(a) == 1 and "Úl 1" in json.loads(a[0]["detail"])["navazuje"]
    assert not db.get_setting("power_pending") and db.get_setting("power_restored_ts") == "9000"


def test_stejne_boot_id_neni_vypadek_proudu(svc):
    db = svc.db
    db.set_setting("alive_ts", "5000")
    db.set_setting("clean_stop", "0")
    db.set_setting("boot_id", "boot-a")
    health.check_startup_gap(db, 9000, btime=99999, boot="boot-a", synced=True)   # spadl jen Hlídač
    assert outages(db) == [] and not db.get_setting("power_pending")
    assert alerts(db, "health")


def test_tick_dokonci_cekajici_vypadek(svc, monkeypatch):
    db = svc.db
    db.set_setting("power_pending", "5000")
    monkeypatch.setattr(health, "clock_synced", lambda *a, **k: True)
    monkeypatch.setattr(health, "boot_time", lambda *a, **k: 6000)
    svc.health.tick(7000)
    assert outages(db) == [(5000, 6000, None)]


def test_clock_synced(tmp_path):
    assert health.clock_synced(tmp_path / "neni" / "synchronized")             # bez timesyncd: nevíme -> True
    assert not health.clock_synced(tmp_path / "synchronized")                  # timesyncd ano, ještě nesynchronizováno
    (tmp_path / "synchronized").write_text("")
    assert health.clock_synced(tmp_path / "synchronized")


def test_web_neběží_v_okne_po_vypadku_jen_pripsat_a_po_okne_ohlasit(svc, monkeypatch):
    from hlidac import weby
    db = svc.db
    vypadek_proudu(db, alive=T0, btime=T0 + 3600, ts=T0 + 3600)
    weby.save_sites(db, [{"url": "https://ssz.cz", "name": "SSZ"}])
    monkeypatch.setattr(weby, "check", lambda url: (False, "chyba 502", 100))
    m = weby.WebMonitor(db, internet_ok=lambda: True)
    m.round(now=T0 + 3600 + 60)
    m.round(now=T0 + 3600 + 360)                                # 2. neúspěch v okně: jen připsat
    assert not alerts(db, "web_down")
    m.round(now=T0 + 3600 + health.POWER_GRACE + 300)           # pořád neběží po okně: ohlásit
    assert len(alerts(db, "web_down")) == 1


def test_web_ktery_po_vypadku_nabehne_neposle_zase_bezi(svc, monkeypatch):
    from hlidac import weby
    db = svc.db
    vypadek_proudu(db, alive=T0, btime=T0 + 3600, ts=T0 + 3600)
    weby.save_sites(db, [{"url": "https://ssz.cz", "name": "SSZ"}])
    results = iter([(False, "chyba 502", 100), (False, "chyba 502", 100), (True, "OK (200)", 80)])
    monkeypatch.setattr(weby, "check", lambda url: next(results))
    m = weby.WebMonitor(db, internet_ok=lambda: True)
    for t in (60, 360, 660):
        m.round(now=T0 + 3600 + t)
    assert not alerts(db, "web_down") and not alerts(db, "web_up")
