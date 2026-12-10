#!/usr/bin/env bash
# Verze Hlídače vedle sebe a návrat zpět (posudek K2). Načítá ho install.sh:  . releases.sh
#
#   /opt/hlidac/releases/<čas>-<commit>/venv   každá verze ve vlastním venv
#   /opt/hlidac/venv -> releases/…/venv        běžící verze (symlink, přepíná se atomicky)
#
# Postup aktualizace (install.sh):
#   1. nová verze se nainstaluje do nové složky - stará mezitím běží, DNS nevypadne,
#   2. smoke_test: nová verze se zkušebně spustí na jiných portech s prázdnými daty
#      (nic neposílá: žádný router, Telegram ani databáze) a musí odpovědět na DNS i web,
#   3. switch_to: přepnutí symlinku, restart služby,
#   4. health_check: skutečné DNS a web musí odpovědět do 60 s, jinak switch_to zpět.
# Funkce nic nepředpokládají o systemd, aby šly testovat (tests/test_aktualizace.py).

# migrate_legacy_venv <venv> <releases> -> přesune starý venv (adresář) mezi verze a nahradí
# ho symlinkem. Běžící proces to nepozná (stejný souborový systém), skripty venvu mají v
# shebangu /opt/hlidac/venv/... a ta cesta přes symlink vede pořád na stejné místo.
migrate_legacy_venv() {
    local venv=$1 releases=$2
    [ -d "$venv" ] && [ ! -L "$venv" ] || return 0
    mkdir -p "$releases"
    if "$venv/bin/python" -c 'import sys' >/dev/null 2>&1; then
        local dest
        dest="$releases/puvodni-$(date +%Y%m%d-%H%M%S)"
        mkdir -p "$dest"
        # přesun + odkaz hned za ním (adresář nejde atomicky nahradit symlinkem; okno je
        # zlomek milisekundy a běžící proces má otevřené soubory, ne cesty)
        ln -s "$dest/venv" "$dest/odkaz"
        mv "$venv" "$dest/venv" && mv -Tf "$dest/odkaz" "$venv"
    else
        rm -rf "$venv"          # rozbitý venv (nový Python po aktualizaci systému): není kam se vracet
    fi
}

# current_release <venv> -> cesta k venv běžící verze (nebo nic)
current_release() {
    [ -L "$1" ] && readlink -f "$1" || true
}

# _release_key <jméno složky verze>: řazení podle času v názvu; puvodni-* (před verzemi vedle sebe) je nejstarší
_release_key() {
    case "$1" in puvodni-*) printf '0-%s' "$1" ;; *) printf '1-%s' "$1" ;; esac
}

# previous_release <venv-symlink> <releases> -> venv nejnovější verze STARŠÍ než běžící (nebo nic).
# Podle názvu (čas instalace), ne podle času změny složky - druhý návrat tak jde ještě o krok zpět,
# ne zpátky na novější verzi. Verze se značkou „odmitnuta“ (opuštěná návratem) se přeskakují. Stejná logika je v hlidac/update.py previous_release (zobrazení v GUI).
previous_release() {
    local link=$1 releases=$2 cur ck best="" bk="" d n k
    cur=$(readlink -f "$link" 2>/dev/null) || return 0
    cur=$(basename "$(dirname "$cur")")
    ck=$(_release_key "$cur")
    for d in "$releases"/*/; do
        [ -d "$d" ] || continue
        n=$(basename "$d")
        [ "$n" = "$cur" ] && continue
        [ -x "$d/venv/bin/python" ] || continue
        [ -e "$d/odmitnuta" ] && continue     # verze, ze které se už jednou vracelo
        k=$(_release_key "$n")
        if [[ "$k" < "$ck" ]] && { [ -z "$bk" ] || [[ "$k" > "$bk" ]]; }; then best=$n; bk=$k; fi
    done
    [ -n "$best" ] && printf '%s\n' "$releases/$best/venv"
    return 0
}

# switch_to <venv-symlink> <cílový venv>: atomické přepnutí (rename symlinku)
switch_to() {
    local link=$1 target=$2
    [ -x "$target/bin/python" ] || return 1
    ln -sfn "$target" "$link.new" && mv -Tf "$link.new" "$link"
}

# smoke_test <venv> <uživatel nebo ""> <upstream>
# Spustí verzi ve zkušebním režimu (HLIDAC_ZKUSEBNI: bez routeru, upozornění a skenu sítě) na
# volných portech 127.0.0.1 s prázdným datovým adresářem a ověří DNS i web. Proces se vždy
# ukončí (celá skupina, po 10 s natvrdo), ani zaseknutá verze nezdrží aktualizaci.
smoke_test() {
    local venv=$1 user=$2 upstream=$3
    local home dns_port web_port pid rc=1
    home=$(mktemp -d /tmp/hlidac-zkouska.XXXXXX)
    read -r dns_port web_port < <("$venv/bin/python" - <<'PY' 2>/dev/null
import socket
def free():
    for _ in range(50):
        u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); u.bind(("127.0.0.1", 0)); p = u.getsockname()[1]
        t = socket.socket()
        try:
            t.bind(("127.0.0.1", p)); return p
        except OSError:
            pass
        finally:
            u.close(); t.close()
    raise SystemExit(1)
a = free(); b = free()
while b == a:
    b = free()
print(a, b)
PY
)
    case "$dns_port$web_port" in ''|*[!0-9]*) rm -rf "$home"; echo "Zkouška: nejde najít volný port"; return 1 ;; esac
    # jen upstream z konfigurace; žádná data, hesla ani tokeny se do zkoušky nekopírují
    printf '[dns]\nupstream = ["%s"]\ntimeout = 1\n[discovery]\nenabled = false\n' "$upstream" > "$home/hlidac.toml"
    local run=(env HLIDAC_HOME="$home" HLIDAC_ZKUSEBNI=1 HLIDAC_DNS_LISTEN=127.0.0.1 HLIDAC_DNS_PORT="$dns_port"
               HLIDAC_WEB_HOST=127.0.0.1 HLIDAC_WEB_PORT="$web_port" HLIDAC_DISCOVERY=0
               "$venv/bin/python" -I -m hlidac --home "$home")   # -I: nikdy zdrojáky z aktuální složky
    if [ -n "$user" ] && [ "$(id -u)" -eq 0 ]; then
        chown -R "$user" "$home"
        run=(runuser -u "$user" -- "${run[@]}")
    fi
    setsid "${run[@]}" > "$home/zkouska.log" 2>&1 &
    pid=$!
    if probe "$venv" 127.0.0.1 "$dns_port" 127.0.0.1 "$web_port" 30 "$pid" 5 30; then rc=0; fi
    kill -TERM -- "-$pid" 2>/dev/null || kill -TERM "$pid" 2>/dev/null
    for _ in 1 2 3 4 5 6 7 8 9 10; do
        kill -0 "$pid" 2>/dev/null || break
        sleep 1
    done
    kill -KILL -- "-$pid" 2>/dev/null || kill -KILL "$pid" 2>/dev/null
    wait "$pid" 2>/dev/null
    if [ "$rc" != 0 ]; then
        echo "--- zkušební spuštění nové verze (posledních 30 řádků) ---"
        tail -n 30 "$home/zkouska.log" 2>/dev/null
    fi
    rm -rf "$home"
    return $rc
}

# probe <venv> <dns adresa> <dns port> <web adresa> <web port> <sekund> [pid] [dns timeout] [dns do]
# 0 = DNS odpověděl (jakýkoli rcode - server běží) a web vrátil stránku Hlídače (X-Hlidac);
# 2 = web hlásí nouzový režim (DNS běží, databáze ne); 1 = jinak.
# DNS musí odpovědět do <dns do> s (startuje jako první), na web se čeká až <sekund>
# (po aktualizaci může běžet převod databáze). [pid] = hlavní proces: když skončí nebo se
# služba restartuje (jiný pid), je to hned neúspěch - nečeká se zbytečně.
# [dns timeout] = počet upstreamů × jejich timeout + rezerva (při výpadku LTE vrací DNS
# SERVFAIL až po vyzkoušení všech upstreamů - i to je odpověď).
probe() {
    local venv=$1 addr=$2 dport=$3 whost=$4 wport=$5 secs=$6 pid=${7:-} dto=${8:-5} dsecs=${9:-30}
    "$venv/bin/python" - "$addr" "$dport" "$whost" "$wport" "$secs" "$pid" "$dto" "$dsecs" <<'PY'
import os, sys, time, urllib.error, urllib.request
from dnslib import DNSRecord
addr, dport, whost, wport, secs, pid, dto, dsecs = sys.argv[1:9]
dport, wport, secs, dto, dsecs = int(dport), int(wport), float(secs), float(dto), float(dsecs)
start = time.time()
dns_ok = not addr                       # bez IP v síti (DNS čeká na síť) se DNS neověřuje
web = False
if not addr:
    print("Kontrola: počítač nemá IP v místní síti, DNS se neověřuje (jen web).", flush=True)
while time.time() - start < secs:
    if pid and pid != "0":
        try:
            os.kill(int(pid), 0)
        except (OSError, ValueError):
            print("Kontrola: proces Hlídače skončil nebo se restartoval.", flush=True)
            sys.exit(1)
    if not dns_ok:
        try:
            # hlidac-kontrola.invalid: Recorder ji nezaznamenává (žádné upozornění na novou doménu)
            DNSRecord.parse(DNSRecord.question("hlidac-kontrola.invalid").send(addr, dport, timeout=dto))
            dns_ok = True
        except Exception:
            if time.time() - start > dsecs:
                print(f"Kontrola: DNS na {addr}:{dport} neodpovídá.", flush=True)
                sys.exit(1)
    if not web:
        try:
            with urllib.request.urlopen(f"http://{whost}:{wport}/login", timeout=3) as r:
                web = r.headers.get("X-Hlidac") == "1"
        except urllib.error.HTTPError as e:
            if e.code == 503 and e.headers.get("X-Hlidac") == "1":
                print("Kontrola: Hlídač běží v nouzovém režimu (databáze).", flush=True)
                sys.exit(2)
        except Exception:
            pass
    if dns_ok and web:
        sys.exit(0)
    time.sleep(1)
print("Kontrola: web Hlídače neodpověděl včas." if dns_ok else "Kontrola: DNS neodpovědělo včas.", flush=True)
sys.exit(1)
PY
}

# cleanup_releases <releases> <ponechat> <chráněné...>: smaže nejstarší verze, ponechá N
# nejnovějších a vždy ty chráněné (běžící a předchozí).
cleanup_releases() {
    local releases=$1 keep=$2; shift 2
    local protected=" " n=0 d p
    for p in "$@"; do protected="$protected$(readlink -f "$p" 2>/dev/null || echo "$p") "; done
    [ -d "$releases" ] || return 0
    while IFS= read -r d; do
        [ -n "$d" ] || continue
        n=$((n + 1))
        [ "$n" -le "$keep" ] && continue
        d=$(readlink -f "$d")
        case "$protected" in *" $d/venv "*|*" $d "*) continue ;; esac
        rm -rf "$d"
    done < <(ls -1dt "$releases"/*/ 2>/dev/null | sed 's:/*$::')
}

# hw_watchdog_dropin <drop-in> [model] [zařízení] [system.conf]
# Hardwarový hlídací pes jen na Raspberry Pi (posudek P1, 7. 12. 2026): systemd krmí /dev/watchdog
# a zamrzlé jádro restartuje do 15 s (maximum ovladače bcm2835_wdt). Na PC ne - watchdogy desek
# (sp5100_tco, iTCO_wdt) bývají chybové a restartovaly by počítač. Nic nepřepisuje, když už
# RuntimeWatchdogSec nastavuje něco jiného. Projeví se až po restartu (bez daemon-reexec).
# Vypíše: ne | jinde | stejne | zapsano
hw_watchdog_dropin() {
    local dropin=$1 model=${2:-/proc/device-tree/model} dev=${3:-/dev/watchdog} sysconf=${4:-/etc/systemd/system.conf}
    local dir f new
    dir=$(dirname "$dropin")
    if [ ! -e "$dev" ] || ! tr -d '\0' < "$model" 2>/dev/null | grep -q "Raspberry Pi"; then
        echo ne; return 0
    fi
    if grep -qsE '^[[:space:]]*RuntimeWatchdogSec=' "$sysconf"; then echo jinde; return 0; fi
    for f in "$dir"/*.conf; do
        [ -f "$f" ] && [ "$f" != "$dropin" ] || continue
        if grep -qsE '^[[:space:]]*RuntimeWatchdogSec=' "$f"; then echo jinde; return 0; fi
    done
    new="# Hlídač: hardwarový hlídací pes Raspberry Pi - zamrzlý systém se do 15 s restartuje.
# Vytvořeno instalací Hlídače, odebere ho uninstall.sh. Platí od příštího restartu.
[Manager]
RuntimeWatchdogSec=15"
    if [ -f "$dropin" ] && [ "$(cat "$dropin")" = "$new" ]; then echo stejne; return 0; fi
    mkdir -p "$dir" && printf '%s\n' "$new" > "$dropin" && echo zapsano
}
