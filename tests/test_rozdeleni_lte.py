"""Logika mobilní buňky je oddělená z lte.py do lte_bunka.py. lte.py jména re-exportuje (tytéž objekty),
moduly jdou načíst v libovolném pořadí a lte_bunka nezávisí na ničem, co pracuje s heslem k routeru."""
import ast
import subprocess
import sys
from pathlib import Path

from hlidac import lte, lte_bunka

PRESUNUTO = ("CELL_PREFIX", "CELL_ID_NAMES", "CELL_EXTRA_NAMES", "CELL_STRONG", "CELL_EMPTY", "CELL_RETRY",
             "CELL_ERRORS", "CELL_GAP", "EARFCN_BANDS", "RSRP_JUMP_DB", "RSRP_JUMP_WINDOW", "_cell_name",
             "cell_fields", "cell_id_fields", "cell_key", "cell_strong", "earfcn_info", "cell_summary",
             "rsrp_jumps", "read_cell", "record_cell")


def test_moduly_jdou_nacist_v_libovolnem_poradi():
    for first, second in (("hlidac.lte_bunka", "hlidac.lte"), ("hlidac.lte", "hlidac.lte_bunka")):
        subprocess.run([sys.executable, "-c", f"import {first}; import {second}"], check=True)


def test_reexporty_jsou_tytez_objekty():
    for name in PRESUNUTO:
        assert getattr(lte, name) is getattr(lte_bunka, name), name


def test_lte_bunka_neimportuje_nic_s_hesly():
    tree = ast.parse(Path(lte_bunka.__file__).read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            imported.add(("." * node.level) + (node.module or ""))
    assert imported <= {"__future__", "json", "re", "statistics"}, imported
    for name in ("RouterSignal", "RouterLoginError", "RouterAuthError", "auth_pause_key", "LteMonitor",
                 "load_settings", "LteSettings"):
        assert not hasattr(lte_bunka, name), name
        assert getattr(lte, name).__module__ == "hlidac.lte", name
