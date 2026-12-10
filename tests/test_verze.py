"""Číslo verze, seznam změn (Co je nového), číslo předchozí verze a pravidla, na kterých stojí
návrat zpět (migrace jen přidávají). Číslo je jen informativní - aktualizace se řídí commitem."""
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import hlidac
from hlidac import update

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture()
def svc(tmp_path):
    (tmp_path / "hlidac.toml").write_text('[dns]\nport=53532\n', encoding="utf-8")
    from hlidac.__main__ import Services
    return Services(str(tmp_path))


@pytest.fixture()
def client(svc):
    from hlidac.web.app import create_app
    c = TestClient(create_app(svc))
    c.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    return c


def test_version_is_semver_and_single_source():
    assert re.fullmatch(r"\d+\.\d+\.\d+", hlidac.__version__)
    py = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert 'dynamic = ["version"]' in py and 'attr = "hlidac.__version__"' in py
    assert not re.search(r'^version\s*=\s*"', py, re.M)          # verze napevno jen v __init__.py
    src = (ROOT / "hlidac" / "__init__.py").read_text(encoding="utf-8")
    assert re.search(hlidac.VERSION_RE, src, re.M).group(1) == hlidac.__version__


def test_current_version_has_changelog_entry():
    entries = hlidac.changelog()
    assert entries and entries[0]["version"] == hlidac.__version__
    assert entries[0]["date"] and entries[0]["items"]
    # nadpis, který není číslo verze, začíná vlastní sekci (dřív se jeho odrážky připsaly k 1.0.0)
    old = [e for e in entries if e["version"].startswith("Před verzí")]
    assert len(old) == 1 and old[0]["items"]
    assert not any("DNS senzor celé domácnosti" in i for i in entries[0]["items"])


def test_changelog_is_packaged():
    py = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert '"data/*"' in py and (ROOT / "hlidac" / "data" / "CHANGELOG.md").exists()


def test_changelog_missing_or_huge_is_empty(monkeypatch, tmp_path):
    fake = tmp_path / "hlidac"
    (fake / "data").mkdir(parents=True)
    monkeypatch.setattr(hlidac, "__file__", str(fake / "__init__.py"))
    assert hlidac.changelog() == []
    (fake / "data" / "CHANGELOG.md").write_text("## 9.9.9 – dnes\n" + "- x\n" * 200_000, encoding="utf-8")
    assert hlidac.changelog() == []


def test_changelog_parses_wrapped_items(monkeypatch, tmp_path):
    fake = tmp_path / "hlidac"
    (fake / "data").mkdir(parents=True)
    (fake / "data" / "CHANGELOG.md").write_text(
        "# Nadpis\n\n## 1.1.0 – 1. 1. 2027\n\n- první\n  pokračování\n- druhá\n\n## 1.0.0\n- stará\n"
        "## Dřív bez čísla\n- pravěk\n",
        encoding="utf-8")
    monkeypatch.setattr(hlidac, "__file__", str(fake / "__init__.py"))
    assert hlidac.changelog() == [
        {"version": "1.1.0", "date": "1. 1. 2027", "items": ["první pokračování", "druhá"]},
        {"version": "1.0.0", "date": "", "items": ["stará"]},
        {"version": "Dřív bez čísla", "date": "", "items": ["pravěk"]}]


def test_changes_page(client):
    r = client.get("/zmeny")
    assert r.status_code == 200 and hlidac.__version__ in r.text and "tahle verze běží" in r.text
    assert 'href="/zmeny"' in client.get("/").text


def test_changes_page_escapes_content(client, monkeypatch):
    monkeypatch.setattr(hlidac, "changelog", lambda: [
        {"version": "1.0.0", "date": "", "items": ["<script>alert(1)</script>"]}])
    html = client.get("/zmeny").text
    assert "<script>alert(1)</script>" not in html and "&lt;script&gt;" in html


def test_changes_page_without_changelog(client, monkeypatch):
    monkeypatch.setattr(hlidac, "changelog", lambda: [])
    r = client.get("/zmeny")
    assert r.status_code == 200 and "není k dispozici" in r.text


# ---------------------------------------------------------------- číslo předchozí verze

def _release(app: Path, name: str, init: str | None, py: str = "python3.13") -> None:
    d = app / "releases" / name / "venv" / "lib" / py / "site-packages" / "hlidac"
    d.mkdir(parents=True)
    if init is not None:
        (d / "__init__.py").write_text(init, encoding="utf-8")


def test_release_version_reads_number(tmp_path):
    _release(tmp_path, "20261210-0300-abc", '"""x"""\n__version__ = "1.2.3"\n')
    assert update.release_version("20261210-0300-abc", tmp_path) == "1.2.3"


def test_release_version_old_or_broken(tmp_path):
    _release(tmp_path, "stara", None)
    _release(tmp_path, "rozbita", '__version__ = nic()\n')
    _release(tmp_path, "velka", '__version__ = "9.9.9"\n' + "#" * 70_000)
    for name in ("stara", "rozbita", "velka", "neni", None, "../venv", ".skryta"):
        assert update.release_version(name, tmp_path) is None


def test_version_does_not_decide_updates():
    """O aktualizaci rozhoduje commit na stabilni - číslo verze do is_newer nesmí."""
    import inspect
    src = inspect.getsource(update.is_newer) + (ROOT / "scripts" / "linux" / "update.sh").read_text(encoding="utf-8")
    assert "__version__" not in src and "release_version" not in src


# ---------------------------------------------------------------- návrat zpět se stejnou DB

def test_migrations_only_add():
    from hlidac.db import MIGRATIONS
    for version, table, column, definition, backfill in MIGRATIONS:
        d = definition.upper()
        assert "NOT NULL" not in d or "DEFAULT" in d, (table, column)
        for sql in (definition, backfill or ""):
            assert not re.search(r"\b(DROP|RENAME|DELETE)\b", sql.upper()), (table, column)


# ---------------------------------------------------------------- instalace

def test_install_works_from_root_dir():
    """Python spuštěný ve složce se staženým Hlídačem importoval jeho zdrojáky a nechával tam __pycache__ roota."""
    sh = (ROOT / "scripts" / "linux" / "install.sh").read_text(encoding="utf-8")
    src_found = sh.index('ok "Zdroj: $SRC"')
    first_py = sh.index('"$NEWPY" -I -c')
    cd_root = sh.index("\ncd /\n", src_found)
    assert src_found < cd_root < first_py


def test_install_update_message_differs():
    sh = (ROOT / "scripts" / "linux" / "install.sh").read_text(encoding="utf-8")
    i = sh.index('if [ -n "$PREV" ] && [ "$SVC_OK" = 1 ]; then\n    # aktualizace: heslo')
    assert "Co je nového" in sh[i:i + 600] and "Další kroky" in sh[i:]


# ---------------------------------------------------------------- spotřeba dat: nemožné skoky počítadla

def test_lte_delta_rejects_impossible_jump():
    from hlidac.traffic import lte_delta
    assert lte_delta(1_000_000_000, 900_000_000, 60) == 100_000_000        # 100 MB za minutu: v pořádku
    assert lte_delta(350_000_000_000, 0, 60) is None                       # 350 GB za minutu po přečtené 0
    assert lte_delta(5_000_000, 350_000_000_000, 60) == 5_000_000          # restart routeru: od nuly
    assert lte_delta(1, None, 60) is None and lte_delta(1, 0, 0) is None
    # po dlouhé přestávce (Hlídač neběžel 9 h) je velký přírůstek uvěřitelný
    assert lte_delta(20_000_000_000, 0, 9 * 3600) == 20_000_000_000


def test_record_lte_skips_glitch(svc):
    from hlidac import traffic
    with svc.db.session() as conn:
        traffic.record_lte(conn, 1000, 350_000_000_000)
        assert traffic.record_lte(conn, 1060, 0) == 0                     # chyba čtení: 0
        assert traffic.record_lte(conn, 1120, 350_000_100_000) is None    # ne 350 GB za minutu
        assert traffic.record_lte(conn, 1180, 350_000_200_000) == 100_000


def test_old_glitch_recomputed_on_start(tmp_path):
    (tmp_path / "hlidac.toml").write_text('[dns]\nport=53533\n', encoding="utf-8")
    from hlidac.__main__ import Services
    s = Services(str(tmp_path))
    with s.db.session() as conn:     # data ze starší verze: skok uložený bez kontroly
        for ts, total, delta in [(1000, 350_000_000_000, None), (1060, 0, 0), (1120, 350_000_100_000, 350_000_100_000)]:
            conn.execute("INSERT INTO lte_traffic(ts, total_bytes, delta_bytes, span, own_bytes) VALUES(?,?,?,60,0)",
                         (ts, total, delta))
    s.db.set_setting("traffic_fix_version", "")
    s2 = Services(str(tmp_path))
    with s2.db.session() as conn:
        assert conn.execute("SELECT delta_bytes FROM lte_traffic WHERE ts=1120").fetchone()[0] is None
    from hlidac import traffic
    assert s2.db.get_setting("traffic_fix_version") == traffic.TRAFFIC_FIX_VERSION


def test_python_never_imports_from_current_dir():
    """Smoke test i dotazy na verzi spouští nainstalovaný Python s -I (nezávisle na cwd)."""
    rel = (ROOT / "scripts" / "linux" / "releases.sh").read_text(encoding="utf-8")
    sh = (ROOT / "scripts" / "linux" / "install.sh").read_text(encoding="utf-8")
    assert '"$venv/bin/python" -I -m hlidac' in rel
    assert '"$NEWPY" -c' not in sh and '"$NEWPY" -I -c' in sh


def test_update_message_only_when_service_ok():
    sh = (ROOT / "scripts" / "linux" / "install.sh").read_text(encoding="utf-8")
    assert 'if [ -n "$PREV" ] && [ "$SVC_OK" = 1 ]; then' in sh
    assert sh.count("Aktualizace hotová") == 1
