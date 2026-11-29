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


@pytest.mark.parametrize("change", [{"channel": "ntfy"}, {"tg_chat": "666"}, {"tg_token": "999:CIZI"},
                                    {"sms_fwd": "1"}, {"channel": ""}])
def test_sensitive_change_needs_password(svc, client, change):
    configure(svc)
    data = {"channel": "telegram", "detail": "full"} | change
    r = client.post("/settings/notify", data=data)
    assert "Nic se neuložilo" in r.text
    st = notify.load_settings(svc.db)
    assert (st.channel, st.tg_token, st.tg_chat, st.sms) == ("telegram", "111:MOJE", "42", False)
    r = client.post("/settings/notify", data=data | {"gui_password": PW["password"]})
    assert "uloženo" in r.text


def test_other_options_without_password(svc, client):
    configure(svc)
    r = client.post("/settings/notify", data={"channel": "telegram", "detail": "short", "outage_min": "10"})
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


def test_settings_form_has_password_field(client):
    assert 'name="gui_password"' in client.get("/settings").text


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
    ip.write_text(textwrap.dedent(f"""\
        #!/bin/bash
        args="$*"
        case "$args" in
          "-4 route show default") printf '%s\\n' {" ".join(repr(r) for r in routes.get("", []))} ;;
          "-4 route show default dev "*) dev=${{args##* }}; case "$dev" in
              {"".join(f'{k}) printf "%s\\n" {" ".join(repr(r) for r in v)} ;; ' for k, v in routes.items() if k)} *) ;; esac ;;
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


def test_install_network_vpn_without_home_default_route(tmp_path):
    """WireGuard přebere výchozí cestu úplně: brána domácí sítě není známá -> záložní DNS se
    nepřepíše (nebrat bránu tunelu)."""
    out = run_network_block(tmp_path, "192.168.1.50", {"": ["default dev wg0 scope link"]},
                            ["2: eth0    inet 192.168.1.50/24 scope global eth0",
                             "6: wg0    inet 10.2.0.2/32 scope global wg0"])
    assert "IF=eth0" in out and "GW= " in out and "VPN=1" in out and "NET=192.168.1.0/24" in out
    text = (ROOT / "scripts/linux/install.sh").read_text(encoding="utf-8")
    assert 'if [ -z "$GATEWAY" ] && [ -f "$RESOLVED_DROPIN" ]; then' in text


def test_install_network_no_lan(tmp_path):
    out = run_network_block(tmp_path, "127.0.0.1", {"": []}, [])
    assert "IF= IP= NET= GW= UP=192.168.1.1 VPN=0" in out
