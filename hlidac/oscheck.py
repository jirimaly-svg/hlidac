"""Čekající aktualizace operačního systému (posudek poradce 12. 12. 2026, téma 1).

Služba Hlídače aktualizace systému sama nezjistí ani neinstaluje: běží bez roota v sandboxu systemd
(ProtectSystem=strict, NoNewPrivileges, ProtectKernelModules) a ``apt-get update`` potřebuje roota.
Proto je to rozdělené:

  - ``scripts/linux/os-check.sh`` běží jednou denně v noci jako root (hlidac-os-check.timer),
    udělá ``apt-get update`` a jen *simulaci* ``apt-get -s dist-upgrade`` (nic neinstaluje) a výstup
    předá funkci :func:`main` tohoto modulu, která zapíše ``/var/lib/hlidac-update/os.json``,
  - Hlídač ten soubor jen čte (:func:`read_state`): stránka Stav systému a upozornění do mobilu.

Nic se automaticky neinstaluje a nic se nerestartuje. Restart po aktualizaci jádra znamená asi
2 minuty bez DNS celé domácnosti a 3B+ nemá návrat na předchozí jádro – rozhoduje uživatel.

Spuštění (os-check.sh):  apt-get -s dist-upgrade | python -I -m hlidac.oscheck --write <os.json>
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path

STATE_FILE = Path("/var/lib/hlidac-update/os.json")
MODULES_DIR = Path("/lib/modules")
REBOOT_FLAG = Path("/run/reboot-required")
STALE_DAYS = 3          # kontrola neběžela déle než tohle = časovač nefunguje
MAX_LISTED = 30         # do souboru jen prvních N balíků (zbytek jen počtem)

# „Inst balík [stará] (nová Původ:verze/větev [arch])“ – formát simulace apt-get -s
_INST = re.compile(r"^Inst (\S+)(?: \[([^\]]*)\])? \((\S+) (.*?)\)", re.M)
# jádro a firmware: Debian (linux-image-*), Raspberry Pi OS (linux-image-rpi-*, raspberrypi-kernel,
# raspi-firmware, rpi-eeprom). Jejich aktualizace potřebuje restart a nemá návrat zpět.
_KERNEL = re.compile(r"^(linux-image-|linux-headers-|raspberrypi-kernel|raspberrypi-bootloader|"
                     r"raspi-firmware|rpi-eeprom)")
_VER = re.compile(r"^(\d+(?:\.\d+)*)(.*)$")


def parse_simulation(text: str) -> dict:
    """Spočítá balíky z výstupu ``apt-get -s dist-upgrade``. Bezpečnostní = z větve *-security."""
    pkgs = []
    for m in _INST.finditer(text or ""):
        name, old, new, origin = m.group(1), m.group(2), m.group(3), m.group(4)
        pkgs.append({"name": name, "old": old or "", "new": new,
                     "security": "-security" in origin.lower(),
                     "kernel": bool(_KERNEL.match(name))})
    return {"total": len(pkgs),
            "security": sum(p["security"] for p in pkgs),
            "kernel": sum(p["kernel"] for p in pkgs),
            "packages": pkgs[:MAX_LISTED]}


def _vkey(v: str) -> tuple[int, ...]:
    return tuple(int(x) for x in v.split("."))


def reboot_needed(running: str, modules: Path = MODULES_DIR, flag: Path = REBOOT_FLAG) -> bool:
    """Je nainstalované novější jádro, než které běží? (= po restartu se přepne)

    Na /run/reboot-required se nelze spolehnout (Debian ho vytváří jen s update-notifier), proto
    navíc porovnání ``uname -r`` s jádry v /lib/modules se stejnou variantou (např. ``+rpt-rpi-v8``):
    na Raspberry Pi bývají vedle sebe i varianty pro jiné modely (``-2712`` pro Pi 5).
    Jádra s číslem ABI ve variantě (Debian 12 ``6.1.0-13-arm64``, Ubuntu) takhle nové nepoznají –
    tam to pokryje /run/reboot-required (Ubuntu a Mint ho vytvářejí)."""
    if flag.exists():
        return True
    m = _VER.match(running or "")
    if not m:
        return False
    run_v, flavor = _vkey(m.group(1)), m.group(2)
    try:
        names = [d.name for d in modules.iterdir() if d.is_dir()]
    except OSError:
        return False
    for n in names:
        mm = _VER.match(n)
        if mm and mm.group(2) == flavor and _vkey(mm.group(1)) > run_v:
            return True
    return False


def build_state(sim_text: str, running: str, ok: bool, error: str = "", now: float | None = None,
                modules: Path = MODULES_DIR, flag: Path = REBOOT_FLAG) -> dict:
    st = {"ts": int(time.time() if now is None else now), "ok": bool(ok), "error": error[:300],
          "running_kernel": running, "reboot": reboot_needed(running, modules, flag)}
    if ok:
        st.update(parse_simulation(sim_text))
    return st


def write_state(state: dict, path: Path = STATE_FILE) -> None:
    """Atomicky (tmp + rename): Hlídač nikdy nepřečte napůl zapsaný soubor."""
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)


def read_state(path: Path = STATE_FILE, now: float | None = None) -> dict | None:
    """Pro Hlídač: obsah os.json, nebo None (kontrola ještě neproběhla, poškozený soubor)."""
    try:
        st = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(st, dict) or not isinstance(st.get("ts"), int):
        return None
    now = time.time() if now is None else now
    st["stale"] = now - st["ts"] > STALE_DAYS * 86400
    for k in ("total", "security", "kernel"):
        if not isinstance(st.get(k, 0), int):
            st[k] = 0
    st.setdefault("packages", [])
    # „čeká na restart“ platí jen pro jádro, které běželo při kontrole: po restartu do nového jádra
    # by jinak stránka do další noci vyzývala k dalšímu restartu (služba /lib/modules nevidí).
    if st.get("reboot") and st.get("running_kernel") != _running_kernel():
        st["reboot"] = False
    return st


def _running_kernel() -> str | None:
    try:
        return os.uname().release
    except AttributeError:      # systém bez os.uname
        return None


def issues(st: dict | None) -> list[str]:
    """Řádky pro „K vyřešení“ na stránce Stav systému. Běžné aktualizace nejsou problém – jen počet."""
    if not st:
        return []
    out = []
    if st.get("reboot"):
        out.append("Je nainstalované nové jádro systému: Raspberry Pi čeká na restart "
                   "(sudo reboot, asi 2 minuty bez internetu doma – nejlépe večer, ne na dálku).")
    if st.get("security"):
        out.append(f"Čekají bezpečnostní aktualizace systému ({st['security']}). "
                   "Postup: Stav systému → Aktualizace systému.")
    if st.get("stale"):
        out.append("Kontrola aktualizací systému neproběhla déle než 3 dny (hlidac-os-check.timer).")
    elif st.get("ok") is False:
        out.append("Poslední kontrola aktualizací systému selhala (internet nebo apt): "
                   + (st.get("error") or "neznámá chyba"))
    return out


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) < 2 or argv[0] != "--write":
        print("Použití: apt-get -s dist-upgrade | python -I -m hlidac.oscheck --write <os.json> "
              "[--failed <zpráva>]", file=sys.stderr)
        return 2
    path = Path(argv[1])
    failed = argv[3] if len(argv) >= 4 and argv[2] == "--failed" else ""
    text = "" if failed else sys.stdin.read()
    write_state(build_state(text, os.uname().release, ok=not failed, error=failed), path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
