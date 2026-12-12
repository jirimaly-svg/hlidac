#!/bin/bash
# Příprava oddělené WSL instalace na Windows notebooku jako vlastního runneru GitHub Actions.
# Návod: docs/CI_NA_NOTEBOOKU.md. Spouští se JEDNOU, jako root, uvnitř nové WSL instalace určené jen pro CI.
#
#   sudo bash nb-runner-pripravit.sh              instalace „hlidac-ci“ pro Hlídač (runner se sudo bez hesla –
#                                                 instalační test Hlídače volá sudo install.sh)
#   sudo bash nb-runner-pripravit.sh --bez-sudo   instalace „hlidac-ci-hub“ pro Hub (runner BEZ sudo)
#   ci-kontrola --kontrola                        po restartu instalace: vypíše stav, výstup pošli architektovi
#
# Co dělá:
#  - zapne systemd a systemd-resolved s pevnými DNS servery (jako čisté Ubuntu, na kterém se testuje instalace),
#  - vypne běžné připojení disků Windows (/mnt/c) a spouštění programů Windows – ochrana proti nehodě,
#    ne proti záměru: kód s právy správce by si přístup mohl zjednat, proto se tu spouští jen kód z vlastních PR,
#  - založí uživatele „runner“ a nainstaluje nástroje, které workflow používají (gh, dig, gcc, ufw…).
# Runner samotný se stahuje a registruje podle stránky GitHubu (token je jednorázový a do souboru nepatří).
set -eu

if [ "${1:-}" = "--kontrola" ]; then
    set +e
    echo "== systém";  . /etc/os-release; echo "$PRETTY_NAME"; uname -r
    echo "== systemd"; systemctl is-system-running
    echo "== resolved"; systemctl is-active systemd-resolved; ls -l /etc/resolv.conf
    echo "== DNS";     resolvectl query github.com | head -3; dig +short github.com | head -2
    echo "== nástroje"; for c in gh dig gcc git jq ufw python3 sqlite3; do printf '%-8s %s\n' "$c" "$(command -v $c || echo CHYBÍ)"; done
    echo "== sudo";    if sudo -n true 2>/dev/null; then echo "runner má sudo"; else echo "runner nemá sudo"; fi
    echo "== disky Windows"; if [ -d /mnt/c/Windows ]; then echo "VIDITELNÉ (špatně)"; else echo "nepřipojené (dobře)"; fi
    echo "== síť";     ip -4 route | head -3
    exit 0
fi

SUDO=1
[ "${1:-}" = "--bez-sudo" ] && SUDO=0

[ "$(id -u)" = 0 ] || { echo "Spusť jako root:  sudo bash nb-runner-pripravit.sh"; exit 1; }
grep -qi microsoft /proc/version || { echo "Tenhle skript je jen pro WSL na Windows."; exit 1; }

export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y --no-install-recommends git curl ca-certificates tar jq sqlite3 ufw gh \
    bind9-dnsutils build-essential iproute2 iputils-ping python3 python3-venv python3-pip systemd-resolved

cat > /etc/wsl.conf <<'EOF'
# Oddělená instalace jen pro CI Hlídače / Hubu (docs/CI_NA_NOTEBOOKU.md)
[boot]
systemd=true

[automount]
enabled=false
mountFsTab=false

[interop]
enabled=false
appendWindowsPath=false

[network]
generateResolvConf=false

[user]
default=runner
EOF

# DNS jako na čistém Ubuntu: systemd-resolved s pevnými servery (brána WSL se po restartu mění).
# Název souboru nesmí začínat „hlidac“ – úklid instalačního testu maže hlidac*.
mkdir -p /etc/systemd/resolved.conf.d
cat > /etc/systemd/resolved.conf.d/00-ci.conf <<'EOF'
[Resolve]
DNS=1.1.1.1 9.9.9.9
EOF
systemctl enable systemd-resolved 2>/dev/null || true
ln -sf /run/systemd/resolve/stub-resolv.conf /etc/resolv.conf

id runner >/dev/null 2>&1 || useradd -m -s /bin/bash runner
if [ "$SUDO" = 1 ]; then
    echo 'runner ALL=(ALL) NOPASSWD:ALL' > /etc/sudoers.d/runner
    chmod 440 /etc/sudoers.d/runner
    visudo -cf /etc/sudoers.d/runner
else
    rm -f /etc/sudoers.d/runner
    gpasswd -d runner sudo 2>/dev/null || true
fi

install -m 755 "$0" /usr/local/bin/ci-kontrola     # kontrola po restartu: ci-kontrola --kontrola

echo
echo "Hotovo. Teď ve Windows PowerShellu restartuj instalaci (wsl --terminate <jméno>),"
echo "znovu ji otevři a spusť:  ci-kontrola --kontrola   – výstup pošli hlavnímu architektovi."
