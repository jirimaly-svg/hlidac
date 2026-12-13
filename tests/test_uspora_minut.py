"""Úspora minut GitHub Actions (12. 12. 2026): PR levněji, main a posun stabilni beze změny přísnosti."""
from pathlib import Path

WF = Path(__file__).resolve().parent.parent / ".github" / "workflows"
DRAFT = "if: ${{ github.event_name != 'pull_request' || !github.event.pull_request.draft }}"


def test_pr_jen_jeden_python_main_oba():
    t = (WF / "tests.yml").read_text(encoding="utf-8")
    assert "github.event_name == 'pull_request' && fromJSON('[\"3.11\"]') || fromJSON('[\"3.11\", \"3.13\"]')" in t


def test_draft_pr_se_netestuje():
    for name in ("tests.yml", "linux-instalace.yml", "firmware.yml"):
        t = (WF / name).read_text(encoding="utf-8")
        assert "ready_for_review" in t and DRAFT in t, name
    assert (WF / "tests.yml").read_text(encoding="utf-8").count(DRAFT) == 1
    assert (WF / "aarch64.yml").read_text(encoding="utf-8").count(DRAFT) == 1


def test_instalace_po_slouceni_vzdy():
    t = (WF / "linux-instalace.yml").read_text(encoding="utf-8")
    push = t[t.index("  push:"):t.index("  pull_request:")]
    assert "paths" not in push                     # stabilni vyžaduje instalaci u každého commitu v main
    pr = t[t.index("  pull_request:"):t.index("  workflow_dispatch:")]
    assert '"hlidac/**"' in pr and '"scripts/**"' in pr and '"requirements.lock"' in pr


def test_firmware_neběží_dvakrát():
    t = (WF / "firmware.yml").read_text(encoding="utf-8")
    assert "branches: [main]" in t[t.index("  push:"):t.index("  pull_request:")]


def test_kontrola_aarch64_jen_pri_zmene_knihoven():
    t = (WF / "aarch64.yml").read_text(encoding="utf-8")
    assert "  raspberry:" in t and "  raspberry:" not in (WF / "tests.yml").read_text(encoding="utf-8")
    for trig in ("  push:", "  pull_request:"):
        part = t[t.index(trig):]
        assert '"requirements.lock"' in part.split("\n  ", 1)[0] + part[:400]
