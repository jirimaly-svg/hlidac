"""CI na vlastním runneru (docs/CI_NA_NOTEBOOKU.md): každý job jde přepnout proměnnou VLASTNI_RUNNER."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WF = ROOT / ".github" / "workflows"


def test_kazdy_job_jde_na_vlastni_runner():
    for wf in WF.glob("*.yml"):
        text = wf.read_text(encoding="utf-8")
        for runs_on in re.findall(r"^\s+runs-on:\s*(.+)$", text, re.M):
            if wf.name == "nejnovejsi-knihovny.yml":         # nezamčené knihovny jen na čistém stroji GitHubu
                assert runs_on.strip() == "ubuntu-latest"
            elif runs_on.strip() == "${{ matrix.os }}":
                assert "vars.VLASTNI_RUNNER && fromJSON(format(" in text, wf.name
            else:
                assert re.fullmatch(r"\$\{\{ vars\.VLASTNI_RUNNER \|\| '[\w.-]+' \}\}", runs_on.strip()), (wf.name, runs_on)


def test_cache_na_github_jen_bez_vlastniho_runneru():
    tests = (WF / "tests.yml").read_text(encoding="utf-8")
    assert "cache: ${{ !vars.VLASTNI_RUNNER && 'pip' || '' }}" in tests
    fw = (WF / "firmware.yml").read_text(encoding="utf-8")
    assert "if: ${{ !vars.VLASTNI_RUNNER }}" in fw


def test_instalacni_test_na_vlastnim_runneru_nejdriv_uklidi():
    wf = (WF / "linux-instalace.yml").read_text(encoding="utf-8")
    uklid = wf.index("Úklid po předchozím běhu")
    assert uklid < wf.index("Instalace (install.sh)")
    assert "uninstall.sh --yes" in wf[uklid:wf.index("Instalace (install.sh)")]


def test_priprava_wsl_vypina_pristup_k_windows():
    sh = (ROOT / "scripts/ci/nb-runner-pripravit.sh").read_text(encoding="utf-8")
    for line in ("[automount]\nenabled=false", "[interop]\nenabled=false", "appendWindowsPath=false", "systemd=true"):
        assert line in sh
    assert "--token" not in sh                       # token je jednorázový, do repozitáře nepatří
    assert (ROOT / "docs/CI_NA_NOTEBOOKU.md").exists()


def test_priprava_instaluje_nastroje_a_dns_jako_ubuntu():
    sh = (ROOT / "scripts/ci/nb-runner-pripravit.sh").read_text(encoding="utf-8")
    for pkg in (" gh ", "bind9-dnsutils", "build-essential", " jq ", " ufw "):
        assert pkg in sh, pkg
    assert "generateResolvConf=false" in sh and "systemctl enable systemd-resolved" in sh
    dropin = re.search(r"/etc/systemd/resolved.conf.d/([\w.-]+)", sh).group(1)
    assert not dropin.startswith("hlidac")             # úklid instalačního testu maže hlidac*
    assert "--bez-sudo" in sh and "--kontrola" in sh


def test_uklid_je_dukladny_a_overeny():
    wf = (WF / "linux-instalace.yml").read_text(encoding="utf-8")
    uklid = wf[wf.index("Úklid po předchozím běhu"):wf.index("Instalace (install.sh)")]
    assert "--purge" in uklid and "rm -rf /opt/hlidac" in uklid and "test ! -e /opt/hlidac" in uklid


def test_cisty_python_na_vlastnim_runneru():
    for name in ("tests.yml", "firmware.yml"):
        wf = (WF / name).read_text(encoding="utf-8")
        venv = wf.index('python -m venv "$RUNNER_TEMP/venv"')
        assert venv < wf.index("pip install"), name
    tests = (WF / "tests.yml").read_text(encoding="utf-8")
    raspberry = (WF / "aarch64.yml").read_text(encoding="utf-8")
    assert "/tmp/" not in raspberry


def test_tydenni_kontrola_se_nejmenuje_test():
    wf = (WF / "nejnovejsi-knihovny.yml").read_text(encoding="utf-8")
    assert not re.search(r"^  test:", wf, re.M)
