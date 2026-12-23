"""Aktualizace z webu: kontrola verze na GitHubu, žádost pro systemd, ochrany."""
import io
import json
import urllib.error

import pytest
from fastapi.testclient import TestClient

from hlidac import update
from hlidac.__main__ import Services
from hlidac.web import app as webapp

TOKEN = "github_pat_" + "A" * 40
LATEST = {"sha": "abcdef1234567890", "commit": {"message": "Nová funkce\n\npodrobnosti",
                                                 "committer": {"date": "2026-11-28T05:00:00Z"}}}


class Resp(io.BytesIO):
    def __enter__(self): return self
    def __exit__(self, *a): return False


@pytest.fixture
def svc(tmp_path):
    return Services(str(tmp_path))


@pytest.fixture
def github(monkeypatch):
    seen = []

    def fake(req, timeout):
        seen.append(req)
        if req.headers.get("Authorization") != f"Bearer {TOKEN}":
            raise urllib.error.HTTPError(req.full_url, 404, "nf", {}, None)
        return Resp(json.dumps(LATEST).encode())
    monkeypatch.setattr(update.urllib.request, "urlopen", fake)
    return seen


def test_token_validation():
    assert update.valid_token(TOKEN) and update.valid_token("ghp_" + "x" * 36)
    assert not update.valid_token("abc") and not update.valid_token(TOKEN + "; rm -rf /")


def test_check_latest_and_newer(github):
    latest = update.check_latest(TOKEN)
    assert latest["sha"] == "abcdef1" and latest["message"] == "Nová funkce"
    assert update.is_newer(latest, "abcdef1") is False
    assert update.is_newer(latest, "1234567") is True
    assert update.is_newer(latest, "") is None
    with pytest.raises(RuntimeError, match="vlož přístupový token"):
        update.check_latest("")


def test_daily_check_notifies_once(svc, github, monkeypatch):
    monkeypatch.setattr(update, "current_commit", lambda: "1234567")
    assert update.daily_check(svc.db, 1000) is None               # bez tokenu nic
    svc.db.set_setting("update_github_token", TOKEN)
    assert update.daily_check(svc.db, 200_000)["sha"] == "abcdef1"
    assert update.daily_check(svc.db, 210_000) is None               # do druhého dne znovu ne
    update.daily_check(svc.db, 200_000 + 86400)
    with svc.db.session() as conn:
        rows = conn.execute("SELECT * FROM alerts WHERE title LIKE 'Je k dispozici%'").fetchall()
    assert len(rows) == 1


def test_web_token_check_and_run(svc, github, monkeypatch, tmp_path):
    c = TestClient(webapp.create_app(svc))
    c.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    assert "nevypadá" in c.post("/settings/update/token", data={"token": "spatny"}).text
    r = c.post("/settings/update/token", data={"token": TOKEN})
    assert "Token uložen" in r.text and "abcdef1" in r.text
    assert "Aktualizace z webu jde jen" in c.post("/settings/update/run").text   # ne-Linux instalace
    unit = tmp_path / "hlidac-update.path"
    unit.write_text("x")
    monkeypatch.setattr(update, "UPDATE_PATH_UNIT", unit)
    (svc.cfg.home / "aktualizace").mkdir()
    r = c.post("/settings/update/run")
    assert "Aktualizace spuštěna" in r.text and update.pending(svc.cfg.home)
    assert "Aktualizace běží" in c.get("/aktualizace").text      # od 1.24.0 vlastní stránka


def test_web_rollback_button(svc, monkeypatch, tmp_path):
    c = TestClient(webapp.create_app(svc))
    c.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    assert "jde jen v instalaci na Linuxu" in c.post("/settings/update/rollback").text
    unit = tmp_path / "hlidac-update.path"
    unit.write_text("x")
    monkeypatch.setattr(update, "UPDATE_PATH_UNIT", unit)
    monkeypatch.setattr(update, "STATE_FILE", tmp_path / "stav.json")
    (svc.cfg.home / "aktualizace").mkdir()
    monkeypatch.setattr(update, "previous_release", lambda app_dir=None: None)
    assert "Starší verze není" in c.post("/settings/update/rollback").text
    assert "Vrátit předchozí verzi" not in c.get("/aktualizace").text
    monkeypatch.setattr(update, "previous_release", lambda app_dir=None: "20261205-100000-bbb")
    assert "Vrátit předchozí verzi" in c.get("/aktualizace").text
    update.request_update(svc.cfg.home)                          # běží aktualizace: návrat počká
    assert "Právě běží" in c.post("/settings/update/rollback").text
    assert not (svc.cfg.home / "aktualizace" / "vratit").exists()
    (svc.cfg.home / "aktualizace" / "pozadavek").unlink()
    assert "Návrat na předchozí verzi spuštěn" in c.post("/settings/update/rollback").text
    assert (svc.cfg.home / "aktualizace" / "vratit").exists()


def test_state_file(tmp_path, monkeypatch):
    st = tmp_path / "stav.json"
    monkeypatch.setattr(update, "STATE_FILE", st)
    monkeypatch.setattr(update, "LOG_FILE", tmp_path / "log")
    assert update.last_state() is None
    st.write_text(json.dumps({"state": "failed", "message": "x", "ts": 1}))
    (tmp_path / "log").write_text("chyba pip")
    assert update.last_state()["log"] == "chyba pip"
