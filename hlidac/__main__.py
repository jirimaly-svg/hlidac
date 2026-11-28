"""Spuštění: python -m hlidac [--home ADRESÁŘ]

Další příkazy:
  python -m hlidac import-lte lte_log.csv [další.csv ...]   import měření ze skriptu lte_monitor.py
  python -m hlidac demo-data                                ukázková zařízení a DNS dotazy (DEMO)
"""
from __future__ import annotations

import argparse
import logging
import threading
import time
from logging.handlers import RotatingFileHandler

import uvicorn

from . import __version__, version_label
from .categorize import CATEGORIZER_VERSION, Categorizer
from .config import load_config
from .db import Database
from .discovery import Discovery
from .dns_sensor import DNSSensor
from .lists import recategorize_all, seed_sources
from .lte import LteMonitor
from . import netutil
from .store import Recorder, apply_retention, fix_self_device
from .web.app import create_app

log = logging.getLogger("hlidac")


class Services:
    def __init__(self, home: str | None = None):
        self.cfg = load_config(home)
        from . import backup
        self.restored = backup.apply_pending_restore(self.cfg.db_path, self.cfg.home)
        self.db = Database(self.cfg.db_path)
        self.db.init()
        seed_sources(self.db)
        with self.db.session() as conn:
            fix_self_device(conn, netutil.own_mac(), netutil.local_ip())
        self.categorizer = Categorizer()
        with self.db.session() as conn:
            n = self.categorizer.load_lists(conn)
        log.info("Načteno %d domén ze seznamů", n)
        if self.db.get_setting("categorizer_version") != CATEGORIZER_VERSION:
            changed = recategorize_all(self.db, self.categorizer)
            self.db.set_setting("categorizer_version", CATEGORIZER_VERSION)
            log.info("Nová verze kategorizace: překategorizováno %d domén", changed)
        if self.cfg.trial:
            trial_safety(self.db)
        self.recorder = Recorder(self.db, self.cfg, self.categorizer)
        self.dns = DNSSensor(self.cfg, self.recorder)
        self.discovery = Discovery(self.db, self.cfg, self.recorder)
        self.lte = LteMonitor(self.db)
        from .health import HealthMonitor
        self.health = HealthMonitor(self.db, self.dns, trial=self.cfg.trial)
        from .notify import Notifier
        self.notifier = Notifier(self.db)
        self._stop = threading.Event()
        self._backup_lock = threading.Lock()

    def start(self) -> None:
        if not self.cfg.trial:      # zkušební verze běží jen občas - mezery nehlásit
            from .health import check_startup_gap
            check_startup_gap(self.db)
        self.health.start()
        self.recorder.start()
        self.dns.start()
        self.discovery.start()
        self.lte.start()
        self.notifier.start()
        threading.Thread(target=self._maintenance, name="maintenance", daemon=True).start()

    def stop(self) -> None:
        if self._stop.is_set():
            return
        self._stop.set()
        self.health.stop(clean=True)
        self.dns.stop()
        self.discovery.stop()
        self.lte.stop()
        self.notifier.stop()
        self.recorder.stop()

    def _maintenance(self) -> None:
        # první údržba krátce po startu (notebook nemusí běžet celou hodinu), pak každou hodinu
        delay = 120
        while not self._stop.wait(delay):
            delay = 3600
            try:
                deleted = apply_retention(self.db, self.cfg.retention_days)
                if deleted:
                    log.info("Retence: smazáno %d starých DNS záznamů", deleted)
            except Exception:
                log.exception("Údržba selhala")
            self.backup_if_due()
            if not self.cfg.trial:
                try:
                    from .update import daily_check
                    daily_check(self.db)
                except Exception:
                    log.exception("Kontrola nové verze selhala")

    def backup_if_due(self, force: bool = False):
        """Denní záloha databáze (při údržbě), nebo hned (force). Vrací cestu, nebo None."""
        from . import backup
        if not force and not (self.cfg.backup_enabled
                              and backup.due(int(self.db.get_setting("backup_last") or 0))):
            return None
        with self._backup_lock:
            try:
                path = backup.make_backup(self.cfg.db_path, self.cfg.home, self.cfg.backup_keep)
            except Exception as exc:
                log.exception("Záloha databáze selhala")
                self.db.set_setting("backup_error", str(exc)[:300])
                return None
            self.db.set_setting("backup_last", str(int(time.time())))
            self.db.set_setting("backup_error", "")
            return path


def trial_safety(db: Database) -> list[str]:
    """Zkušební verze: měření LTE (přihlašování k routeru, čtení SMS) a upozornění do mobilu
    při každém startu vypnout. Uložené heslo a tokeny zůstanou. Vrací, co bylo vypnuto."""
    off = []
    if db.get_setting("lte_enabled") == "1":
        db.set_setting("lte_enabled", "0")
        off.append("měření LTE")
    if db.get_setting("notify_channel"):
        db.set_setting("notify_channel", "")
        off.append("upozornění do mobilu")
    if off:
        log.info("Zkušební verze: vypnuto %s", " a ".join(off))
    return off


def read_csv_file(path) -> str:
    raw = open(path, "rb").read()
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp1250", errors="replace")  # starší lte_monitor.py na Windows


def import_lte_files(home, paths) -> int:
    """Import lte_log.csv bez spouštění služeb. Vrací 0 = vše v pořádku, 1 = některý soubor selhal."""
    from .lte import import_csv
    cfg = load_config(home)
    db = Database(cfg.db_path)
    db.init()
    rc = 0
    for p in paths:
        try:
            added, skipped = import_csv(db, read_csv_file(p))
            print(f"{p}: přidáno {added} měření, přeskočeno {skipped} (už byla v databázi nebo vadný řádek)")
        except (OSError, ValueError) as exc:
            print(f"{p}: import selhal: {exc}")
            rc = 1
    return rc


def setup_logging(svc_home) -> None:
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    console = logging.StreamHandler()
    console.setFormatter(fmt)
    root.addHandler(console)
    fileh = RotatingFileHandler(svc_home / "hlidac.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    fileh.setFormatter(fmt)
    root.addHandler(fileh)


def run(home: str | None = None, on_ready=None) -> None:
    """Spustí služby a webové GUI; skončí po Ctrl+C (služby se čistě zastaví)."""
    cfg = load_config(home)
    setup_logging(cfg.home)
    log.info("Hlídač %s, data v %s", version_label(), cfg.home)

    svc = Services(home)
    svc.start()
    app = create_app(svc)
    if on_ready:
        on_ready(svc)
    else:
        print(f"\n  Hlídač {version_label()} běží:  http://{'localhost' if svc.cfg.web_host in ('127.0.0.1', '0.0.0.0') else svc.cfg.web_host}:{svc.cfg.web_port}\n")
    try:
        uvicorn.run(app, host=svc.cfg.web_host, port=svc.cfg.web_port, log_level="warning")
    finally:
        svc.stop()
        log.info("Hlídač ukončen")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="hlidac", description="Lokální monitor domácí sítě")
    parser.add_argument("--home", help="datový adresář (výchozí ./instance nebo HLIDAC_HOME)")
    sub = parser.add_subparsers(dest="cmd")
    home_opt = argparse.ArgumentParser(add_help=False)
    home_opt.add_argument("--home", default=argparse.SUPPRESS, help="datový adresář")
    p_imp = sub.add_parser("import-lte", parents=[home_opt], help="import lte_log.csv ze skriptu lte_monitor.py")
    p_imp.add_argument("files", nargs="+", help="cesta k lte_log.csv")
    sub.add_parser("demo-data", parents=[home_opt], help="přidat ukázková DEMO zařízení a DNS dotazy")
    args = parser.parse_args(argv)

    if args.cmd == "import-lte":
        return import_lte_files(args.home, args.files)
    if args.cmd == "demo-data":
        from .demo import add_demo_data
        n = add_demo_data(Services(args.home))
        print(f"Přidáno {n} ukázkových DNS dotazů (DEMO)." if n else "Ukázková data už v databázi jsou.")
        return 0
    run(args.home)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
