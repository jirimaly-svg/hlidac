#!/usr/bin/env bash
# Odinstalace Hlídače z Linuxu.
#
#   sudo bash /opt/hlidac/uninstall.sh            službu a program odebere, data v /var/lib/hlidac PONECHÁ
#   sudo bash /opt/hlidac/uninstall.sh --purge    smaže i data (databázi, nastavení, heslo) a uživatele hlidac
#   --yes                                          bez kontrolní otázky
#
# DŮLEŽITÉ: pokud má router (Archer MR600) jako Primary DNS nastavenou IP tohoto PC, vrať ho NEJDŘÍV
# zpět na 0.0.0.0 - jinak po odinstalaci přestane v celé síti fungovat internet (překlad jmen).
set -euo pipefail

APP_DIR=/opt/hlidac
DATA_DIR=/var/lib/hlidac
SVC_USER=hlidac
UNIT_FILE=/etc/systemd/system/hlidac.service
RESOLVED_DROPIN=/etc/systemd/resolved.conf.d/hlidac.conf
NM_DROPIN=/etc/NetworkManager/conf.d/hlidac-dns.conf
WATCHDOG_DROPIN=/etc/systemd/system.conf.d/hlidac-watchdog.conf
IMPORT_CMD=/usr/local/bin/hlidac-import
ROLLBACK_CMD=/usr/local/bin/hlidac-vratit
DESKTOP_FILE=/usr/share/applications/hlidac.desktop

PURGE=0; YES=0
for a in "$@"; do
    case "$a" in
        --purge) PURGE=1 ;;
        --yes|-y) YES=1 ;;
        -h|--help) sed -n '2,10p' "$0"; exit 0 ;;
        *) echo "Neznámý parametr: $a (povolené: --purge, --yes)" >&2; exit 2 ;;
    esac
done
[ "$(id -u)" -eq 0 ] || { echo "Spusť jako správce:  sudo bash $0 $*" >&2; exit 1; }

echo "Odinstalace Hlídače."
echo "Pokud router posílá zařízením jako DNS adresu tohoto PC, vrať v routeru Primary DNS na 0.0.0.0"
echo "(http://tplinkmodem.net -> Advanced -> Network -> LAN Settings), jinak síť po odinstalaci ztratí internet."
if [ "$PURGE" = 1 ]; then echo "Smažou se i DATA v $DATA_DIR (historie, nastavení, hesla)."; fi
if [ "$YES" = 0 ] && [ -t 0 ]; then
    read -r -p "Pokračovat? [a/N] " ans
    case "$ans" in a|A|ano|y|Y|yes) ;; *) echo "Zrušeno."; exit 0 ;; esac
fi

if [ -d /run/systemd/system ]; then
    # volitelné měření televizního signálu (tv-install.sh) – bez programu v /opt/hlidac by jen selhávalo
    systemctl disable --now hlidac-tv.timer >/dev/null 2>&1 || true
    systemctl stop hlidac-tv.service >/dev/null 2>&1 || true
    systemctl disable --now hlidac-update.path >/dev/null 2>&1 || true
    systemctl disable --now hlidac-os-check.timer >/dev/null 2>&1 || true
    systemctl stop hlidac-os-check.service >/dev/null 2>&1 || true
    systemctl disable --now hlidac >/dev/null 2>&1 || true
fi
rm -f "$UNIT_FILE" /etc/systemd/system/hlidac-update.service /etc/systemd/system/hlidac-update.path \
    /etc/systemd/system/hlidac-tv.service /etc/systemd/system/hlidac-tv.timer \
    /etc/systemd/system/hlidac-os-check.service /etc/systemd/system/hlidac-os-check.timer
rm -rf /var/lib/hlidac-update
[ -d /run/systemd/system ] && systemctl daemon-reload
echo "  Služba hlidac odebrána."

if [ -f "$RESOLVED_DROPIN" ]; then
    rm -f "$RESOLVED_DROPIN"
    rmdir --ignore-fail-on-non-empty "$(dirname "$RESOLVED_DROPIN")" 2>/dev/null || true
    if [ -d /run/systemd/system ] && systemctl is-active --quiet systemd-resolved; then
        systemctl restart systemd-resolved
    fi
    echo "  Záložní DNS pro systemd-resolved odebráno (původní nastavení)."
fi

if [ -f "$NM_DROPIN" ]; then
    rm -f "$NM_DROPIN"
    if [ -d /run/systemd/system ] && systemctl is-active --quiet NetworkManager; then
        systemctl reload NetworkManager || true
    fi
    echo "  DNS routeru pro NetworkManager odebráno (původní nastavení)."
fi
if [ -f "$WATCHDOG_DROPIN" ]; then
    rm -f "$WATCHDOG_DROPIN"
    rmdir --ignore-fail-on-non-empty "$(dirname "$WATCHDOG_DROPIN")" 2>/dev/null || true
    echo "  Hardwarový hlídací pes odebrán (projeví se po restartu)."
fi

if command -v ufw >/dev/null; then
    # `ufw show added` vypíše pravidla i při vypnutém ufw, např.:
    #   ufw allow from 192.168.1.0/24 to any port 53 proto udp comment 'Hlidac DNS'
    n=0
    while IFS= read -r line; do
        rule=${line#ufw }
        # shellcheck disable=SC2086  # pravidlo se má rozdělit na slova (bez komentáře, ten ufw delete nepotřebuje)
        ufw delete ${rule%% comment *} >/dev/null && n=$((n + 1))
    done < <(LC_ALL=C ufw show added 2>/dev/null | grep -E "^ufw allow .*comment 'Hlidac (DNS|web|Ecowitt|cidla)'" || true)
    echo "  Firewall: odebraná pravidla Hlídače: $n."
fi

rm -rf "$APP_DIR" "$IMPORT_CMD" "$ROLLBACK_CMD" "$DESKTOP_FILE"
echo "  Program ($APP_DIR) odebrán."

if [ "$PURGE" = 1 ]; then
    rm -rf "$DATA_DIR" /var/lib/hlidac-tv
    if id -u "$SVC_USER" >/dev/null 2>&1; then userdel "$SVC_USER" 2>/dev/null || true; fi
    if id -u hlidac-tv >/dev/null 2>&1; then userdel hlidac-tv 2>/dev/null || true; fi
    getent group "$SVC_USER" >/dev/null && groupdel "$SVC_USER" 2>/dev/null || true
    echo "  Data a uživatel $SVC_USER smazány."
else
    echo "  Data zůstala v $DATA_DIR (při nové instalaci se použijí). Smazání: sudo rm -rf $DATA_DIR"
fi
echo "Hotovo."
