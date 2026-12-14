"""Heslo při změně, kam chodí upozornění (a zapnutí SMS), a instalace při zapnuté VPN."""
import os
import subprocess
import textwrap
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from hlidac import notify

ROOT = Path(__file__).resolve().parents[1]
PW = {"password": "tajneheslo", "password2": "tajneheslo"}


@pytest.fixture()
def svc(tmp_path):
    (tmp_path / "hlidac.toml").write_text('[dns]\nport=53530\n', encoding="utf-8")
    from hlidac.__main__ import Services
    return Services(str(tmp_path))


@pytest.fixture()
def client(svc):
    from hlidac.web.app import create_app
    c = TestClient(create_app(svc))
    c.post("/setup", data=PW)
    return c


def configure(svc):
    for k, v in {"notify_channel": "telegram", "notify_tg_token": "111:MOJE", "notify_tg_chat": "42",
                 "notify_sms": "0"}.items():
        svc.db.set_setting(k, v)


@pytest.mark.parametrize("change", [{"channel": "ntfy"}, {"tg_chat": "666"},
                                    {"tg_token": "999999:CIZIcizi-CIZIcizi_CIZIcizi-CIZIcizi"},
                                    {"sms_fwd": "1"}, {"channel": ""}, {"health_url": "https://hc-ping.com/cizi"}])
def test_sensitive_change_needs_password(svc, client, change):
    configure(svc)
    data = {"channel": "telegram", "detail": "full"} | change
    r = client.post("/settings/notify", data=data)
    assert "Nic se neuložilo" in r.text
    st = notify.load_settings(svc.db)
    assert (st.channel, st.tg_token, st.tg_chat, st.sms) == ("telegram", "111:MOJE", "42", False)
    assert not svc.db.get_setting("health_ping_url")
    r = client.post("/settings/notify", data=data | {"gui_password": PW["password"]})
    assert "uloženo" in r.text


def test_other_options_without_password(svc, client):
    """Přesně to, co vrací vykreslený formulář (chat, SMS zapnuté, hlídání zvenku) - bez hesla."""
    configure(svc)
    svc.db.set_setting("notify_sms", "1")
    svc.db.set_setting("health_ping_url", "https://hc-ping.com/moje")
    page = client.get("/mobil").text                    # do 1.22.0 v Nastavení
    assert 'value="42"' in page
    r = client.post("/settings/notify", data={"channel": "telegram", "detail": "short", "outage_min": "10",
                                              "tg_chat": "42", "ntfy_url": "", "tg_token": "", "sms_fwd": "1",
                                              "health_url": "https://hc-ping.com/moje"})
    assert "uloženo" in r.text
    st = notify.load_settings(svc.db)
    assert st.detail == "short" and st.outage_min == 10 and st.tg_chat == "42"


def test_chat_lookup_and_new_topic_need_password(svc, client, monkeypatch):
    configure(svc)
    monkeypatch.setattr(notify, "telegram_chat_id", lambda token: "666")
    r = client.post("/settings/notify/telegram-chat")
    assert "Chat se nehledal" in r.text and notify.load_settings(svc.db).tg_chat == "42"
    svc.db.set_setting("notify_ntfy_url", "https://ntfy.sh/hlidac-puvodni")
    r = client.post("/settings/notify/new-topic")
    assert "Téma se nezměnilo" in r.text and svc.db.get_setting("notify_ntfy_url").endswith("puvodni")
    r = client.post("/settings/notify/telegram-chat", data={"gui_password": PW["password"]})
    assert "Chat nalezen (666)" in r.text


def test_password_guessing_here_is_rate_limited(svc, client):
    configure(svc)
    for _ in range(5):
        client.post("/settings/notify", data={"channel": "ntfy", "gui_password": "spatne"})
    r = client.post("/settings/notify", data={"channel": "ntfy", "gui_password": PW["password"]})
    assert "Příliš mnoho" in r.text and notify.load_settings(svc.db).channel == "telegram"


def test_restore_needs_password(svc, client):
    from hlidac import backup
    svc.backup_if_due(force=True)
    name = backup.list_backups(svc.cfg.home)[0]["name"]
    raw = (svc.cfg.home / backup.DIR_NAME / name).read_bytes()
    for pw in ("", "spatne"):
        r = client.post("/settings/backup/restore", files={"file": (name, raw, "application/gzip")},
                        data={"gui_password": pw})
        assert "Obnova nepřipravena" in r.text and not backup.has_pending(svc.cfg.home)
    r = client.post("/settings/backup/restore", files={"file": (name, raw, "application/gzip")},
                    data={"gui_password": PW["password"]})
    assert backup.has_pending(svc.cfg.home)


def test_empty_password_is_not_a_failed_attempt(svc, client):
    configure(svc)
    for _ in range(8):
        r = client.post("/settings/notify", data={"channel": "ntfy", "gui_password": ""})
        assert "Zadej heslo" in r.text
    client.post("/logout")
    assert client.post("/login", data={"password": PW["password"]}, follow_redirects=False).status_code == 303


@pytest.mark.parametrize("token", ["tajneheslo", "999:kratky", "abc:" + "x" * 40])
def test_bad_or_gui_password_token_rejected(svc, client, token):
    configure(svc)
    r = client.post("/settings/notify", data={"channel": "telegram", "tg_token": token, "gui_password": PW["password"]})
    assert "Nic se neuložilo" in r.text and svc.db.get_setting("notify_tg_token") == "111:MOJE"


def test_ntfy_topic_hidden_until_password(svc, client):
    svc.db.set_setting("notify_channel", "ntfy")
    svc.db.set_setting("notify_ntfy_url", "https://ntfy.sh/hlidac-tajne-tema-12345")
    page = client.get("/mobil").text                    # do 1.22.0 v Nastavení
    assert "tajne-tema-12345" not in page and "Ukázat téma ntfy" in page
    assert "tajne-tema-12345" not in client.get("/settings").text
    r = client.post("/settings/notify/show-topic", data={"gui_password": "spatne"})
    assert "tajne-tema-12345" not in r.text
    r = client.post("/settings/notify/show-topic", data={"gui_password": PW["password"]})
    assert "https://ntfy.sh/hlidac-tajne-tema-12345" in r.text
    # uložení formuláře s prázdným polem téma zachová
    client.post("/settings/notify", data={"channel": "ntfy", "ntfy_url": ""})
    assert svc.db.get_setting("notify_ntfy_url").endswith("12345")


def test_settings_form_has_password_field(client):
    assert 'name="gui_password"' in client.get("/zalohy").text        # zálohy (od 1.24.0 vlastní stránka)
    assert 'name="gui_password"' in client.get("/mobil").text         # upozornění do mobilu (1.23.0)


# ------------------------------------------------------------------ instalace při VPN

BLOCK_START = "# Domácí síť se bere z rozhraní"
BLOCK_END = "UPSTREAM=${GATEWAY:-192.168.1.1}\n"


def run_network_block(tmp_path, local_ip, routes, addrs):
    """Spustí skutečný kus install.sh (zjištění sítě) s podvrženým `ip` a Pythonem Hlídače."""
    text = (ROOT / "scripts/linux/install.sh").read_text(encoding="utf-8")
    block = text[text.index(BLOCK_START):text.index(BLOCK_END) + len(BLOCK_END)]
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    ip = bin_dir / "ip"
    # mimo f-string: zpětné lomítko uvnitř {} umí až Python 3.12 (CI testuje i 3.11)
    nl = "\\n"
    dev_cases = "".join(f'{k}) printf "%s{nl}" {" ".join(repr(r) for r in v)} ;; ' for k, v in routes.items() if k)
    ip.write_text(textwrap.dedent(f"""\
        #!/bin/bash
        args="$*"
        case "$args" in
          "-4 route show default") printf '%s\\n' {" ".join(repr(r) for r in routes.get("", []))} ;;
          "-4 route show default dev "*) dev=${{args##* }}; case "$dev" in
              {dev_cases} *) ;; esac ;;
          "-4 -o addr show scope global") printf '%s\\n' {" ".join(repr(a) for a in addrs)} ;;
        esac
        """))
    ip.chmod(0o755)
    py = bin_dir / "newpy"
    py.write_text(f"#!/bin/bash\necho {local_ip}\n")
    py.chmod(0o755)
    script = (f'set -euo pipefail\nwarn() {{ echo "WARN $*"; }}\nNEWPY={py}\n{block}\n'
              'echo "IF=$LAN_IF IP=$LAN_IP NET=$LAN_NET GW=$GATEWAY UP=$UPSTREAM VPN=$VPN_NOW"\n')
    r = subprocess.run(["bash", "-c", script], capture_output=True, text=True,
                       env=dict(os.environ, PATH=f"{bin_dir}:{os.environ['PATH']}"))
    assert r.returncode == 0, r.stderr
    return r.stdout


def test_install_network_without_vpn(tmp_path):
    out = run_network_block(tmp_path, "192.168.1.50",
                            {"": ["default via 192.168.1.1 dev eth0 proto dhcp"],
                             "eth0": ["default via 192.168.1.1 proto dhcp"]},
                            ["2: eth0    inet 192.168.1.50/24 brd 192.168.1.255 scope global eth0"])
    assert "IF=eth0 IP=192.168.1.50 NET=192.168.1.0/24 GW=192.168.1.1 UP=192.168.1.1 VPN=0" in out


def test_install_network_with_vpn_uses_home_network(tmp_path):
    out = run_network_block(tmp_path, "192.168.1.50",
                            {"": ["default dev tun0 scope link", "default via 192.168.1.1 dev eth0 metric 600"],
                             "eth0": ["default via 192.168.1.1 proto dhcp metric 600"]},
                            ["2: eth0    inet 192.168.1.50/24 brd 192.168.1.255 scope global eth0",
                             "5: tun0    inet 10.8.0.2/24 scope global tun0"])
    assert "IF=eth0 IP=192.168.1.50 NET=192.168.1.0/24 GW=192.168.1.1" in out and "VPN=1" in out
    assert "WARN" in out


def test_install_network_tunnel_not_recognized(tmp_path):
    """VPN s vlastním názvem rozhraní a policy routingem: local_ip vrátí IP tunelu (peer)."""
    out = run_network_block(tmp_path, "10.64.0.2", {"": ["default via 192.168.1.1 dev eth0"],
                                                    "eth0": ["default via 192.168.1.1"]},
                            ["2: eth0    inet 192.168.1.50/24 scope global eth0",
                             "7: praha0    inet 10.64.0.2 peer 10.64.0.1/32 scope global praha0"])
    assert "IF= " in out and "NET= GW= " in out


def test_install_network_gateway_outside_lan_net(tmp_path):
    """OpenVPN (0.0.0.0/1): local_ip dá IP tunelu, výchozí cesta je přes eth0 - nebrat nic."""
    out = run_network_block(tmp_path, "10.8.0.2", {"": ["default via 192.168.1.1 dev eth0"],
                                                   "tun0": []},
                            ["2: eth0    inet 192.168.1.50/24 scope global eth0",
                             "5: tun0    inet 10.8.0.2/24 scope global tun0"])
    assert "NET= GW= " in out


def test_install_network_ip_not_in_addr_list(tmp_path):
    out = run_network_block(tmp_path, "192.168.1.99", {"": ["default via 10.8.0.1 dev tun0"]},
                            ["5: tun0    inet 10.8.0.2/24 scope global tun0"])
    assert "IF= " in out and "GW= " in out


def test_install_network_ip_route_fails(tmp_path):
    """`ip route … dev X` skončí chybou (zvláštní název rozhraní): blok nesmí shodit instalaci."""
    bad = tmp_path / "x"
    bad.mkdir()
    out = run_network_block(bad, "192.168.1.50", {"": ["default via 192.168.1.1 dev eth0@if3"]},
                            ["2: eth0@if3    inet 192.168.1.50/24 scope global eth0"])
    assert "IP=192.168.1.50" in out


def test_install_first_run_without_router_stops(tmp_path):
    text = (ROOT / "scripts/linux/install.sh").read_text(encoding="utf-8")
    i_die = text.index('Nepodařilo se zjistit router domácí sítě')
    assert text.index('[ -z "$GATEWAY" ] && [ ! -e "$DATA_DIR/hlidac.toml" ]') < i_die < text.index('step "Data v $DATA_DIR"')
    assert 'if [ -z "$GATEWAY" ]; then\n    ok "Bránu domácí sítě se nepodařilo zjistit' in text


def test_install_network_vpn_without_home_default_route(tmp_path):
    """WireGuard přebere výchozí cestu úplně: brána domácí sítě není známá -> záložní DNS se
    nepřepíše (nebrat bránu tunelu)."""
    out = run_network_block(tmp_path, "192.168.1.50", {"": ["default dev wg0 scope link"]},
                            ["2: eth0    inet 192.168.1.50/24 scope global eth0",
                             "6: wg0    inet 10.2.0.2/32 scope global wg0"])
    assert "IF=eth0" in out and "GW= " in out and "VPN=1" in out


def test_install_network_no_lan(tmp_path):
    out = run_network_block(tmp_path, "127.0.0.1", {"": []}, [])
    assert "IF= IP= NET= GW= UP=192.168.1.1 VPN=0" in out
