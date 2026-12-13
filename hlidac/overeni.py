"""Kontrola po aktualizaci: `python -m hlidac overit` a stránka /overit (Nastavení → Aktualizace).

Jen čte: nic nerestartuje, nic nezapisuje do databáze ani do nastavení. Každá kontrola vrací
jeden řádek OK / POZOR / CHYBA; CHYBA znamená „zvaž návrat na předchozí verzi“ (docs/VYDANI.md).

Do výstupu nejde žádná hodnota z nastavení (hesla, tokeny, ani text chyby zálohy) - jen
verze, adresy a porty Hlídače, čísla a pevné české věty.

DNS se ptá na `hlidac-kontrola.invalid` (store.CHECK_DOMAIN): Recorder ho nezaznamenává, takže
kontrola nevytvoří záznam ani upozornění „nová doména“ pro Raspberry Pi. Dotaz projde celou cestou
(Hlídač → router), takže odpověď NXDOMAIN zároveň ukáže, že přeposílání funguje.
"""
from __future__ import annotations

import shutil
import sqlite3
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

OK, POZOR, CHYBA = "OK", "POZOR", "CHYBA"

DNS_SLOW_MS = 1000              # odpověď pomalejší než tohle = POZOR
DNS_TIMEOUT_MAX = 10.0          # s; kontrola nesmí viset
WEB_TIMEOUT = 3.0               # s
BACKUP_FRESH_H = 26             # denní záloha + rezerva
DISK_CRITICAL = 200 * 1024 * 1024   # pod 200 MB hrozí, že SQLite přestane zapisovat


@dataclass
class Result:
    level: str          # OK / POZOR / CHYBA
    name: str           # co se kontrolovalo
    detail: str         # stručně česky

    def line(self) -> str:
        return f"{self.level:<5} {self.name}: {self.detail}"


def _safe(fn, name: str) -> Result:
    """Kontrola nesmí shodit ostatní; text výjimky nevypisujeme (mohl by nést cestu či hodnotu)."""
    try:
        return fn()
    except Exception as exc:        # noqa: BLE001
        return Result(CHYBA, name, f"kontrola selhala ({type(exc).__name__})")


# ---------------------------------------------------------------- jednotlivé kontroly

def check_web_inprocess() -> Result:
    return Result(OK, "Webové rozhraní", "běží (tenhle dotaz zpracovalo)")


def check_web_http(cfg, opener=urllib.request.urlopen) -> Result:
    host = "127.0.0.1" if cfg.web_host in ("0.0.0.0", "::", "") else cfg.web_host
    host_url = f"[{host}]" if ":" in host else host
    url = f"http://{host_url}:{cfg.web_port}/login"
    where = f"{host}:{cfg.web_port}"
    try:
        with opener(url, timeout=WEB_TIMEOUT) as r:
            if r.headers.get("X-Hlidac") == "1":
                return Result(OK, "Webové rozhraní", f"odpovídá na {where}")
            return Result(CHYBA, "Webové rozhraní", f"na {where} odpovídá jiný program než Hlídač")
    except urllib.error.HTTPError as e:
        if e.headers.get("X-Hlidac") == "1":
            if e.code == 503:
                return Result(CHYBA, "Webové rozhraní",
                              "Hlídač běží v nouzovém režimu (databáze nejde otevřít, DNS přeposílá)")
            return Result(POZOR, "Webové rozhraní", f"odpovídá na {where}, ale s kódem {e.code}")
        return Result(CHYBA, "Webové rozhraní", f"na {where} odpovídá jiný program než Hlídač")
    except Exception:               # noqa: BLE001 - spojení odmítnuto, timeout …
        return Result(CHYBA, "Webové rozhraní", f"neodpovídá na {where}")


def dns_target(cfg, running_address: str | None = None) -> str | None:
    """Kam poslat kontrolní dotaz. V procesu služby skutečná adresa DNS senzoru, z příkazové
    řádky stejně jako DNS senzor (listen = "auto" → IP tohoto počítače v místní síti)."""
    addr = running_address
    if not addr:
        listen = (cfg.dns_listen or "").strip().lower()
        if listen == "auto":
            from . import netutil
            from .config import split_upstream
            hint = split_upstream(cfg.dns_upstream[0])[0] if cfg.dns_upstream else None
            addr = netutil.local_ip(hint)
            if addr == "127.0.0.1":         # bez sítě
                return None
        else:
            addr = cfg.dns_listen.strip()
    return {"0.0.0.0": "127.0.0.1", "::": "::1"}.get(addr, addr)


def check_dns(cfg, running_address: str | None = None, send=None, clock=time.monotonic) -> Result:
    from dnslib import RCODE, DNSRecord

    from .store import CHECK_DOMAIN
    name = "DNS server"
    addr = dns_target(cfg, running_address)
    if not addr:
        return Result(CHYBA, name, "počítač nemá IP adresu v místní síti, DNS neposlouchá")
    where = f"{addr}:{cfg.dns_port}"
    timeout = min(DNS_TIMEOUT_MAX, float(cfg.dns_timeout) * max(1, len(cfg.dns_upstream)) + 1)
    q = DNSRecord.question(CHECK_DOMAIN, "A")
    if send is None:
        def send(packet, host, port, t):
            return packet.send(host, port, timeout=t)
    t0 = clock()
    try:
        raw = send(q, addr, cfg.dns_port, timeout)
        reply = DNSRecord.parse(raw)
    except Exception:               # noqa: BLE001 - timeout, odmítnuto, nesmyslná odpověď
        return Result(CHYBA, name, f"neodpovídá na {where} (čekal jsem {timeout:g} s)")
    ms = round((clock() - t0) * 1000)
    rcode = reply.header.rcode
    if rcode == RCODE.SERVFAIL:
        return Result(POZOR, name, f"odpovídá na {where} ({ms} ms), ale router (upstream) ne – "
                                   "výpadek LTE, nebo špatně nastavený upstream")
    if rcode not in (RCODE.NOERROR, RCODE.NXDOMAIN):
        return Result(POZOR, name, f"odpovídá na {where} ({ms} ms) s neobvyklým kódem "
                                   f"{RCODE.get(rcode)}")
    if ms > DNS_SLOW_MS:
        return Result(POZOR, name, f"odpovídá na {where}, ale pomalu ({ms} ms)")
    return Result(OK, name, f"odpovídá na {where} ({ms} ms)")


def _ro_connect(db_path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=10)


def check_db_integrity(db_path: Path) -> Result:
    name = "Databáze"
    if not Path(db_path).is_file():
        return Result(CHYBA, name, "soubor databáze neexistuje")
    try:
        conn = _ro_connect(db_path)
        try:
            rows = conn.execute("PRAGMA quick_check").fetchall()
        finally:
            conn.close()
    except sqlite3.DatabaseError:
        return Result(CHYBA, name, "nejde otevřít nebo není databáze")
    if rows and rows[0][0] == "ok":
        return Result(OK, name, "integrita v pořádku (quick_check)")
    return Result(CHYBA, name, f"poškozená (quick_check hlásí {len(rows)} problémů) – obnov zálohu")


def check_schema(db_path: Path, code_version: int | None = None) -> Result:
    from .db import SCHEMA_VERSION
    code = SCHEMA_VERSION if code_version is None else code_version
    name = "Verze databáze"
    if not Path(db_path).is_file():
        return Result(CHYBA, name, "soubor databáze neexistuje")
    try:
        conn = _ro_connect(db_path)
        try:
            db_ver = conn.execute("PRAGMA user_version").fetchone()[0]
        finally:
            conn.close()
    except sqlite3.DatabaseError:
        return Result(CHYBA, name, "nejde přečíst")
    if db_ver == code:
        return Result(OK, name, f"{db_ver} odpovídá kódu")
    if db_ver < code:
        return Result(CHYBA, name, f"databáze {db_ver}, kód {code} – převod databáze neproběhl "
                                   "(služba neběží v nové verzi, nebo spadla při startu)")
    return Result(POZOR, name, f"databáze {db_ver} je z novější verze než kód ({code}) – "
                               "po návratu na předchozí verzi je to v pořádku")


def check_version() -> Result:
    from . import BUILD_COMMIT, __version__, version_label
    if not BUILD_COMMIT:
        return Result(POZOR, "Verze", f"{__version__}, commit neznámý (ne z GitHubu ani z gitu)")
    return Result(OK, "Verze", version_label())


def check_backup(cfg, setting=None, now: float | None = None) -> Result:
    """`setting(key)` čte nastavení (jen backup_error); bez databáze None."""
    from . import backup
    name = "Záloha"
    now = time.time() if now is None else now
    if not cfg.backup_enabled:
        return Result(POZOR, name, "automatické zálohy jsou vypnuté ([backup] enabled v hlidac.toml)")
    regular = [b for b in backup.list_backups(cfg.home) if b["kind"] == "hlidac"]
    failed = False
    if setting is not None:
        try:
            failed = bool(setting("backup_error"))
        except Exception:           # noqa: BLE001
            failed = False
    if not regular:
        return Result(POZOR, name, "žádná denní záloha zatím není (první vznikne pár minut po startu)"
                      + (" a poslední pokus selhal" if failed else ""))
    age_h = (now - regular[0]["ts"]) / 3600
    when = f"{regular[0]['name']}, před {age_h:.0f} h" if age_h >= 1 else f"{regular[0]['name']}, před chvílí"
    if failed:
        return Result(POZOR, name, f"poslední pokus o zálohu selhal (podrobnosti v Nastavení → Zálohy); "
                                   f"poslední zdařilá: {when}")
    if age_h > BACKUP_FRESH_H:
        return Result(POZOR, name, f"poslední je stará ({when})")
    return Result(OK, name, when)


def check_disk(home: Path, usage=shutil.disk_usage) -> Result:
    from .sysinfo import DISK_WARN_BYTES, DISK_WARN_PCT
    name = "Místo na disku"
    try:
        du = usage(home)
    except OSError:
        return Result(POZOR, name, "nejde zjistit")
    pct = du.free / du.total * 100 if du.total else 0
    text = f"volno {du.free / 1e9:.1f} GB ({pct:.0f} %)".replace(".", ",")
    if du.free < DISK_CRITICAL:
        return Result(CHYBA, name, text + " – databáze brzy přestane zapisovat")
    if du.free < DISK_WARN_BYTES or pct < DISK_WARN_PCT:
        return Result(POZOR, name, text + " – dochází místo")
    return Result(OK, name, text)


def check_service(state_fn=None) -> Result | None:
    """Služba systemd hlidac. Bez systemd (zkušební verze, vývoj) None = kontrola se vynechá."""
    from . import systemd
    state = (state_fn or systemd.service_state)()
    if state is None:
        return None
    name = "Služba systemd"
    if state == "active":
        return Result(OK, name, "hlidac.service běží (active)")
    if state in ("activating", "reloading"):
        return Result(POZOR, name, f"hlidac.service se právě spouští ({state}) – zkus kontrolu za minutu")
    return Result(CHYBA, name, f"hlidac.service neběží ({state})")


# ---------------------------------------------------------------- celek

def run_checks(cfg, svc=None, *, dns_send=None, web_opener=None, service_state=None,
               now: float | None = None) -> list[Result]:
    """Všechny kontroly. `svc` = běžící služby (stránka v GUI); bez něj (příkazová řádka) se
    web i DNS zkouší zvenku jako u jiného programu."""
    out: list[Result] = []
    if svc is not None:
        out.append(check_web_inprocess())
    else:
        out.append(_safe(lambda: check_web_http(cfg, web_opener or urllib.request.urlopen), "Webové rozhraní"))
    addr = getattr(getattr(svc, "dns", None), "address", None) if svc is not None else None
    out.append(_safe(lambda: check_dns(cfg, addr, send=dns_send), "DNS server"))
    out.append(_safe(lambda: check_db_integrity(cfg.db_path), "Databáze"))
    out.append(_safe(lambda: check_schema(cfg.db_path), "Verze databáze"))
    out.append(_safe(check_version, "Verze"))
    setting = _setting_reader(cfg.db_path)
    out.append(_safe(lambda: check_backup(cfg, setting, now), "Záloha"))
    out.append(_safe(lambda: check_disk(cfg.home), "Místo na disku"))
    svc_res = None
    try:
        svc_res = check_service(service_state)
    except Exception as exc:        # noqa: BLE001
        svc_res = Result(POZOR, "Služba systemd", f"stav nejde zjistit ({type(exc).__name__})")
    if svc_res:
        out.append(svc_res)
    return out


def _setting_reader(db_path: Path):
    """Čtení jednoho nastavení z DB jen pro čtení (bez Database(), ta by DB inicializovala)."""
    def get(key: str):
        if not Path(db_path).is_file():
            return None
        conn = _ro_connect(db_path)
        try:
            row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        finally:
            conn.close()
        return row[0] if row else None
    return get


def exit_code(results: list[Result]) -> int:
    return 1 if any(r.level == CHYBA for r in results) else 0


def summary(results: list[Result]) -> str:
    if any(r.level == CHYBA for r in results):
        return "Výsledek: CHYBA – zvaž návrat na předchozí verzi (docs/VYDANI.md)."
    if any(r.level == POZOR for r in results):
        return "Výsledek: běží, ale něco chce pozornost (řádky POZOR)."
    return "Výsledek: vše v pořádku."


def main(home: str | None = None, out=print) -> int:
    from .config import load_config
    cfg = load_config(home)
    results = run_checks(cfg)
    for r in results:
        out(r.line())
    out(summary(results))
    return exit_code(results)
