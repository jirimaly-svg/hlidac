"""Dokumentace drží krok s kódem: nouzový postup v README a tabulka modulů v ARCHITEKTURA.md."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_readme_has_emergency_procedure():
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    sec = text.split("## Nouzový postup", 1)[1].split("\n## ", 1)[0]
    for must in ("Primary DNS `0.0.0.0`", "systemctl restart hlidac", "hlidac-vratit", "healthchecks.io"):
        assert must in sec
    assert "(#nouzový-postup)" in text.split("## Jak to funguje", 1)[0]      # odkaz hned nahoře
    assert "MVP (fáze 1)" not in text


def test_architecture_lists_every_module():
    doc = (ROOT / "docs" / "ARCHITEKTURA.md").read_text(encoding="utf-8")
    listed = set(re.findall(r"`([a-z0-9_]+)\.py`", doc))
    modules = {p.stem for p in (ROOT / "hlidac").glob("*.py")} - {"__init__", "__main__", "_build"}
    assert not modules - listed, f"chybí v tabulce modulů: {sorted(modules - listed)}"


def test_team_agents_are_consistent():
    """Každý agent v .claude/agents má platnou hlavičku a je uvedený v CLAUDE.md i docs/TYM.md."""
    claude = (ROOT / "CLAUDE.md").read_text(encoding="utf-8")
    tym = (ROOT / "docs" / "TYM.md").read_text(encoding="utf-8")
    assert "Hlavní architekt" in claude and "Hlavní architekt" in tym
    agents = sorted((ROOT / ".claude" / "agents").glob("*.md"))
    names = set()
    for path in agents:
        text = path.read_text(encoding="utf-8")
        assert text.startswith("---\n"), path.name
        head = dict(
            line.split(":", 1) for line in text.split("---", 2)[1].strip().splitlines() if ":" in line
        )
        head = {k.strip(): v.strip() for k, v in head.items()}
        assert head.get("name") == path.stem, path.name
        assert head.get("model") in {"haiku", "sonnet", "opus"}, path.name
        assert head.get("description") and head.get("tools"), path.name
        assert f"`{path.stem}`" in claude, f"{path.stem} chybí v CLAUDE.md"
        assert f"`{path.stem}`" in tym, f"{path.stem} chybí v docs/TYM.md"
        names.add(path.stem)
    assert {"meteo", "lora", "zapojeni", "dokumentace"} <= names
