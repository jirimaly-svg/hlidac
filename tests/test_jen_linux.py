"""Hlídač běží jen na Linuxu (Raspberry Pi, PC s Linux Mint – rozhodnutí 12. 12. 2026, verze 1.10.0):
žádné instalační skripty pro Windows, žádné větve pro Windows v kódu, žádná ikona u hodin (pystray)."""
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _repo_files() -> list[Path]:
    try:
        out = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard"], cwd=ROOT,
                             capture_output=True, text=True, timeout=10, check=True).stdout
        return [ROOT / line for line in out.splitlines() if line]
    except (OSError, subprocess.SubprocessError):
        skip = {".git", ".venv", "__pycache__", ".pytest_cache", "node_modules"}
        return [p for p in ROOT.rglob("*") if p.is_file() and not skip & set(p.relative_to(ROOT).parts)]


def test_v_repozitari_nejsou_skripty_pro_windows():
    bad = sorted(str(p.relative_to(ROOT)) for p in _repo_files()
                 if p.suffix.lower() in (".bat", ".cmd", ".ps1") and p.exists())
    assert not bad, f"skripty pro Windows: {bad}"
    assert not (ROOT / "scripts" / "windows").exists()
    assert not (ROOT / "hlidac" / "tray.py").exists()


def test_kod_nema_vetve_pro_windows():
    for p in sorted((ROOT / "hlidac").rglob("*.py")):
        text = p.read_text(encoding="utf-8")
        for bad in ("IS_WINDOWS", 'sys.platform.startswith("win")', "sys.platform.startswith('win')",
                    'sys.platform == "win32"', 'os.name == "nt"', 'os.name != "nt"', "CREATE_NO_WINDOW",
                    "pystray"):
            assert bad not in text, f"{p.relative_to(ROOT)}: {bad}"


def test_kod_nema_zbytecne_podminky_na_linux():
    """Běží se jen na Linuxu: podmínka „jsme na Linuxu/POSIXu“ je vždy pravda (úklid 13. 12. 2026)."""
    for p in sorted((ROOT / "hlidac").rglob("*.py")):
        text = p.read_text(encoding="utf-8")
        for bad in ('os.name == "posix"', "os.name == 'posix'",
                    'sys.platform.startswith("linux")', "sys.platform.startswith('linux')"):
            assert bad not in text, f"{p.relative_to(ROOT)}: {bad}"


def test_zavislosti_bez_pystray():
    assert "pystray" not in (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    lock = (ROOT / "requirements.lock").read_text(encoding="utf-8")
    for name in ("pystray", "python-xlib", "pyobjc"):
        assert name not in lock, name
    assert "pillow==" in lock          # mapa Wi-Fi ho dál potřebuje


def test_napoveda_k_obsazenemu_portu_dns():
    """Chybová cesta startu DNS (posudek poradce 13. 12. 2026): po odebrání Windows větve vrací jen Linux texty."""
    import errno
    from hlidac.dns_sensor import _bind_hint
    assert "CAP_NET_BIND_SERVICE" in _bind_hint(OSError(errno.EACCES, "x"))
    assert "ss -lunp" in _bind_hint(OSError(errno.EADDRINUSE, "x"))
    assert "listen" in _bind_hint(OSError(errno.EADDRNOTAVAIL, "x"))
    assert _bind_hint(OSError(errno.ENOENT, "x")) == ""


def test_zadne_zbytky_windows_cest_a_balicku():
    root = Path(__file__).resolve().parent.parent
    lock = (root / "requirements.lock").read_text(encoding="utf-8")
    assert not [ln for ln in lock.splitlines() if ln.startswith("six==")]
    for f in (root / "hlidac").rglob("*.py"):
        assert "LOCALAPPDATA" not in f.read_text(encoding="utf-8"), f.name
