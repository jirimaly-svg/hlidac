"""A6: proč je DNS pomalé (rozbor za 24 h), paměť Hlídače (RSS) a zápisy na SD kartu."""
import json
import time

import pytest
from fastapi.testclient import TestClient

from hlidac import dns_rozbor, health, sysinfo

NOW = 1_800_000_000


@pytest.fixture()
def svc(tmp_path):
    (tmp_path / "hlidac.toml").write_text('[dns]\nport=53532\n', encoding="utf-8")
    from hlidac.__main__ import Services
    sysinfo.clear_cache()
    return Services(str(tmp_path))


def _dom(conn, name):
    row = conn.execute("SELECT id FROM domains WHERE name=?", (name,)).fetchone()
    if row:
        return row[0]
    return conn.execute("INSERT INTO domains(name, etld1, first_seen, last_seen) VALUES(?,?,?,?)",
                        (name, name, NOW, NOW)).lastrowid


def _q(conn, name, lat, rcode="NOERROR", ip="192.168.1.5", ts=NOW - 60, n=1, qtype="A"):
    d = _dom(conn, name)
    for _ in range(n):
        conn.execute("INSERT INTO dns_queries(ts, client_ip, domain_id, qtype, rcode, latency_ms) "
                     "VALUES(?,?,?,?,?,?)", (ts, ip, d, qtype, rcode, lat))


def _alerts(db):
    with db.session() as conn:
        return [dict(r) for r in conn.execute("SELECT type, severity, title FROM alerts")]


def _fill(conn):
    _q(conn, "seznam.cz", 10, n=80)                       # rychlé odpovědi z cache routeru
    _q(conn, "google.com", 150, n=10)
    _q(conn, "nas.loc", 3000, rcode="SERVFAIL", ip="192.168.1.20", n=8)   # interní jméno → timeout
    _q(conn, "nas.loc", 40, rcode="SERVFAIL", ip="192.168.1.20", n=2)     # rychlá chyba od routeru
    _q(conn, "neni.cz", 60, rcode="NXDOMAIN", n=5)
    _q(conn, "reklama.cz", None, rcode="BLOCKED", n=7)
    _q(conn, "stare.cz", 9999, ts=NOW - 3 * 86400, n=5)   # mimo okno 24 h


def test_rozbor_rozdeli_kody_timeouty_pripony_klienty(svc):
    with svc.db.session() as conn:
        _fill(conn)
        r = dns_rozbor.analyze(conn, NOW - 86400, timeout_s=3.0)
    assert r["total"] == 112 and r["measured"] == 105 and r["blocked"] == 7
    g = r["groups"]
    assert g["NOERROR"]["count"] == 90 and g["NOERROR"]["p50"] == 10 and g["NOERROR"]["p95"] == 150
    assert g["timeout"]["count"] == 8 and g["timeout"]["p50"] == 3000
    assert g["SERVFAIL"]["count"] == 2 and g["NXDOMAIN"]["count"] == 5
    assert r["timeout_pct"] == round(8 * 100 / 105, 1) and r["error_pct"] == round(10 * 100 / 105, 1)
    assert r["domains"][0]["name"] == "nas.loc" and r["domains"][0]["fail"] == 10
    assert all(d["name"] != "stare.cz" for d in r["domains"])
    assert r["suffixes"][0]["suffix"] == "loc" and r["suffixes"][0]["local"]
    assert r["clients"][0]["ip"] == "192.168.1.5"
    assert any(c["ip"] == "192.168.1.20" and c["fail"] == 10 for c in r["clients"])
    texty = " ".join(v["text"] for v in r["verdict"])
    assert "bez odpovědi routeru" in texty and ".loc" in texty
    assert any(not v["jiste"] and v["text"].startswith("Podezření") for v in r["verdict"])
    # bez přímého měření routeru se netvrdí, že Hlídač nezdržuje
    assert "Hlídač sám nezdržuje" not in texty


def test_verdikt_lte_vs_hlidac_podle_primeho_dotazu_na_router(svc):
    with svc.db.session() as conn:
        _q(conn, "a.cz", 10, n=50)
        _q(conn, "b.cz", 600, n=10)
        lte = dns_rozbor.analyze(conn, NOW - 86400, upstream_ms=500, upstream_src="měření LTE")
        hl = dns_rozbor.analyze(conn, NOW - 86400, upstream_ms=20, upstream_src="měření LTE")
    # medián přes Hlídač 10 ms: přímý dotaz 500 ms i 20 ms -> Hlídač nezdržuje (měří se jen čekání na router)
    assert any(v["jiste"] and "Hlídač sám nezdržuje" in v["text"] for v in lte["verdict"])
    assert any(v["jiste"] and "Hlídač sám nezdržuje" in v["text"] for v in hl["verdict"])
    assert not any("Podezření na Hlídač" in v["text"] for v in lte["verdict"] + hl["verdict"])


def test_verdikt_porovnava_median_s_medianem_pomaly_router(svc):
    with svc.db.session() as conn:
        _q(conn, "a.cz", 400, n=50)
        r = dns_rozbor.analyze(conn, NOW - 86400, upstream_ms=26, upstream_src="měření LTE")
    texty = [v for v in r["verdict"] if "Typický dotaz" in v["text"]]
    assert texty and texty[0]["jiste"] and "router nebo LTE, ne Hlídač" in texty[0]["text"]
    assert not any("Podezření na Hlídač" in v["text"] for v in r["verdict"])


def test_rozpad_podle_typu_dotazu_a_verdikt(svc):
    with svc.db.session() as conn:
        _q(conn, "google.com", 30, n=280)
        _q(conn, "google.com", 3000, rcode="SERVFAIL", n=140, qtype="HTTPS")
        _q(conn, "google.com", 30, n=10, qtype="HTTPS")
        _q(conn, "google.com", 3000, rcode="SERVFAIL", n=8, qtype="AAAA")
        _q(conn, "seznam.cz", 3000, rcode="SERVFAIL", n=4)
        r = dns_rozbor.analyze(conn, NOW - 86400, timeout_s=3.0)
    assert r["qtypes"][0] == {**r["qtypes"][0], "qtype": "HTTPS", "fail": 140, "count": 150}
    assert {x["qtype"] for x in r["qtypes"]} == {"A", "AAAA", "HTTPS"}
    g = next(d for d in r["domains"] if d["name"] == "google.com")
    assert g["fail"] == 148 and g["fail_types"] == "HTTPS 140, AAAA 8"
    v = [x for x in r["verdict"] if "typu HTTPS" in x["text"]]
    assert len(v) == 2 and v[0]["jiste"] and "140 z 152" in v[0]["text"] and not v[1]["jiste"]


def test_bez_prevahy_jednoho_typu_neni_verdikt_o_typu(svc):
    with svc.db.session() as conn:
        _q(conn, "a.cz", 3000, rcode="SERVFAIL", n=5, qtype="A")
        _q(conn, "a.cz", 3000, rcode="SERVFAIL", n=5, qtype="AAAA")
        _q(conn, "b.cz", 3000, rcode="SERVFAIL", n=5, qtype="HTTPS")
        r = dns_rozbor.analyze(conn, NOW - 86400, timeout_s=3.0)
    assert not any("dotazů typu" in v["text"] for v in r["verdict"])


def test_hourly_ulozi_rozbor_a_neposila_upozorneni(svc, tmp_path):
    with svc.db.session() as conn:
        _fill(conn)
        conn.execute("INSERT INTO lte_measurements(ts, verdict, source, dns_ms) VALUES(?,?,?,?)",
                     (NOW - 600, "OK", "hlidac", 120))
    r = health.hourly(svc.db, ["192.168.1.1"], 3.0, t=NOW, probe=lambda _u: pytest.fail("nemá se ptát"),
                      sd_path=tmp_path / "chybi")
    assert r["upstream_ms"] == 120 and r["upstream_src"] == "měření LTE"
    stored = json.loads(svc.db.get_setting(sysinfo.DNS_KEY))
    assert stored["ts"] == NOW and stored["groups"]["timeout"]["count"] == 8
    assert _alerts(svc.db) == []                     # upozornění na pomalé DNS je jen to staré na stránce Stav
    assert svc.db.get_setting(sysinfo.SD_SAMPLES_KEY) is None    # bez mmcblk0 se nic neukládá


def test_bez_mereni_lte_se_router_zepta_primo(svc):
    with svc.db.session() as conn:
        _q(conn, "a.cz", 10, n=5)
    r = health.hourly(svc.db, ["192.168.1.1"], t=NOW, probe=lambda u: (42, True))
    assert r["upstream_ms"] == 42 and r["upstream_src"] == "přímý dotaz na router"
    assert health.probe_upstream(["192.168.1.1:5353"]) == (None, False)   # jiný port neumíme
    assert health.probe_upstream([]) == (None, False)


def test_sd_karta_mb_za_24h_restart_a_chybejici_soubor(svc, tmp_path):
    assert sysinfo.sd_sectors_written(tmp_path / "chybi") is None
    stat = tmp_path / "stat"
    stat.write_text("  100 0 200 0 300 0 4000 0 0 0 0\n")
    assert sysinfo.sd_sectors_written(stat) == 4000
    samples = [[NOW - 30 * 3600, 0], [NOW - 20 * 3600, 1_000_000], [NOW - 10 * 3600, 3_000_000],
               [NOW - 5 * 3600, 500_000]]           # pokles = restart systému
    r = sysinfo.sd_written(samples, NOW, current=1_500_000)
    # 1 000 000→3 000 000 (+2 M), restart (+0,5 M), 0,5 M→1,5 M (+1 M) = 3,5 M sektorů × 512 B
    assert r == {"mb": round(3_500_000 * 512 / 1e6, 1), "hours": 20.0}
    for i in range(30):
        stat.write_text(f"0 0 0 0 0 0 {i * 2048} 0\n")
        health.sd_sample(svc.db, NOW - (29 - i) * 3600, stat)
    kept = json.loads(svc.db.get_setting(sysinfo.SD_SAMPLES_KEY))
    assert len(kept) == 27 and kept[-1] == [NOW, 29 * 2048]      # drží se ~26 h


class _Dns:
    running, error, address = True, None, None


def test_rss_spicka_prah_limit_6h_a_zkusebni(svc):
    mon = health.HealthMonitor(svc.db, _Dns())
    mon.check_memory(NOW - 7200, rss=120_000_000)
    mon.check_memory(NOW, rss=150_000_000)
    b = json.loads(svc.db.get_setting(sysinfo.RSS_KEY))
    assert sysinfo.rss_peak(b, NOW) == 150_000_000 and _alerts(svc.db) == []
    assert sysinfo.rss_peak(b, NOW + 86400 + 3600) is None       # starší než 24 h se nepočítá
    mon.check_memory(NOW + 60, rss=350_000_000)
    a = _alerts(svc.db)
    assert len(a) == 1 and a[0]["type"] == "health" and "350 MB" in a[0]["title"]
    mon.check_memory(NOW + 5 * 3600, rss=400_000_000)            # do 6 h podruhé ne
    assert len(_alerts(svc.db)) == 1
    mon.check_memory(NOW + 6 * 3600 + 120, rss=400_000_000)
    assert len(_alerts(svc.db)) == 2
    svc.db.set_setting(sysinfo.RSS_WARN_MB_KEY, "500")           # nastavitelný práh
    mon.check_memory(NOW + 13 * 3600, rss=400_000_000)
    assert len(_alerts(svc.db)) == 2
    trial = health.HealthMonitor(svc.db, _Dns(), trial=True)
    svc.db.set_setting(sysinfo.RSS_WARN_MB_KEY, "100")
    trial.check_memory(NOW + 20 * 3600, rss=400_000_000)
    assert len(_alerts(svc.db)) == 2
    assert sysinfo.process_rss() > 0


def test_stranka_stav_ukaze_rozbor_pamet_a_skryje_sd(svc, monkeypatch):
    with svc.db.session() as conn:
        _fill(conn)
    health.hourly(svc.db, ["192.168.1.1"], t=time.time(), probe=lambda u: (None, False))
    monkeypatch.setattr(sysinfo, "sd_sectors_written", lambda *a: None)
    from hlidac.web.app import create_app
    c = TestClient(create_app(svc))
    c.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    html = c.get("/stav").text
    assert "Proč je DNS pomalé" in html and "nas.loc" in html and ".loc" in html
    assert "Podle typu dotazu" in html and "chyby podle typu" in html
    assert "Paměť Hlídače" in html and "Špička za 24 h" in html
    assert "Zápisy na SD kartu" not in html
    monkeypatch.setattr(sysinfo, "sd_sectors_written", lambda *a: 2048)
    assert "Zápisy na SD kartu" in c.get("/stav").text


def test_stara_hlaska_o_pomalem_dns_zustava():
    base = {"dns_latency": {"p95": 1574}, "backups": {"downloaded": NOW}}
    assert any("DNS odpovídá pomalu (95 % dotazů do 1574 ms)" in i for i in sysinfo.issues(base, NOW))
    assert not any("DNS" in i for i in sysinfo.issues({"dns_latency": {"p95": 200},
                                                       "backups": {"downloaded": NOW}}, NOW))
    over = {"proces": {"rss": 400_000_000}, "prahy": {"rss_mb": 300}, "backups": {"downloaded": NOW}}
    assert any("400 MB" in i for i in sysinfo.issues(over, NOW))


def test_rozpad_po_hodinach(svc):
    hour = (NOW // 3600) * 3600
    with svc.db.session() as conn:
        _q(conn, "a.cz", 40, ts=hour - 7200 + 10, n=9)
        _q(conn, "a.cz", 3000, rcode="SERVFAIL", ts=hour - 7200 + 20)
        _q(conn, "a.cz", 700, ts=hour - 3600 + 10, n=4)
        r = dns_rozbor.analyze(conn, NOW - 86400, timeout_s=3.0)
    assert [h["ts"] for h in r["hours"]] == [hour - 7200, hour - 3600]
    first, second = r["hours"]
    assert (first["count"], first["timeouts"], first["timeout_pct"], first["p50"]) == (10, 1, 10.0, 40)
    assert (second["count"], second["timeouts"], second["p95"]) == (4, 0, 700)
