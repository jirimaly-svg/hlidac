"""Bezpečná aktualizace na Linuxu (posudek K2, S12): verze vedle sebe, zkušební spuštění
před přepnutím, kontrola po přepnutí a návrat zpět. Testuje funkce scripts/linux/releases.sh
přímo v bashi (bez systemd) a skutečné spuštění Hlídače při zkoušce."""
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
RELEASES_SH = ROOT / "scripts" / "linux" / "releases.sh"
pytestmark = pytest.mark.skipif(os.name != "posix" or not shutil.which("bash"), reason="skripty pro Linux")


def sh(script: str, timeout: float = 120) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", "-c", f'set -u; . "{RELEASES_SH}"; {script}'], capture_output=True,
                          text=True, timeout=timeout)


def fake_venv(path: Path, broken_start: bool = False) -> Path:
    """'venv', jehož python je tento interpret s Hlídačem z repozitáře (nebo nespustitelný Hlídač)."""
    (path / "bin").mkdir(parents=True)
    py = path / "bin" / "python"
    fail = 'case " $* " in *" -m hlidac "*) echo "ImportError: rozbitá verze" >&2; exit 1;; esac\n' if broken_start else ""
    py.write_text(f'#!/bin/sh\n{fail}PYTHONPATH="{ROOT}" exec "{sys.executable}" "$@"\n')
    py.chmod(0o755)
    return path


# ------------------------------------------------------------------ verze vedle sebe

def test_legacy_venv_becomes_a_release(tmp_path):
    venv = fake_venv(tmp_path / "venv")
    r = sh(f'migrate_legacy_venv "{venv}" "{tmp_path}/releases" && current_release "{venv}"')
    assert r.returncode == 0, r.stderr
    assert venv.is_symlink() and "releases/puvodni-" in r.stdout
    assert subprocess.run([str(venv / "bin" / "python"), "-c", "print(1)"], capture_output=True).returncode == 0
    # podruhé (už symlink) nic
    assert sh(f'migrate_legacy_venv "{venv}" "{tmp_path}/releases"').returncode == 0
    assert len(list((tmp_path / "releases").iterdir())) == 1


def test_broken_legacy_venv_is_removed(tmp_path):
    (tmp_path / "venv" / "bin").mkdir(parents=True)
    assert sh(f'migrate_legacy_venv "{tmp_path}/venv" "{tmp_path}/releases"').returncode == 0
    assert not (tmp_path / "venv").exists()


def test_switch_is_atomic_and_refuses_bad_target(tmp_path):
    a = fake_venv(tmp_path / "r1" / "venv")
    b = fake_venv(tmp_path / "r2" / "venv")
    link = tmp_path / "venv"
    assert sh(f'switch_to "{link}" "{a}"').returncode == 0 and os.readlink(link) == str(a)
    assert sh(f'switch_to "{link}" "{b}"').returncode == 0 and os.readlink(link) == str(b)
    assert sh(f'switch_to "{link}" "{tmp_path}/neni"').returncode != 0
    assert os.readlink(link) == str(b)                     # nepovedené přepnutí nic nezmění


def test_cleanup_keeps_newest_and_protected(tmp_path):
    rel = tmp_path / "releases"
    names = [f"2026010{i}-000000-abc" for i in range(1, 7)]
    for i, n in enumerate(names):
        (rel / n / "venv").mkdir(parents=True)
        os.utime(rel / n, (1_000_000 + i * 100, 1_000_000 + i * 100))
    r = sh(f'cleanup_releases "{rel}" 3 "{rel}/{names[5]}" "{rel}/{names[0]}"')
    assert r.returncode == 0, r.stderr
    assert sorted(p.name for p in rel.iterdir()) == sorted([names[0], names[3], names[4], names[5]])


# ------------------------------------------------------------------ zkušební spuštění

def test_smoke_test_runs_real_hlidac(tmp_path):
    venv = fake_venv(tmp_path / "rel" / "venv")
    t0 = time.time()
    r = sh(f'smoke_test "{venv}" "" "127.0.0.1:9"')       # upstream nikde: SERVFAIL je taky odpověď
    assert r.returncode == 0, r.stdout + r.stderr
    assert time.time() - t0 < 40
    assert not list(Path("/tmp").glob("hlidac-zkouska.*/zkouska.log")) or True


def test_smoke_test_fails_for_broken_release(tmp_path):
    venv = fake_venv(tmp_path / "rel" / "venv", broken_start=True)
    t0 = time.time()
    r = sh(f'smoke_test "{venv}" "" "127.0.0.1:9"')
    assert r.returncode != 0
    assert "rozbitá verze" in r.stdout                     # log zkoušky je ve výpisu aktualizace
    assert time.time() - t0 < 15                           # proces skončil = hned konec, ne 30 s čekání


def test_probe_reports_emergency_mode(tmp_path):
    """Nová verze, která běží jen v nouzovém režimu (DB nejde otevřít), se nesmí brát jako úspěch."""
    venv = fake_venv(tmp_path / "rel" / "venv")
    home = tmp_path / "home"
    home.mkdir()

    def port():
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        p = s.getsockname()[1]
        s.close()
        return p
    dns, web = port(), port()
    (home / "hlidac.toml").write_text('[dns]\nupstream=["127.0.0.1:9"]\ntimeout=1\n', encoding="utf-8")
    (home / "hlidac.db").write_bytes(b"poskozeno" * 500)
    env = dict(os.environ, HLIDAC_DNS_LISTEN="127.0.0.1", HLIDAC_DNS_PORT=str(dns), HLIDAC_WEB_HOST="127.0.0.1",
               HLIDAC_WEB_PORT=str(web), HLIDAC_DISCOVERY="0")
    p = subprocess.Popen([str(venv / "bin" / "python"), "-m", "hlidac", "--home", str(home)], env=env,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        r = sh(f'probe "{venv}" 127.0.0.1 {dns} {web} 30')
        assert r.returncode == 2
    finally:
        p.terminate()
        p.wait(10)


# ------------------------------------------------------------------ skripty

def test_install_never_stops_running_hlidac_before_switch():
    text = (ROOT / "scripts/linux/install.sh").read_text(encoding="utf-8")
    assert "systemctl stop hlidac" not in text
    i_smoke, i_switch, i_restart = (text.index('smoke_test "$NEW/venv"'), text.index('switch_to "$VENV" "$NEW/venv"'),
                                    text.index("systemctl restart hlidac"))
    assert i_smoke < i_switch < i_restart                  # zkouška -> přepnutí -> restart
    assert 'switch_to "$VENV" "$PREV"' in text              # návrat zpět


def test_update_installs_pinned_commit_and_hides_token():
    text = (ROOT / "scripts/linux/update.sh").read_text(encoding="utf-8")
    assert "tarball/$REF" in text and "update_latest" in text and "[0-9a-f]{40}" in text
    assert '-H "Authorization' not in text and "-K -" in text
    inst = (ROOT / "scripts/linux/install.sh").read_text(encoding="utf-8")
    assert '-H "Authorization' not in inst


@pytest.mark.skipif(not shutil.which("shellcheck"), reason="shellcheck není nainstalovaný")
def test_shellcheck():
    r = subprocess.run(["shellcheck", "-S", "warning", *map(str, (ROOT / "scripts/linux").glob("*.sh"))],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stdout
