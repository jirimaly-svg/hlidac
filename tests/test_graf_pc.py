"""Grafy čidla herního PC: každá jednotka má vlastní graf (spouští skutečnou funkci v node, když je)."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from hlidac import sensors

APP_JS = Path(__file__).parents[1] / "hlidac" / "web" / "static" / "app.js"
KLICE = ["procesor_pct", "pamet_pct", "teplota_procesoru", "teplota_grafiky", "ventilator_procesoru_rpm",
         "ventilator_deska3_rpm", "prikon_grafiky_w", "disk_pct"]


def test_nazvy_a_jednotky():
    assert sensors.METRICS["teplota_grafiky"] == ("teplota grafiky", "°C")
    assert sensors.METRICS["ventilator_skrin1_rpm"][1] == "ot/min"


@pytest.mark.skipif(not shutil.which("node"), reason="chybí node")
def test_ctyri_grafy_podle_jednotek():
    js = APP_JS.read_text(encoding="utf-8")
    start = js.index("function drawSensor")
    funkce = js[start:js.index("\n}\n", start) + 3]
    stub = """
const grafy = [];
const window = {Chart: true};
function Chart(el, cfg) { grafy.push(cfg.data.datasets.map(d => d.label)); }
const uzel = () => ({style: {}, appendChild() {}, insertBefore() {}, nextSibling: null});
const box = uzel(); box.parentNode = uzel();
const platno = {parentNode: box};
const document = {getElementById: () => platno, createElement: () => { const u = uzel(); u.parentNode = uzel(); return u; }};
box.parentNode.insertBefore = (n) => { n.parentNode = box.parentNode; };
"""
    series = {k: [[1000, 1], [1300, 2]] for k in KLICE}
    labels = {k: list(v) for k, v in sensors.METRICS.items()}
    kod = stub + funkce + f'drawSensor("x", {json.dumps(series)}, {json.dumps(labels)}, []);' \
        + "console.log(JSON.stringify(grafy));"
    out = subprocess.run(["node", "-e", kod], capture_output=True, text=True, check=True).stdout
    grafy = json.loads(out)
    assert [sorted(g) for g in grafy] == [
        sorted(["teplota procesoru", "teplota grafiky"]),
        sorted(["ventilátor procesoru", "ventilator_deska3_rpm"]),
        sorted(["procesor", "paměť", "zaplnění disku"]),
        ["příkon grafiky"]]
