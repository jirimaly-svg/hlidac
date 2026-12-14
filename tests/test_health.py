"""Hlídač hlídá sám sebe: mezery v běhu, nefunkční DNS senzor, volání hlídací služby."""
import json

import pytest

from hlidac import health, notify
from hlidac.__main__ import Services


class FakeDNS:
    def __init__(self):
        self.running = True
        self.error = None


@pytest.fixture
def svc(tmp_path):
    return Services(str(tmp_path))


def alerts(svc):
    with svc.db.session() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM alerts WHERE type='health' ORDER BY id")]


def test_startup_gap_crash_vs_clean(svc, monkeypatch):
    db = svc.db
    monkeypatch.setattr(health, "boot_time", lambda *a, **k: None)  # fiktivní časy: skutečný start systému neřešit
    assert health.check_startup_gap(db, 1_000_000) is None          # první start
    db.set_setting("alive_ts", str(1_000_000))
    assert health.check_startup_gap(db, 1_000_000 + 300) is None    # krátká mezera (restart)
    db.set_setting("alive_ts", str(1_000_000))
    assert health.check_startup_gap(db, 1_000_000 + 3 * 3600) == 3 * 3600
    a = alerts(svc)[-1]
    assert a["severity"] == "warn" and "3 h" in a["title"] and "spadl" in a["detail"]
    db.set_setting("alive_ts", str(2_000_000))
    db.set_setting("clean_stop", "1")
    health.check_startup_gap(db, 2_000_000 + 7200)
    assert alerts(svc)[-1]["severity"] == "info"


def test_services_stop_marks_clean(svc):
    svc.health.stop(clean=True)
    assert svc.db.get_setting("clean_stop") == "1"


def test_dns_down_alert_once_and_recovery(svc):
    dns = FakeDNS()
    h = health.HealthMonitor(svc.db, dns)
    dns.running, dns.error = False, "port 53 obsazený"
    h.tick(1000)
    h.tick(1000 + 200)
    assert not alerts(svc)
    h.tick(1000 + 400)
    h.tick(1000 + 460)
    a = alerts(svc)
    assert len(a) == 1 and a[0]["severity"] == "high" and "port 53" in a[0]["detail"]
    dns.running = True
    h.tick(1000 + 520)
    assert "znovu běží" in alerts(svc)[-1]["title"]


def test_ping_only_when_healthy_and_fail_for_healthchecks(svc, monkeypatch):
    calls = []

    class Resp:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self, n=-1): return b"OK"
    monkeypatch.setattr(health.urllib.request, "urlopen", lambda req, timeout: calls.append(req.full_url) or Resp())
    dns = FakeDNS()
    h = health.HealthMonitor(svc.db, dns)
    svc.db.set_setting("health_ping_url", "https://hc-ping.com/abc")
    h.tick(10_000)
    h.tick(10_060)                                   # do 5 minut znovu nevolá
    assert calls == ["https://hc-ping.com/abc"] and h.last_ping_ok
    dns.running = False
    h.tick(10_400)
    assert calls[-1] == "https://hc-ping.com/abc/fail"
    svc.db.set_setting("health_ping_url", "https://kuma.local/api/push/x")
    h.tick(11_000)
    assert calls[-1].endswith("/fail")               # jiná služba: při problému se nevolá vůbec


def test_health_alert_is_sent_and_formatted(svc):
    st = notify.load_settings(svc.db)
    assert notify.wanted({"type": "health", "severity": "warn"}, st)
    svc.db.set_setting("notify_health", "0")
    st = notify.load_settings(svc.db)
    assert not notify.wanted({"type": "health", "severity": "warn"}, st)
    assert notify.wanted({"type": "health", "severity": "high"}, st)
    a = {"type": "health", "ts": 1_000_000, "title": "Hlídač neběžel 3 h", "device": None,
         "detail": json.dumps({"od": "1.1. 10:00", "do": "1.1. 13:00", "příčina": "pád"}, ensure_ascii=False)}
    title, body = notify.format_alert(a, st)
    assert title == "Hlídač: Stav Hlídače" and "Od: 1.1. 10:00" in body and "Příčina: pád" in body


def test_settings_save_ping_url(svc):
    from fastapi.testclient import TestClient
    from hlidac.web import app as webapp
    c = TestClient(webapp.create_app(svc))
    c.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    c.post("/settings/notify", data={"health_url": "https://hc-ping.com/abc", "health": "1", "gui_password": "tajneheslo"})
    assert svc.db.get_setting("health_ping_url") == "https://hc-ping.com/abc"
    assert "hc-ping.com" in c.get("/settings").text
    c.post("/settings/notify", data={"health_url": "javascript:alert(1)", "gui_password": "tajneheslo"})
    assert svc.db.get_setting("health_ping_url") == "https://hc-ping.com/abc"


# ------------------------------------------------------------------ zaseknuté DNS a hlídací pes systemd
import os
import socket
import types

from hlidac import systemd


class ProbeDNS:
    """DNS 'běží' (vlákna žijí) na skutečném UDP portu, který buď odpovídá, nebo mlčí (zaseknutý)."""
    def __init__(self, answer: bool):
        self.running, self.error = True, None
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("127.0.0.1", 0))
        self.address = "127.0.0.1"
        self.cfg = types.SimpleNamespace(dns_port=self.sock.getsockname()[1], dns_timeout=0.2)
        self.resolver = types.SimpleNamespace(upstreams=[("192.168.1.1", 53)])
        self.server = None
        if answer:
            from dnslib import RCODE
            from dnslib.server import BaseResolver, DNSServer
            self.sock.close()

            class Fail(BaseResolver):                      # i SERVFAIL (výpadek LTE) = DNS žije
                def resolve(self, request, handler):
                    r = request.reply()
                    r.header.rcode = RCODE.SERVFAIL
                    return r
            self.server = DNSServer(Fail(), address="127.0.0.1", port=self.cfg.dns_port)
            self.server.start_thread()

    def close(self):
        if self.server:
            self.server.stop()
        else:
            self.sock.close()


class Hodiny:
    """Monotónní hodiny pro hlídacího psa (time.monotonic) - posouvají se ručně."""
    def __init__(self, monkeypatch):
        self.t = 50_000.0
        monkeypatch.setattr(health.time, "monotonic", lambda: self.t)


def test_skutecny_dotaz_servfail_je_v_poradku(svc, monkeypatch):
    hod = Hodiny(monkeypatch)
    dns = ProbeDNS(answer=True)
    try:
        h = health.HealthMonitor(svc.db, dns)
        assert h.probe_dns()
        for k in range(5):
            hod.t += 60
            h.tick(1000 + 60 * k)
        assert h.watchdog_ok() and not alerts(svc)
    finally:
        dns.close()


def test_zaseknute_dns_upozorni_jednou_za_hodinu_a_zastavi_hlidaciho_psa(svc, monkeypatch):
    hod = Hodiny(monkeypatch)
    dns = ProbeDNS(answer=False)
    try:
        h = health.HealthMonitor(svc.db, dns)
        for k, t in enumerate((1060, 1120)):
            hod.t += 60
            h.tick(t)
        assert not alerts(svc) and h.watchdog_ok()                   # 1–2 chybějící odpovědi = nic
        hod.t += 60
        h.tick(1180)
        a = alerts(svc)
        assert len(a) == 1 and a[0]["severity"] == "high" and "DNS neodpovídá" in a[0]["title"]
        hod.t += health.WATCHDOG_STALE
        assert not h.watchdog_ok()                                   # -> systemd restart
        # „restart“: nová instance nad stejnou DB - do hodiny žádné další upozornění
        h2 = health.HealthMonitor(svc.db, dns)
        for t in (1600, 1660, 1720, 1780):
            h2.tick(t)
        assert len(alerts(svc)) == 1
        for t in (1180 + 3600, 1240 + 3600, 1300 + 3600):
            h2.tick(t)
        assert len(alerts(svc)) == 2
    finally:
        dns.close()
    ok = ProbeDNS(answer=True)                                       # obnovení -> info
    try:
        h3 = health.HealthMonitor(svc.db, ok)
        h3.tick(9000)
        assert alerts(svc)[-1]["title"] == "DNS zase odpovídá"
        h3.tick(9060)
        assert len(alerts(svc)) == 3
    finally:
        ok.close()


def test_skok_hodin_nebo_uspani_nevyvola_restart(svc, monkeypatch):
    hod = Hodiny(monkeypatch)
    h = health.HealthMonitor(svc.db, FakeDNS())
    h.tick(1000)
    monkeypatch.setattr(health.time, "time", lambda: 1000 + 10 * 3600)   # NTP skok / probuzení
    hod.t += 30
    assert h.watchdog_ok()


def test_vsechny_adresy_se_kontroluji_pres_loopback(svc):
    dns = ProbeDNS(answer=True)
    try:
        dns.address = "0.0.0.0"                                      # Windows: listen = "0.0.0.0"
        assert health.HealthMonitor(svc.db, dns).probe_dns()
    finally:
        dns.close()


def test_dns_cekajici_na_sit_restart_nevyvola(svc, monkeypatch):
    hod = Hodiny(monkeypatch)
    dns = FakeDNS()
    dns.running = False
    h = health.HealthMonitor(svc.db, dns)
    h.tick(1000)
    hod.t += 600
    h.tick(1600)
    assert h.watchdog_ok()                                           # restart by nepomohl


def test_chyba_databaze_nevypada_jako_zaseknute_dns(svc, monkeypatch):
    h = health.HealthMonitor(svc.db, FakeDNS())
    monkeypatch.setattr(svc.db, "set_setting", lambda *a: (_ for _ in ()).throw(OSError("disk plný")))
    with pytest.raises(OSError):
        h.tick(5000)
    assert h.last_good == 5000                                       # DNS zkontrolováno dřív než DB


def test_hlidaci_pes_se_zapina_sam_a_jen_s_promennou(tmp_path):
    path = str(tmp_path / "notify.sock")
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    srv.bind(path)
    srv.settimeout(2)
    try:
        assert not systemd.Watchdog({"NOTIFY_SOCKET": path}).enabled         # bez HLIDAC_WATCHDOG nic
        assert not systemd.Watchdog({"HLIDAC_WATCHDOG": "120"}).enabled      # bez systemd nic
        assert not systemd.Watchdog({"NOTIFY_SOCKET": path, "HLIDAC_WATCHDOG": "5"}).enabled
        wd = systemd.Watchdog({"NOTIFY_SOCKET": path, "HLIDAC_WATCHDOG": "120"})
        assert wd.start(lambda: True)
        assert srv.recv(64) == b"WATCHDOG_USEC=120000000"                    # zapne si ho sám
        assert srv.recv(64) == b"WATCHDOG=1"                                 # a hned první zpráva
        wd.gate = lambda: False
        assert not wd.beat() and wd.sent == 1                                # zaseknuté = nic neposlat
        wd.gate = lambda: 1 / 0
        assert not wd.beat()                                                 # chyba kontroly = taky nic
        wd.stop()
    finally:
        srv.close()


def test_promenne_systemd_nededi_podprocesy(monkeypatch):
    monkeypatch.setenv("NOTIFY_SOCKET", "/run/x")
    monkeypatch.setenv("HLIDAC_WATCHDOG", "120")
    systemd.forget_env()
    assert "NOTIFY_SOCKET" not in os.environ and "HLIDAC_WATCHDOG" not in os.environ


def test_sluzba_hlidaciho_psa_nezapina_v_unite():
    """WatchdogSec v unitě by po návratu na starší verzi (hlidac-guard.sh) vedl k restartům dokola."""
    from pathlib import Path
    inst = (Path(__file__).resolve().parents[1] / "scripts/linux/install.sh").read_text(encoding="utf-8")
    assert "WatchdogSec=" not in inst.replace("Záměrně ne WatchdogSec", "")
    assert "Environment=HLIDAC_WATCHDOG=120" in inst and "NotifyAccess=main" in inst and "LimitCORE=0" in inst


# ------------------------------------------------------------------ napájení a teplota Raspberry Pi

UV_NOW = {"undervoltage_now": True, "undervoltage_past": True}
UV_PAST = {"undervoltage_now": False, "undervoltage_past": True}
OK_PI = {"undervoltage_now": False, "undervoltage_past": False}


def test_undervoltage_alert_once_per_boot(svc):
    h = health.HealthMonitor(svc.db, FakeDNS())
    h.check_power(1000, power=UV_NOW, temp=50.0, boot="b1")
    h.check_power(1300, power=UV_NOW, temp=50.0, boot="b1")       # stejný běh: znovu ne
    a = alerts(svc)
    assert len(a) == 1 and a[0]["severity"] == "high" and "podpětí" in a[0]["title"]
    h.check_power(2000, power=UV_PAST, temp=50.0, boot="b2")      # po restartu znovu
    a = alerts(svc)
    assert len(a) == 2 and a[1]["severity"] == "warn"
    assert notify.wanted(a[0], notify.load_settings(svc.db))      # jde do mobilu


def test_power_ok_and_not_a_pi_send_nothing(svc):
    h = health.HealthMonitor(svc.db, FakeDNS())
    h.check_power(1000, power=OK_PI, temp=60.0, boot="b1")
    h.check_power(1000, power={}, temp=95.0, boot="b1")           # PC/Windows: bez firmwaru Pi
    assert not alerts(svc)


def test_overheat_alert_with_cooldown(svc):
    h = health.HealthMonitor(svc.db, FakeDNS())
    h.check_power(10_000, power=OK_PI, temp=82.5, boot="b1")
    h.check_power(10_000 + 3600, power=OK_PI, temp=83.0, boot="b1")
    assert len(alerts(svc)) == 1 and "82.5" in alerts(svc)[0]["title"]
    h.check_power(10_000 + 7 * 3600, power=OK_PI, temp=81.0, boot="b1")
    assert len(alerts(svc)) == 2


def test_tick_power_check_failure_does_not_break_tick(svc, monkeypatch):
    h = health.HealthMonitor(svc.db, FakeDNS())
    monkeypatch.setattr(health.sysinfo, "throttled", lambda: (_ for _ in ()).throw(RuntimeError("x")))
    h.tick(5000)                                                  # nesmí spadnout
    assert svc.db.get_setting("alive_ts") == "5000"
