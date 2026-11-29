#!/usr/bin/env bash
# Aktualizace Hlídače z webu (Nastavení → Aktualizace). Spouští ji systemd jako root
# (hlidac-update.service), když služba Hlídače vytvoří soubor-žádost
# /var/lib/hlidac/aktualizace/pozadavek (hlídá ho hlidac-update.path).
#
# Bezpečnost: obsah žádosti se nečte. Zdroj je pevně tento repozitář na GitHubu (větev main);
# z databáze Hlídače se bere jen přístupový token (jen písmena, čísla a _).
# Stav a log jdou do /var/lib/hlidac-update (patří rootovi, Hlídač je jen čte).
#
# Ručně:  sudo systemctl start hlidac-update.service   (nebo spusť znovu instalaci ze ZIPu)
set -uo pipefail
umask 022

REPO=jirimaly-svg/hlidac
DATA_DIR=/var/lib/hlidac
REQ=$DATA_DIR/aktualizace/pozadavek
STATE_DIR=/var/lib/hlidac-update
VENV=/opt/hlidac/venv

rm -f "$REQ"                      # hned smazat, jinak by ji hlidac-update.path spustil znovu
mkdir -p "$STATE_DIR"
chmod 0755 "$STATE_DIR"
LOG=$STATE_DIR/posledni.log
: > "$LOG"
exec > >(tee -a "$LOG") 2>&1

state() {  # state <stav> <zpráva>  -> stav.json (čte ho web Hlídače)
    "$VENV/bin/python" - "$1" "$2" > "$STATE_DIR/stav.json.tmp" <<'PY'
import json, sys, time
print(json.dumps({"state": sys.argv[1], "message": sys.argv[2], "ts": int(time.time())}, ensure_ascii=False))
PY
    mv -f "$STATE_DIR/stav.json.tmp" "$STATE_DIR/stav.json"
}

state running "Aktualizace běží…"
echo "Aktualizace Hlídače $(date '+%d.%m.%Y %H:%M:%S')"

# Token a commit, který web ukázal jako „nová verze“ (update_latest) - instaluje se přesně ten,
# ne co je v main zrovna teď (posudek S12). Obojí se ověří, než se použije.
read -r TOKEN SHA < <("$VENV/bin/python" - "$DATA_DIR/hlidac.db" <<'PY' 2>/dev/null
import json, re, sqlite3, sys
tok = sha = "-"
try:
    c = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True)
    r = c.execute("SELECT value FROM settings WHERE key='update_github_token'").fetchone()
    t = (r[0] if r else "") or ""
    if re.fullmatch(r"[A-Za-z0-9_]{20,255}", t):
        tok = t
    r = c.execute("SELECT value FROM settings WHERE key='update_latest'").fetchone()
    s = (json.loads(r[0]).get("full_sha") if r and r[0] else "") or ""
    if re.fullmatch(r"[0-9a-f]{40}", s):
        sha = s
except Exception:
    pass
print(tok, sha)
PY
)
[ "${TOKEN:--}" = "-" ] && TOKEN=""
[ "${SHA:--}" = "-" ] && SHA=""
REF=${SHA:-main}
if [ -n "$SHA" ]; then echo "Instaluji verzi ${SHA:0:7} (ta, kterou ukázalo Nastavení)"
else echo "Instaluji nejnovější verzi z main"; fi

TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
# token jen přes stdin (curl -K -), ne na příkazové řádce - tu vidí každý uživatel PC v `ps`
CURLCFG="header = \"Accept: application/vnd.github+json\""
[ -n "$TOKEN" ] && CURLCFG="$CURLCFG
header = \"Authorization: Bearer $TOKEN\""
if ! printf '%s\n' "$CURLCFG" | curl -fsSL --max-time 300 -K - \
        "https://api.github.com/repos/$REPO/tarball/$REF" -o "$TMP/hlidac.tar.gz"; then
    state failed "Stažení z GitHubu selhalo – zkontroluj token (Nastavení → Aktualizace) a připojení k internetu. Hlídač běží dál."
    exit 1
fi
mkdir -p "$TMP/src"
if ! tar -xzf "$TMP/hlidac.tar.gz" -C "$TMP/src" --strip-components=1 \
        || [ ! -f "$TMP/src/scripts/linux/install.sh" ]; then
    state failed "Stažený archiv není Hlídač. Hlídač běží dál."
    exit 1
fi
rc=0
HLIDAC_UPDATE=1 HLIDAC_SHA=${SHA:0:12} bash "$TMP/src/scripts/linux/install.sh" || rc=$?
if [ "$rc" = 0 ]; then
    V=$("$VENV/bin/python" -c 'import hlidac; print(hlidac.version_label())' 2>/dev/null || echo "?")
    state ok "Aktualizováno na verzi $V"
elif [ "$rc" = 3 ]; then
    state failed "Nová verze nefungovala – Hlídač běží dál v předchozí verzi (nic se nezměnilo nebo se sám vrátil). Podrobnosti v logu níže."
    exit 1
else
    state failed "Instalace nové verze selhala – podrobnosti v logu níže."
    systemctl start hlidac 2>/dev/null || true
    exit 1
fi
