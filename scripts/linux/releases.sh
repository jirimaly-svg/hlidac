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
        mv "$venv" "$dest/venv"
        ln -s "$dest/venv" "$venv"
    else
        rm -rf "$venv"          # rozbitý venv (nový Python po aktualizaci systému): není kam se vracet
    fi
}

# current_release <venv> -> cesta k venv běžící verze (nebo nic)
current_release() {
    [ -L "$1" ] && readlink -f "$1" || true
}

# switch_to <venv-symlink> <cílový venv>: atomické přepnutí (rename symlinku)
switch_to() {
    local link=$1 target=$2
    [ -x "$target/bin/python" ] || return 1
    ln -sfn "$target" "$link.new" && mv -Tf "$link.new" "$link"
}

# smoke_test <venv> <uživatel nebo ""> <upstream>
# Spustí verzi na volných portech 127.0.0.1 s prázdným datovým adresářem a ověří DNS i web.
smoke_test() {
    local venv=$1 user=$2 upstream=$3
    local home dns_port web_port pid rc=1
    home=$(mktemp -d /tmp/hlidac-zkouska.XXXXXX)
    read -r dns_port web_port < <("$venv/bin/python" - <<'PY'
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
a = free(); b = free()
while b == a:
    b = free()
print(a, b)
PY
)
    [ -n "$dns_port" ] && [ -n "$web_port" ] || { rm -rf "$home"; return 1; }
    # jen upstream z konfigurace; žádná data, hesla ani tokeny se do zkoušky nekopírují
    printf '[dns]\nupstream = ["%s"]\ntimeout = 1\n[discovery]\nenabled = false\n' "$upstream" > "$home/hlidac.toml"
    local run=(env HLIDAC_HOME="$home" HLIDAC_DNS_LISTEN=127.0.0.1 HLIDAC_DNS_PORT="$dns_port"
               HLIDAC_WEB_HOST=127.0.0.1 HLIDAC_WEB_PORT="$web_port" HLIDAC_DISCOVERY=0
               "$venv/bin/python" -m hlidac --home "$home")
    if [ -n "$user" ] && [ "$(id -u)" -eq 0 ]; then
        chown -R "$user" "$home"
        run=(runuser -u "$user" -- "${run[@]}")
    fi
    "${run[@]}" > "$home/zkouska.log" 2>&1 &
    pid=$!
    if probe "$venv" 127.0.0.1 "$dns_port" "$web_port" 30 "$pid"; then rc=0; fi
    kill "$pid" 2>/dev/null; wait "$pid" 2>/dev/null
    if [ "$rc" != 0 ]; then
        echo "--- zkušební spuštění nové verze (posledních 30 řádků) ---"
        tail -n 30 "$home/zkouska.log" 2>/dev/null
    fi
    rm -rf "$home"
    return $rc
}

# probe <venv> <dns adresa> <dns port> <web port> <sekund> [pid]
# 0 = DNS odpověděl (jakýkoli rcode - server běží) a web vrátil stránku Hlídače;
# 2 = web hlásí nouzový režim (DNS běží, databáze ne) - pro aktualizaci to je selhání.
probe() {
    local venv=$1 addr=$2 dport=$3 wport=$4 secs=$5 pid=${6:-}
    "$venv/bin/python" - "$addr" "$dport" "$wport" "$secs" "$pid" <<'PY'
import os, socket, sys, time, urllib.error, urllib.request
from dnslib import DNSRecord
addr, dport, wport, secs, pid = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), float(sys.argv[4]), sys.argv[5]
end = time.time() + secs
dns_ok = web = False
while time.time() < end:
    if pid:
        try:
            os.kill(int(pid), 0)
        except OSError:
            sys.exit(1)                     # proces skončil
    if not dns_ok and addr:
        try:
            DNSRecord.parse(DNSRecord.question("hlidac-kontrola.cz").send(addr, dport, timeout=5))
            dns_ok = True
        except Exception:
            pass
    if not addr:
        dns_ok = True                       # bez IP v síti (DNS čeká na síť) se DNS neověřuje
    if not web:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{wport}/login", timeout=2) as r:
                web = r.headers.get("X-Hlidac") == "1" or r.status == 200
        except urllib.error.HTTPError as e:
            if e.code == 503 and e.headers.get("X-Hlidac") == "1":
                sys.exit(2)
        except Exception:
            pass
    if dns_ok and web:
        sys.exit(0)
    time.sleep(1)
sys.exit(1)
PY
}

# cleanup_releases <releases> <ponechat> <chráněné...>: smaže nejstarší verze, ponechá N
# nejnovějších a vždy ty chráněné (běžící a předchozí).
cleanup_releases() {
    local releases=$1 keep=$2; shift 2
    local protected=" $* " n=0 d
    [ -d "$releases" ] || return 0
    while IFS= read -r d; do
        [ -n "$d" ] || continue
        n=$((n + 1))
        [ "$n" -le "$keep" ] && continue
        case "$protected" in *" $d/venv "*|*" $d "*) continue ;; esac
        rm -rf "$d"
    done < <(ls -1dt "$releases"/*/ 2>/dev/null | sed 's:/*$::')
}
