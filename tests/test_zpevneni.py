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
    assert r.status_code == 400 and "Tuto adresu Hlídač nezná" in r.text
    assert not svc.db.get_setting("password_hash")
    assert c.get("/login").status_code == 400


def test_rejected_page_links_to_real_address_and_hides_host(svc, monkeypatch):
    from hlidac import netutil
    monkeypatch.setattr(netutil, "local_ip", lambda: "192.168.1.50")
    c = TestClient(app(svc), base_url="http://evil.example:8080")
    r = c.get("/", headers={"Host": "evil.example:8080<script>"})
    assert "http://192.168.1.50:8080/" in r.text and "http://localhost:8080/" in r.text
    assert "evil" not in r.text and "<script>" not in r.text


def test_fqdn_hostname_short_name_allowed(svc, monkeypatch):
    monkeypatch.setattr(socket, "gethostname", lambda: "PC.domena")
    for h in ("pc", "pc.local", "pc.domena", "pc.home"):
        assert TestClient(app(svc), base_url=f"http://{h}").get("/login").status_code == 200, h


@pytest.mark.parametrize("host", ["[::1]evil.example", "[::1]:80x", "localhost:abc", "localhost:8080:1", ""])
def test_malformed_hosts_rejected(svc, host):
    c = TestClient(app(svc))
    assert c.get("/login", headers={"Host": host}).status_code == 400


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
    from urllib.parse import unquote
    loc = r.headers["location"]
    assert loc.startswith("/router?msg=") and loc.endswith("#nastaveni")      # od 1.22.0 stránka Router
    assert "zadej znovu heslo" in unquote(loc) and "utocnik" not in loc
    c.post("/connection/settings", data=form(router_url="http://192.168.0.1", password="nove"))
    assert svc.db.get_setting("lte_router_password") == "nove"                   # nová adresa + nové heslo


@pytest.mark.parametrize("url,kept", [("http://192.168.0.1/", True), ("HTTP://192.168.0.1:80", True),
                                      ("192.168.0.1", True), ("http://192.168.0.1:8443", False),
                                      ("https://192.168.0.1", False), ("http://192.168.0.2", False)])
def test_router_url_normalized(svc, url, kept):
    c = logged_in(svc)
    c.post("/connection/settings", data=form(router_url="http://192.168.0.1", password="heslo"))
    c.post("/connection/settings", data=form(router_url=url))
    assert (svc.db.get_setting("lte_router_password") == "heslo") is kept


# ------------------------------------------------------------------ hádání hesla zevnitř GUI

def test_password_checks_inside_gui_are_rate_limited(svc):
    from hlidac import backup
    c = logged_in(svc)
    svc.backup_if_due(force=True)
    name = backup.list_backups(svc.cfg.home)[0]["name"]
    for _ in range(5):
        r = c.post("/settings/backup/download", data={"name": name, "password": "spatne"})
        assert r.content[:2] != b"\x1f\x8b"
    r = c.post("/settings/backup/download", data={"name": name, "password": PW["password"]})
    assert r.content[:2] != b"\x1f\x8b" and "Příliš mnoho" in r.text      # ani správné heslo hned
    r = c.post("/settings/password", data={"old": PW["password"], "new": "noveheslo123"})
    assert "Příliš mnoho" in r.text and svc.db.get_setting("password_hash")
    c.post("/logout")
    assert c.post("/login", data={"password": PW["password"]}).status_code == 429      # stejné počítadlo


# ------------------------------------------------------------------ S1: install.sh a symlinky

def test_install_refuses_symlinks_in_service_dirs():
    text = (ROOT / "scripts/linux/install.sh").read_text(encoding="utf-8")
    assert '[ -L "$DATA_DIR" ] && die' in text
    # vše uvnitř datového adresáře dělá uživatel služby (žádné install -d / chmod / sed / python jako root)
    assert 'as_svc() { (cd / && runuser -u "$SVC_USER" -- "$@"); }' in text
    assert 'as_svc mkdir -p -m 0700 "$DATA_DIR/aktualizace"' in text
    assert 'install -d -o "$SVC_USER" -g "$SVC_USER" -m 0700 "$DATA_DIR/aktualizace"' not in text
    assert 'as_svc find "$DATA_DIR"' in text and 'as_svc sed -i' in text
    assert 'as_svc "$NEWPY" -I - "$TOML"' in text and "O_EXCL" in text
    assert 'as_svc env HLIDAC_HOME="$DATA_DIR" "$NEWPY" -I -' in text
    assert text.index('-execdir chown -h "$SVC_USER:$SVC_USER" {} +') < text.index('as_svc "$NEWPY" -I - "$TOML"')
    assert 'chown -R "$SVC_USER:$SVC_USER" "$DATA_DIR"' not in text      # souboj se zanikajícími -shm/-wal (1.35.1)
    assert 'Nepodařilo se nastavit vlastníka souborů' in text and "-print -quit" in text
    assert "-ignore_readdir_race" in text and "Nepodařilo se ověřit vlastníka souborů" in text
    assert 'Konfiguraci Hlídače nejde načíst' in text                            # read nesmí tiše skončit
    on_exit = text[text.index("on_exit() {"):text.index("trap on_exit EXIT")]
    assert "restore_managed" in on_exit and 'declare -F restore_managed' in on_exit
    upd = (ROOT / "scripts/linux/update.sh").read_text(encoding="utf-8")
    assert 'runuser -u hlidac -- "$VENV/bin/python" -I - "$DATA_DIR/hlidac.db"' in upd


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


def test_firewall_povoli_meteostanici_a_cidla_a_odinstalace_je_ukliti():
    """Bez pravidel ufw by data ze stanice (8091) a čidel (8092) na Linuxu nedošla. Jen z místní
    sítě, chyba nesmí zastavit instalaci a odinstalace musí pravidla zase smazat."""
    inst = (ROOT / "scripts/linux/install.sh").read_text(encoding="utf-8")
    uninst = (ROOT / "scripts/linux/uninstall.sh").read_text(encoding="utf-8")
    assert '"8091/tcp:Hlidac Ecowitt" "8092/tcp:Hlidac cidla"' in inst
    assert '|| warn "Pravidlo firewallu pro port $port se nepodařilo přidat"' in inst
    assert inst.count('ufw allow from "$LAN_NET" to any port') == 2          # nikdy ne z celého světa
    assert "comment 'Hlidac (DNS|web|Ecowitt|cidla)'" in uninst


def test_workflow_instalace_nepouziva_negaci_ktera_pod_bash_e_nic_nekontroluje():
    wf = (ROOT / ".github/workflows/linux-instalace.yml").read_text(encoding="utf-8")
    assert not [ln for ln in wf.splitlines() if ln.strip().startswith("! ")]
    assert wf.count('bash "$RUNNER_TEMP/ufw_check.sh"') >= 2                # i po opakované instalaci
    inst = (ROOT / "scripts/linux/install.sh").read_text(encoding="utf-8")
    uninst = (ROOT / "scripts/linux/uninstall.sh").read_text(encoding="utf-8")
    import re
    comments = set(re.findall(r":Hlidac (\w+)\"", inst))
    allowed = re.search(r"comment 'Hlidac \(([^)]*)\)'", uninst).group(1).split("|")
    assert comments and comments <= set(allowed)                             # odinstalace smaže vše, co instalace přidá


# ------------------------------------------------------------------ 5b: přístup přes Tailscale
def test_tailscale_ip_projde_jmeno_jen_kdyz_je_povolene(tmp_path, monkeypatch):
    """Z mobilu přes Tailscale: IP 100.x jde bez nastavení; jméno *.ts.net jen v allowed_hosts."""
    monkeypatch.delenv("HLIDAC_WEB_ALLOWED_HOSTS")
    from hlidac.__main__ import Services
    s = Services(str(tmp_path))
    ts_ip, ts_name = "100.101.102.103", "pc.tailnet-1234.ts.net"
    assert TestClient(app(s), base_url=f"http://{ts_ip}:8080").get("/login").status_code == 200
    assert TestClient(app(s), base_url=f"http://{ts_name}:8080").get("/login").status_code == 400
    (tmp_path / "hlidac.toml").write_text(f'[web]\nallowed_hosts = ["{ts_name}"]\n', encoding="utf-8")
    s = Services(str(tmp_path))
    assert TestClient(app(s), base_url=f"http://{ts_name}:8080").get("/login").status_code == 200


def test_heslo_nejde_nastavit_pres_tailscale(svc):
    """První heslo jen z počítače, kde Hlídač běží - ne z mobilu přes Tailscale (100.x)."""
    c = TestClient(app(svc), base_url="http://100.101.102.103:8080", client=("100.101.102.103", 50000))
    r = c.post("/setup", data=PW, headers={"Origin": "http://100.101.102.103:8080"}, follow_redirects=False)
    assert not svc.db.get_setting("password_hash")
    assert r.status_code != 303


def test_zamek_knihoven_pokryva_zavislosti_a_instalace_ho_pouziva():
    """Uživatel má dostat verze knihoven, které prošly testy (posudek 6. 12. 2026)."""
    import tomllib
    from packaging.requirements import Requirement
    from packaging.version import Version
    deps = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["dependencies"]
    pins = {}
    for line in (ROOT / "requirements.lock").read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].split(";", 1)[0].strip()
        if line:
            name, _, ver = line.partition("==")
            assert ver, f"v zámku musí být přesná verze: {line}"
            pins[name.lower().replace("_", "-")] = ver
    for d in deps:
        r = Requirement(d)
        name = r.name.lower().replace("_", "-")
        assert name in pins, f"{name} chybí v requirements.lock"
        assert Version(pins[name]) in r.specifier, f"{name}=={pins[name]} neodpovídá {r.specifier}"
    inst = (ROOT / "scripts/linux/install.sh").read_text(encoding="utf-8")
    assert 'LOCK=(-c "$SRC/requirements.lock")' in inst and '"${PIP[@]}" install "${LOCK[@]}" "$TMP/build"' in inst
    assert 'pip install -c requirements.lock -e ".[dev]"' in (ROOT / ".github/workflows/tests.yml").read_text(encoding="utf-8")


def test_zamek_je_cisty_a_uplny_pro_tuto_platformu():
    """Zámek: jen jména a přesné verze (žádné URL, -e, hlidac) a všechny tranzitivní závislosti
    nainstalovaného Hlídače pro tuhle platformu."""
    from importlib.metadata import PackageNotFoundError, distribution
    from packaging.requirements import Requirement
    text = (ROOT / "requirements.lock").read_text(encoding="utf-8")
    pins = set()
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        assert not line.startswith("-") and not any(x in line for x in ("git+", "://", "@")), raw
        assert "==" in line, raw
        name = line.split("==", 1)[0].strip().lower().replace("_", "-")
        assert name != "hlidac", raw
        pins.add(name)
    seen, todo = set(), ["hlidac"]
    while todo:
        name = todo.pop()
        try:
            dist = distribution(name)
        except PackageNotFoundError:
            continue
        for req in dist.requires or []:
            r = Requirement(req)
            if r.marker and not r.marker.evaluate({"extra": ""}):
                continue
            n = r.name.lower().replace("_", "-")
            if n not in seen:
                seen.add(n)
                todo.append(n)
    missing = sorted(seen - pins)
    assert not missing, f"v requirements.lock chybí: {missing}"


def _blok_vlastnika(text: str) -> str:
    """Blok s kontrolou vlastníka z install.sh (od definice funkce `vlastnik` po konec `fi`)."""
    od = text.index("vlastnik() {")
    return text[od:text.index("\nfi\n", od) + 4]


def test_blok_vlastnika_meni_jen_cizi_soubory_a_nesaha_pres_symlink(tmp_path):
    """Skutečný běh bloku (jen jako root, jinak chown nejde): symlink se změní sám, jeho cíl ne."""
    import os
    import subprocess
    if os.geteuid() != 0:
        pytest.skip("potřebuje root (chown)")
    import grp
    import pwd
    jmeno = None                      # uživatel služby má stejnojmennou skupinu (hlidac:hlidac)
    for kandidat in ("daemon", "bin", "sys"):
        try:
            uid, gid = pwd.getpwnam(kandidat).pw_uid, grp.getgrnam(kandidat).gr_gid
            jmeno = kandidat
            break
        except KeyError:
            continue
    if jmeno is None:
        pytest.skip("není uživatel se stejnojmennou skupinou")
    data, mimo = tmp_path / "data", tmp_path / "mimo"
    (data / "sub").mkdir(parents=True)
    mimo.mkdir()
    (data / "a").write_text("x")
    (data / "sub" / "b").write_text("x")
    (mimo / "cizi").write_text("x")
    os.symlink(mimo, data / "odkaz")
    script = ("die() { echo \"$*\" >&2; exit 1; }\n"
              f"DATA_DIR={data}\nSVC_USER={jmeno}\n" + _blok_vlastnika(
                  (Path(__file__).resolve().parents[1] / "scripts/linux/install.sh").read_text(encoding="utf-8")))
    r = subprocess.run(["bash", "-euo", "pipefail", "-c", script], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert os.lstat(data / "a").st_uid == uid and os.lstat(data / "sub" / "b").st_uid == uid
    assert os.lstat(data / "odkaz").st_uid == uid                 # odkaz sám ano (chown -h)
    assert os.stat(mimo / "cizi").st_uid == 0                     # cíl odkazu ne
