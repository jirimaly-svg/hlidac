"""Kontrola nového firmwaru routeru na stránce TP-Link (jen upozornění, nic se neinstaluje)."""
import io
import json
import urllib.error

import pytest
from fastapi.testclient import TestClient

from hlidac import fwcheck, notify
from hlidac.__main__ import Services
from hlidac.web import app as webapp

# zkrácená podoba stránky https://www.tp-link.com/cz/support/download/archer-mr600/v5/ (30. 11. 2026)
PAGE = """
<div class="product-name">Archer MR600 V5</div>
<table class="download-resource-table">
<tr><th class="download-resource-name">Archer MR600(EU)_V5_1.9.0 Build 260805</th>
<td><a href="https://static.tp-link.com/upload/firmware/2026/202609/20260902/Archer_MR600v5_1.9.0 Build 260805.zip">Stáhnout</a></td></tr>
</table>
<table><tr><th>Archer MR600(EU)_V5_1.7.0 Build 260518</th>
<td><a href="https://static.tp-link.com/upload/firmware/2026/202606/20260605/Archer_MR600v5_1.7.0_Build_260518.zip">Stáhnout</a></td></tr></table>
<table><tr><th>Archer MR600(EU)_V5_240830</th>
<td><a href="https://static.tp-link.com/upload/firmware/2025/202504/20250416/Archer_MR600v5_1.1.0%20Build%20240830.zip">Stáhnout</a></td></tr></table>
<div class="related">Deco X50 firmware 2.0.0 Build 270101</div>
"""
ROUTER_FW = {"model": "Archer MR600", "hardware": "Archer MR600 v5.0 00000001",
             "version": "1.7.0 0.9.1 v0001.0 Build 260518 Rel.67803n"}


class Resp(io.BytesIO):
    def __enter__(self): return self
    def __exit__(self, *a): return False


@pytest.fixture
def svc(tmp_path):
    return Services(str(tmp_path))


@pytest.fixture
def web(monkeypatch):
    seen = {"urls": [], "page": PAGE, "fail": None}

    def fake(req, timeout):
        seen["urls"].append(req.full_url)
        if seen["fail"]:
            raise seen["fail"]
        return Resp(seen["page"].encode())
    monkeypatch.setattr(fwcheck.urllib.request, "urlopen", fake)
    return seen


def _router(svc, fw=ROUTER_FW):
    svc.db.set_setting("router_config", json.dumps({"ts": 1, "firmware": fw}))


def _alerts(svc):
    with svc.db.session() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM alerts WHERE type='router_firmware'")]


def test_parse_versions_newest_first_and_only_model():
    v = fwcheck.parse_versions(PAGE, "archer-mr600")
    assert [x["build"] for x in v] == ["260805", "260518", "240830"]
    assert v[0] == {"version": "1.9.0", "build": "260805"}
    assert all(x["build"] != "270101" for x in v)      # Deco ze „souvisejících produktů“ se nepočítá
    assert fwcheck.parse_versions("<html>nic</html>", "archer-mr600") == []


def test_installed_and_model_slug():
    assert fwcheck.parse_installed(ROUTER_FW["version"]) == {"version": "1.7.0", "build": "260518"}
    assert fwcheck.parse_installed("neznámé") is None
    assert fwcheck.model_slug(ROUTER_FW) == ("archer-mr600", "v5")
    assert fwcheck.model_slug(None) == fwcheck.DEFAULT_MODEL
    assert fwcheck.model_slug({"model": "../evil", "hardware": "v5"}) == fwcheck.DEFAULT_MODEL
    assert fwcheck.is_newer({"version": "1.9.0", "build": "260805"}, {"version": "1.7.0", "build": "260518"})
    assert not fwcheck.is_newer({"version": "1.7.0", "build": "260518"}, {"version": "1.7.0", "build": "260518"})


def test_disabled_by_default_no_outbound(svc, web):
    _router(svc)
    assert fwcheck.daily_check(svc.db, 100_000) is None
    assert web["urls"] == []                           # bez zapnutí žádné spojení ven


def test_daily_check_notifies_once_per_version(svc, web):
    _router(svc)
    svc.db.set_setting("fwcheck_enabled", "1")
    st = fwcheck.daily_check(svc.db, 100_000)
    assert st["newer"] is True and st["latest"]["build"] == "260805"
    assert web["urls"] == ["https://www.tp-link.com/cz/support/download/archer-mr600/v5/"]
    assert fwcheck.daily_check(svc.db, 100_500) is None          # jednou denně
    fwcheck.daily_check(svc.db, 100_000 + 86400)                 # stejná verze -> bez nového upozornění
    alerts = _alerts(svc)
    assert len(alerts) == 1 and "1.9.0" in alerts[0]["title"] and alerts[0]["severity"] == "info"
    assert json.loads(alerts[0]["detail"])["stažení"].startswith("https://www.tp-link.com/")


def test_up_to_date_and_unknown_installed(svc, web):
    svc.db.set_setting("fwcheck_enabled", "1")
    st = fwcheck.check(svc.db, 1)                                 # router ještě nezkontrolovaný
    assert st["installed"] is None and st["newer"] is None and not _alerts(svc)
    _router(svc, dict(ROUTER_FW, version="1.9.0 0.9.1 v0001.0 Build 260805 Rel.1n"))
    assert fwcheck.check(svc.db, 2)["newer"] is False and not _alerts(svc)


def test_po_aktualizaci_routeru_se_hned_zmeni_stav(svc, web):
    _router(svc)
    svc.db.set_setting("fwcheck_enabled", "1")
    assert fwcheck.daily_check(svc.db, 100_000)["newer"] is True
    # uživatel router aktualizoval; hodinové čtení routeru uložilo novou verzi
    _router(svc, dict(ROUTER_FW, version="1.9.0 0.9.1 v0001.0 Build 260805 Rel.1n"))
    st = fwcheck.load_state(svc.db)
    assert st["installed"] == {"version": "1.9.0", "build": "260805"} and st["newer"] is False
    n = len(web["urls"])
    assert fwcheck.daily_check(svc.db, 100_500)["newer"] is False   # nečeká se celý den
    assert len(web["urls"]) == n + 1
    assert fwcheck.daily_check(svc.db, 100_600) is None             # a pak zase jednou denně


def test_errors_are_stored_not_raised(svc, web):
    _router(svc)
    web["fail"] = urllib.error.URLError("offline")
    st = fwcheck.check(svc.db, 5)
    assert "není dostupná" in st["error"] and not _alerts(svc)
    web["fail"], web["page"] = None, "<html>předělaná stránka</html>"
    assert "nenašel" in fwcheck.check(svc.db, 6)["error"]
    with pytest.raises(RuntimeError):
        fwcheck.fetch_page("https://evil.example/")


def test_notify_always_wanted_and_formatted():
    st = notify.NotifySettings(channel="telegram", ntfy_url="", ntfy_token="", tg_token="", tg_chat="",
                               detail="full", new_device=False, malware=False, domains=False, router=False,
                               sms=False, health=False, outage_min=0, data_daily_mb=0)
    a = {"type": "router_firmware", "severity": "info", "ts": 1_700_000_000,
         "title": "Pro router je nový firmware 1.9.0 (Build 260805)",
         "detail": json.dumps({"stažení": "https://www.tp-link.com/cz/support/download/archer-mr600/v5/"})}
    assert notify.wanted(a, st)
    title, body = notify.format_alert(a, st)
    assert "Nový firmware" in title and "tp-link.com" in body


def test_web_toggle_and_settings(svc, web):
    _router(svc)
    c = TestClient(webapp.create_app(svc))
    c.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    assert "Jednou denně zkontrolovat stránku TP-Link" in c.get("/router").text     # od 1.22.0 na stránce Router
    r = c.post("/settings/router-firmware", data={"enabled": "1", "action": "save"})
    assert "zapnuta" in r.text and fwcheck.enabled(svc.db)
    fwcheck.check(svc.db, 10)
    page = c.get("/router").text
    assert "1.9.0" in page and "novější verze" in page
    assert "stránka s firmwarem" in c.get("/alerts").text
    r = c.post("/settings/router-firmware", data={"action": "save"})
    assert "vypnuta" in r.text and not fwcheck.enabled(svc.db)
