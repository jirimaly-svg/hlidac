#!/usr/bin/env bash
# Kontrola čekajících aktualizací operačního systému (posudek poradce 12. 12. 2026).
# Spouští ji systemd jako root jednou denně v noci (hlidac-os-check.timer).
#
# NIC NEINSTALUJE a nic nerestartuje: jen `apt-get update` (seznam balíků) a SIMULACE
# `apt-get -s dist-upgrade`. Výsledek zapíše do /var/lib/hlidac-update/os.json, odkud ho Hlídač
# (bez práv roota) čte pro stránku Stav systému a upozornění do mobilu.
#
# Ručně:  sudo systemctl start hlidac-os-check.service
set -uo pipefail
umask 022

STATE_DIR=/var/lib/hlidac-update
OUT=$STATE_DIR/os.json
PY=/opt/hlidac/venv/bin/python
LOCK_FILE=/run/hlidac-install.lock   # stejný zámek drží install.sh a update.sh

[ "$(id -u)" -eq 0 ] || { echo "Spusť jako root (sudo)." >&2; exit 1; }
command -v apt-get >/dev/null || { echo "Chybí apt-get – kontrola se přeskakuje."; exit 0; }
# Po návratu na starší verzi Hlídače (bez oscheck) časovač zůstane: nic nespouštět, ani apt.
"$PY" -I -c 'import hlidac.oscheck' 2>/dev/null || { echo "Tato verze Hlídače kontrolu aktualizací nemá."; exit 0; }
# Instalace nebo aktualizace Hlídače právě běží: dnes nic. Zámek se jen vyzkouší a HNED pustí -
# kontrola systému nesmí blokovat aktualizaci ani návrat Hlídače (posudek). Souběh apt s apt
# z install.sh hlídá DPkg::Lock::Timeout.
exec 9>"$LOCK_FILE"
flock -n 9 || { echo "Běží instalace nebo aktualizace Hlídače – kontrola se přeskakuje."; exit 0; }
exec 9>&-
mkdir -p "$STATE_DIR"
chmod 0755 "$STATE_DIR"

write_failed() {
    "$PY" -I -m hlidac.oscheck --write "$OUT" --failed "$1" || echo "Zápis $OUT selhal" >&2
}

# Zámek apt (unattended-upgrades, ruční apt) čekat nejvýš 10 minut, pak to vzdát.
# --error-on=any: nestažený seznam balíků = chyba (jinak by simulace běžela nad starými seznamy).
APT_OPTS=(-o DPkg::Lock::Timeout=600 -o Acquire::Retries=2)
if ! LC_ALL=C apt-get "${APT_OPTS[@]}" --error-on=any -qq update >/dev/null 2>"$STATE_DIR/os-check.err"; then
    write_failed "apt-get update selhal ($(tail -n1 "$STATE_DIR/os-check.err" | cut -c1-200))"
    exit 0
fi
SIM=$(LC_ALL=C apt-get "${APT_OPTS[@]}" -s -q dist-upgrade 2>"$STATE_DIR/os-check.err") || {
    write_failed "simulace aktualizace selhala ($(tail -n1 "$STATE_DIR/os-check.err" | cut -c1-200))"
    exit 0
}
rm -f "$STATE_DIR/os-check.err"
printf '%s\n' "$SIM" | "$PY" -I -m hlidac.oscheck --write "$OUT" || { echo "Zápis $OUT selhal" >&2; exit 1; }
echo "Kontrola aktualizací systému hotová: $OUT"
