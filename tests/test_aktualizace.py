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


def fake_venv(path: Path, broken_start: bool = False, hang: bool = False) -> Path:
    """'venv', jehož python je tento interpret s Hlídačem z repozitáře (nebo nespustitelný /
    zaseknutý Hlídač, který ignoruje SIGTERM)."""
    (path / "bin").mkdir(parents=True)
    py = path / "bin" / "python"
    fail = 'case " $* " in *" -m hlidac "*) echo "ImportError: rozbitá verze" >&2; exit 1;; esac\n' if broken_start else ""
    if hang:
        fail = 'case " $* " in *" -m hlidac "*) trap "" TERM; while :; do sleep 1; done;; esac\n'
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
    assert not [p for p in Path("/tmp").glob("hlidac-zkouska.*") if p.stat().st_mtime >= t0 - 1]  # uklizeno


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
        r = sh(f'probe "{venv}" 127.0.0.1 {dns} 127.0.0.1 {web} 30')
        assert r.returncode == 2
    finally:
        p.terminate()
        p.wait(10)


# ------------------------------------------------------------------ skripty

def test_install_never_stops_running_hlidac_before_switch():
    text = (ROOT / "scripts/linux/install.sh").read_text(encoding="utf-8")
    assert "systemctl stop hlidac" not in text
    i_smoke, i_switch = text.index('smoke_test "$NEW/venv"'), text.index('switch_to "$VENV" "$NEW/venv"')
    i_restart = text.index("systemctl restart hlidac", i_switch)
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


# ------------------------------------------------------------------ připomínky poradce

def start_hlidac(venv, home, toml, web_host="127.0.0.1"):
    def port():
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        p = s.getsockname()[1]
        s.close()
        return p
    dns, web = port(), port()
    home.mkdir(exist_ok=True)
    (home / "hlidac.toml").write_text(toml, encoding="utf-8")
    env = dict(os.environ, HLIDAC_DNS_LISTEN="127.0.0.1", HLIDAC_DNS_PORT=str(dns), HLIDAC_WEB_HOST=web_host,
               HLIDAC_WEB_PORT=str(web), HLIDAC_DISCOVERY="0")
    p = subprocess.Popen([str(venv / "bin" / "python"), "-m", "hlidac", "--home", str(home)], env=env,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return p, dns, web


def test_probe_waits_for_all_dead_upstreams(tmp_path):
    """Výpadek LTE: DNS vrací SERVFAIL až po vyzkoušení všech upstreamů (2 × 3 s) - to je
    funkční DNS, ne důvod k návratu zpět."""
    venv = fake_venv(tmp_path / "rel" / "venv")
    p, dns, web = start_hlidac(venv, tmp_path / "home",
                               '[dns]\nupstream=["127.0.0.1:9","127.0.0.1:19"]\ntimeout=3\n')
    try:
        assert sh(f'probe "{venv}" 127.0.0.1 {dns} 127.0.0.1 {web} 60 {p.pid} 9 30').returncode == 0
    finally:
        p.terminate()
        p.wait(10)


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="adresy 127.0.0.x jen na Linuxu")
def test_probe_uses_configured_web_host(tmp_path):
    venv = fake_venv(tmp_path / "rel" / "venv")
    p, dns, web = start_hlidac(venv, tmp_path / "home", '[dns]\nupstream=["127.0.0.1:9"]\ntimeout=1\n',
                               web_host="127.0.0.2")
    try:
        assert sh(f'probe "{venv}" 127.0.0.1 {dns} 127.0.0.2 {web} 40 {p.pid} 4 30').returncode == 0
    finally:
        p.terminate()
        p.wait(10)


def test_probe_fails_fast_when_process_restarts(tmp_path):
    venv = fake_venv(tmp_path / "rel" / "venv")
    t0 = time.time()
    r = sh(f'probe "{venv}" 127.0.0.1 9 127.0.0.1 9 300 999999 4 30')     # pid neexistuje
    assert r.returncode == 1 and time.time() - t0 < 10 and "skončil" in r.stdout


def test_smoke_test_kills_hanging_release(tmp_path):
    venv = fake_venv(tmp_path / "rel" / "venv", hang=True)
    t0 = time.time()
    r = sh(f'smoke_test "{venv}" "" "127.0.0.1:9"', timeout=90)
    assert r.returncode != 0 and time.time() - t0 < 50
    assert not subprocess.run(["pgrep", "-f", str(venv)], capture_output=True).stdout


def test_guard_reverts_after_interrupted_update(tmp_path):
    """Výpadek proudu mezi přepnutím a kontrolou: při startu služby se vrátí předchozí verze."""
    guard = ROOT / "scripts/linux/hlidac-guard.sh"
    prev = fake_venv(tmp_path / "releases" / "stara" / "venv")
    new = fake_venv(tmp_path / "releases" / "nova" / "venv")
    link = tmp_path / "venv"
    os.symlink(new, link)
    mark = tmp_path / "ceka"
    env = dict(os.environ, HLIDAC_GUARD_MARK=str(mark), HLIDAC_GUARD_VENV=str(link))
    # instalátor ještě běží (tento proces se tváří jako install.sh) -> nic nedělat
    runner = subprocess.Popen(["bash", "-c", "sleep 30; true", "install.sh"])
    try:
        mark.write_text(f"{prev}\n{runner.pid}\n")
        subprocess.run(["bash", str(guard)], env=env, check=True)
        assert os.readlink(link) == str(new) and mark.exists()
    finally:
        runner.kill()
        runner.wait()
    # instalátor už neběží (výpadek proudu) -> návrat
    mark.write_text(f"{prev}\n999999\n")
    subprocess.run(["bash", str(guard)], env=env, check=True)
    assert os.readlink(link) == str(prev) and not mark.exists()
    # podvržená cesta mimo releases se nepoužije
    os.unlink(link)
    os.symlink(new, link)
    mark.write_text("/etc\n999999\n")
    subprocess.run(["bash", str(guard)], env=env, check=True)
    assert os.readlink(link) == str(new) and not mark.exists()


def test_install_rollback_safety_net():
    text = (ROOT / "scripts/linux/install.sh").read_text(encoding="utf-8")
    assert "trap on_exit EXIT" in text and "trap 'exit 143' TERM INT HUP" in text
    i_switch = text.index('switch_to "$VENV" "$NEW/venv"')
    assert text.index("SWITCHED=1", i_switch) < text.index("set +e", i_switch) < text.index("systemctl restart hlidac", i_switch)
    assert text.index('printf \'%s\\n%s\\n\' "$PREV" "$$" > "$MARK"') < i_switch     # pojistka před přepnutím
    assert "ExecStartPre=+/bin/bash $APP_DIR/hlidac-guard.sh" in text
    i_backup = text.index('cp -a "$f" "$TMP/predchozi/')
    assert i_backup < text.index('install -m 0755 "$SRC/scripts/linux/update.sh"')      # záloha před přepsáním
    assert "restore_managed" in text[text.index("rollback_now() {"):]
    assert "flock -n 9" in text and "^[A-Za-z0-9_]{20,255}$" in text


def test_update_reports_interrupted_and_checks_pinned_commit():
    text = (ROOT / "scripts/linux/update.sh").read_text(encoding="utf-8")
    assert 'FINISHED" = 1 ] || state failed' in text
    assert "compare/$CUR...$SHA" in text and '"$CUR"*) done_state ok' in text


def test_update_has_single_exit_trap_doing_both():
    """Druhý `trap ... EXIT` přepíše první: dřív smazání TMP zrušilo zápis stavu „přerušeno“."""
    import re
    text = (ROOT / "scripts/linux/update.sh").read_text(encoding="utf-8")
    traps = re.findall(r"^\s*trap\s+(.+?)\s+EXIT\s*$", text, re.M)
    assert traps == ["on_exit"]
    body = text[text.index("on_exit() {"):text.index("trap on_exit EXIT")]
    assert "state failed" in body and 'rm -rf "$TMP"' in body


STABLE_SHA = "abc1234" + "0" * 33


def _api_ok(log=None):
    """Začátek falešného curl: zaloguje adresy a odpoví na zjištění verze ve stabilni a kontrolu v main."""
    rec = f'; echo "$a" >> "{log}"' if log else ""
    return ('#!/bin/sh\nout=""; prev=""; u=""\nfor a; do [ "$prev" = "-o" ] && out=$a; prev=$a\n'
            f'  case $a in https://*) u=$a{rec};; esac; done\n'
            f'case $u in */commits/stabilni) echo \'{{"sha": "{STABLE_SHA}"}}\'; exit 0;;\n'
            '  *...main) echo \'{"status": "identical"}\'; exit 0;; esac\n')


def _update_sandbox(tmp_path, curl_script):
    """update.sh v bashi bez roota a systemd: cesty přesměrované do tmp_path, podvržené
    `runuser` a `curl` v PATH. Vrací (cesta ke kopii skriptu, env, složka stavu)."""
    state, data = tmp_path / "stav", tmp_path / "data"
    (data / "aktualizace").mkdir(parents=True)
    venv = fake_venv(tmp_path / "venv")
    script = (ROOT / "scripts/linux/update.sh").read_text(encoding="utf-8")
    for old, new in (("STATE_DIR=/var/lib/hlidac-update", f"STATE_DIR={state}"),
                     ("DATA_DIR=/var/lib/hlidac", f"DATA_DIR={data}"),
                     ("VENV=/opt/hlidac/venv", f"VENV={venv}")):
        assert old in script
        script = script.replace(old, new)
    copy = tmp_path / "update.sh"
    copy.write_text(script, encoding="utf-8")
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    (bin_ / "runuser").write_text('#!/bin/sh\nshift 3\nexec "$@"\n')   # runuser -u hlidac -- cmd…
    (bin_ / "curl").write_text(curl_script)
    for f in bin_.iterdir():
        f.chmod(0o755)
    tmpdir = tmp_path / "tmp"
    tmpdir.mkdir()
    env = dict(os.environ, PATH=f"{bin_}:{os.environ['PATH']}", TMPDIR=str(tmpdir))
    return copy, env, state, tmpdir


def test_update_interrupted_writes_state_and_removes_tmp(tmp_path):
    """Zabití aktualizace během stahování (jako timeout systemd: SIGTERM celé skupině):
    v GUI nesmí zůstat „běží…“ a dočasná složka se smaže."""
    import json
    import signal
    marker = tmp_path / "curl-bezi"
    copy, env, state, tmpdir = _update_sandbox(tmp_path, _api_ok() + f'touch "{tmp_path}/curl-bezi"\nexec sleep 60\n')
    p = subprocess.Popen(["bash", str(copy)], env=env, start_new_session=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(100):
            if marker.exists():
                break
            time.sleep(0.1)
        assert marker.exists(), "skript se nedostal ke stahování"
        assert json.loads((state / "stav.json").read_text())["state"] == "running"
        assert list(tmpdir.iterdir())
        os.killpg(p.pid, signal.SIGTERM)
        p.wait(timeout=20)
    finally:
        if p.poll() is None:
            os.killpg(p.pid, signal.SIGKILL)
    st = json.loads((state / "stav.json").read_text())
    assert st["state"] == "failed" and "přerušena" in st["message"]
    assert not list(tmpdir.iterdir())


def test_update_download_failure_keeps_its_message_and_removes_tmp(tmp_path):
    import json
    copy, env, state, tmpdir = _update_sandbox(tmp_path, _api_ok() + "exit 22\n")
    r = subprocess.run(["bash", str(copy)], env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 1
    st = json.loads((state / "stav.json").read_text())
    assert st["state"] == "failed" and "Stažení z GitHubu selhalo" in st["message"]   # ne „přerušena“
    assert not list(tmpdir.iterdir())


def test_check_query_is_not_recorded(tmp_path):
    from hlidac.store import CHECK_DOMAIN, QueryEvent, Recorder
    r = Recorder.__new__(Recorder)
    r.discard = False
    import queue
    r.queue = queue.Queue()
    r.dropped = 0
    r.submit(QueryEvent(ts=1, client_ip="127.0.0.1", qname=CHECK_DOMAIN + ".", qtype="A", rcode="NXDOMAIN", latency_ms=1))
    assert r.queue.qsize() == 0
    assert CHECK_DOMAIN in (ROOT / "scripts/linux/releases.sh").read_text(encoding="utf-8")


# ------------------------------------------------------------------ stabilní kanál a návrat (posudek 6. 12. 2026)

def _releases(tmp_path, names, current):
    rel = tmp_path / "app" / "releases"
    for n in names:
        fake_venv(rel / n / "venv")
    (rel / "neuplna").mkdir()                       # rozbitá složka bez pythonu se přeskočí
    link = tmp_path / "app" / "venv"
    link.symlink_to(rel / current / "venv")
    return link, rel


@pytest.mark.parametrize("current,expected", [
    ("20261206-100000-ccc", "20261205-100000-bbb"),
    ("20261205-100000-bbb", "20261201-100000-aaa"),     # druhý návrat jde ještě dál zpět
    ("20261201-100000-aaa", "puvodni-1"),               # puvodni-* je nejstarší
    ("puvodni-1", ""),
])
def test_previous_release_goes_back_by_name(tmp_path, current, expected):
    names = ["20261201-100000-aaa", "20261205-100000-bbb", "20261206-100000-ccc", "puvodni-1"]
    link, rel = _releases(tmp_path, names, current)
    r = sh(f'previous_release "{link}" "{rel}"')
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == (f"{rel}/{expected}/venv" if expected else "")
    from hlidac import update
    assert update.previous_release(tmp_path / "app") == (expected or None)   # GUI ukazuje totéž


def _rollback_sandbox(tmp_path, probe_rc):
    import textwrap
    state, data = tmp_path / "stav", tmp_path / "data"
    (data / "aktualizace").mkdir(parents=True)
    link, rel = _releases(tmp_path, ["20261205-100000-bbb", "20261206-100000-ccc"], "20261206-100000-ccc")
    app = tmp_path / "app"
    hang = 'touch "%s/probe-bezi"; while :; do read -r -t 1 _ < /dev/null; done' % tmp_path if probe_rc == "hang" else f"return {probe_rc}"
    (app / "releases.sh").write_text(RELEASES_SH.read_text(encoding="utf-8")
                                     + f'\nprobe() {{ echo "probe $1" >> "{tmp_path}/volani"; {hang}; }}\n')
    script = (ROOT / "scripts/linux/update.sh").read_text(encoding="utf-8")
    for old, new in (("STATE_DIR=/var/lib/hlidac-update", f"STATE_DIR={state}"),
                     ("DATA_DIR=/var/lib/hlidac", f"DATA_DIR={data}"),
                     ("VENV=/opt/hlidac/venv", f"VENV={link}"),
                     ("APP_DIR=/opt/hlidac", f"APP_DIR={app}"),
                     ("LOCK_FILE=/run/hlidac-install.lock", f"LOCK_FILE={tmp_path}/zamek")):
        assert old in script
        script = script.replace(old, new)
    copy = tmp_path / "update.sh"
    copy.write_text(script, encoding="utf-8")
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    (bin_ / "runuser").write_text('#!/bin/sh\nshift 3\nexec "$@"\n')
    (bin_ / "systemctl").write_text(f'#!/bin/sh\necho "systemctl $*" >> "{tmp_path}/volani"\n')
    (bin_ / "journalctl").write_text("#!/bin/sh\n")
    (bin_ / "curl").write_text(textwrap.dedent(f'#!/bin/sh\necho curl >> "{tmp_path}/volani"\nexit 22\n'))
    (bin_ / "sleep").write_text("#!/bin/sh\n")
    for f in bin_.iterdir():
        f.chmod(0o755)
    env = dict(os.environ, PATH=f"{bin_}:{os.environ['PATH']}", TMPDIR=str(tmp_path))
    return copy, env, state, data, link, rel


@pytest.mark.parametrize("via_file", [True, False])
def test_rollback_switches_to_previous_and_keeps_it_when_healthy(tmp_path, via_file):
    import json
    copy, env, state, data, link, rel = _rollback_sandbox(tmp_path, probe_rc=0)
    if via_file:
        (data / "aktualizace" / "vratit").write_text("1")
    r = subprocess.run(["bash", str(copy)] + ([] if via_file else ["--vratit"]),
                       env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr
    assert os.readlink(link) == str(rel / "20261205-100000-bbb" / "venv")
    assert not (data / "aktualizace" / "vratit").exists()
    st = json.loads((state / "stav.json").read_text())
    assert st["state"] == "ok" and "Vráceno" in st["message"]
    calls = (tmp_path / "volani").read_text()
    assert "systemctl restart hlidac" in calls and "curl" not in calls     # žádné stahování


def test_rollback_reverts_when_previous_version_does_not_answer(tmp_path):
    import json
    copy, env, state, data, link, rel = _rollback_sandbox(tmp_path, probe_rc=1)
    r = subprocess.run(["bash", str(copy), "--vratit"], env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 1
    assert os.readlink(link) == str(rel / "20261206-100000-ccc" / "venv")      # zpět na dosavadní
    st = json.loads((state / "stav.json").read_text())
    assert st["state"] == "failed" and "dosavadní" in st["message"]
    assert (tmp_path / "volani").read_text().count("systemctl restart hlidac") == 2


def test_rollback_without_older_version_changes_nothing(tmp_path):
    import json
    copy, env, state, data, link, rel = _rollback_sandbox(tmp_path, probe_rc=0)
    shutil.rmtree(rel / "20261205-100000-bbb")
    r = subprocess.run(["bash", str(copy), "--vratit"], env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 1
    assert os.readlink(link) == str(rel / "20261206-100000-ccc" / "venv")
    assert "Starší verze není" in json.loads((state / "stav.json").read_text())["message"]
    assert not (tmp_path / "volani").exists()


def test_update_follows_stable_branch_without_main_fallback(tmp_path):
    """Bez uložené verze se stahuje přesně commit, na který ukazuje stabilni; když ho nejde zjistit,
    nestahuje se nic (žádná náhrada za neověřený main)."""
    import json
    log = tmp_path / "urls"
    copy, env, state, tmpdir = _update_sandbox(tmp_path, f'#!/bin/sh\n'
                                               f'for a; do case $a in https://*) echo "$a" >> "{log}";; esac; done\nexit 22\n')
    subprocess.run(["bash", str(copy)], env=env, capture_output=True, text=True, timeout=60)
    urls = log.read_text().split()
    assert urls[-1].endswith("/commits/stabilni") and not any("/tarball/" in u for u in urls)
    assert "Nejde zjistit" in json.loads((state / "stav.json").read_text())["message"]
    log.unlink()
    copy, env, state, tmpdir = _update_sandbox(tmp_path / "b", _api_ok(log) + "exit 22\n")
    subprocess.run(["bash", str(copy)], env=env, capture_output=True, text=True, timeout=60)
    urls = log.read_text().split()
    assert urls[-1].endswith(f"/tarball/{STABLE_SHA}") and any(u.endswith(f"/compare/{STABLE_SHA}...main") for u in urls)


def test_pinned_commit_not_in_stable_branch_is_not_installed(tmp_path):
    """update_latest zapisuje služba (a mohla ho uložit stará verze z main): commit, který není
    ve stabilni, se neinstaluje přišpendlený, bere se stabilni."""
    import json
    log = tmp_path / "urls"
    curl = (f'#!/bin/sh\nfor a; do case $a in https://*) u=$a; echo "$a" >> "{log}";; esac; done\n'
            'case $u in *...stabilni) echo \'{"status": "diverged"}\'; exit 0;;\n'
            '  */compare/*) echo \'{"status": "ahead"}\'; exit 0;; esac\nexit 22\n')
    copy, env, state, tmpdir = _update_sandbox(tmp_path, curl)
    db_py = tmp_path / "venv" / "bin" / "python"
    orig = db_py.read_text()
    # podvržené čtení DB: token a uložená verze (python - <<PY s print(tok, sha))
    db_py.write_text(orig.replace("#!/bin/sh\n", '#!/bin/sh\ncase "$*" in *hlidac.db*) cat >/dev/null; echo "ghp_x abcdef1234567"; exit 0;; esac\n', 1))
    r = subprocess.run(["bash", str(copy)], env=env, capture_output=True, text=True, timeout=60)
    urls = log.read_text().split()
    assert any("/compare/abcdef1234567...stabilni" in u for u in urls), r.stdout
    assert any(u.endswith("/commits/stabilni") for u in urls) and not any("abcdef1234567" in u and "/tarball/" in u for u in urls)
    assert json.loads((state / "stav.json").read_text())["state"] == "failed"


def test_install_wires_rollback():
    inst = (ROOT / "scripts/linux/install.sh").read_text(encoding="utf-8")
    assert "PathExists=$DATA_DIR/aktualizace/vratit" in inst
    assert "/usr/local/bin/hlidac-vratit" in inst and "update.sh --vratit" in inst
    assert "hlidac-vratit" in (ROOT / "scripts/linux/uninstall.sh").read_text(encoding="utf-8")


def test_stable_workflow_only_fast_forwards_after_green_ci():
    import re
    text = (ROOT / ".github/workflows/stabilni.yml").read_text(encoding="utf-8")
    wanted = {w.strip() for w in re.search(r"workflows: \[(.*?)\]", text).group(1).split(",")}
    names = {re.search(r"^name: (.+)$", p.read_text(encoding="utf-8"), re.M).group(1).strip()
             for p in (ROOT / ".github/workflows").glob("*.yml")}
    assert wanted and wanted <= names          # jména sedí se skutečnými workflow (jinak by se nespustil)
    push = [ln for ln in text.splitlines() if "git push" in ln]
    assert push and all("--force" not in ln and " -f" not in ln and "+" not in ln for ln in push)
    assert "conclusion == 'success'" in text and "is-ancestor" in text


class _Resp:
    def __init__(self, body):
        self.body = body

    def read(self):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_check_latest_uses_only_stable_branch(monkeypatch):
    import io
    import json
    import urllib.error
    from hlidac import update
    seen = []
    body = json.dumps({"sha": "a" * 40, "commit": {"message": "x", "committer": {"date": "2026-12-06T10:00:00Z"}}}).encode()

    def ok(req, timeout=0):
        seen.append(req.full_url)
        return _Resp(body)
    monkeypatch.setattr(update.urllib.request, "urlopen", ok)
    assert update.check_latest("ghp_x")["branch"] == "stabilni"
    assert seen == [update.API_BASE + "stabilni"]

    def missing(req, timeout=0):
        seen.append(req.full_url)
        raise urllib.error.HTTPError(req.full_url, 422, "x", {}, io.BytesIO(b""))
    monkeypatch.setattr(update.urllib.request, "urlopen", missing)
    with pytest.raises(RuntimeError, match="stabilni"):
        update.check_latest("ghp_x")
    assert not any(u.endswith("/main") for u in seen)


def test_rollback_request_and_pending(tmp_path):
    from hlidac import update
    (tmp_path / "aktualizace").mkdir()
    assert not update.pending(tmp_path)
    update.request_rollback(tmp_path)
    assert (tmp_path / "aktualizace" / "vratit").exists() and update.pending(tmp_path)


def test_rollback_treats_emergency_mode_as_failure(tmp_path):
    """probe 2 = nouzový režim (třeba starší verze neotevře novější DB) - zpět na dosavadní."""
    copy, env, state, data, link, rel = _rollback_sandbox(tmp_path, probe_rc=2)
    r = subprocess.run(["bash", str(copy), "--vratit"], env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 1
    assert os.readlink(link) == str(rel / "20261206-100000-ccc" / "venv")


def test_rollback_interrupted_after_switch_goes_back(tmp_path):
    import json
    import signal
    copy, env, state, data, link, rel = _rollback_sandbox(tmp_path, probe_rc="hang")
    p = subprocess.Popen(["bash", str(copy), "--vratit"], env=env, start_new_session=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(200):
            if (tmp_path / "probe-bezi").exists():
                break
            time.sleep(0.1)
        assert os.readlink(link) == str(rel / "20261205-100000-bbb" / "venv")
        os.kill(p.pid, signal.SIGTERM)
        p.wait(timeout=20)
    finally:
        if p.poll() is None:
            os.killpg(p.pid, signal.SIGKILL)
    assert os.readlink(link) == str(rel / "20261206-100000-ccc" / "venv")
    assert "přerušen" in json.loads((state / "stav.json").read_text())["message"]


def test_rollback_marks_abandoned_version_and_clears_stale_guard_mark(tmp_path):
    copy, env, state, data, link, rel = _rollback_sandbox(tmp_path, probe_rc=0)
    state.mkdir()
    (state / "ceka").write_text("x")
    r = subprocess.run(["bash", str(copy), "--vratit"], env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout
    assert not (state / "ceka").exists()
    assert (rel / "20261206-100000-ccc" / "odmitnuta").exists()
    # po další „aktualizaci“ (nová verze) nabídne návrat verzi bbb, ne odmítnutou ccc
    fake_venv(rel / "20261207-100000-ddd" / "venv")
    link.unlink()
    link.symlink_to(rel / "20261207-100000-ddd" / "venv")
    assert sh(f'previous_release "{link}" "{rel}"').stdout.strip() == f"{rel}/20261205-100000-bbb/venv"
    from hlidac import update
    assert update.previous_release(tmp_path / "app") == "20261205-100000-bbb"


def test_rollback_refuses_while_install_holds_lock(tmp_path):
    copy, env, state, data, link, rel = _rollback_sandbox(tmp_path, probe_rc=0)
    holder = subprocess.Popen(["flock", str(tmp_path / "zamek"), "sleep", "30"])
    try:
        time.sleep(0.5)
        r = subprocess.run(["bash", str(copy), "--vratit"], env=env, capture_output=True, text=True, timeout=60)
    finally:
        holder.kill()
    assert r.returncode == 1 and "Běží jiná instalace" in r.stdout
    assert os.readlink(link) == str(rel / "20261206-100000-ccc" / "venv")


def test_update_refuses_symlinked_request_dir(tmp_path):
    copy, env, state, tmpdir = _update_sandbox(tmp_path, "#!/bin/sh\nexit 22\n")
    d = tmp_path / "data" / "aktualizace"
    d.rename(tmp_path / "jinde")
    d.symlink_to(tmp_path / "jinde")
    r = subprocess.run(["bash", str(copy)], env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 1 and "symlink" in r.stderr


@pytest.mark.parametrize("rows,ok", [
    (["test (ubuntu-latest, 3.11)\tcompleted\tsuccess", "instalace\tcompleted\tsuccess"], True),
    (["test (ubuntu-latest, 3.11)\tcompleted\tsuccess", "instalace\tcompleted\tsuccess",
      "vceli-vaha\tcompleted\tskipped", "posun\tin_progress\t"], True),
    (["test (ubuntu-latest, 3.11)\tcompleted\tsuccess"], False),                      # instalace ve frontě
    (["test (a)\tcompleted\tsuccess", "instalace\tin_progress\t"], False),
    (["test (a)\tcompleted\tsuccess", "instalace\tcompleted\tsuccess", "vceli-vaha\tcompleted\tfailure"], False),
    (["test (a)\tcompleted\tcancelled", "instalace\tcompleted\tsuccess"], False),
    (["test (self-hosted, 3.11)\tcompleted\tsuccess", "test (self-hosted, 3.13)\tcompleted\tsuccess",
      "instalace\tcompleted\tsuccess"], True),                                        # vlastní runner
    (["test\tcompleted\tsuccess", "instalace\tcompleted\tsuccess"], False),           # cizí job „test“ nestačí
    (["test (self-hosted, 3.11)\tqueued\t", "instalace\tcompleted\tsuccess"], False),
    ([], False),
])
def test_stable_branch_decision(rows, ok):
    sys.path.insert(0, str(ROOT / "scripts" / "ci"))
    try:
        import stabilni_kontroly
    finally:
        sys.path.pop(0)
    assert stabilni_kontroly.decide([r + "\n" for r in rows])[0] is ok


def _tarball(tmp_path, top):
    """Archiv jako z GitHubu: horní složka vlastník-repo-<sha>, uvnitř instalační skript, který jen zapíše značku."""
    import tarfile
    src = tmp_path / "zdroj" / top / "scripts" / "linux"
    src.mkdir(parents=True)
    (src / "install.sh").write_text(f'#!/bin/sh\ntouch "{tmp_path}/instalovano"\n')
    out = tmp_path / "archiv.tar.gz"
    with tarfile.open(out, "w:gz") as t:
        t.add(tmp_path / "zdroj" / top, arcname=top)
    return out


def _curl_with_tarball(tmp_path, archive, main_status):
    log = tmp_path / "urls"
    return log, (f'#!/bin/sh\nout=""; prev=""; u=""\nfor a; do [ "$prev" = "-o" ] && out=$a; prev=$a\n'
                 f'  case $a in https://*) u=$a; echo "$a" >> "{log}";; esac; done\n'
                 f'case $u in */tarball/*) cp "{archive}" "$out"; exit 0;;\n'
                 f'  */commits/stabilni) echo \'{{"sha": "{STABLE_SHA}"}}\'; exit 0;;\n'
                 f'  *...main) echo \'{{"status": "{main_status}"}}\'; exit 0;; esac\nexit 22\n')


@pytest.mark.parametrize("status,installed", [("identical", True), ("ahead", True),
                                              ("diverged", False), ("behind", False)])
def test_update_installs_only_commit_that_is_in_main(tmp_path, status, installed):
    """Bezpečnostní analýza 12. 12. 2026: commit poslaný přímo do stabilni (mimo main a CI) se neinstaluje;
    stahuje se a ověřuje stejný plný commit."""
    import json
    archive = _tarball(tmp_path, "jirimaly-svg-hlidac-abc1234")
    log, curl = _curl_with_tarball(tmp_path, archive, status)
    copy, env, state, tmpdir = _update_sandbox(tmp_path, curl)
    subprocess.run(["bash", str(copy)], env=env, capture_output=True, text=True, timeout=60)
    urls = log.read_text().split()
    assert any(u.endswith(f"/compare/{STABLE_SHA}...main") for u in urls)
    assert (tmp_path / "instalovano").exists() is installed
    if installed:
        assert any(u.endswith(f"/tarball/{STABLE_SHA}") for u in urls)
    else:
        assert not any("/tarball/" in u for u in urls)
        st = json.loads((state / "stav.json").read_text())
        assert st["state"] == "failed" and "není v hlavní větvi main" in st["message"]


def test_update_without_main_check_answer_installs_nothing(tmp_path):
    """GitHub na kontrolu neodpoví: nic se nestahuje ani neinstaluje (selhání do bezpečného stavu)."""
    import json
    archive = _tarball(tmp_path, "jirimaly-svg-hlidac-abc1234")
    log, curl = _curl_with_tarball(tmp_path, archive, "x")
    curl = curl.replace("*...main) echo", "*...main) exit 22; echo")
    copy, env, state, tmpdir = _update_sandbox(tmp_path, curl)
    subprocess.run(["bash", str(copy)], env=env, capture_output=True, text=True, timeout=60)
    assert not (tmp_path / "instalovano").exists()
    assert "Nejde ověřit" in json.loads((state / "stav.json").read_text())["message"]
