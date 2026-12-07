"""P1 z auditu (posudek poradce 7. 12. 2026): odolnost Raspberry Pi jako jediného DNS domácnosti."""
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
LINUX = ROOT / "scripts" / "linux"
RELEASES_SH = LINUX / "releases.sh"
INSTALL = (LINUX / "install.sh").read_text(encoding="utf-8")
UNINSTALL = (LINUX / "uninstall.sh").read_text(encoding="utf-8")

bash_only = pytest.mark.skipif(os.name != "posix" or not shutil.which("bash"), reason="skripty pro Linux")


def _dropin(tmp_path, model="Raspberry Pi 3 Model B Plus Rev 1.3\0", dev=True, sysconf=""):
    (tmp_path / "model").write_text(model)
    if dev:
        (tmp_path / "watchdog").write_text("")
    (tmp_path / "system.conf").write_text(sysconf)
    target = tmp_path / "system.conf.d" / "hlidac-watchdog.conf"
    r = subprocess.run(["bash", "-c", f'set -u; . "{RELEASES_SH}"; hw_watchdog_dropin '
                        f'"{target}" "{tmp_path}/model" "{tmp_path}/watchdog" "{tmp_path}/system.conf"'],
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip(), target


@bash_only
def test_watchdog_zapnuty_na_raspberry_pi(tmp_path):
    out, target = _dropin(tmp_path)
    assert out == "zapsano"
    assert "RuntimeWatchdogSec=15" in target.read_text()
    assert "RebootWatchdogSec" not in target.read_text()
    mtime = target.stat().st_mtime_ns
    out, _ = _dropin(tmp_path)
    assert out == "stejne" and target.stat().st_mtime_ns == mtime     # opakovaná instalace nepřepisuje


@bash_only
def test_watchdog_ne_na_pc(tmp_path):
    out, target = _dropin(tmp_path, model="")                          # PC nemá device-tree model
    assert out == "ne" and not target.exists()


@bash_only
def test_watchdog_ne_bez_zarizeni(tmp_path):
    out, target = _dropin(tmp_path, dev=False)
    assert out == "ne" and not target.exists()


@bash_only
def test_watchdog_nerusi_cizi_nastaveni(tmp_path):
    out, target = _dropin(tmp_path, sysconf="[Manager]\nRuntimeWatchdogSec=10\n")
    assert out == "jinde" and not target.exists()
    other = tmp_path / "system.conf.d" / "jiny.conf"
    other.parent.mkdir()
    other.write_text("[Manager]\nRuntimeWatchdogSec=30\n")
    out, target = _dropin(tmp_path)
    assert out == "jinde" and not target.exists()


def test_instalace_bez_daemon_reexec_a_time_sync():
    assert "daemon-reexec" not in INSTALL            # aktualizace běží na živém DNS
    assert "time-sync.target" not in INSTALL         # NTP potřebuje DNS -> kruh, DNS by nenaběhlo
    assert "is-enabled --quiet watchdog" in INSTALL  # /dev/watchdog smí mít otevřený jen jeden proces


def test_oom_chrani_dns_pred_aktualizaci():
    main_unit = INSTALL.split('cat > "$UNIT_FILE" <<UNIT')[1].split("\nUNIT\n")[0]
    update_unit = INSTALL.split('cat > "$UPDATE_UNIT" <<UNIT')[1].split("\nUNIT\n")[0]
    assert "OOMScoreAdjust=-500" in main_unit
    assert "OOMScoreAdjust=500" in update_unit and "Nice=10" in update_unit


def test_vlastni_dns_pres_networkmanager_jen_s_routerem():
    nm = INSTALL.split('systemctl is-active --quiet NetworkManager; then')[1].split("\nelse\n")[0]
    assert "servers=$UPSTREAM" in nm and "[global-dns-domain-*]" in nm
    assert "systemctl reload NetworkManager" in nm and "restart NetworkManager" not in nm
    # větev NM je až za kontrolou, že je brána sítě potvrzená
    assert INSTALL.index('if [ -z "$GATEWAY" ]; then') < INSTALL.index("NetworkManager; then")


def test_odinstalace_maze_dropiny():
    for name in ("NM_DROPIN=/etc/NetworkManager/conf.d/hlidac-dns.conf",
                 "WATCHDOG_DROPIN=/etc/systemd/system.conf.d/hlidac-watchdog.conf"):
        assert name in UNINSTALL and name in INSTALL
    assert 'rm -f "$NM_DROPIN"' in UNINSTALL and 'rm -f "$WATCHDOG_DROPIN"' in UNINSTALL


def test_navod_obsahuje_zkousku_restartu_a_nouzovy_postup():
    text = (ROOT / "docs" / "PRECHOD_NA_RASPBERRY.md").read_text(encoding="utf-8")
    assert text.index("Zkouška restartu") < text.index("### 9. Přepnout celou síť")
    assert "RuntimeWatchdogUSec" in text and "healthchecks.io – povinné" in text
    assert "## G. Když Raspberry Pi selže" in text and "Heslo k routeru na papír nepište" in text
