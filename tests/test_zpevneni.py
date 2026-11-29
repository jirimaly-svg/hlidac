"""Bezpečnostní zpevnění (posudek S1, S2, S3)."""
import socket
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from hlidac.config import load_config

ROOT = Path(__file__).resolve().parents[1]
PW = {"password": "tajneheslo", "password2": "tajneheslo"}


@pytest.fixture()
def svc(tmp_path):
    (tmp_path / "hlidac.toml").write_text('[dns]\nport=53530\n', encoding="utf-8")
    from hlidac.__main__ import Services
    return Services(str(tmp_path))


def app(svc):
    from hlidac.web.app import create_app
    return create_app(svc)


# ------------------------------------------------------------------ S2: Host / DNS rebinding

def test_dns_rebinding_cannot_set_first_password(svc):
    """Přesně pokus z posudku: cizí stránka přesměruje svou doménu na 127.0.0.1 a pošle
    POST /setup s Origin = Host = evil.example. Dřív tím nastavila vlastní heslo."""
    c = TestClient(app(svc), base_url="http://evil.example:8080")
    r = c.post("/setup", data=PW, headers={"Origin": "http://evil.example:8080"}, follow_redirects=False)
    assert r.status_code == 400 and "tuto adresu neznám" in r.text
    assert not svc.db.get_setting("password_hash")
    assert c.get("/login").status_code == 400


@pytest.mark.parametrize("host", ["127.0.0.1:8080", "192.168.1.50:8080", "192.168.1.50", "localhost:8080",
                                  "[::1]:8080", "hlidac.localhost", socket.gethostname() + ":8080",
                                  socket.gethostname() + ".local"])
def test_allowed_hosts(svc, host):
    c = TestClient(app(svc), base_url=f"http://{host}")
    assert c.get("/login", headers={"Host": host}).status_code == 200


def test_configured_host_name(tmp_path, monkeypatch):
    monkeypatch.delenv("HLIDAC_WEB_ALLOWED_HOSTS")
    (tmp_path / "hlidac.toml").write_text('[web]\nallowed_hosts = ["Hlidac.LAN."]\n', encoding="utf-8")
    from hlidac.__main__ import Services
    s = Services(str(tmp_path))
    assert s.cfg.web_allowed_hosts == ["hlidac.lan"]
    c = TestClient(app(s), base_url="http://hlidac.lan:8080")
    assert c.get("/login").status_code == 200
    assert TestClient(app(s), base_url="http://jiny.lan").get("/login").status_code == 400


def test_bad_allowed_hosts_value(tmp_path, monkeypatch):
    monkeypatch.delenv("HLIDAC_WEB_ALLOWED_HOSTS")
    (tmp_path / "hlidac.toml").write_text('[web]\nallowed_hosts = ["http://x/y"]\n', encoding="utf-8")
    cfg = load_config(tmp_path)
    assert cfg.web_allowed_hosts == [] and any("allowed_hosts" in e for e in cfg.errors)


# ------------------------------------------------------------------ S3: heslo k routeru

def logged_in(svc):
    c = TestClient(app(svc))
    c.post("/setup", data=PW)
    return c


def form(**kw):
    base = {"enabled": "1", "router_url": "http://192.168.1.1", "interval": "60", "speedtest_minutes": "180",
            "speedtest_mb": "10"}
    return base | kw


def test_router_password_not_sent_to_new_address(svc):
    c = logged_in(svc)
    c.post("/connection/settings", data=form(password="tajne-routerove"))
    assert svc.db.get_setting("lte_router_password") == "tajne-routerove"
    c.post("/connection/settings", data=form())                                  # stejná adresa: heslo zůstane
    assert svc.db.get_setting("lte_router_password") == "tajne-routerove"
    r = c.post("/connection/settings", data=form(router_url="http://utocnik.example"), follow_redirects=False)
    assert svc.db.get_setting("lte_router_password") == ""                       # na cizí adresu nepůjde
    assert "zadej+znovu+heslo" in r.headers["location"]
    c.post("/connection/settings", data=form(router_url="http://192.168.0.1", password="nove"))
    assert svc.db.get_setting("lte_router_password") == "nove"                   # nová adresa + nové heslo


# ------------------------------------------------------------------ S1: install.sh a symlinky

def test_install_refuses_symlinks_in_service_dirs():
    text = (ROOT / "scripts/linux/install.sh").read_text(encoding="utf-8")
    assert '[ -L "$DATA_DIR/aktualizace" ] && rm -f "$DATA_DIR/aktualizace"' in text
    assert text.index('[ -L "$DATA_DIR/aktualizace" ]') < text.index('install -d -o "$SVC_USER" -g "$SVC_USER" -m 0700 "$DATA_DIR/aktualizace"')
    assert '[ -L "$DATA_DIR" ] && die' in text and '[ -L "$TOML" ] && die' in text
    # konfiguraci (zapisuje pojistku do datového adresáře) čte uživatel služby, ne root
    i = text.index("from hlidac.config import load_config\nc = load_config()")
    assert 'runuser -u "$SVC_USER" -- env HLIDAC_HOME="$DATA_DIR" "$NEWPY"' in text[i - 300:i]
    assert text.index('chown -R "$SVC_USER:$SVC_USER" "$DATA_DIR"') < i


@pytest.mark.skipif(not hasattr(__import__("os"), "symlink"), reason="symlinky")
def test_install_d_follows_symlink_which_is_why_we_check(tmp_path):
    """Důvod opravy S1: `install -d` na existující symlink nevytvoří adresář, ale nechá odkaz."""
    import shutil
    import subprocess
    if not shutil.which("install"):
        pytest.skip("install(1) chybí")
    target = tmp_path / "cizi"
    target.mkdir()
    (tmp_path / "aktualizace").symlink_to(target)
    subprocess.run(["install", "-d", "-m", "0700", str(tmp_path / "aktualizace")], check=True)
    assert (tmp_path / "aktualizace").is_symlink() and oct(target.stat().st_mode)[-3:] == "700"
