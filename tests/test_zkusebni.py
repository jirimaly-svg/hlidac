"""Zkušební verze (python -m hlidac.zkusebni): konfigurace z prostředí, vypnuté LTE/upozornění/sken,
CLI import lte_log.csv, DEMO data a banner v GUI."""
import socket

import pytest
from fastapi.testclient import TestClient

from hlidac import config, zkusebni
from hlidac.__main__ import Services, main, trial_safety
from hlidac.db import Database

CSV = (
    "time,place,rsrp,rsrq,snr,latency_ms,download_mbps,error,verdikt,loss_pct,jitter_ms,router_ms,dns_ms,"
    "lte_total,lte_rx_speed,lte_tx_speed\n"
    "2026-11-27T10:00:00,obývák,-92,-11,9.5,48,,,OK,0,4.1,3,25,1000000000,1200,300\n"
    "2026-11-27T10:01:00,obývák,-93,-12,8.0,55,12.5,,OK,0,5.0,2,30,1001000000,1500,350\n"
    "2026-11-27T10:02:00,obývák,,,,,,bez internetu,VÝPADEK,100,,2,,1001000000,0,0\n"
    "nesmysl,,,,,,,,,,,,,,,\n"
)

ENV = ("HLIDAC_HOME", "HLIDAC_DNS_LISTEN", "HLIDAC_DNS_PORT", "HLIDAC_WEB_HOST", "HLIDAC_WEB_PORT",
       "HLIDAC_DISCOVERY", "HLIDAC_ZKUSEBNI", "HLIDAC_ZKUSEBNI_DIR")


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for k in ENV:
        monkeypatch.delenv(k, raising=False)


def count(home, sql):
    with Database(config.load_config(home).db_path).session() as conn:
        return conn.execute(sql).fetchone()[0]


def test_env_overrides_bind_addresses(tmp_path, monkeypatch):
    (tmp_path / "hlidac.toml").write_text('[dns]\nlisten="0.0.0.0"\nport=53\n[web]\nhost="0.0.0.0"\n',
                                          encoding="utf-8")
    cfg = config.load_config(tmp_path)
    assert (cfg.dns_listen, cfg.dns_port, cfg.web_host, cfg.discovery_enabled, cfg.trial) == \
        ("0.0.0.0", 53, "0.0.0.0", True, False)
    monkeypatch.setenv("HLIDAC_DNS_LISTEN", "127.0.0.1")
    monkeypatch.setenv("HLIDAC_DNS_PORT", "5353")
    monkeypatch.setenv("HLIDAC_WEB_HOST", "127.0.0.1")
    monkeypatch.setenv("HLIDAC_DISCOVERY", "0")
    cfg = config.load_config(tmp_path)
    assert (cfg.dns_listen, cfg.dns_port, cfg.web_host, cfg.discovery_enabled) == ("127.0.0.1", 5353, "127.0.0.1", False)


def test_trial_defaults_are_local_only(tmp_path, monkeypatch):
    (tmp_path / "hlidac.toml").write_text('[dns]\nlisten="0.0.0.0"\nport=53\n[web]\nhost="0.0.0.0"\nport=8080\n',
                                          encoding="utf-8")
    monkeypatch.setenv("HLIDAC_ZKUSEBNI", "1")
    cfg = config.load_config(tmp_path)
    assert cfg.trial
    assert (cfg.dns_listen, cfg.dns_port) == ("127.0.0.1", config.TRIAL_DNS_PORT)
    assert (cfg.web_host, cfg.web_port) == ("127.0.0.1", config.TRIAL_WEB_PORT)
    assert cfg.discovery_enabled is False


def test_discovery_disabled_never_scans(tmp_path, monkeypatch):
    from hlidac import netutil
    from hlidac.discovery import Discovery
    monkeypatch.setenv("HLIDAC_DISCOVERY", "0")
    cfg = config.load_config(tmp_path)
    monkeypatch.setattr(netutil, "poke_subnet", lambda s: (_ for _ in ()).throw(AssertionError("sken!")))
    d = Discovery(None, cfg, None)
    d._run()          # vrátí se hned, nic neskenuje
    assert d.last_scan is None and d.error is None


def test_trial_safety_switches_off_lte_and_notify(tmp_path, monkeypatch):
    db = Database(tmp_path / "x.db")
    db.init()
    db.set_setting("lte_enabled", "1")
    db.set_setting("notify_channel", "telegram")
    db.set_setting("notify_tg_token", "123:abc")
    assert trial_safety(db) == ["měření LTE", "upozornění do mobilu"]
    assert db.get_setting("lte_enabled") == "0" and db.get_setting("notify_channel") == ""
    assert db.get_setting("notify_tg_token") == "123:abc"   # uložené údaje zůstávají
    assert trial_safety(db) == []

    monkeypatch.setenv("HLIDAC_ZKUSEBNI", "1")
    s = Services(str(tmp_path))
    s.db.set_setting("lte_enabled", "1")
    Services(str(tmp_path))
    assert s.db.get_setting("lte_enabled") == "0"


def test_cli_import_lte(tmp_path, capsys):
    """Import lte_log.csv z příkazové řádky jde přes hlidac-import (import_lte.py)."""
    from hlidac import import_lte
    csv = tmp_path / "lte_log.csv"
    csv.write_text(CSV, encoding="utf-8")
    home = tmp_path / "data"
    assert import_lte.main(["--home", str(home), str(csv)]) == 0
    assert "Importováno 3" in capsys.readouterr().out
    assert count(home, "SELECT COUNT(*) FROM lte_measurements") == 3
    assert count(home, "SELECT COUNT(*) FROM lte_measurements WHERE place='obývák'") == 3
    assert count(home, "SELECT COUNT(*) FROM lte_traffic") == 3
    # opakovaný import nic nezdvojí
    assert import_lte.main([str(csv), "--home", str(home)]) == 0
    assert "Importováno 0" in capsys.readouterr().out
    # starší soubor v cp1250 a chybějící soubor
    old = tmp_path / "stary.csv"
    old.write_bytes(CSV.replace("2026-11-27", "2026-11-20").encode("cp1250"))
    assert import_lte.main(["--home", str(home), str(old)]) == 0
    assert import_lte.main(["--home", str(home), str(tmp_path / "neni.csv")]) == 1
    assert count(home, "SELECT COUNT(*) FROM lte_measurements") == 6


def test_cli_import_lte_podprikaz_zrusen(tmp_path):
    """python -m hlidac import-lte zrušen (dělal totéž co hlidac-import)."""
    with pytest.raises(SystemExit):
        main(["--home", str(tmp_path), "import-lte", str(tmp_path / "lte_log.csv")])


def test_cli_demo_data(tmp_path, capsys):
    assert main(["--home", str(tmp_path), "demo-data"]) == 0
    assert count(tmp_path, "SELECT COUNT(*) FROM devices WHERE name LIKE 'DEMO –%'") == 4
    assert count(tmp_path, "SELECT COUNT(*) FROM dns_queries") == 600
    assert main(["--home", str(tmp_path), "demo-data"]) == 0
    assert "už v databázi" in capsys.readouterr().out
    assert count(tmp_path, "SELECT COUNT(*) FROM dns_queries") == 600


def test_trial_banner_and_cookie(tmp_path, monkeypatch):
    monkeypatch.setenv("HLIDAC_ZKUSEBNI", "1")
    from hlidac.demo import add_demo_data
    from hlidac.web.app import create_app
    s = Services(str(tmp_path))
    add_demo_data(s)
    client = TestClient(create_app(s))
    r = client.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    assert "hlidac_zkusebni" in client.cookies
    assert "Zkušební verze" in r.text and "lte_monitor.py" in r.text and "DEMO" in r.text
    assert "Zkušební verze:" in client.get("/router").text      # upozornění u nastavení měření (od 1.22.0 Router)
    assert "vypnutý" in client.get("/stav").text                # sken sítě (od 1.24.0 na Stavu systému)
    assert "po každém spuštění" in client.get("/mobil").text    # upozornění do mobilu (od 1.23.0 vlastní stránka)
    assert client.get("/devices").status_code == 200 and "DEMO – Televize" in client.get("/devices").text


def test_collect_csvs_next_to_bat(tmp_path, monkeypatch):
    monkeypatch.setattr(zkusebni, "ROOT", tmp_path)
    monkeypatch.setattr(zkusebni, "find_lte_monitor_csvs", lambda: [])
    monkeypatch.setattr(zkusebni, "_interactive", lambda: False)
    db = Database(tmp_path / "x.db")
    db.init()
    assert zkusebni.collect_csvs(db, []) == []
    (tmp_path / "lte_log.csv").write_text(CSV, encoding="utf-8")
    other = tmp_path / "jinde"
    other.mkdir()
    (other / "lte_log.csv").write_text(CSV, encoding="utf-8")
    # přetažená složka i soubor; stejný soubor jen jednou
    got = zkusebni.collect_csvs(db, [f'"{other}"', str(tmp_path / "lte_log.csv")])
    assert got == [(other / "lte_log.csv").resolve(), (tmp_path / "lte_log.csv").resolve()]
    zkusebni.import_csvs(db, got)
    assert db.get_setting("zkusebni_csv") == str(got[-1])
    zkusebni.find_lte_monitor_csvs()   # projde běžící procesy, nesmí spadnout


def test_port_busy():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen()
    try:
        assert zkusebni._port_busy("127.0.0.1", s.getsockname()[1])
    finally:
        s.close()
