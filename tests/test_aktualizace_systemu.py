"""Čekající aktualizace systému (oscheck.py, os-check.sh, posudek poradce 12. 12. 2026)."""
import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from hlidac import health, oscheck, sysinfo

ROOT = Path(__file__).resolve().parent.parent

SIM = """NOTE: This is only a simulation!
Reading package lists...
Inst libssl3t64 [3.5.1-1] (3.5.1-1+deb13u1 Debian-Security:13/stable-security [arm64])
Inst openssh-server [1:10.0p1-7] (1:10.0p1-7+deb13u1 Debian-Security:13/stable-security [arm64]) []
Inst linux-image-6.12.47+rpt-rpi-v8 (1:6.12.47-1+rpt1 Raspberry Pi Foundation:stable [arm64])
Inst rpi-eeprom [28.2-1] (28.3-1 Raspberry Pi Foundation:stable [arm64])
Inst tzdata [2025b-4] (2025b-4+deb13u1 Debian:13.2/stable [all])
Conf libssl3t64 (3.5.1-1+deb13u1 Debian-Security:13/stable-security [arm64])
"""


def test_parse_simulace_pocty():
    r = oscheck.parse_simulation(SIM)
    assert r["total"] == 5 and r["security"] == 2 and r["kernel"] == 2
    names = [p["name"] for p in r["packages"]]
    assert names[0] == "libssl3t64" and "tzdata" in names
    nove = next(p for p in r["packages"] if p["name"].startswith("linux-image"))
    assert nove["old"] == "" and nove["kernel"] and not nove["security"]
    assert oscheck.parse_simulation("") == {"total": 0, "security": 0, "kernel": 0, "packages": []}


def test_restart_jen_pro_novejsi_jadro_stejne_varianty(tmp_path):
    mods = tmp_path / "modules"
    for n in ("6.12.34+rpt-rpi-v8", "6.12.47+rpt-rpi-2712"):
        (mods / n).mkdir(parents=True)
    flag = tmp_path / "reboot-required"
    # novější je jen varianta pro Pi 5 -> na 3B+ restart není potřeba
    assert not oscheck.reboot_needed("6.12.34+rpt-rpi-v8", mods, flag)
    (mods / "6.12.47+rpt-rpi-v8").mkdir()
    assert oscheck.reboot_needed("6.12.34+rpt-rpi-v8", mods, flag)
    assert not oscheck.reboot_needed("6.12.47+rpt-rpi-v8", mods, flag)
    flag.write_text("*** System restart required ***")
    assert oscheck.reboot_needed("6.12.47+rpt-rpi-v8", mods, flag)
    assert not oscheck.reboot_needed("nesmysl", tmp_path / "chybi", tmp_path / "chybi2")


def test_zapis_a_cteni_souboru(tmp_path):
    path = tmp_path / "os.json"
    st = oscheck.build_state(SIM, "6.12.34+rpt-rpi-v8", ok=True, now=1_000_000,
                             modules=tmp_path / "chybi", flag=tmp_path / "chybi")
    oscheck.write_state(st, path)
    r = oscheck.read_state(path, now=1_000_000 + 3600)
    assert r["security"] == 2 and r["ok"] and not r["stale"] and not r["reboot"]
    assert oscheck.read_state(path, now=1_000_000 + 4 * 86400)["stale"]
    assert not (tmp_path / "os.json.tmp").exists()


def test_po_restartu_do_noveho_jadra_uz_necheka(tmp_path, monkeypatch):
    path = tmp_path / "os.json"
    oscheck.write_state({"ts": 100, "ok": True, "reboot": True, "running_kernel": "6.12.34+rpt-rpi-v8"}, path)
    monkeypatch.setattr(oscheck, "_running_kernel", lambda: "6.12.34+rpt-rpi-v8")
    assert oscheck.read_state(path, now=200)["reboot"] is True
    monkeypatch.setattr(oscheck, "_running_kernel", lambda: "6.12.47+rpt-rpi-v8")
    assert oscheck.read_state(path, now=200)["reboot"] is False


def test_cteni_chybejiciho_a_poskozeneho_nespadne(tmp_path):
    assert oscheck.read_state(tmp_path / "chybi.json") is None      # Windows, kontrola ještě neproběhla
    bad = tmp_path / "os.json"
    bad.write_text("{nedopsan")
    assert oscheck.read_state(bad) is None
    bad.write_text(json.dumps([1, 2]))
    assert oscheck.read_state(bad) is None
    bad.write_text(json.dumps({"ts": 5, "security": "x"}))
    assert oscheck.read_state(bad, now=10)["security"] == 0


def test_main_zapise_i_selhani(tmp_path, monkeypatch):
    path = tmp_path / "os.json"
    assert oscheck.main(["--write", str(path), "--failed", "apt-get update selhal"]) == 0
    st = json.loads(path.read_text())
    assert st["ok"] is False and "selhal" in st["error"]
    assert oscheck.main([]) == 2


def test_problemy_na_strance_stav():
    assert oscheck.issues(None) == []
    st = {"ok": True, "security": 3, "reboot": True, "stale": False}
    out = oscheck.issues(st)
    assert any("restart" in i for i in out) and any("(3)" in i for i in out)
    assert any("neproběhla" in i for i in oscheck.issues({"ok": True, "stale": True}))
    assert any("selhala" in i for i in oscheck.issues({"ok": False, "stale": False, "error": "x"}))
    assert oscheck.issues({"ok": True, "security": 0, "total": 40, "reboot": False, "stale": False}) == []
    info = {"os": st, "backups": {"downloaded": int(time.time())}}
    assert any("bezpečnostní" in i for i in sysinfo.issues(info, time.time()))


@pytest.fixture()
def svc(tmp_path):
    (tmp_path / "hlidac.toml").write_text('[dns]\nport=53532\n', encoding="utf-8")
    from hlidac.__main__ import Services
    sysinfo.clear_cache()
    return Services(str(tmp_path))


def _alerts(svc):
    with svc.db.session() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM alerts WHERE type='health' ORDER BY id")]


def test_upozorneni_bezpecnostni_tydne_restart_jednou(svc):
    h = health.HealthMonitor(svc.db, object())
    st = {"ok": True, "stale": False, "security": 2, "total": 7, "reboot": True,
          "running_kernel": "6.12.34+rpt-rpi-v8"}
    h.check_os(1_000_000, st)
    a = _alerts(svc)
    assert len(a) == 2 and all(x["severity"] == "warn" for x in a)
    assert any("restart" in x["title"] for x in a) and any("(2)" in x["title"] for x in a)
    h.check_os(1_000_000 + 86400, st)                    # druhý den nic nového
    assert len(_alerts(svc)) == 2
    h.check_os(1_000_000 + 8 * 86400, st)                # po týdnu jen připomenutí bezpečnostních
    assert len(_alerts(svc)) == 3
    # nainstalováno a restartováno -> ticho; nové bezpečnostní hned znovu
    h.check_os(1_000_000 + 9 * 86400, dict(st, security=0, reboot=False))
    h.check_os(1_000_000 + 9 * 86400 + 60, dict(st, security=1, reboot=False))
    assert len(_alerts(svc)) == 4


def test_bez_udaju_zastarale_nebo_selhani_nic_neposle(svc):
    h = health.HealthMonitor(svc.db, object())
    for st in ({"ok": True, "stale": True, "security": 5, "reboot": True},
               {"ok": False, "stale": False, "security": 5}):
        h.check_os(1_000_000, st)
    assert _alerts(svc) == []


def test_stranka_stav_ukaze_aktualizace(svc, monkeypatch):
    st = {"ts": int(time.time()), "ok": True, "error": "", "running_kernel": "6.12.34+rpt-rpi-v8",
          "reboot": False, "stale": False, **oscheck.parse_simulation(SIM)}
    monkeypatch.setattr(oscheck, "read_state", lambda *a, **k: st)
    from hlidac.web.app import create_app
    c = TestClient(create_app(svc))
    c.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    r = c.get("/stav")
    assert r.status_code == 200 and "Aktualizace systému" in r.text
    assert "openssh-server" in r.text and "full-upgrade" in r.text
    monkeypatch.setattr(oscheck, "read_state", lambda *a, **k: None)
    sysinfo.clear_cache()
    assert "Zatím bez údajů" in c.get("/stav").text


def test_skript_a_instalace():
    script = (ROOT / "scripts" / "linux" / "os-check.sh").read_text(encoding="utf-8")
    assert "-s -q dist-upgrade" in script and "/run/hlidac-install.lock" in script
    # nic neinstaluje a nerestartuje (kontrolují se příkazy, ne komentáře)
    code = "\n".join(line for line in script.splitlines() if not line.lstrip().startswith("#"))
    for bad in ("apt-get install", "apt install", " -y", "reboot", "shutdown", "unattended"):
        assert bad not in code
    # zámek instalace se jen vyzkouší a pustí dřív, než začne apt; stará verze bez oscheck = nic
    assert code.index("exec 9>&-") < code.index("apt-get \"${APT_OPTS")
    assert code.index("import hlidac.oscheck") < code.index("flock -n 9") and "--error-on=any" in code
    inst = (ROOT / "scripts" / "linux" / "install.sh").read_text(encoding="utf-8")
    assert "hlidac-os-check.timer" in inst and '"$APP_DIR/os-check.sh"' in inst
    assert "IOSchedulingClass=idle" in inst and "OOMScoreAdjust=500" in inst
    assert "DPkg::Lock::Timeout" in inst
    un = (ROOT / "scripts" / "linux" / "uninstall.sh").read_text(encoding="utf-8")
    assert "hlidac-os-check.timer" in un and "hlidac-os-check.service" in un


def test_instalace_nepadne_na_zmizelem_souboru_sqlite():
    # 12. 12. 2026: find vypsal hlidac.db-shm, běžící Hlídač ho smazal a chmod ukončil celou aktualizaci
    inst = (ROOT / "scripts" / "linux" / "install.sh").read_text(encoding="utf-8")
    lines = inst.splitlines()
    i = next(n for n, ln in enumerate(lines) if "-exec chmod 0600" in ln)
    assert lines[i].rstrip().endswith("\\") and lines[i + 1].strip().startswith("|| warn ")
