"""Kontrola po aktualizaci: `python -m hlidac overit` a stránka /overit (hlidac/overeni.py)."""
import gzip
import os
import socket
import sqlite3
import time
from collections import namedtuple
from types import SimpleNamespace

import pytest
from dnslib import RCODE, DNSRecord

from hlidac import overeni
from hlidac.config import load_config
from hlidac.db import SCHEMA_VERSION

DU = namedtuple("DU", "total used free")
SECRETS = ("routerHeslo-123", "123456789:AAtelegramTokenXYZ", "github_pat_TAJNYTOKEN0123456789",
           "ntfyTokenTajny42")


@pytest.fixture()
def svc(tmp_path):
    (tmp_path / "hlidac.toml").write_text('[dns]\nlisten="127.0.0.1"\nport=53532\n', encoding="utf-8")
    from hlidac.__main__ import Services
    return Services(str(tmp_path))


def _reply(rcode=RCODE.NXDOMAIN):
    def send(q, host, port, timeout):
        r = q.reply()
        r.header.rcode = rcode
        return r.pack()
    return send


def _timeout(q, host, port, timeout):
    raise socket.timeout("timed out")


def _fresh_backup(home, age_s=60):
    d = home / "zalohy"
    d.mkdir(exist_ok=True)
    p = d / "hlidac-2026-12-13-0300.db.gz"
    p.write_bytes(gzip.compress(b"x"))
    t = time.time() - age_s
    os.utime(p, (t, t))
    return p


# ---------------------------------------------------------------- DNS

def test_dns_odpoved_je_ok_a_meri_cas(svc):
    clock = iter([10.0, 10.042])
    r = overeni.check_dns(svc.cfg, send=_reply(), clock=lambda: next(clock))
    assert r.level == overeni.OK and "42 ms" in r.detail and "127.0.0.1:53532" in r.detail


def test_dns_pta_se_na_nezaznamenavane_jmeno(svc):
    seen = {}

    def send(q, host, port, timeout):
        seen.update(name=str(q.q.qname), host=host, port=port, timeout=timeout)
        return q.reply().pack()
    overeni.check_dns(svc.cfg, send=send)
    from hlidac.store import CHECK_DOMAIN
    assert seen["name"].rstrip(".") == CHECK_DOMAIN       # žádné upozornění „nová doména“
    assert (seen["host"], seen["port"]) == ("127.0.0.1", 53532)
    assert seen["timeout"] <= overeni.DNS_TIMEOUT_MAX


def test_dns_timeout_je_chyba(svc):
    r = overeni.check_dns(svc.cfg, send=_timeout)
    assert r.level == overeni.CHYBA and "neodpovídá" in r.detail


def test_dns_servfail_a_pomala_odpoved_jsou_pozor(svc):
    assert overeni.check_dns(svc.cfg, send=_reply(RCODE.SERVFAIL)).level == overeni.POZOR
    clock = iter([0.0, 2.5])
    assert overeni.check_dns(svc.cfg, send=_reply(), clock=lambda: next(clock)).level == overeni.POZOR


def test_dns_adresa_vsech_rozhrani_se_pta_loopbacku(tmp_path):
    cfg = SimpleNamespace(dns_listen="0.0.0.0", dns_upstream=["192.168.1.1"])
    assert overeni.dns_target(cfg) == "127.0.0.1"
    assert overeni.dns_target(cfg, running_address="192.168.1.101") == "192.168.1.101"


def test_dns_skutecny_dotaz_na_mistni_server(tmp_path):
    """Bez mocku: malý UDP server na náhodném portu, kontrola pošle dotaz a dostane odpověď."""
    import threading
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]

    def serve():
        data, addr = s.recvfrom(512)
        r = DNSRecord.parse(data).reply()
        r.header.rcode = RCODE.NXDOMAIN
        s.sendto(r.pack(), addr)
    t = threading.Thread(target=serve, daemon=True)
    t.start()
    cfg = SimpleNamespace(dns_listen="127.0.0.1", dns_port=port, dns_upstream=["192.168.1.1"], dns_timeout=1.0)
    try:
        assert overeni.check_dns(cfg).level == overeni.OK
    finally:
        t.join(2)
        s.close()


# ---------------------------------------------------------------- databáze

def test_db_v_poradku(svc):
    assert overeni.check_db_integrity(svc.cfg.db_path).level == overeni.OK
    r = overeni.check_schema(svc.cfg.db_path)
    assert r.level == overeni.OK and str(SCHEMA_VERSION) in r.detail


def test_poskozena_db_je_chyba(tmp_path):
    p = tmp_path / "hlidac.db"
    conn = sqlite3.connect(p)
    conn.execute("PRAGMA page_size=1024")
    conn.execute("CREATE TABLE t(x TEXT)")
    conn.execute("CREATE INDEX ti ON t(x)")
    with conn:
        conn.executemany("INSERT INTO t VALUES(?)", [(str(i) * 50,) for i in range(2000)])
    conn.close()
    data = bytearray(p.read_bytes())
    for off in range(1024 * 3, len(data) - 1024, 1024 * 5):    # rozbít několik stránek uprostřed
        data[off + 10:off + 200] = b"\xa5" * 190
    p.write_bytes(bytes(data))
    assert overeni.check_db_integrity(p).level == overeni.CHYBA


def test_neni_databaze_je_chyba(tmp_path):
    (tmp_path / "hlidac.db").write_bytes(b"tohle neni sqlite" * 100)
    assert overeni.check_db_integrity(tmp_path / "hlidac.db").level == overeni.CHYBA
    assert overeni.check_db_integrity(tmp_path / "chybi.db").level == overeni.CHYBA


def test_nesouhlasna_verze_schematu(svc):
    path = svc.cfg.db_path
    r = overeni.check_schema(path, code_version=SCHEMA_VERSION + 1)       # převod neproběhl
    assert r.level == overeni.CHYBA
    r = overeni.check_schema(path, code_version=SCHEMA_VERSION - 1)       # po návratu na starší verzi
    assert r.level == overeni.POZOR and "návratu" in r.detail


def test_kontrola_db_nic_nezapisuje(svc):
    path = svc.cfg.db_path
    before = (path.stat().st_mtime_ns, path.stat().st_size)
    overeni.check_db_integrity(path)
    overeni.check_schema(path)
    overeni._setting_reader(path)("backup_error")
    assert (path.stat().st_mtime_ns, path.stat().st_size) == before


# ---------------------------------------------------------------- záloha, disk, služba, verze

def test_chybejici_zaloha_je_pozor(svc):
    r = overeni.check_backup(svc.cfg, svc.db.get_setting)
    assert r.level == overeni.POZOR and "žádná" in r.detail


def test_cerstva_a_stara_zaloha(svc):
    p = _fresh_backup(svc.cfg.home)
    assert overeni.check_backup(svc.cfg, svc.db.get_setting).level == overeni.OK
    t = time.time() - 3 * 86400
    os.utime(p, (t, t))
    r = overeni.check_backup(svc.cfg, svc.db.get_setting)
    assert r.level == overeni.POZOR and "stará" in r.detail


def test_selhana_zaloha_nevypise_text_chyby(svc):
    _fresh_backup(svc.cfg.home)
    svc.db.set_setting("backup_error", "chyba s tajnou-cestou " + SECRETS[0])
    r = overeni.check_backup(svc.cfg, svc.db.get_setting)
    assert r.level == overeni.POZOR and SECRETS[0] not in r.detail and "tajnou" not in r.detail


def test_vypnute_zalohy_jsou_pozor(svc):
    svc.cfg.backup_enabled = False
    assert overeni.check_backup(svc.cfg).level == overeni.POZOR


def test_misto_na_disku(tmp_path):
    gb = 1 << 30
    assert overeni.check_disk(tmp_path, usage=lambda _: DU(32 * gb, 10 * gb, 22 * gb)).level == overeni.OK
    assert overeni.check_disk(tmp_path, usage=lambda _: DU(32 * gb, 31 * gb, gb // 2)).level == overeni.POZOR
    assert overeni.check_disk(tmp_path, usage=lambda _: DU(32 * gb, 32 * gb, 50 << 20)).level == overeni.CHYBA


def test_sluzba_systemd():
    assert overeni.check_service(lambda: None) is None                       # bez systemd se vynechá
    assert overeni.check_service(lambda: "active").level == overeni.OK
    assert overeni.check_service(lambda: "activating").level == overeni.POZOR
    assert overeni.check_service(lambda: "failed").level == overeni.CHYBA


def test_service_state_cte_systemctl():
    from hlidac import systemd
    calls = []

    def run(cmd, **kw):
        calls.append(cmd)
        return SimpleNamespace(stdout="inactive\n", returncode=3)
    assert systemd.service_state(run=run) == "inactive"
    assert calls == [["systemctl", "is-active", "hlidac.service"]]       # jen čte, nic nespouští

    def broken(cmd, **kw):
        raise OSError("systemctl chybí")
    assert systemd.service_state(run=broken) is None


def test_verze_a_commit(monkeypatch):
    import hlidac
    monkeypatch.setattr(hlidac, "BUILD_COMMIT", "abc1234")
    r = overeni.check_version()
    assert r.level == overeni.OK and hlidac.__version__ in r.detail
    monkeypatch.setattr(hlidac, "BUILD_COMMIT", "")
    assert overeni.check_version().level == overeni.POZOR


# ---------------------------------------------------------------- web

class _Resp:
    def __init__(self, headers):
        self.headers = headers

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_web_zvenku(svc):
    import urllib.error
    ok = overeni.check_web_http(svc.cfg, opener=lambda url, timeout: _Resp({"X-Hlidac": "1"}))
    assert ok.level == overeni.OK
    other = overeni.check_web_http(svc.cfg, opener=lambda url, timeout: _Resp({}))
    assert other.level == overeni.CHYBA

    def emergency(url, timeout):
        raise urllib.error.HTTPError(url, 503, "x", {"X-Hlidac": "1"}, None)
    r = overeni.check_web_http(svc.cfg, opener=emergency)
    assert r.level == overeni.CHYBA and "nouzovém" in r.detail

    def refused(url, timeout):
        raise ConnectionRefusedError()
    assert overeni.check_web_http(svc.cfg, opener=refused).level == overeni.CHYBA


# ---------------------------------------------------------------- celek a návratový kód

def _all_ok(svc, **kw):
    _fresh_backup(svc.cfg.home)
    kw.setdefault("dns_send", _reply())
    kw.setdefault("web_opener", lambda url, timeout: _Resp({"X-Hlidac": "1"}))
    kw.setdefault("service_state", lambda: "active")
    return kw


def test_navratovy_kod(svc, monkeypatch):
    import hlidac
    monkeypatch.setattr(hlidac, "BUILD_COMMIT", "abc1234")
    monkeypatch.setattr(overeni.shutil, "disk_usage", lambda _: DU(32 << 30, 1 << 30, 20 << 30))
    res = overeni.run_checks(svc.cfg, **_all_ok(svc))
    assert [r.level for r in res] == [overeni.OK] * len(res), [r.line() for r in res]
    assert len(res) == 8 and overeni.exit_code(res) == 0
    res = overeni.run_checks(svc.cfg, **_all_ok(svc, dns_send=_timeout))
    assert overeni.exit_code(res) == 1 and "CHYBA" in overeni.summary(res)
    res = overeni.run_checks(svc.cfg, **_all_ok(svc, service_state=lambda: "activating"))
    assert overeni.exit_code(res) == 0 and "POZOR" in overeni.summary(res)


def test_kontrola_ktera_spadne_neshodi_ostatni(svc, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("tajne " + SECRETS[2])
    monkeypatch.setattr(overeni, "check_disk", boom)
    res = overeni.run_checks(svc.cfg, **_all_ok(svc))
    disk = [r for r in res if r.name == "Místo na disku"][0]
    assert disk.level == overeni.CHYBA and SECRETS[2] not in disk.detail
    assert len(res) == 8


def _plant_secrets(svc):
    svc.db.set_setting("lte_password", SECRETS[0])
    svc.db.set_setting("telegram_token", SECRETS[1])
    svc.db.set_setting("update_github_token", SECRETS[2])
    svc.db.set_setting("ntfy_token", SECRETS[3])
    svc.db.set_setting("backup_error", "selhalo " + SECRETS[0])


def test_prikaz_overit_bez_tajemstvi(svc, monkeypatch, capsys):
    _plant_secrets(svc)
    real = overeni.check_dns
    monkeypatch.setattr(overeni, "check_dns", lambda cfg, addr=None, send=None: real(cfg, addr, send=_reply()))
    from hlidac import systemd
    monkeypatch.setattr(systemd, "service_state", lambda: None)
    from hlidac.__main__ import main
    code = main(["overit", "--home", str(svc.cfg.home)])
    out = capsys.readouterr().out
    assert code == 1                                # web na testovacím portu neběží -> CHYBA
    assert "Webové rozhraní" in out and "Databáze" in out and "Výsledek:" in out
    for line in out.strip().splitlines()[:-1]:
        assert line.split()[0] in ("OK", "POZOR", "CHYBA"), line
    all_settings = {k: v for k, v in sqlite3.connect(svc.cfg.db_path).execute("SELECT key, value FROM settings")}
    for s in list(SECRETS) + [v for k, v in all_settings.items() if k in ("session_secret", "gui_password")]:
        if s:
            assert s not in out


def test_stranka_overit(svc, monkeypatch):
    _plant_secrets(svc)
    from fastapi.testclient import TestClient
    from hlidac import systemd
    from hlidac.web.app import create_app
    monkeypatch.setattr(systemd, "service_state", lambda: None)
    real = overeni.check_dns
    monkeypatch.setattr(overeni, "check_dns", lambda cfg, addr=None, send=None: real(cfg, addr, send=_reply()))
    c = TestClient(create_app(svc))
    assert c.get("/overit", follow_redirects=False).status_code in (302, 303)      # jen přihlášený
    c.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    r = c.get("/overit")
    assert r.status_code == 200
    assert "Kontrola po aktualizaci" in r.text and "dotaz zpracoval" in r.text and "DNS server" in r.text
    for s in SECRETS + ("tajneheslo",):
        assert s not in r.text
    assert 'href="/overit"' in c.get("/aktualizace").text        # od 1.24.0 stránka Aktualizace
