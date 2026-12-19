#!/usr/bin/env bash
# Instalace / aktualizace Hlídače na Linux Mint 22 / Ubuntu 24.04 / Raspberry Pi OS 64-bit (stále zapnutý
# počítač v domácí síti; Raspberry Pi bez monitoru: docs/PRECHOD_NA_RASPBERRY.md).
#
#   Ze staženého repozitáře:   sudo bash scripts/linux/install.sh
#   Repozitář je soukromý: stáhni ZIP z GitHubu (Code → Download ZIP), rozbal a spusť skript z něj.
#   Další aktualizace jdou tlačítkem v Nastavení → Aktualizace (s přístupovým tokenem k GitHubu).
#
# Opakované spuštění = aktualizace (data v /var/lib/hlidac zůstanou).
# Co skript udělá:
#   - doinstaluje přes apt python3-venv, iproute2, iputils-ping (jen chybějící balíky),
#   - vytvoří systémového uživatele "hlidac" (služba neběží pod rootem),
#   - aplikaci nainstaluje do /opt/hlidac/releases/<verze> (vlastní venv), /opt/hlidac/venv ukazuje
#     na běžící verzi; nová se před přepnutím zkusí a při selhání se vrátí předchozí,
#     data do /var/lib/hlidac,
#   - vytvoří a spustí službu systemd "hlidac" (start po zapnutí PC, restart vždy, když skončí),
#   - DNS senzor poslouchá jen na IP adrese PC v místní síti (listen = "auto"), takže
#     nekoliduje se systemd-resolved (127.0.0.53:53) a internet tohoto PC zůstane beze změny,
#   - systemd-resolved dostane záložní DNS = router (/etc/systemd/resolved.conf.d/hlidac.conf),
#     aby PC mělo internet, i když Hlídač zrovna neběží,
#   - je-li nainstalovaný firewall ufw, povolí porty 53 (DNS), 8080 (web), 8091 (meteostanice Ecowitt)
#     a 8092 (vlastní čidla) jen z místní sítě. Příjem 8091/8092 běží, jen když ho uživatel zapne.
# Odinstalace: sudo bash /opt/hlidac/uninstall.sh   (data ponechá; --purge smaže i data)
set -euo pipefail
umask 022

APP_DIR=/opt/hlidac
VENV=$APP_DIR/venv
DATA_DIR=/var/lib/hlidac
BACKUP_USB_DIR=/media/hlidac-zaloha     # přípojný bod flashky pro kopie záloh (docs/PRECHOD_NA_RASPBERRY.md, F)
SVC_USER=hlidac
UNIT_FILE=/etc/systemd/system/hlidac.service
RESOLVED_DROPIN=/etc/systemd/resolved.conf.d/hlidac.conf
NM_DROPIN=/etc/NetworkManager/conf.d/hlidac-dns.conf
WATCHDOG_DROPIN=/etc/systemd/system.conf.d/hlidac-watchdog.conf
IMPORT_CMD=/usr/local/bin/hlidac-import
ROLLBACK_CMD=/usr/local/bin/hlidac-vratit
DESKTOP_FILE=/usr/share/applications/hlidac.desktop
SRC_URL=${HLIDAC_SRC_URL:-https://api.github.com/repos/jirimaly-svg/hlidac/tarball/main}
UPDATE_UNIT=/etc/systemd/system/hlidac-update.service
UPDATE_PATH=/etc/systemd/system/hlidac-update.path
OSCHECK_UNIT=/etc/systemd/system/hlidac-os-check.service
OSCHECK_TIMER=/etc/systemd/system/hlidac-os-check.timer

if [ -t 1 ]; then B=$'\e[1m'; G=$'\e[32m'; Y=$'\e[33m'; R=$'\e[31m'; C=$'\e[36m'; N=$'\e[0m'; else B=''; G=''; Y=''; R=''; C=''; N=''; fi
step() { printf '\n%s==> %s%s\n' "$C$B" "$*" "$N"; }
ok()   { printf '%s    %s%s\n' "$G" "$*" "$N"; }
warn() { printf '%s    POZOR: %s%s\n' "$Y" "$*" "$N"; }
die()  { printf '\n%sCHYBA: %s%s\n' "$R$B" "$*" "$N" >&2; exit 1; }

TMP=$(mktemp -d)
SWITCHED=0     # 1 = symlink už ukazuje na novou verzi
EVER_SWITCHED=0  # 1 = nová verze už někdy běžela (i po návratu) - její složku pak nemazat
COMMITTED=0    # 1 = nová verze prošla kontrolou (nebo není kam se vracet)
on_exit() {
    # Skript skončil po přepnutí, ale před úspěšnou kontrolou (chyba příkazu, Ctrl+C, SIGTERM
    # od systemd): nová verze není ověřená -> vrátit předchozí. Platí pro jakýkoli konec.
    if [ "$SWITCHED" = 1 ] && [ "$COMMITTED" = 0 ]; then
        rollback_now || true
    elif [ "$COMMITTED" = 0 ] && declare -F restore_managed >/dev/null; then
        restore_managed || true   # skončilo před přepnutím: stará verze běží - i se starými skripty
    fi
    # nová verze se nikdy nepřepnula (chyba venv, konfigurace, kontroly): její složku uklidit.
    # Po přepnutí a návratu ji nechat - mohl z ní ještě běžet proces; uklidí ji cleanup_releases.
    if [ "$EVER_SWITCHED" = 0 ] && [ "$COMMITTED" = 0 ] && [ -n "${NEW:-}" ] && [ -d "$NEW" ] \
            && [ "$(readlink -f "$VENV" 2>/dev/null)" != "$(readlink -f "$NEW/venv")" ]; then
        rm -rf "$NEW"
    fi
    rm -rf "$TMP"
}
trap on_exit EXIT
trap 'exit 143' TERM INT HUP

# ---------------------------------------------------------------- 0) kontroly
[ "$(id -u)" -eq 0 ] || die "Instalace potřebuje práva správce. Spusť ji takto:  sudo bash scripts/linux/install.sh"
exec 9>/run/hlidac-install.lock
flock -n 9 || die "Už běží jiná instalace nebo aktualizace Hlídače – počkej, až doběhne."
command -v apt-get >/dev/null || die "Tento skript je pro Linux Mint / Ubuntu (chybí apt-get)."
# --- architektura (začátek)
# 32bitový systém (Raspberry Pi OS 32-bit = armhf) nemá hotové balíčky knihoven (pillow, pydantic-core…),
# pip by spadl až po minutách s nesrozumitelnou chybou. Ověřit hned, dřív než se cokoli změní.
ARCH=$(dpkg --print-architecture 2>/dev/null || uname -m)
case "$ARCH" in
    amd64|x86_64|arm64|aarch64) ;;
    armhf|armel|armv6l|armv7l|i386|i686)
        die "Systém je 32bitový ($ARCH). Hlídač potřebuje 64bitový. Na Raspberry Pi nahraj v Raspberry Pi Imageru Raspberry Pi OS Lite (64-bit)." ;;
    *) warn "Neznámá architektura $ARCH – zkouším pokračovat." ;;
esac
# --- architektura (konec)
command -v systemctl >/dev/null || die "Chybí systemd (systemctl) – tento skript je pro Linux Mint / Ubuntu."
if [ -r /etc/os-release ]; then
    # shellcheck disable=SC1091
    . /etc/os-release
    case " ${ID:-} ${ID_LIKE:-} " in
        *" ubuntu "*|*" debian "*|*" linuxmint "*) ;;
        *) warn "Systém ${PRETTY_NAME:-?} není Mint/Ubuntu – zkouším pokračovat." ;;
    esac
fi
HAVE_SYSTEMD=0
[ -d /run/systemd/system ] && HAVE_SYSTEMD=1

printf '%sHlídač – instalace / aktualizace pro Linux%s\n' "$B" "$N"

# ---------------------------------------------------------------- 1) zdrojové soubory
step "Zdrojové soubory"
SCRIPT_PATH=${BASH_SOURCE[0]:-}
SRC=""
if [ -n "$SCRIPT_PATH" ] && [ -f "$SCRIPT_PATH" ]; then
    CAND=$(cd "$(dirname "$SCRIPT_PATH")/../.." && pwd)
    [ -f "$CAND/pyproject.toml" ] && [ -d "$CAND/hlidac" ] && SRC=$CAND
fi
if [ -z "$SRC" ]; then
    command -v curl >/dev/null || { apt-get update -o DPkg::Lock::Timeout=300 -qq && apt-get install -o DPkg::Lock::Timeout=300 -y -qq curl; }
    ok "Stahuji aktuální verzi z GitHubu…"
    AUTHCFG=""   # token přes stdin, ne na příkazové řádce (viditelná v `ps`)
    if [ -n "${HLIDAC_GITHUB_TOKEN:-}" ] && ! [[ $HLIDAC_GITHUB_TOKEN =~ ^[A-Za-z0-9_]{20,255}$ ]]; then
        die "HLIDAC_GITHUB_TOKEN má neplatný tvar (jen písmena, číslice a _)."
    fi
    [ -n "${HLIDAC_GITHUB_TOKEN:-}" ] && AUTHCFG="header = \"Authorization: Bearer $HLIDAC_GITHUB_TOKEN\""
    printf '%s\n' "$AUTHCFG" | curl -fsSL -K - "$SRC_URL" -o "$TMP/hlidac.tar.gz" \
        || die "Stažení z GitHubu selhalo. Repozitář je soukromý: stáhni ZIP (Code → Download ZIP), rozbal ho a spusť  sudo bash scripts/linux/install.sh  z rozbalené složky."
    mkdir -p "$TMP/dl"
    tar -xzf "$TMP/hlidac.tar.gz" -C "$TMP/dl" --strip-components=1
    SRC=$TMP/dl
    [ -f "$SRC/pyproject.toml" ] || die "Stažený archiv neobsahuje Hlídač."
fi
ok "Zdroj: $SRC"
# Dál pracovat z / : python spuštěný ve složce se staženým Hlídačem by importoval jeho zdrojáky
# místo nainstalované verze a nechával v nich __pycache__ roota (pak nejdou smazat bez sudo).
cd /

# ---------------------------------------------------------------- 2) balíky systému
step "Systémové balíky"
PKGS=(python3 python3-venv iproute2 iputils-ping ca-certificates)
MISSING=()
for p in "${PKGS[@]}"; do
    dpkg-query -W -f='${Status}' "$p" 2>/dev/null | grep -q "install ok installed" || MISSING+=("$p")
done
if [ ${#MISSING[@]} -gt 0 ]; then
    ok "Instaluji: ${MISSING[*]}"
    apt-get update -o DPkg::Lock::Timeout=300 -qq || warn "apt-get update hlásí chybu, zkouším pokračovat"
    DEBIAN_FRONTEND=noninteractive apt-get install -o DPkg::Lock::Timeout=300 -y -qq "${MISSING[@]}" >/dev/null \
        || die "Instalace balíků selhala (${MISSING[*]}). Zkus: sudo apt update && sudo apt install ${MISSING[*]}"
fi
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' \
    || die "Hlídač potřebuje Python 3.11 nebo novější (máš $(python3 --version 2>&1))."
ok "$(python3 --version), balíky v pořádku"

# ---------------------------------------------------------------- 3) uživatel služby
step "Uživatel služby"
if id -u "$SVC_USER" >/dev/null 2>&1; then
    ok "Uživatel '$SVC_USER' už existuje"
else
    useradd --system --user-group --home-dir "$DATA_DIR" --no-create-home \
        --shell /usr/sbin/nologin --comment "Hlidac - monitor domaci site" "$SVC_USER"
    ok "Vytvořen systémový uživatel '$SVC_USER' (nemá heslo ani přihlášení)"
fi

# ---------------------------------------------------------------- 4) aplikace do /opt/hlidac
step "Aplikace do $APP_DIR"
# Nová verze jde do vlastní složky VEDLE běžící (posudek K2): Hlídač i DNS běží dál po celou
# dobu stahování a instalace. Přepne se až po zkušebním spuštění (krok 11), při selhání zpět.
# shellcheck source=releases.sh
. "$SRC/scripts/linux/releases.sh"
RELEASES=$APP_DIR/releases
mkdir -p "$APP_DIR" "$RELEASES"
migrate_legacy_venv "$VENV" "$RELEASES"
PREV=$(current_release "$VENV")
SHA_TAG=${HLIDAC_SHA:-}
SHA_TAG=${SHA_TAG//[^0-9a-f]/}
CAND=$RELEASES/$(date +%Y%m%d-%H%M%S)-${SHA_TAG:0:12}
CAND=${CAND%-}
# existující složku nikdy nepřepisovat ani nemazat (on_exit maže jen $NEW, proto se nastaví až po kontrole)
[ -e "$CAND" ] && die "Složka nové verze $CAND už existuje (posunuté hodiny?) – zkus instalaci za minutu znovu."
NEW=$CAND
python3 -m venv "$NEW/venv" || die "Nejde vytvořit Python venv (chybí python3-venv?)"
NEWPY=$NEW/venv/bin/python
# build v dočasné kopii, ať v adresáři se staženým repem nevznikají soubory roota
mkdir -p "$TMP/build"
cp -a "$SRC/pyproject.toml" "$SRC/README.md" "$SRC/hlidac" "$TMP/build/"
[ -f "$SRC/LICENSE" ] && cp -a "$SRC/LICENSE" "$TMP/build/"
find "$TMP/build" -name '__pycache__' -prune -exec rm -rf {} +
PIP=("$NEWPY" -m pip --disable-pip-version-check --no-input --quiet)
# otestované verze knihoven (requirements.lock): bez nich by pip vzal nejnovější, které testy neviděly
LOCK=()
[ -f "$SRC/requirements.lock" ] && LOCK=(-c "$SRC/requirements.lock")
ok "Instaluji závislosti (stahuje cca 30 MB, chvíli to trvá – Hlídač zatím běží dál)…"
"${PIP[@]}" install "${LOCK[@]}" "$TMP/build" || { rm -rf "$NEW"; die "pip install selhal (internet, nebo knihovny nejdou nainstalovat – viz výpis výše). Hlídač běží dál ve staré verzi."; }
# Skripty a unity systemd se přepisují dřív, než je nová verze ověřená - proto záloha a při
# návratu zpět i obnova (jinak by stará verze zůstala s novým, třeba rozbitým update.sh).
MANAGED=("$APP_DIR/uninstall.sh" "$APP_DIR/update.sh" "$APP_DIR/releases.sh" "$APP_DIR/hlidac-guard.sh"
         "$APP_DIR/os-check.sh" "$UNIT_FILE" "$UPDATE_UNIT" "$UPDATE_PATH" "$OSCHECK_UNIT" "$OSCHECK_TIMER")
mkdir -p "$TMP/predchozi"
for f in "${MANAGED[@]}"; do
    [ -f "$f" ] && cp -a "$f" "$TMP/predchozi/$(echo "$f" | tr / _)"
done
restore_managed() {
    local f b
    for f in "${MANAGED[@]}"; do
        b="$TMP/predchozi/$(echo "$f" | tr / _)"
        [ -f "$b" ] && cp -a "$b" "$f"
    done
    [ "$HAVE_SYSTEMD" = 1 ] && systemctl daemon-reload
    return 0
}
install -m 0755 "$SRC/scripts/linux/uninstall.sh" "$APP_DIR/uninstall.sh"
install -m 0755 "$SRC/scripts/linux/update.sh" "$APP_DIR/update.sh"
install -m 0644 "$SRC/scripts/linux/releases.sh" "$APP_DIR/releases.sh"
install -m 0755 "$SRC/scripts/linux/hlidac-guard.sh" "$APP_DIR/hlidac-guard.sh"
install -m 0755 "$SRC/scripts/linux/os-check.sh" "$APP_DIR/os-check.sh"
VERSION=$("$NEWPY" -I -c 'import hlidac; print(hlidac.version_label())')
ok "Hlídač $VERSION připraven v $NEW (zatím neběží)"

# ---------------------------------------------------------------- 5) síť (IP, brána, rozsah)
# Domácí síť se bere z rozhraní, které vybere Hlídač sám (netutil.local_ip, jako u DNS
# senzoru; DNS navíc dostává nápovědu podle upstreamu), ne z výchozí cesty: při zapnuté VPN vede výchozí cesta přes tunel
# a záložní DNS i firewall by se nastavily pro síť tunelu (posudek S9).
DEF_IF=$(ip -4 route show default 2>/dev/null | awk '{for(i=1;i<NF;i++) if($i=="dev"){print $(i+1); exit}}' || true)
LAN_IP=$(cd / && "$NEWPY" -I -c 'from hlidac import netutil; print(netutil.local_ip())' 2>/dev/null || true)
case "$LAN_IP" in ''|127.*) LAN_IP="" ;; esac
LAN_IF="" LAN_CIDR="" GATEWAY=""
if [ -n "$LAN_IP" ]; then
    # řádek s „peer“ (bod-bod) nebo /32 je tunel, ne domácí síť
    read -r LAN_IF LAN_CIDR < <(ip -4 -o addr show scope global 2>/dev/null \
        | awk -v ip="$LAN_IP" '{split($4, a, "/"); if (a[1] == ip && $5 != "peer" && a[2] != "32") {print $2, $4; exit}}') || true
fi
if [ -n "$LAN_IF" ]; then
    GATEWAY=$(ip -4 route show default dev "${LAN_IF%@*}" 2>/dev/null \
        | awk '{for(i=1;i<NF;i++) if($i=="via"){print $(i+1); exit}}' || true)
fi
VPN_NOW=0
if [ -n "$LAN_IF" ] && [ -n "$DEF_IF" ] && [ "$DEF_IF" != "$LAN_IF" ]; then
    VPN_NOW=1
    warn "Výchozí cesta vede přes $DEF_IF (VPN?) – nastavuji podle domácí sítě na $LAN_IF ($LAN_IP)."
fi
if [ -z "$GATEWAY" ] && [ -n "$LAN_IF" ] && [ "$VPN_NOW" = 0 ]; then
    GATEWAY=$(ip -4 route show default 2>/dev/null | awk '{for(i=1;i<NF;i++) if($i=="via"){print $(i+1); exit}}' || true)
fi
LAN_NET=""
[ -n "$LAN_CIDR" ] && LAN_NET=$(python3 -c 'import ipaddress,sys; print(ipaddress.ip_interface(sys.argv[1]).network)' "$LAN_CIDR" 2>/dev/null || true)
# Jediné pravidlo proti VPN, kterou Hlídač nepozná (policy routing, vlastní názvy rozhraní):
# síť i bránu brát jen když brána leží v síti rozhraní. Jinak nic z toho neměnit.
if [ -n "$GATEWAY" ] && ! python3 -c 'import ipaddress,sys; sys.exit(0 if ipaddress.ip_address(sys.argv[1]) in ipaddress.ip_network(sys.argv[2]) else 1)' "$GATEWAY" "${LAN_NET:-0.0.0.0/32}" 2>/dev/null; then
    warn "Brána $GATEWAY neleží v síti ${LAN_NET:-?} (VPN?) – síť ani firewall podle ní nenastavuji. Pro jistotu spusť instalaci znovu s vypnutou VPN."
    GATEWAY="" LAN_NET=""
fi
# bez potvrzené brány nebrat ani síť - mohla by to být síť tunelu (firewall by otevřel porty jí)
[ -z "$GATEWAY" ] && LAN_NET=""
UPSTREAM=${GATEWAY:-192.168.1.1}

if [ -z "$GATEWAY" ] && [ ! -e "$DATA_DIR/hlidac.toml" ]; then
    # Odhad 192.168.1.1 by šel do konfigurace jako upstream celé domácnosti - když router
    # je jinde, po nastavení DNS v routeru by doma nešel internet. Radši skončit.
    die "Nepodařilo se zjistit router domácí sítě (zapnutá VPN?). Vypni VPN a spusť instalaci znovu – nic se nezměnilo."
fi

# ---------------------------------------------------------------- 6) data a konfigurace
step "Data v $DATA_DIR"
[ -L "$DATA_DIR" ] && die "$DATA_DIR je symbolický odkaz – to instalace nepovoluje (bezpečnost)."
install -d -o "$SVC_USER" -g "$SVC_USER" -m 0700 "$DATA_DIR"
# Vlastníka se mění jen u souborů, které ho mají jiného (find nenásleduje symlinky, chown -h taky). Za běhu
# služby (aktualizace) SQLite zakládá a ruší soubory hlidac.db-shm a -wal: samotné `chown -R` na takový soubor
# narazilo, až zmizel, a celá aktualizace skončila chybou (CI 19. 12. 2026). Soubory, které už patří službě
# (včetně těch živých), se tak nedotkne vůbec. -execdir spouští chown přímo v adresáři souboru (jen ./jméno),
# takže symlink podstrčený doprostřed cesty nemá kam svést (posudek S1); PATH je pevná, -execdir jinak odmítne
# relativní položky. -ignore_readdir_race: soubor zmizelý za běhu není chyba.
vlastnik() { PATH=/usr/sbin:/usr/bin:/sbin:/bin find "$DATA_DIR" -ignore_readdir_race \
    \( ! -user "$SVC_USER" -o ! -group "$SVC_USER" \) "$@"; }
if ! vlastnik -execdir chown -h "$SVC_USER:$SVC_USER" {} + && ! vlastnik -execdir chown -h "$SVC_USER:$SVC_USER" {} + ; then
    zbylo=$(vlastnik -print -quit) || die "Nepodařilo se ověřit vlastníka souborů v $DATA_DIR – nic se nezměnilo."
    [ -z "$zbylo" ] || die "Nepodařilo se nastavit vlastníka souborů v $DATA_DIR (např. ${zbylo@Q}) – nic se nezměnilo."
fi
chmod 0700 "$DATA_DIR"
# Přípojný bod pro flashku se zálohami - mimo $DATA_DIR (chown výše by sahal na flashku).
# Bez připojené flashky do něj služba nezapíše (adresář patří rootovi, Hlídač pozná i stejnou kartu).
# Připojená flashka (mountpoint) se nechá, jak je: install -d by na FAT/exFAT chown neprovedl a skončil chybou.
if [ -L "$BACKUP_USB_DIR" ]; then
    warn "$BACKUP_USB_DIR je symbolický odkaz – nechávám ho být (kopie záloh na flashku nemusí fungovat)."
elif ! mountpoint -q "$BACKUP_USB_DIR" 2>/dev/null; then
    install -d -o root -g root -m 0755 "$BACKUP_USB_DIR"
fi
# Vše uvnitř datového adresáře (patří službě) dělá uživatel služby, ne root: root by mohl přes
# symlink, který kompromitovaná služba podstrčí mezi kontrolou a zápisem, přepsat cizí soubor
# (posudek S1). Python s -I a z / (ne z rozbaleného ZIPu v aktuální složce).
as_svc() { (cd / && runuser -u "$SVC_USER" -- "$@"); }
TOML=$DATA_DIR/hlidac.toml
if [ ! -e "$TOML" ]; then
    as_svc "$NEWPY" -I - "$TOML" "$UPSTREAM" <<'PY' || die "Nejde vytvořit konfiguraci $TOML"
import os, sys
from hlidac.config import DEFAULT_TOML as t
path, upstream = sys.argv[1], sys.argv[2]
for old, new in (('listen = "0.0.0.0"', 'listen = "auto"'),
                 ('host = "127.0.0.1"', 'host = "0.0.0.0"'),
                 ('upstream = ["192.168.1.1"]', f'upstream = ["{upstream}"]')):
    assert old in t, old
    t = t.replace(old, new)
t = t.replace("# 127.0.0.1 = GUI jen z tohoto počítače.",
              "# Linux: 0.0.0.0 = GUI i z ostatních zařízení v síti (firewall ho pouští jen z místní sítě).\n"
              "# 127.0.0.1 = GUI jen z tohoto počítače.")
fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)   # nikdy přes existující odkaz
with os.fdopen(fd, "w", encoding="utf-8") as f:
    f.write(t)
PY
    ok "Vytvořena konfigurace $TOML (DNS na IP v místní síti, upstream $UPSTREAM, web z celé sítě)"
else
    if grep -Eq '^[[:space:]]*listen[[:space:]]*=[[:space:]]*"0\.0\.0\.0"' "$TOML"; then
        as_svc sed -i -E 's/^([[:space:]]*listen[[:space:]]*=[[:space:]]*)"0\.0\.0\.0"/\1"auto"/' "$TOML"
        ok "V konfiguraci změněno listen = \"0.0.0.0\" na \"auto\" (kvůli systemd-resolved)"
    fi
    ok "Konfigurace zůstává: $TOML"
fi
# Běžící Hlídač mezitím může smazat dočasné soubory SQLite (hlidac.db-shm, -wal): find je vypíše,
# chmod je už nenajde a bez "|| warn" by set -e ukončilo celou aktualizaci (12. 12. 2026). Soubor,
# který zmizel, práva nepotřebuje; ostatní chmod nastaví (chyba jednoho neruší ostatní) - jen varování.
as_svc find "$DATA_DIR" -maxdepth 1 -type f -exec chmod 0600 {} + \
    || warn "Práva některých souborů v $DATA_DIR se nepodařilo nastavit (soubor mezitím zmizel?) – pokračuji"
# load_config zapisuje do datového adresáře (pojistka hlidac.toml.posledni-funkcni): běží proto jako
# uživatel služby, ne root - root by v adresáři, který patří službě, mohl přes podstrčený symlink
# přepsat cizí soubor (posudek S1).
CFG_LINE=$(as_svc env HLIDAC_HOME="$DATA_DIR" "$NEWPY" -I - <<'PY'

from hlidac import netutil
from hlidac.config import load_config
c = load_config()
web = "127.0.0.1" if c.web_host in ("0.0.0.0", "::", "") else c.web_host
# kontrola DNS míří tam, kde ho aplikace opravdu otevře (stejná funkce jako DNS senzor)
dns = (netutil.local_ip() or "-") if c.dns_listen in ("auto", "0.0.0.0", "::") else c.dns_listen
wait = int(len(c.dns_upstream) * c.dns_timeout + 3)
print(c.web_port, c.dns_port, c.dns_upstream[0], web, dns, wait)
PY
) || die "Konfiguraci Hlídače nejde načíst – Hlídač běží dál ve staré verzi."
read -r WEB_PORT DNS_PORT CFG_UPSTREAM WEB_CHECK_HOST DNS_CHECK_ADDR DNS_WAIT <<< "$CFG_LINE"
[ -n "$DNS_WAIT" ] || die "Konfiguraci Hlídače nejde načíst – Hlídač běží dál ve staré verzi."
[ "$DNS_CHECK_ADDR" = "-" ] && DNS_CHECK_ADDR=""
ok "Web na portu $WEB_PORT, DNS na portu $DNS_PORT"

# ---------------------------------------------------------------- 7) příkaz hlidac-import a zástupce
cat > "$IMPORT_CMD" <<IMP
#!/bin/bash
# Import lte_log.csv (ze skriptu lte_monitor.py) do Hlídače:  sudo hlidac-import /cesta/k/lte_log.csv
set -e
if [ "\$(id -u)" -ne 0 ]; then exec sudo "\$0" "\$@"; fi
if [ \$# -ne 1 ] || [ ! -f "\$1" ]; then
    echo "Použití: sudo hlidac-import /cesta/k/lte_log.csv" >&2; exit 1
fi
cd /
# soubor čte root (může být v domovské složce), do databáze zapisuje uživatel $SVC_USER
runuser -u $SVC_USER -- env HLIDAC_HOME=$DATA_DIR $VENV/bin/hlidac-import - < "\$1"
IMP
chmod 0755 "$IMPORT_CMD"
cat > "$ROLLBACK_CMD" <<VRT
#!/bin/bash
# Návrat Hlídače na předchozí nainstalovanou verzi (když nová běží, ale něco nedělá):  sudo hlidac-vratit
if [ "\$(id -u)" -ne 0 ]; then exec sudo "\$0" "\$@"; fi
exec /bin/bash $APP_DIR/update.sh --vratit
VRT
chmod 0755 "$ROLLBACK_CMD"
cat > "$DESKTOP_FILE" <<DSK
[Desktop Entry]
Type=Application
Name=Hlídač
Comment=Monitor domácí sítě (otevře přehled v prohlížeči)
Exec=xdg-open http://localhost:$WEB_PORT
Icon=network-workgroup
Terminal=false
Categories=Network;System;
DSK
chmod 0644 "$DESKTOP_FILE"
ok "Příkazy 'sudo hlidac-import soubor.csv', 'sudo hlidac-vratit' a zástupce Hlídač v nabídce aplikací"

# ---------------------------------------------------------------- 8) služba systemd
step "Služba systemd"
cat > "$UNIT_FILE" <<UNIT
# Vytvořeno instalačním skriptem Hlídače (scripts/linux/install.sh) – při aktualizaci se přepíše.
[Unit]
Description=Hlídač – monitor domácí sítě (DNS senzor a webové rozhraní)
Documentation=https://github.com/jirimaly-svg/hlidac
Wants=network-online.target
After=network-online.target
# Na Hlídači visí DNS celé domácnosti: restartovat vždy a nikdy to nevzdat
StartLimitIntervalSec=0

[Service]
Type=simple
User=$SVC_USER
Group=$SVC_USER
Environment=HLIDAC_HOME=$DATA_DIR
Environment=PYTHONUNBUFFERED=1
WorkingDirectory=$DATA_DIR
# pojistka: aktualizace nedoběhla (výpadek proudu) -> předchozí ověřená verze (root, mimo sandbox)
ExecStartPre=+/bin/bash $APP_DIR/hlidac-guard.sh
ExecStart=$VENV/bin/python -m hlidac --home $DATA_DIR
Restart=always
RestartSec=5
# hlídací pes: Hlídač si ho zapne sám (WATCHDOG_USEC) a posílá WATCHDOG=1 jen když jeho DNS opravdu
# odpovídá na kontrolní dotaz (hlidac/systemd.py, health.py); zaseknuté DNS = do ~7 minut restart.
# Záměrně ne WatchdogSec: starší verze po návratu přes hlidac-guard.sh by se restartovala dokola.
Environment=HLIDAC_WATCHDOG=120
NotifyAccess=main
# výpis paměti při pádu by obsahoval heslo k routeru a tokeny
LimitCORE=0
# při nedostatku paměti (pip během aktualizace na RPi s 1 GB) má zemřít aktualizace, ne DNS domácnosti
OOMScoreAdjust=-500
# rezerva deskriptorů pro souběžné DNS dotazy (výchozích 1024 jde vyčerpat z LAN)
LimitNOFILE=8192
TimeoutStopSec=20
UMask=0077

# Port 53 bez roota; CAP_NET_RAW jen pro ping (měření LTE)
AmbientCapabilities=CAP_NET_BIND_SERVICE CAP_NET_RAW
CapabilityBoundingSet=CAP_NET_BIND_SERVICE CAP_NET_RAW

# Zabezpečení: zápis jen do $DATA_DIR, žádné nové privilegia, oddělený /tmp
NoNewPrivileges=yes
ProtectSystem=strict
ReadWritePaths=$DATA_DIR
# volitelná šifrovaná kopie záloh na flashku (Nastavení → Zálohy); "-" = nevadí, když adresář chybí
ReadWritePaths=-$BACKUP_USB_DIR
ProtectHome=yes
PrivateTmp=yes
PrivateDevices=yes
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectKernelLogs=yes
ProtectControlGroups=yes
ProtectClock=yes
ProtectHostname=yes
ProtectProc=invisible
RestrictNamespaces=yes
RestrictRealtime=yes
RestrictSUIDSGID=yes
LockPersonality=yes
SystemCallArchitectures=native
RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX AF_NETLINK

[Install]
WantedBy=multi-user.target
UNIT
chmod 0644 "$UNIT_FILE"
ok "Služba: $UNIT_FILE"

# Aktualizace z webu: Hlídač (bez práv roota) jen vytvoří soubor-žádost, systemd pak jako root
# spustí update.sh, který stáhne novou verzi z GitHubu (pevný repozitář) a spustí tuto instalaci.
# Adresář patří službě: kdyby ho (po napadení služby) nahradila symlinkem, install -d jako root
# by odkaz následoval a předal službě cizí adresář (posudek S1). Symlink proto smazat.
[ -L "$DATA_DIR/aktualizace" ] && rm -f "$DATA_DIR/aktualizace"
as_svc mkdir -p -m 0700 "$DATA_DIR/aktualizace"   # jako služba: symlink by jí nic nedal
install -d -m 0755 /var/lib/hlidac-update
cat > "$UPDATE_UNIT" <<UNIT
# Vytvořeno instalačním skriptem Hlídače – aktualizace spuštěná z webu (Nastavení → Aktualizace).
[Unit]
Description=Hlídač – aktualizace z GitHubu
After=network-online.target

[Service]
Type=oneshot
ExecStart=/bin/bash $APP_DIR/update.sh
# ustoupí běžícímu Hlídači: při nedostatku paměti zemře aktualizace (stará verze běží dál)
OOMScoreAdjust=500
Nice=10
TimeoutStartSec=1800
UNIT
cat > "$UPDATE_PATH" <<UNIT
# Vytvořeno instalačním skriptem Hlídače – čeká na žádost o aktualizaci z webu.
[Unit]
Description=Hlídač – žádost o aktualizaci

[Path]
PathExists=$DATA_DIR/aktualizace/pozadavek
PathExists=$DATA_DIR/aktualizace/vratit
Unit=hlidac-update.service

[Install]
WantedBy=multi-user.target
UNIT
chmod 0644 "$UPDATE_UNIT" "$UPDATE_PATH"
ok "Aktualizace z webu: hlidac-update.path"

# Kontrola čekajících aktualizací SYSTÉMU (ne Hlídače): jednou denně v noci jako root, jen apt-get update
# a simulace upgradu - nic neinstaluje ani nerestartuje. Výsledek /var/lib/hlidac-update/os.json čte
# Hlídač (stránka Stav systému, upozornění do mobilu). Ustoupí DNS: nízká priorita CPU i disku.
cat > "$OSCHECK_UNIT" <<UNIT
# Vytvořeno instalačním skriptem Hlídače – kontrola čekajících aktualizací systému (nic neinstaluje).
[Unit]
Description=Hlídač – kontrola aktualizací systému
Wants=network-online.target
After=network-online.target

[Service]
Type=oneshot
ExecStart=/bin/bash $APP_DIR/os-check.sh
OOMScoreAdjust=500
Nice=15
IOSchedulingClass=idle
TimeoutStartSec=1800
UNIT
cat > "$OSCHECK_TIMER" <<UNIT
# Vytvořeno instalačním skriptem Hlídače – jednou denně v noci (mimo denní zálohu a souhrny).
[Unit]
Description=Hlídač – denní kontrola aktualizací systému

[Timer]
OnCalendar=*-*-* 04:20
RandomizedDelaySec=30min
Persistent=true

[Install]
WantedBy=timers.target
UNIT
chmod 0644 "$OSCHECK_UNIT" "$OSCHECK_TIMER"
ok "Kontrola aktualizací systému: hlidac-os-check.timer (jen zjišťuje, nic neinstaluje)"

# ---------------------------------------------------------------- 9) systemd-resolved: záložní DNS pro toto PC
step "DNS tohoto počítače (systemd-resolved)"
if [ -z "$GATEWAY" ]; then
    ok "Bránu domácí sítě se nepodařilo zjistit (VPN?) – záložní DNS nechávám beze změny"
elif [ "$HAVE_SYSTEMD" = 1 ] && systemctl is-active --quiet systemd-resolved; then
    mkdir -p "$(dirname "$RESOLVED_DROPIN")"
    NEW_DROPIN="# Hlídač: router jako záložní DNS tohoto PC, aby mělo internet i když Hlídač neběží.
# Stub listener 127.0.0.53 zůstává zapnutý (Hlídač poslouchá jen na IP v místní síti).
# Vrácení: smaž tento soubor a spusť  sudo systemctl restart systemd-resolved
[Resolve]
DNS=$UPSTREAM"
    if [ ! -f "$RESOLVED_DROPIN" ] || [ "$(cat "$RESOLVED_DROPIN")" != "$NEW_DROPIN" ]; then
        printf '%s\n' "$NEW_DROPIN" > "$RESOLVED_DROPIN"
        systemctl restart systemd-resolved
    fi
    ok "systemd-resolved zůstává (127.0.0.53), záložní DNS = $UPSTREAM"
elif [ "$HAVE_SYSTEMD" = 1 ] && systemctl is-active --quiet NetworkManager; then
    # Raspberry Pi OS: router dává přes DHCP jako DNS adresu Hlídače i tomuto počítači. Když se DNS
    # Hlídače zasekne, nepřeloží si jména ani on sám (Telegram, healthchecks, čas, aktualizace).
    # Tento počítač se proto ptá přímo routeru; domácnost dál chodí jen přes Hlídač (posudek P1).
    mkdir -p "$(dirname "$NM_DROPIN")"
    NEW_DROPIN="# Hlídač: tento počítač se ptá na DNS přímo routeru, aby měl internet i když Hlídač neběží.
# Vrácení: smaž tento soubor a spusť  sudo systemctl reload NetworkManager
[global-dns-domain-*]
servers=$UPSTREAM"
    if [ ! -f "$NM_DROPIN" ] || [ "$(cat "$NM_DROPIN")" != "$NEW_DROPIN" ]; then
        printf '%s\n' "$NEW_DROPIN" > "$NM_DROPIN"
        systemctl reload NetworkManager || warn "NetworkManager se nepodařilo znovu načíst – DNS routeru platí po restartu"
    fi
    ok "DNS tohoto počítače = router $UPSTREAM (NetworkManager)"
else
    ok "systemd-resolved ani NetworkManager neběží – nic neměním"
fi

# ---------------------------------------------------------------- 9b) hardwarový hlídací pes (jen Raspberry Pi)
step "Hardwarový hlídací pes"
if [ "$HAVE_SYSTEMD" != 1 ]; then
    ok "Bez systemd – přeskočeno"
elif systemctl is-enabled --quiet watchdog 2>/dev/null; then
    ok "Hlídacího psa obsluhuje služba watchdog – nic neměním"
else
    case "$(hw_watchdog_dropin "$WATCHDOG_DROPIN")" in
        zapsano) ok "Zapnut hlídací pes Raspberry Pi (15 s) – projeví se po příštím restartu" ;;
        stejne)  ok "Hlídací pes Raspberry Pi je nastavený" ;;
        jinde)   ok "Hlídacího psa už nastavuje jiný soubor – nic neměním" ;;
        *)       ok "Není Raspberry Pi – hlídací pes se nezapíná" ;;
    esac
fi

# ---------------------------------------------------------------- 10) firewall
step "Firewall"
if command -v ufw >/dev/null; then
    if [ -n "$LAN_NET" ]; then
        for rule in "$DNS_PORT/udp:Hlidac DNS" "$DNS_PORT/tcp:Hlidac DNS" "$WEB_PORT/tcp:Hlidac web"; do
            port=${rule%%/*}; rest=${rule#*/}; proto=${rest%%:*}; comment=${rest#*:}
            ufw allow from "$LAN_NET" to any port "$port" proto "$proto" comment "$comment" >/dev/null
        done
        # meteostanice a čidla: bez nich by data na Linuxu se zapnutým ufw nedošla. Nepovinné -
        # chyba tady nesmí zastavit instalaci ani aktualizaci (DNS a web jsou už povolené výše).
        for rule in "8091/tcp:Hlidac Ecowitt" "8092/tcp:Hlidac cidla"; do
            port=${rule%%/*}; rest=${rule#*/}; proto=${rest%%:*}; comment=${rest#*:}
            ufw allow from "$LAN_NET" to any port "$port" proto "$proto" comment "$comment" >/dev/null \
                || warn "Pravidlo firewallu pro port $port se nepodařilo přidat"
        done
        if LC_ALL=C ufw status | grep -q "Status: active"; then
            ok "ufw je zapnutý: povoleno DNS ($DNS_PORT), web ($WEB_PORT), meteostanice (8091) a čidla (8092) jen z $LAN_NET"
        else
            ok "ufw je vypnutý; pravidla (jen z $LAN_NET) jsou připravena pro případ, že ho zapneš"
        fi
    else
        warn "Nepodařilo se zjistit místní síť – pravidla firewallu nepřidána"
    fi
else
    ok "Firewall ufw není nainstalovaný – nic nenastavuji"
fi

# ---------------------------------------------------------------- 11) kontrola portu 53 a spuštění
step "Spuštění"
if command -v ss >/dev/null && [ -n "$LAN_IP" ]; then
    BUSY=$(ss -H -lnu "sport = :$DNS_PORT" 2>/dev/null | awk '{print $4}' \
        | grep -Ev '^(127\.0\.0\.53|127\.0\.0\.54)%?[^:]*:' | grep -E "^(0\.0\.0\.0|\*|\[::\]|$LAN_IP)[:%]" || true)
    # při aktualizaci drží port běžící Hlídač - to není cizí program
    HPID=$(systemctl show -p MainPID --value hlidac 2>/dev/null || echo 0)
    if [ -n "$BUSY" ] && { [ "${HPID:-0}" = 0 ] || ! ss -H -lnup "sport = :$DNS_PORT" 2>/dev/null | grep -q "pid=$HPID,"; }; then
        warn "Port $DNS_PORT už drží jiný program ($BUSY) – DNS senzor se nespustí. Zjistíš: sudo ss -lunp 'sport = :$DNS_PORT'"
    fi
fi
SVC_OK=0
MARK=/var/lib/hlidac-update/ceka
rollback_now() {
    set +e
    if [ -z "$PREV" ] || [ ! -x "$PREV/bin/python" ]; then
        rm -f "$MARK"; COMMITTED=1; return 1
    fi
    warn "Vracím předchozí verzi ($PREV)"
    switch_to "$VENV" "$PREV"
    restore_managed
    rm -f "$MARK"
    SWITCHED=0
    [ "$HAVE_SYSTEMD" = 1 ] && systemctl restart hlidac
    return 0
}
ok "Zkušební spuštění nové verze (jiné porty, bez dat – doma se nic nemění)…"
if ! smoke_test "$NEW/venv" "$SVC_USER" "${CFG_UPSTREAM:-$UPSTREAM}"; then
    rm -rf "$NEW"
    restore_managed
    [ -n "$PREV" ] || die "Nová instalace se nespustila (viz výpis výše)."
    printf '\n%sCHYBA: Nová verze se při zkoušce nespustila – NIC SE NEZMĚNILO, Hlídač běží dál ve staré verzi.%s\n' "$R$B" "$N" >&2
    exit 3
fi
ok "Zkouška prošla"
if [ -n "$PREV" ] && [ -f "$DATA_DIR/hlidac.db" ]; then
    # nová verze může převést databázi na nové schéma - záloha pro jistotu
    runuser -u "$SVC_USER" -- env HLIDAC_HOME="$DATA_DIR" "$NEWPY" -I -c \
        'from pathlib import Path; from hlidac import backup; h = Path("'"$DATA_DIR"'"); backup.make_backup(h / "hlidac.db", h, keep=10**6, prefix="pred-aktualizaci")' \
        >/dev/null 2>&1 && ok "Záloha databáze před aktualizací" || warn "Zálohu databáze se nepodařilo udělat – pokračuji"
fi
if [ -n "$PREV" ]; then
    mkdir -p "$(dirname "$MARK")"
    printf '%s\n%s\n' "$PREV" "$$" > "$MARK"     # pojistka pro výpadek proudu (hlidac-guard.sh)
fi
switch_to "$VENV" "$NEW/venv" || die "Přepnutí na novou verzi selhalo"
SWITCHED=1; EVER_SWITCHED=1
ok "Přepnuto na novou verzi, kontroluji ji"
set +e          # od teď každá chyba vede na návrat zpět, ne na konec skriptu
if [ "$HAVE_SYSTEMD" = 1 ]; then
    systemctl daemon-reload
    systemctl enable hlidac >/dev/null 2>&1
    systemctl enable --now hlidac-update.path >/dev/null 2>&1 || warn "Nepodařilo se zapnout hlidac-update.path (aktualizace z webu)"
    systemctl enable --now hlidac-os-check.timer >/dev/null 2>&1 || warn "Nepodařilo se zapnout hlidac-os-check.timer (kontrola aktualizací systému)"
    systemctl restart hlidac
    sleep 2
    MAINPID=$(systemctl show -p MainPID --value hlidac 2>/dev/null)
    rc=0
    probe "$NEW/venv" "$DNS_CHECK_ADDR" "$DNS_PORT" "$WEB_CHECK_HOST" "$WEB_PORT" 300 "$MAINPID" "$DNS_WAIT" 30 || rc=$?
    if [ "$rc" = 0 ]; then
        COMMITTED=1; rm -f "$MARK"; SVC_OK=1
        ok "Služba hlidac běží (DNS i web odpovídají) a spouští se sama po zapnutí PC"
        cleanup_releases "$RELEASES" 3 "$NEW" "${PREV%/venv}" || true
    elif [ -n "$PREV" ] && [ -x "$PREV/bin/python" ]; then
        [ "$rc" = 2 ] && warn "Nová verze běží jen v NOUZOVÉM REŽIMU (databázi nejde otevřít)."
        warn "Nová verze nefunguje – vracím předchozí. Log nové verze:"
        journalctl -u hlidac -n 30 --no-pager
        rollback_now
        sleep 2
        prc=0
        probe "$PREV" "$DNS_CHECK_ADDR" "$DNS_PORT" "$WEB_CHECK_HOST" "$WEB_PORT" 300 \
            "$(systemctl show -p MainPID --value hlidac 2>/dev/null)" "$DNS_WAIT" 30 || prc=$?
        if [ "$prc" = 0 ]; then
            printf '\n%sCHYBA: Nová verze nefungovala, Hlídač se VRÁTIL na předchozí verzi a běží.%s\n' "$R$B" "$N" >&2
        elif [ "$prc" = 2 ]; then
            printf '\n%sCHYBA: Nová verze nefungovala, Hlídač se vrátil na předchozí verzi. DNS běží, databáze ne (nouzový režim).%s\n' "$R$B" "$N" >&2
        else
            printf '\n%sCHYBA: Nová verze nefungovala, vrácena předchozí verze, ale ani ta zatím neodpovídá. Stav: systemctl status hlidac%s\n' "$R$B" "$N" >&2
        fi
        exit 3
    elif [ "$rc" = 2 ]; then
        COMMITTED=1; SVC_OK=2
        warn "Hlídač běží v NOUZOVÉM REŽIMU: DNS (internet doma) funguje, ale databáze nejde otevřít."
        journalctl -u hlidac -n 30 --no-pager
    else
        COMMITTED=1
        warn "Služba se nerozběhla. Posledních 30 řádků logu:"
        journalctl -u hlidac -n 30 --no-pager
        die "Hlídač neběží – pošli výpis výše. Stav: systemctl status hlidac"
    fi
else
    COMMITTED=1; rm -f "$MARK"
    warn "systemd tu neběží (kontejner?) – službu nespouštím. Ručně: sudo -u $SVC_USER HLIDAC_HOME=$DATA_DIR $VENV/bin/python -m hlidac"
fi
set -e
[ -n "$PREV" ] && [ "$SVC_OK" = 1 ] && ok "Aktualizace hotová. DNS v síti vypadlo jen na pár sekund při přepnutí."

# ---------------------------------------------------------------- 12) shrnutí
SHOW_IP=${LAN_IP:-"(nezjištěno – příkaz: ip -4 addr)"}
printf '\n%s%s==================== Hotovo ====================%s\n' "$G" "$B" "$N"
printf '  IP adresa tohoto PC:  %s%s%s\n' "$B" "$SHOW_IP" "$N"
printf '  Web Hlídače:          %shttp://%s:%s%s   (na tomto PC i http://localhost:%s)\n' "$B" "${LAN_IP:-localhost}" "$WEB_PORT" "$N" "$WEB_PORT"
printf '  DNS server pro síť:   %s%s%s  (tuto adresu zadej v routeru / na zařízení jako DNS)\n' "$B" "$SHOW_IP" "$N"
printf '  Data:                 %s\n' "$DATA_DIR"
if [ -n "$PREV" ] && [ "$SVC_OK" = 1 ]; then
    # aktualizace: heslo, rezervace IP i token už jsou nastavené z první instalace („hotová“ hlásí ř. výše)
    printf '\n  Data i nastavení zůstala. Co je nového: http://%s:%s/zmeny\n' "${LAN_IP:-localhost}" "$WEB_PORT"
    printf '   Stav služby: systemctl status hlidac    Log: journalctl -u hlidac -f\n'
    printf '   Když něco nefunguje: sudo hlidac-vratit (návrat na předchozí verzi)\n'
else
printf '\n  Další kroky:\n'
printf '   1. Na TOMTO PC otevři http://localhost:%s a nastav heslo (jinde to při prvním spuštění nejde).\n' "$WEB_PORT"
printf '   2. V routeru zarezervuj tomuto PC pevnou IP %s (viz README, Varianta B).\n' "$SHOW_IP"
printf '   3. Stav služby: systemctl status hlidac    Log: journalctl -u hlidac -f\n'
printf '   4. Aktualizace: v Nastavení → Aktualizace (vlož token GitHubu).  Odinstalace: sudo bash %s/uninstall.sh\n' "$APP_DIR"
fi
