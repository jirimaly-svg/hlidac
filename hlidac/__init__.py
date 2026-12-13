"""Hlídač – lokální monitor domácí sítě."""

# Číslo verze pro lidi (MINOR.PATCH se zvedá v PR, který mění chování – viz CLAUDE.md a
# data/CHANGELOG.md). O aktualizacích rozhoduje commit na větvi stabilni, ne tohle číslo.
__version__ = "1.11.0"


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


VERSION_RE = r'^__version__ = "(\d+\.\d+\.\d+)"$'
CHANGELOG_MAX = 256 * 1024


def changelog() -> list[dict]:
    """Přibalený seznam změn: [{"version", "date", "items": [text…]}], nejnovější první.
    Bez souboru (nebo s poškozeným) prázdný seznam - stránka i štítek fungují dál."""
    import re
    from pathlib import Path
    try:
        p = Path(__file__).parent / "data" / "CHANGELOG.md"
        if p.stat().st_size > CHANGELOG_MAX:
            return []
        text = p.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return []
    out: list[dict] = []
    for line in text.splitlines():
        if line.startswith("## "):
            # „## 1.0.0 – 10. 12. 2026“; jiný nadpis („## Před verzí 1.0.0 …“) je samostatná sekce
            head = line[3:].strip()
            m = re.match(r"^(\d+\.\d+\.\d+)(?: +[–-] +(.+))?$", head)
            out.append({"version": m.group(1) if m else head, "date": (m.group(2) or "").strip() if m else "",
                        "items": []})
        elif out and line.lstrip().startswith(("- ", "* ")):
            out[-1]["items"].append(line.strip()[2:].strip())
        elif out and out[-1]["items"] and line.startswith("  ") and line.strip():
            out[-1]["items"][-1] += " " + line.strip()        # pokračování odrážky na dalším řádku
    return out
