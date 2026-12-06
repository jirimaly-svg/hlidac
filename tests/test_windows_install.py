"""Instalace na Windows: Hlídač (= DNS domácnosti) se smí ukončit až po úspěšném stažení
závislostí, jinak by pip neměl internet a domácnost by zůstala bez DNS. Skript se v CI nespouští
(běží na Ubuntu), proto kontrolujeme jeho stavbu."""
from pathlib import Path

PS1 = (Path(__file__).resolve().parents[1] / "scripts" / "windows" / "install.ps1").read_text(encoding="utf-8-sig")


def _pos(text: str) -> int:
    i = PS1.find(text)
    assert i >= 0, f"v install.ps1 chybí: {text}"
    return i


def test_dependencies_installed_before_hlidac_is_stopped():
    assert _pos("pip install -c requirements.lock -e .") < _pos("Stop-Process")
    assert _pos("import hlidac.__main__") < _pos("Stop-Process")


def test_new_environment_is_separate_and_swapped_after_stop():
    assert _pos(".venv-new\\Scripts\\python.exe -m pip install -c requirements.lock -e .") < _pos('Rename-Opakovane ".venv-new" ".venv"')
    assert _pos("Stop-Process") < _pos('Rename-Opakovane ".venv-new" ".venv"')


def test_native_exit_codes_are_checked():
    lines = PS1.splitlines()
    for i, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("& ") and ("pip install -c requirements.lock -e ." in stripped or "-m venv" in stripped
                                          or "import hlidac" in stripped):
            assert "$LASTEXITCODE" in lines[i + 1], f"po řádku {i + 1} chybí kontrola $LASTEXITCODE"


def test_failed_swap_restores_previous_environment():
    assert "Rename-Opakovane $OldVenv \".venv\"" in PS1[_pos("Přepnutí na nové prostředí selhalo"):]


def test_hlidac_always_restarted_after_stop():
    """Po zastavení Hlídače už nesmí běžet nic, co by skript ukončilo bez jeho spuštění."""
    after_stop = PS1[_pos("Stop-Process"):]
    finally_block = after_stop[after_stop.index("} finally {"):]
    assert "Start-Hlidac" in finally_block
    for risky in ("New-NetFirewallRule", "CreateShortcut", "ScheduledTask", "--write-icon", "pip install"):
        assert risky not in after_stop, f"{risky} běží až po zastavení Hlídače"


def test_rename_is_retried():
    assert "Rename-Opakovane \".venv-new\" \".venv\"" in PS1
    body = PS1[_pos("function Rename-Opakovane"):_pos("# 2) Závislosti")]
    assert "for (" in body and "Start-Sleep" in body


def test_only_python_exe_from_environment():
    """Po přejmenování .venv-new -> .venv fungují jen python(w).exe; jiné .exe mají pevnou cestu."""
    import re
    for exe in re.findall(r"\\Scripts\\([A-Za-z0-9_.-]+\.exe)", PS1):
        assert exe.lower() in ("python.exe", "pythonw.exe"), exe


def test_no_stderr_redirect_on_pip_lines():
    for line in PS1.splitlines():
        if "pip install" in line:
            assert "2>" not in line
