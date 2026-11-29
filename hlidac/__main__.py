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
    """Služby Hlídače. DNS je jádro: vytvoří se a startuje první a nezávisí na databázi, seznamech
    ani webu. Když selže cokoli z ostatního, Hlídač běží v omezeném režimu (startup_error):
    DNS dál přeposílá, dotazy se ale nezaznamenávají, dokud se neopraví příčina a Hlídač nerestartuje."""

    def __init__(self, home: str | None = None, cfg=None):
        self.cfg = cfg or load_config(home)
        self.startup_error: str | None = None
        self.web_error: str | None = None
        self._stop = threading.Event()
        self._backup_lock = threading.Lock()
        # 1) DNS – jen konfigurace a fronta, žádná databáze
        self.recorder = Recorder(None, self.cfg, None)
        self.dns = DNSSensor(self.cfg, self.recorder)
        self.db = self.categorizer = self.discovery = self.lte = self.health = self.notifier = None
        self.restored = None
        self._recategorize = False
        # 2) všechno ostatní; chyba tady DNS nezastaví
        try:
            self._init_data()
        except Exception as exc:
            self.startup_error = f"{type(exc).__name__}: {exc}"[:500]
            log.exception("Start dat Hlídače selhal – běží jen DNS (omezený režim)")

    def _init_data(self) -> None:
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
        # překategorizování může trvat minuty – běží až po startu DNS na pozadí (start())
        self._recategorize = self.db.get_setting("categorizer_version") != CATEGORIZER_VERSION
        if self.cfg.trial:
            trial_safety(self.db)
        self.recorder.db, self.recorder.categorizer = self.db, self.categorizer
        self.discovery = Discovery(self.db, self.cfg, self.recorder)
        self.lte = LteMonitor(self.db)
        from .health import HealthMonitor
        self.health = HealthMonitor(self.db, self.dns, trial=self.cfg.trial)
        from .notify import Notifier
        self.notifier = Notifier(self.db)
        if self.cfg.config_error:
            log.error("Vadná konfigurace, běží se s výchozími hodnotami: %s", self.cfg.config_error)
            from .store import add_alert
            with self.db.session() as conn:
                add_alert(conn, "config_error", "warning",
                          "Soubor hlidac.toml má chybu – Hlídač běží s výchozím nastavením",
                          detail={"chyba": self.cfg.config_error})

    @property
    def degraded(self) -> bool:
        return self.startup_error is not None

    def start(self) -> None:
        try:
            self.dns.start()            # první a vždy
        except Exception:
            log.exception("Start DNS senzoru selhal – hlídací vlákno to zkusí znovu")
        if self.degraded:
            return
        try:
            if not self.cfg.trial:      # zkušební verze běží jen občas - mezery nehlásit
                from .health import check_startup_gap
                check_startup_gap(self.db)
            self.health.start()
            self.recorder.start()
            self.discovery.start()
            self.lte.start()
            self.notifier.start()
            threading.Thread(target=self._maintenance, name="maintenance", daemon=True).start()
            if self._recategorize:
                threading.Thread(target=self._recategorize_all, name="recategorize", daemon=True).start()
        except Exception as exc:
            self.startup_error = f"{type(exc).__name__}: {exc}"[:500]
            log.exception("Start služeb selhal – DNS běží dál (omezený režim)")

    def _recategorize_all(self) -> None:
        try:
            changed = recategorize_all(self.db, self.categorizer)
            self.db.set_setting("categorizer_version", CATEGORIZER_VERSION)
            log.info("Nová verze kategorizace: překategorizováno %d domén", changed)
        except Exception:
            log.exception("Překategorizování domén selhalo")

    def stop(self) -> None:
        if self._stop.is_set():
            return
        self._stop.set()
        for name in ("health", "dns", "discovery", "lte", "notifier", "recorder"):
            part = getattr(self, name, None)
            if part is None:
                continue
            try:
                part.stop(clean=True) if name == "health" else part.stop()
            except Exception:
                log.exception("Zastavení %s selhalo", name)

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
            try:  # výjimka tady nesmí ukončit vlákno údržby (retence by přestala běžet)
                self.backup_if_due()
            except Exception:
                log.exception("Záloha při údržbě selhala")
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
    try:  # nezapisovatelný adresář nebo plný disk: zůstane jen výpis do konzole (journal), DNS běží
        fileh = RotatingFileHandler(svc_home / "hlidac.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8")
        fileh.setFormatter(fmt)
        root.addHandler(fileh)
    except OSError as exc:
        logging.getLogger("hlidac").error("Soubor s logem nejde otevřít (%s) – loguje se jen do konzole", exc)


class WebRunner:
    """Webové rozhraní ve vlastním vlákně. Když nejde spustit (obsazený port) nebo spadne,
    zkusí to znovu s odkladem – DNS a ostatní služby běží dál."""

    RETRY = (10, 30, 60, 300, 600)

    def __init__(self, svc: "Services", app):
        self.svc, self.app = svc, app
        self.server = None
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="web", daemon=True)

    @property
    def started(self) -> bool:
        return bool(self.server and self.server.started)

    def start(self) -> None:
        self._thread.start()

    def _run(self) -> None:
        attempt = 0
        while not self._stop.is_set():
            config = uvicorn.Config(self.app, host=self.svc.cfg.web_host, port=self.svc.cfg.web_port,
                                    log_level="warning", log_config=None)
            self.server = uvicorn.Server(config)
            threading.Thread(target=self._clear_error_when_up, args=(self.server,), daemon=True).start()
            try:
                self.server.run()
            except BaseException as exc:  # uvicorn při obsazeném portu volá sys.exit()
                if isinstance(exc, KeyboardInterrupt):
                    raise
            if self._stop.is_set():
                break
            delay = self.RETRY[min(attempt, len(self.RETRY) - 1)]
            attempt = attempt + 1 if not self.server.started else 0
            self.svc.web_error = (f"Webové rozhraní neběží (port {self.svc.cfg.web_port} je obsazený "
                                  f"nebo web spadl) – další pokus za {delay} s. DNS běží dál.")
            log.error(self.svc.web_error)
            self._stop.wait(delay)
        self.svc.web_error = None

    def _clear_error_when_up(self, server) -> None:
        for _ in range(300):
            if server.started:
                self.svc.web_error = None
                return
            if self._stop.wait(0.1) or server.should_exit:
                return

    def stop(self) -> None:
        self._stop.set()
        if self.server:
            self.server.should_exit = True
        self._thread.join(timeout=5)


def degraded_app(svc: "Services"):
    """Náhradní web, když data nebo hlavní aplikace nenaběhly: na všem 503 a vysvětlení.
    Detail chyby (cesty, text výjimky) jen pro tento počítač, ne pro ostatní v síti."""
    from starlette.applications import Starlette
    from starlette.responses import PlainTextResponse
    from starlette.routing import Route

    def everything(request):
        msg = ("Hlídač běží v omezeném režimu: DNS přeposílá dotazy a internet funguje, "
               "ale databáze nebo webové rozhraní nenaběhly.\n")
        if request.client and request.client.host in ("127.0.0.1", "::1"):
            msg += f"\nPříčina: {svc.startup_error or svc.web_error}\nPodrobnosti: hlidac.log v {svc.cfg.home}\n"
        return PlainTextResponse(msg, status_code=503)

    app = Starlette(routes=[Route("/{path:path}", everything, methods=["GET", "POST", "HEAD"])])
    return app


def run(home: str | None = None, on_ready=None) -> None:
    """Spustí služby a webové GUI; skončí po Ctrl+C nebo SIGTERM (služby se čistě zastaví).
    Selhání webu, konfigurace ani dat nezastaví DNS – proces běží dál, dokud ho někdo neukončí."""
    cfg = load_config(home)
    setup_logging(cfg.home)
    log.info("Hlídač %s, data v %s", version_label(), cfg.home)
    if cfg.config_error:
        log.error("Problém v konfiguraci: %s", cfg.config_error)

    svc = Services(home, cfg=cfg)
    exit_now = threading.Event()  # jen pro ukončení procesu; komponenty má svc._stop
    try:  # systemd/kill posílá SIGTERM: čistě zastavit (jinak by se příští start hlásil jako pád)
        import signal
        signal.signal(signal.SIGTERM, lambda *_: exit_now.set())
    except (ValueError, OSError, AttributeError):
        pass
    svc.start()
    app = None
    if not svc.degraded:
        try:
            app = create_app(svc)
        except Exception as exc:
            svc.web_error = f"Webové rozhraní nejde vytvořit: {type(exc).__name__}: {exc}"[:300]
            log.exception("Vytvoření webového rozhraní selhalo – DNS běží dál")
    else:
        log.error("Omezený režim: běží jen DNS. Příčina: %s", svc.startup_error)
    web = WebRunner(svc, app or degraded_app(svc))
    web.start()
    if on_ready:
        on_ready(svc)
    elif not svc.degraded:
        print(f"\n  Hlídač {version_label()} běží:  http://{'localhost' if svc.cfg.web_host in ('127.0.0.1', '0.0.0.0') else svc.cfg.web_host}:{svc.cfg.web_port}\n")
    try:
        while not exit_now.wait(1):
            pass
    except KeyboardInterrupt:
        pass
    finally:
        web.stop()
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
