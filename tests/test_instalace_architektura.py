"""install.sh odmítne 32bitový systém hned na začátku (Raspberry Pi OS 32-bit by spadl až v pipu)."""
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TEXT = (ROOT / "scripts/linux/install.sh").read_text(encoding="utf-8")
START = "# --- architektura (začátek)"
END = "# --- architektura (konec)"

bash_only = pytest.mark.skipif(os.name != "posix" or not shutil.which("bash"), reason="skripty pro Linux")


def run_block(tmp_path, arch, uname=None):
    """uname=None: dpkg vrátí arch; jinak dpkg selže a použije se záložní uname -m."""
    block = TEXT[TEXT.index(START):TEXT.index(END)]
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    dpkg = bin_dir / "dpkg"
    dpkg.write_text(f"#!/bin/bash\necho {arch}\n" if uname is None else "#!/bin/bash\nexit 1\n")
    dpkg.chmod(0o755)
    if uname is not None:
        u = bin_dir / "uname"
        u.write_text(f"#!/bin/bash\necho {uname}\n")
        u.chmod(0o755)
    script = ('set -euo pipefail\nwarn() { echo "WARN $*"; }\n'
              'die() { echo "DIE $*"; exit 1; }\n' + block + '\necho "OK $ARCH"\n')
    return subprocess.run(["bash", "-c", script], capture_output=True, text=True,
                          env=dict(os.environ, PATH=f"{bin_dir}:{os.environ['PATH']}"))


def test_check_runs_before_any_change():
    # kontrola musí být před instalací balíků a vytvořením venv
    assert TEXT.index(START) < TEXT.index("apt-get install")
    assert TEXT.index(START) < TEXT.index("python3 -m venv")
    assert TEXT.index(START) < TEXT.index("curl -fsSL")
    assert TEXT.index(START) < TEXT.index("SWITCHED=1")
    # souběžný běh má hlásit „už běží“, ne architekturu
    assert TEXT.index("flock -n 9") < TEXT.index(START)


@bash_only
@pytest.mark.parametrize("uname,ok", [("aarch64", True), ("x86_64", True), ("armv7l", False)])
def test_uname_fallback_without_dpkg(tmp_path, uname, ok):
    r = run_block(tmp_path, "", uname=uname)
    assert (r.returncode == 0) is ok, r.stdout


@bash_only
@pytest.mark.parametrize("arch", ["arm64", "amd64"])
def test_64bit_passes(tmp_path, arch):
    r = run_block(tmp_path, arch)
    assert r.returncode == 0 and f"OK {arch}" in r.stdout


@bash_only
@pytest.mark.parametrize("arch", ["armhf", "armel", "i386"])
def test_32bit_refused_with_hint(tmp_path, arch):
    r = run_block(tmp_path, arch)
    assert r.returncode == 1
    assert "32bitový" in r.stdout and "64-bit" in r.stdout


@bash_only
def test_unknown_arch_only_warns(tmp_path):
    r = run_block(tmp_path, "riscv64")
    assert r.returncode == 0 and "WARN" in r.stdout
