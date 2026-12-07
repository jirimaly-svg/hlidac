#!/usr/bin/env bash
# Měření televizního signálu (DVB-T2) pro Hlídač – volitelný doplněk, instaluje se zvlášť.
#
#   sudo bash scripts/linux/tv-install.sh            instalace (Hlídač už musí být nainstalovaný)
#   sudo bash scripts/linux/tv-install.sh --scan     znovu najít multiplexy (třeba po přeladění vysílačů)
#   sudo bash scripts/linux/tv-install.sh --remove   odebrat (měření v Hlídači zůstanou)
#
# Co skript udělá:
#   - doinstaluje balík dvb-tools (program dvbv5-zap), pokud chybí,
#   - vytvoří systémového uživatele "hlidac-tv" ve skupině "video" (přístup k tuneru /dev/dvb),
#   - nastavení a token v /var/lib/hlidac-tv/tv.json (jen pro hlidac-tv),
#   - službu hlidac-tv.service + časovač hlidac-tv.timer (měření každých 15 minut),
#   - jednou najde multiplexy (kanály 21–48, asi 2 minuty).
# Služba Hlídače (DNS) se NEMĚNÍ: měření běží zvlášť a data posílá na příjem čidel (127.0.0.1:8092).
set -euo pipefail
umask 022

APP_DIR=/opt/hlidac
VENV=$APP_DIR/venv
TV_USER=hlidac-tv
TV_DIR=/var/lib/hlidac-tv
CONFIG=$TV_DIR/tv.json
UNIT=/etc/systemd/system/hlidac-tv.service
TIMER=/etc/systemd/system/hlidac-tv.timer

ok() { printf '  \e[32m✓\e[0m %s\n' "$*"; }
die() { printf '\e[31mChyba:\e[0m %s\n' "$*" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || die "Spusť jako správce:  sudo bash $0 $*"
MODE=install
case "${1:-}" in
    "") ;;
    --scan) MODE=scan ;;
    --remove) MODE=remove ;;
    -h|--help) sed -n '2,14p' "$0"; exit 0 ;;
    *) die "Neznámý parametr: $1 (povolené: --scan, --remove)" ;;
esac

if [ "$MODE" = remove ]; then
    systemctl disable --now hlidac-tv.timer >/dev/null 2>&1 || true
    systemctl stop hlidac-tv.service >/dev/null 2>&1 || true
    rm -f "$UNIT" "$TIMER"
    systemctl daemon-reload
    rm -rf "$TV_DIR"
    id -u "$TV_USER" >/dev/null 2>&1 && userdel "$TV_USER" 2>/dev/null || true
    ok "Měření televizního signálu odebráno. Čidla tv-k… v Hlídači smažeš na stránce Čidla."
    exit 0
fi

[ -x "$VENV/bin/python" ] || die "Hlídač není nainstalovaný ($VENV). Nejdřív: sudo bash scripts/linux/install.sh"
# -I a cd /: kontrolovat nainstalovanou verzi, ne složku rozbaleného ZIPu, ze které se skript spouští
(cd / && "$VENV/bin/python" -I -c "import hlidac.tv") 2>/dev/null \
    || die "Nainstalovaný Hlídač je starší a neumí měřit televizi. Aktualizuj ho (Nastavení → Aktualizace) a spusť znovu."

if [ "$MODE" = install ]; then
    if ! command -v dvbv5-zap >/dev/null; then
        apt-get update -qq || true
        DEBIAN_FRONTEND=noninteractive apt-get install -y -qq dvb-tools >/dev/null \
            || die "Instalace balíku dvb-tools selhala. Zkus: sudo apt update && sudo apt install dvb-tools"
    fi
    ok "dvb-tools: $(command -v dvbv5-zap)"

    if ! id -u "$TV_USER" >/dev/null 2>&1; then
        useradd --system --user-group --no-create-home --home-dir "$TV_DIR" --shell /usr/sbin/nologin "$TV_USER"
    fi
    usermod -a -G video "$TV_USER"
    install -d -m 0700 -o "$TV_USER" -g "$TV_USER" "$TV_DIR"
    ok "Uživatel $TV_USER (skupina video), nastavení v $TV_DIR"

    cat > "$UNIT" <<UNIT
# Vytvořeno skriptem scripts/linux/tv-install.sh (Hlídač) – měření televizního signálu DVB-T2.
[Unit]
Description=Hlídač – měření televizního signálu (DVB-T2)
After=hlidac.service

[Service]
Type=oneshot
User=$TV_USER
Group=$TV_USER
SupplementaryGroups=video
Environment=HLIDAC_TV_CONFIG=$CONFIG
WorkingDirectory=/
# po návratu na starší verzi bez měření televize se služba jen přeskočí (ne selže)
ExecCondition=$VENV/bin/python -I -c "import importlib.util, sys; sys.exit(0 if importlib.util.find_spec('hlidac.tv') else 1)"
ExecStart=$VENV/bin/python -I -m hlidac.tv run
TimeoutStartSec=15min
UMask=0077
Nice=10
NoNewPrivileges=yes
ProtectSystem=strict
ReadWritePaths=$TV_DIR
ProtectHome=yes
PrivateTmp=yes
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectControlGroups=yes
ProtectKernelLogs=yes
ProtectClock=yes
ProtectHostname=yes
ProtectProc=invisible
RestrictNamespaces=yes
RestrictRealtime=yes
RestrictSUIDSGID=yes
LockPersonality=yes
SystemCallArchitectures=native
LimitCORE=0
# data jen do Hlídače na tomtéž počítači – ani upravená adresa v tv.json nepošle token ven
IPAddressDeny=any
IPAddressAllow=localhost
RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX AF_NETLINK
CapabilityBoundingSet=
UNIT
    cat > "$TIMER" <<UNIT
# Vytvořeno skriptem scripts/linux/tv-install.sh (Hlídač).
[Unit]
Description=Hlídač – měření televizního signálu každých 15 minut

[Timer]
OnBootSec=3min
OnUnitActiveSec=15min
RandomizedDelaySec=30

[Install]
WantedBy=timers.target
UNIT
    chmod 0644 "$UNIT" "$TIMER"
    systemctl daemon-reload
    ok "Služba hlidac-tv a časovač (každých 15 min)"
fi

# hledání a pravidelné měření by se přetahovaly o tuner
systemctl stop hlidac-tv.timer hlidac-tv.service >/dev/null 2>&1 || true
ls /dev/dvb/adapter* >/dev/null 2>&1 || die "Tuner nenalezen (/dev/dvb). Je zapojený v USB? Po zapojení spusť:  sudo bash $0 --scan"
if ! (cd / && runuser -u "$TV_USER" -- env HLIDAC_TV_CONFIG="$CONFIG" "$VENV/bin/python" -I -m hlidac.tv scan); then
    systemctl start hlidac-tv.timer >/dev/null 2>&1 || true
    die "Žádný multiplex se nenaladil. Je tuner připojený k anténě (přes rozbočovač)? Zkus znovu:  sudo bash $0 --scan"
fi
systemctl enable --now hlidac-tv.timer >/dev/null
systemctl start --no-block hlidac-tv.service
ok "Měření běží. V Hlídači: Čidla → u čidel tv-k… klikni Přijmout (zapni Čidla → Příjem dat z čidel, pokud je vypnutý)."
# tuner bere z USB stovky mA a na Raspberry Pi 3B+ je na stejné sběrnici i síťová karta: podpětí = výpadek DNS
if command -v vcgencmd >/dev/null; then
    THR=$(vcgencmd get_throttled 2>/dev/null | cut -d= -f2)
    if [ -n "$THR" ] && [ "$THR" != "0x0" ]; then
        printf '\e[33mPozor:\e[0m Raspberry Pi hlásí podpětí (get_throttled=%s). Použij oficiální zdroj 5 V / 2,5 A\n' "$THR"
        printf '       nebo zapoj tuner přes napájený USB hub – jinak může vypadnout síť a s ní DNS celé domácnosti.\n'
    fi
fi
