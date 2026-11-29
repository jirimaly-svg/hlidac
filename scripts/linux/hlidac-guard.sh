#!/bin/bash
# Pojistka aktualizace (spouští ji systemd jako root před každým startem Hlídače:
# ExecStartPre=+ v hlidac.service). Když aktualizace nedoběhla - výpadek proudu, restart PC
# nebo zabitý instalátor mezi přepnutím na novou verzi a její kontrolou - vrátí předchozí,
# ověřenou verzi. Záměrně jednoduché a mimo složky verzí: musí fungovat i s rozbitou novou verzí.
MARK=${HLIDAC_GUARD_MARK:-/var/lib/hlidac-update/ceka}   # proměnné jen pro testy
VENV=${HLIDAC_GUARD_VENV:-/opt/hlidac/venv}
[ -f "$MARK" ] || exit 0
PREV=$(sed -n 1p "$MARK")
PID=$(sed -n 2p "$MARK")
# instalátor ještě běží a kontroluje novou verzi: nic nedělat
if [ -n "$PID" ] && kill -0 "$PID" 2>/dev/null && grep -qa install.sh "/proc/$PID/cmdline" 2>/dev/null; then
    exit 0
fi
case "$PREV" in "${VENV%/venv}"/releases/*/venv) ;; *) rm -f "$MARK"; exit 0 ;; esac
if [ -x "$PREV/bin/python" ]; then
    ln -sfn "$PREV" "$VENV.new" && mv -Tf "$VENV.new" "$VENV"
    echo "Hlídač: aktualizace nedoběhla, vrácena předchozí verze ($PREV)"
fi
rm -f "$MARK"
exit 0
