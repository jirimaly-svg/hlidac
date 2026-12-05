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
chmod 0640 "$LOG"; chgrp hlidac "$LOG" 2>/dev/null || true   # log čte web Hlídače, ostatní ne
exec > >(tee -a "$LOG") 2>&1

state() {  # state <stav> <zpráva>  -> stav.json (čte ho web Hlídače)
    # přepsat jen platným souborem: když Python zrovna nejde spustit (přepínání venv), starý stav zůstane
    if "$VENV/bin/python" - "$1" "$2" > "$STATE_DIR/stav.json.tmp" <<'PY'
import json, sys, time
print(json.dumps({"state": sys.argv[1], "message": sys.argv[2], "ts": int(time.time())}, ensure_ascii=False))
PY
    then
        mv -f "$STATE_DIR/stav.json.tmp" "$STATE_DIR/stav.json"
    else
        # Python nejde spustit (rozbitý venv): záložní zápis, ať v GUI nezůstane „běží…“ navždy.
        # Zprávy jsou pevné texty bez uvozovek a zpětných lomítek - escapování netřeba.
        printf '{"state": "%s", "message": "%s", "ts": %s}\n' "$1" "$2" "$(date +%s)" > "$STATE_DIR/stav.json.tmp" \
            && mv -f "$STATE_DIR/stav.json.tmp" "$STATE_DIR/stav.json"
    fi
}

FINISHED=0
TMP=""
# Jediný trap EXIT (druhý by ten první přepsal): zabitá aktualizace (timeout systemd, vypnutí PC)
# nesmí v GUI viset jako „běží…“ navždy a dočasná složka se smaže při jakémkoli konci.
on_exit() {
    [ "$FINISHED" = 1 ] || state failed "Aktualizace byla přerušena. Hlídač běží dál (nová verze se buď nepřepnula, nebo se vrátí předchozí)."
    if [ -n "$TMP" ]; then rm -rf "$TMP"; fi
}
trap on_exit EXIT
trap 'exit 143' TERM INT HUP      # signál = řádný konec, tedy se provede on_exit (jako v install.sh)
done_state() { FINISHED=1; state "$@"; }
state running "Aktualizace běží…"
echo "Aktualizace Hlídače $(date '+%d.%m.%Y %H:%M:%S')"

# Token a commit, který web ukázal jako „nová verze“ (update_latest) - instaluje se přesně ten,
# ne co je v main zrovna teď (posudek S12). Obojí se ověří, než se použije.
# databázi (patří službě, i s -wal/-shm) čte uživatel služby, ne root (posudek S1)
read -r TOKEN SHA < <(cd / && runuser -u hlidac -- "$VENV/bin/python" -I - "$DATA_DIR/hlidac.db" <<'PY' 2>/dev/null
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
# Přišpendlený commit jen když je NOVĚJŠÍ než nainstalovaný (update_latest může být zastaralé,
# třeba po ruční instalaci ze ZIPu) - jinak by se nainstalovala starší verze.
CUR=$("$VENV/bin/python" -c 'import hlidac; print(hlidac.BUILD_COMMIT.rstrip("+"))' 2>/dev/null || true)
if [ -n "$SHA" ] && [ -n "$CUR" ]; then
    case "$SHA" in
        "$CUR"*) done_state ok "Už máš tuto verzi (${SHA:0:7})."; exit 0 ;;
    esac
    REL=$(printf '%s\n' "header = \"Accept: application/vnd.github+json\"" \
            ${TOKEN:+"header = \"Authorization: Bearer $TOKEN\""} \
          | curl -fsSL --max-time 30 -K - "https://api.github.com/repos/$REPO/compare/$CUR...$SHA" 2>/dev/null \
          | "$VENV/bin/python" -c 'import json,sys; print(json.load(sys.stdin).get("status",""))' 2>/dev/null || true)
    case "$REL" in
        ahead|"") ;;                      # novější (nebo nejde ověřit: verze, kterou ukázalo GUI)
        *) echo "Uložená nová verze ${SHA:0:7} není novější než nainstalovaná ($REL) – beru main."; SHA="" ;;
    esac
fi
REF=${SHA:-main}
if [ -n "$SHA" ]; then echo "Instaluji verzi ${SHA:0:7} (ta, kterou ukázalo Nastavení)"
else echo "Instaluji nejnovější verzi z main"; fi

TMP=$(mktemp -d) || { TMP=""; done_state failed "Nejde vytvořit dočasnou složku (je plný disk?). Hlídač běží dál."; exit 1; }
# token jen přes stdin (curl -K -), ne na příkazové řádce - tu vidí každý uživatel PC v `ps`
CURLCFG="header = \"Accept: application/vnd.github+json\""
[ -n "$TOKEN" ] && CURLCFG="$CURLCFG
header = \"Authorization: Bearer $TOKEN\""
if ! printf '%s\n' "$CURLCFG" | curl -fsSL --max-time 300 -K - \
        "https://api.github.com/repos/$REPO/tarball/$REF" -o "$TMP/hlidac.tar.gz"; then
    done_state failed "Stažení z GitHubu selhalo – zkontroluj token (Nastavení → Aktualizace) a připojení k internetu. Hlídač běží dál."
    exit 1
fi
mkdir -p "$TMP/src"
if ! tar -xzf "$TMP/hlidac.tar.gz" -C "$TMP/src" --strip-components=1 \
        || [ ! -f "$TMP/src/scripts/linux/install.sh" ]; then
    done_state failed "Stažený archiv není Hlídač. Hlídač běží dál."
    exit 1
fi
rc=0
HLIDAC_UPDATE=1 HLIDAC_SHA=${SHA:0:12} bash "$TMP/src/scripts/linux/install.sh" || rc=$?
if [ "$rc" = 0 ]; then
    V=$("$VENV/bin/python" -c 'import hlidac; print(hlidac.version_label())' 2>/dev/null || echo "?")
    done_state ok "Aktualizováno na verzi $V"
else
    # Hlášku podle skutečnosti: běží služba (a tedy DNS) po neúspěchu, nebo ne?
    [ "$rc" = 3 ] || systemctl start hlidac 2>/dev/null || true
    ACTIVE=0
    for _ in $(seq 20); do          # služba může být zrovna v restartu (RestartSec=5)
        if systemctl is-active --quiet hlidac; then ACTIVE=1; break; fi
        sleep 1
    done
    if [ "$ACTIVE" = 1 ]; then
        if [ "$rc" = 3 ]; then
            done_state failed "Nová verze nefungovala – Hlídač běží dál v předchozí verzi. Podrobnosti v logu níže."
        else
            done_state failed "Instalace nové verze selhala (nebo právě běží jiná instalace) – Hlídač běží dál. Podrobnosti v logu níže."
        fi
    else
        done_state failed "Aktualizace selhala a Hlídač NEBĚŽÍ – domácnost může být bez DNS. Spusť: sudo systemctl restart hlidac (podrobnosti v logu níže)."
    fi
    exit 1
fi
