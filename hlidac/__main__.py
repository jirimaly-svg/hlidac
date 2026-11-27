"""Spuštění: python -m hlidac [--home ADRESÁŘ]"""
from __future__ import annotations

import argparse
import logging
import threading
from logging.handlers import RotatingFileHandler

import uvicorn

from . import __version__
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
        self.recorder = Recorder(self.db, self.cfg, self.categorizer)
        self.dns = DNSSensor(self.cfg, self.recorder)
        self.discovery = Discovery(self.db, self.cfg, self.recorder)
        self.lte = LteMonitor(self.db)
        from .notify import Notifier
        self.notifier = Notifier(self.db)
        self._stop = threading.Event()

    def start(self) -> None:
        self.recorder.start()
        self.dns.start()
        self.discovery.start()
        self.lte.start()
        self.notifier.start()
        threading.Thread(target=self._maintenance, name="maintenance", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()
        self.dns.stop()
        self.discovery.stop()
        self.lte.stop()
        self.notifier.stop()
        self.recorder.stop()

    def _maintenance(self) -> None:
        while not self._stop.wait(3600):
            try:
                deleted = apply_retention(self.db, self.cfg.retention_days)
                if deleted:
                    log.info("Retence: smazáno %d starých DNS záznamů", deleted)
            except Exception:
                log.exception("Údržba selhala")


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


def main() -> None:
    parser = argparse.ArgumentParser(prog="hlidac", description="Lokální monitor domácí sítě")
    parser.add_argument("--home", help="datový adresář (výchozí ./instance nebo HLIDAC_HOME)")
    args = parser.parse_args()

    cfg = load_config(args.home)
    setup_logging(cfg.home)
    log.info("Hlídač %s, data v %s", __version__, cfg.home)

    svc = Services(args.home)
    svc.start()
    app = create_app(svc)
    print(f"\n  Hlídač běží:  http://{'localhost' if svc.cfg.web_host in ('127.0.0.1', '0.0.0.0') else svc.cfg.web_host}:{svc.cfg.web_port}\n")
    try:
        uvicorn.run(app, host=svc.cfg.web_host, port=svc.cfg.web_port, log_level="warning")
    finally:
        svc.stop()


if __name__ == "__main__":
    main()
