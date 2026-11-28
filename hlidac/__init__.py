"""Hlídač – lokální monitor domácí sítě."""

__version__ = "0.1.0"


def _detect_build() -> tuple[str, str]:
    """(commit, 'RRRR-MM-DD HH:MM') – ze staženého ZIPu, nebo z gitu ve vývojové kopii."""
    from . import _build as b
    commit, date = b.COMMIT, b.DATE
    if not commit.startswith("$"):
        return commit, date[:16]
    try:
        import subprocess
        from pathlib import Path
        out = subprocess.run(["git", "log", "-1", "--format=%h|%ci"], cwd=Path(__file__).parent,
                             capture_output=True, text=True, timeout=3).stdout.strip()
        if "|" in out:
            commit, date = out.split("|", 1)
            return commit + "+", date[:16]      # + = vývojová kopie (může mít neuložené změny)
    except Exception:
        pass
    return "", ""


BUILD_COMMIT, BUILD_DATE = _detect_build()


def version_label(short: bool = False) -> str:
    """'0.1.0 · 28. 11. 2026 04:57 · 2bbd4df' (short: '0.1.0 · 28. 11. 04:57')."""
    parts = [__version__]
    if BUILD_DATE:
        y, m, d = BUILD_DATE[:10].split("-")
        hm = BUILD_DATE[11:16]
        parts.append(f"{int(d)}. {int(m)}. {hm}" if short else f"{int(d)}. {int(m)}. {y} {hm}")
    if BUILD_COMMIT and not short:
        parts.append(BUILD_COMMIT)
    return " · ".join(parts)
