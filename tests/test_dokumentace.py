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
    listed = set(re.findall(r"`([a-z_]+)\.py`", doc))
    modules = {p.stem for p in (ROOT / "hlidac").glob("*.py")} - {"__init__", "__main__", "_build"}
    assert not modules - listed, f"chybí v tabulce modulů: {sorted(modules - listed)}"
