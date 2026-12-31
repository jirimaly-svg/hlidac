#!/usr/bin/env bash
# Aktualizace Hlídače z webu (Nastavení → Aktualizace). Spouští ji systemd jako root
# (hlidac-update.service), když služba Hlídače vytvoří soubor-žádost
# /var/lib/hlidac/aktualizace/pozadavek (hlídá ho hlidac-update.path).
#
# Bezpečnost: obsah žádosti se nečte. Zdroj je pevně tento repozitář na GitHubu (větev stabilni, ověřená CI);
# z databáze Hlídače se bere jen přístupový token (jen písmena, čísla a _).
# Stav a log jdou do /var/lib/hlidac-update (patří rootovi, Hlídač je jen čte).
#
# Ručně:  sudo systemctl start hlidac-update.service   (nebo spusť znovu instalaci ze ZIPu)
#
# Návrat na předchozí verzi: soubor-žádost /var/lib/hlidac/aktualizace/vratit (tlačítko v Nastavení),
# nebo `sudo hlidac-vratit` (= update.sh --vratit). Přepne na předchozí nainstalovanou verzi,
# zkontroluje DNS i web a když ani ta nefunguje, vrátí zpět tu dosavadní.
set -uo pipefail
umask 022
cd /   # root nikdy neimportuje Python z aktuální složky (sudo hlidac-vratit)

REPO=jirimaly-svg/hlidac
DATA_DIR=/var/lib/hlidac
REQ=$DATA_DIR/aktualizace/pozadavek
BACK=$DATA_DIR/aktualizace/vratit
STATE_DIR=/var/lib/hlidac-update
VENV=/opt/hlidac/venv
APP_DIR=/opt/hlidac
BRANCH=stabilni                   # jen commity, pro které prošlo CI (workflow stabilni.yml)
LOCK_FILE=/run/hlidac-install.lock   # stejný zámek drží install.sh

MODE=update
if [ -e "$BACK" ] || [ "${1:-}" = "--vratit" ]; then MODE=vratit; fi
# složku žádostí vlastní služba: symlink místo ní = pokus o podvrh, root v ní nic nemaže
if [ -L "$DATA_DIR/aktualizace" ]; then echo "aktualizace je symlink – končím" >&2; exit 1; fi
rm -f "$REQ" "$BACK"              # hned smazat, jinak by je hlidac-update.path spustil znovu
mkdir -p "$STATE_DIR"
if [ "$MODE" = vratit ]; then
    # návrat nesmí běžet souběžně s instalací (ta drží zámek celou dobu) ani s druhým návratem.
    # Jen tady: při aktualizaci zámek bere install.sh sám a držet ho tu by ho zablokovalo.
    exec 9>"$LOCK_FILE"
    flock -n 9 || { echo "Běží jiná instalace nebo aktualizace – zkus návrat za chvíli."; exit 1; }
    rm -f "$STATE_DIR/ceka"           # se zámkem žádná instalace neběží: značka hlídače je zastaralá
fi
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
VR_CUR=""                         # návrat: dosavadní verze, dokud nový stav není ověřený
# Jediný trap EXIT (druhý by ten první přepsal): zabitá aktualizace (timeout systemd, vypnutí PC)
# nesmí v GUI viset jako „běží…“ navždy a dočasná složka se smaže při jakémkoli konci.
on_exit() {
    if [ -n "$VR_CUR" ]; then         # přerušený návrat po přepnutí: zpět na dosavadní (ověřenou) verzi
        switch_to "$VENV" "$VR_CUR" && systemctl restart hlidac
        VR_CUR=""
        [ "$FINISHED" = 1 ] || state failed "Návrat byl přerušen – Hlídač běží dál v dosavadní verzi."
        FINISHED=1
    fi
    [ "$FINISHED" = 1 ] || state failed "Aktualizace byla přerušena. Hlídač běží dál (nová verze se buď nepřepnula, nebo se vrátí předchozí)."
    if [ -n "$TMP" ]; then rm -rf "$TMP"; fi
}
trap on_exit EXIT
trap 'exit 143' TERM INT HUP      # signál = řádný konec, tedy se provede on_exit (jako v install.sh)
done_state() { FINISHED=1; state "$@"; }

# ---------------------------------------------------------------- návrat na předchozí verzi
vratit() {
    state running "Vracím předchozí verzi…"
    echo "Návrat na předchozí verzi Hlídače $(date '+%d.%m.%Y %H:%M:%S')"
    # shellcheck source=releases.sh
    . "$APP_DIR/releases.sh" || { done_state failed "Chybí releases.sh – návrat nejde. Hlídač běží dál."; return 1; }
    local cur prev cfg web_port dns_port web_host dns_addr dns_wait rc=0
    cur=$(current_release "$VENV")
    prev=$(previous_release "$VENV" "$APP_DIR/releases")
    if [ -z "$cur" ] || [ -z "$prev" ]; then
        done_state failed "Starší verze není k dispozici (drží se poslední 3). Hlídač běží dál beze změny."
        return 1
    fi
    # kontrolní adresy podle konfigurace (stejně jako install.sh), načtené předchozí verzí jako uživatel služby
    cfg=$(cd / && runuser -u hlidac -- env HLIDAC_HOME="$DATA_DIR" "$prev/bin/python" -I - <<'PY' 2>/dev/null
from hlidac import netutil
from hlidac.config import load_config
c = load_config()
web = "127.0.0.1" if c.web_host in ("0.0.0.0", "::", "") else c.web_host
dns = (netutil.local_ip() or "-") if c.dns_listen in ("auto", "0.0.0.0", "::") else c.dns_listen
print(c.web_port, c.dns_port, web, dns, int(len(c.dns_upstream) * c.dns_timeout + 3))
PY
)
    read -r web_port dns_port web_host dns_addr dns_wait <<< "$cfg"
    if [ -z "${dns_wait:-}" ]; then
        done_state failed "Předchozí verze nejde ani spustit (konfigurace). Hlídač běží dál beze změny."
        return 1
    fi
    [ "$dns_addr" = "-" ] && dns_addr=""
    echo "Přepínám: $(basename "$(dirname "$cur")") -> $(basename "$(dirname "$prev")")"
    VR_CUR=$cur
    switch_to "$VENV" "$prev" || { VR_CUR=""; done_state failed "Přepnutí selhalo. Hlídač běží dál beze změny."; return 1; }
    systemctl restart hlidac
    sleep 2
    probe "$prev" "$dns_addr" "$dns_port" "$web_host" "$web_port" 300 \
        "$(systemctl show -p MainPID --value hlidac 2>/dev/null)" "$dns_wait" 30 || rc=$?
    if [ "$rc" = 0 ]; then            # rc 2 = nouzový režim (např. starší verze neotevře DB) = selhání
        VR_CUR=""
        touch "$(dirname "$cur")/odmitnuta" 2>/dev/null   # další „Vrátit“ ji přeskočí (neskočí zpět na ni)
        local v
        v=$("$VENV/bin/python" -c 'import hlidac; print(hlidac.version_label())' 2>/dev/null || basename "$(dirname "$prev")")
        done_state ok "Vráceno na předchozí verzi $v. Novější verzi nabídne Aktualizace znovu."
        return 0
    fi
    echo "Předchozí verze neodpovídá (kontrola: $rc) – vracím zpět dosavadní."
    journalctl -u hlidac -n 30 --no-pager 2>/dev/null
    VR_CUR=""
    if switch_to "$VENV" "$cur"; then
        systemctl restart hlidac
        local _
        for _ in 1 2 3 4 5 6 7 8 9 10; do
            systemctl is-active --quiet hlidac && { done_state failed "Předchozí verze nefungovala – Hlídač běží dál v dosavadní verzi."; return 1; }
            sleep 2
        done
        done_state failed "Předchozí verze nefungovala; dosavadní je vrácená, ale služba zatím neběží. Spusť: sudo systemctl restart hlidac"
    else
        done_state failed "Předchozí verze nefungovala a dosavadní se nepodařilo vrátit. Spusť: sudo systemctl restart hlidac"
    fi
    return 1
}
if [ "$MODE" = vratit ]; then
    vratit
    exit $?
fi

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
        *) echo "Uložená nová verze ${SHA:0:7} není novější než nainstalovaná ($REL) – beru $BRANCH."; SHA="" ;;
    esac
fi
# Přišpendlený commit musí být v ověřené větvi (stabilni ho obsahuje). update_latest zapisuje
# služba a mohla ho uložit ještě stará verze z main - neověřitelný commit se nebere.
if [ -n "$SHA" ]; then
    REL=$(printf '%s\n' "header = \"Accept: application/vnd.github+json\"" \
            ${TOKEN:+"header = \"Authorization: Bearer $TOKEN\""} \
          | curl -fsSL --max-time 30 -K - "https://api.github.com/repos/$REPO/compare/$SHA...$BRANCH" 2>/dev/null \
          | "$VENV/bin/python" -c 'import json,sys; print(json.load(sys.stdin).get("status",""))' 2>/dev/null || true)
    case "$REL" in
        ahead|identical) ;;
        *) echo "Verze ${SHA:0:7} není ověřená ve větvi $BRANCH – beru $BRANCH."; SHA="" ;;
    esac
fi
gh_api() {  # gh_api <cesta> <klíč JSON> – jedna hodnota z GitHub API; token jen přes stdin (curl -K -)
    printf '%s\n' "header = \"Accept: application/vnd.github+json\"" \
            ${TOKEN:+"header = \"Authorization: Bearer $TOKEN\""} \
        | curl -fsSL --max-time 30 -K - "https://api.github.com/repos/$REPO/$1" 2>/dev/null \
        | "$VENV/bin/python" -c 'import json,sys; print(json.load(sys.stdin).get(sys.argv[1],""))' "$2" 2>/dev/null || true
}
# Bez přišpendlené verze: plný commit, na který teď ukazuje stabilni. Stahuje se přesně ten (ne větev,
# která se mezi kontrolou a stažením může posunout).
PINNED=$SHA
if [ -z "$SHA" ]; then
    SHA=$(gh_api "commits/$BRANCH" sha)
    case "$SHA" in *[!0-9a-f]*) SHA="" ;; esac
    if [ ${#SHA} != 40 ]; then
        done_state failed "Nejde zjistit nejnovější ověřenou verzi na GitHubu (token nebo internet). Hlídač běží dál."
        exit 1
    fi
    if [ -n "$CUR" ]; then
        case "$SHA" in "$CUR"*) done_state ok "Už máš nejnovější verzi (${SHA:0:7})."; exit 0 ;; esac
    fi
fi
# Instalovaný commit musí být i v hlavní větvi main (bezpečnostní analýza 12. 12. 2026): bezplatný GitHub
# větev stabilni nechrání a commit poslaný přímo do stabilni by jinak obešel CI. stabilni se posouvá až
# po CI na main, takže běžná verze v main je vždy. Nejde-li to ověřit, neinstaluje se nic.
INMAIN=$(gh_api "compare/$SHA...main" status)
case "$INMAIN" in
    ahead|identical) ;;
    "") done_state failed "Nejde ověřit, že verze ${SHA:0:7} prošla hlavní větví main (GitHub neodpověděl) – nic se neinstaluje, Hlídač běží dál. Zkus to později."
        exit 1 ;;
    *)  done_state failed "Verze ${SHA:0:7} není v hlavní větvi main – aktualizace zastavena (ochrana proti neověřené změně ve větvi $BRANCH). Hlídač běží dál."
        exit 1 ;;
esac
REF=$SHA
if [ -n "$PINNED" ]; then echo "Instaluji verzi ${SHA:0:7} (ta, kterou ukázalo Nastavení)"
else echo "Instaluji nejnovější ověřenou verzi (větev $BRANCH, ${SHA:0:7})"; fi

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
HLIDAC_UPDATE=1 HLIDAC_SHA=${REF:0:12} bash "$TMP/src/scripts/linux/install.sh" || rc=$?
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
