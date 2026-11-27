"""Zkušební (přenosná) verze Hlídače – spouští ji Vyzkouset.bat, bez instalace a bez práv správce.

  - data ve složce ``zkusebni-data`` vedle Vyzkouset.bat (smazáním složky zmizí),
  - DNS senzor jen na 127.0.0.1 a nestandardním portu, web na localhostu,
  - žádný sken sítě, měření LTE a upozornění do mobilu se při každém startu vypnou
    (router TP-Link pustí do administrace jen jedno přihlášení; běží lte_monitor.py),
  - naimportuje lte_log.csv (vedle .bat, přetažený na .bat, ze složky běžícího
    lte_monitor.py nebo zadaný ručně), volitelně přidá ukázková DEMO data.

Spuštění i bez .bat: python -m hlidac.zkusebni [--demo | --bez-demo] [lte_log.csv ...]
"""
from __future__ import annotations

import argparse
import os
import socket
import sys
import threading
import time
import webbrowser
from pathlib import Path

ROOT = Path(os.environ.get("HLIDAC_ZKUSEBNI_DIR") or Path(__file__).resolve().parents[1])
CSV_NAME = "lte_log.csv"


def _setup_env() -> None:
    os.environ["HLIDAC_ZKUSEBNI"] = "1"
    os.environ.setdefault("HLIDAC_HOME", str(ROOT / "zkusebni-data"))


def _interactive() -> bool:
    return sys.stdin is not None and sys.stdin.isatty() and os.environ.get("HLIDAC_NEPTAT") != "1"


def _ask(prompt: str) -> str:
    try:
        return input(prompt).strip()
    except (EOFError, KeyboardInterrupt):
        print()
        return ""


def _port_busy(host: str, port: int) -> bool:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind((host, port))
        return False
    except OSError:
        return True
    finally:
        s.close()


def find_lte_monitor_csvs() -> list[Path]:
    """lte_log.csv ve složce, odkud běží lte_monitor.py (pracovní adresář i složka skriptu)."""
    try:
        import psutil
    except ImportError:
        return []
    found: list[Path] = []
    for p in psutil.process_iter(["cmdline", "cwd"]):
        try:
            cmd = p.info.get("cmdline") or []
            script = next((a for a in cmd if a.lower().endswith("lte_monitor.py")), None)
            if not script:
                continue
            cwd = Path(p.info.get("cwd") or ".")
            dirs = [cwd, (cwd / script).parent]
        except Exception:
            continue
        for d in dirs:
            f = d / CSV_NAME
            if f.is_file() and f not in found:
                found.append(f)
    return found


def _normalize_path(text: str) -> Path | None:
    text = text.strip().strip('"').strip("'").strip()
    if not text:
        return None
    p = Path(text).expanduser()
    if p.is_dir():
        p = p / CSV_NAME
    return p


def collect_csvs(db, explicit: list[str]) -> list[Path]:
    paths: list[Path] = []

    def add(p: Path | None) -> None:
        if p and p.is_file():
            r = p.resolve()
            if r not in paths:
                paths.append(r)

    for e in explicit:
        p = _normalize_path(e)
        if p and not p.is_file():
            print(f"  Soubor {p} neexistuje – přeskakuji.")
        add(p)
    add(ROOT / CSV_NAME)
    saved = db.get_setting("zkusebni_csv")
    if saved:
        add(Path(saved))
    for p in find_lte_monitor_csvs():
        add(p)
    if not paths and _interactive() and db.get_setting("zkusebni_csv_asked") != "1":
        db.set_setting("zkusebni_csv_asked", "1")
        print("\n  Nenašel jsem lte_log.csv (ani vedle Vyzkouset.bat, ani u běžícího lte_monitor.py).")
        print("  Přetáhni sem soubor lte_log.csv (nebo vlož jeho cestu) a stiskni Enter.")
        print("  Jen Enter = přeskočit (naimportovat jde i později na stránce Připojení).")
        p = _normalize_path(_ask("  Cesta k lte_log.csv: "))
        if p and not p.is_file():
            print(f"  Soubor {p} neexistuje – přeskakuji.")
        add(p)
    return paths


def import_csvs(db, paths: list[Path]) -> None:
    from .__main__ import read_csv_file
    from .lte import import_csv
    if not paths:
        print(f"  Import LTE: žádný {CSV_NAME} – zkopíruj ho vedle Vyzkouset.bat (nebo ho na .bat přetáhni)")
        print("              a spusť znovu, případně ho nahraj na stránce Připojení.")
        return
    for p in paths:
        try:
            # Jen čteme: lte_monitor.py může do souboru dál zapisovat, nic se mu nezmění.
            added, skipped = import_csv(db, read_csv_file(p))
        except (OSError, ValueError) as exc:
            print(f"  Import LTE: {p}: nepovedlo se ({exc})")
            continue
        print(f"  Import LTE: {p}")
        print(f"              nových měření {added}, už známých/přeskočených {skipped}")
        db.set_setting("zkusebni_csv", str(p))   # příště se naimportuje znovu (jen nové řádky)


def main(argv: list[str] | None = None) -> int:
    _setup_env()
    ap = argparse.ArgumentParser(prog="hlidac.zkusebni", description="Zkušební verze Hlídače")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--demo", action="store_true", help="přidat ukázková DEMO data")
    g.add_argument("--bez-demo", action="store_true", help="neptat se na ukázková data")
    ap.add_argument("--neotvirat", action="store_true", help="neotevírat prohlížeč")
    ap.add_argument("csv", nargs="*", help="lte_log.csv k importu")
    args = ap.parse_args(argv)

    from .__main__ import run, trial_safety
    from .config import load_config
    from .db import Database

    cfg = load_config()
    url = f"http://localhost:{cfg.web_port}"
    line = "=" * 66
    print(line)
    print("  HLÍDAČ – ZKUŠEBNÍ VERZE (bez instalace, bez práv správce)")
    print(line)
    if _port_busy(cfg.web_host, cfg.web_port):
        print(f"\n  Port {cfg.web_port} je obsazený – zkušební verze nejspíš už běží v jiném okně.")
        print(f"  Adresa: {url}. Jinak ukonči program, který port používá, a zkus to znovu.")
        if not args.neotvirat:
            webbrowser.open(url)
        return 2

    db = Database(cfg.db_path)
    db.init()
    first_run = db.get_setting("zkusebni_started") is None
    db.set_setting("zkusebni_started", str(int(time.time())))
    off = trial_safety(db)
    if off:
        print(f"  Vypnuto z minula: {', '.join(off)} (zkušební verze je vždy startuje vypnuté).")
    import_csvs(db, collect_csvs(db, args.csv))

    want_demo = args.demo
    if not args.demo and not args.bez_demo and first_run and _interactive():
        print("\n  Chceš přidat ukázková zařízení a DNS dotazy, aby šly proklikat stránky Zařízení a Domény?")
        print("  (budou jasně označená DEMO; zmizí smazáním složky zkusebni-data)")
        want_demo = _ask("  Přidat ukázková data? [a/N]: ").lower() in ("a", "ano", "y", "yes")

    def on_ready(svc) -> None:
        if want_demo:
            from .demo import add_demo_data
            n = add_demo_data(svc)
            if n:
                print(f"  Ukázková data: přidána 4 zařízení DEMO a {n} DNS dotazů.")
        c = svc.cfg
        print()
        print(f"  Web:         {url}" + ("" if args.neotvirat else "   (otevírá se v prohlížeči)"))
        print(f"  Data:        {c.home}")
        print("               (zkušební data smažeš smazáním této složky; plná instalace")
        print("                v %LOCALAPPDATA%\\Hlidac se jí netýká)")
        state = "běží" if svc.dns.running else f"NEBĚŽÍ – {svc.dns.error}"
        print(f"  DNS senzor:  {c.dns_listen}:{c.dns_port} – {state}")
        print("               jen pro tento počítač; DNS, firewall ani síť se nemění.")
        print(f"               Vyzkoušení: nslookup -port={c.dns_port} seznam.cz 127.0.0.1")
        print(f"  Sken sítě:   {'zapnutý' if c.discovery_enabled else 'vypnutý'}")
        print("  Měření LTE:  VYPNUTO – router TP-Link pustí do administrace jen jedno přihlášení,")
        print("               takže by se Hlídač s běžícím lte_monitor.py navzájem odhlašovali")
        print("               a SMS by chodily dvakrát. lte_monitor.py klidně nech běžet.")
        print("  Upozornění do mobilu: VYPNUTO")
        if first_run:
            print("\n  Při prvním otevření si zvolíš heslo – platí jen pro tuto zkušební verzi.")
        print("\n  Ukončení: zavři toto okno, nebo stiskni Ctrl+C.")
        print(line, flush=True)
        if not args.neotvirat:
            threading.Thread(target=_open_when_ready, args=(c.web_port, url), daemon=True).start()

    try:
        run(None, on_ready=on_ready)
    except KeyboardInterrupt:
        pass
    print("\n  Hlídač (zkušební verze) je ukončený. Okno můžeš zavřít.")
    return 0


def _open_when_ready(port: int, url: str) -> None:
    end = time.time() + 30
    while time.time() < end:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=1):
                break
        except OSError:
            time.sleep(0.3)
    webbrowser.open(url)


if __name__ == "__main__":
    raise SystemExit(main())
