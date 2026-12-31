"""Spuštění: python -m hlidac [--home ADRESÁŘ]

Další příkazy:
  python -m hlidac demo-data   ukázková zařízení a DNS dotazy (DEMO)
  python -m hlidac overit      kontrola po aktualizaci (jen čte; návratový kód 0 = bez CHYBA)
  (import lte_log.csv: příkaz hlidac-import, viz import_lte.py)
"""
from __future__ import annotations

import argparse
import logging
import signal
import threading
import time
from logging.handlers import RotatingFileHandler

from . import version_label
from .categorize import CATEGORIZER_VERSION, Categorizer
from .config import load_config
from .db import Database
from .discovery import Discovery
from .dns_sensor import DNSSensor
from .lists import recategorize_all, seed_sources
from .lte import LteMonitor
from . import netutil, traffic
from .store import Recorder, apply_retention, fix_self_device
from .webserver import WebServer

log = logging.getLogger("hlidac")


class Services:
    """Všechny služby Hlídače.

    ``early_dns=True`` (běžný provoz): DNS senzor se spustí jako úplně první věc a všechno
    ostatní (obnova zálohy, databáze, seznamy domén) až po něm. Když něco z toho selže,
    Hlídač běží v nouzovém režimu - DNS dál přeposílá, jen se nic nezaznamenává
    (``storage_error``). Bez ``early_dns`` (testy, příkazy bez DNS) chyba vyletí ven."""

    def __init__(self, home: str | None = None, early_dns: bool = False):
        self.cfg = load_config(home)
        from . import oui
        oui.set_home(self.cfg.home)
        self.restored = False
        self.storage_error: str | None = None
        self.categorizer = Categorizer()
        self.db = Database(self.cfg.db_path)
        self.recorder = Recorder(self.db, self.cfg, self.categorizer)
        self.dns = DNSSensor(self.cfg, self.recorder)
        self.discovery = self.lte = self.health = self.notifier = self.ecowitt = self.sensors = None
        self.blocker = None
        self._stop = threading.Event()
        self._backup_lock = threading.Lock()
        self._copy_lock = threading.Lock()      # kopie na flashku: nejvýš jedna naráz
        self._prev_excepthook = None
        for msg in self.cfg.errors:
            log.error("Konfigurace: %s", msg)
        if not early_dns:
            self._init_storage()
            return
        self.dns.start()
        try:
            self._init_storage()
        except Exception as exc:
            self.storage_error = " ".join(str(exc).split())[:300] or type(exc).__name__
            self.recorder.discard = True
            with self.recorder.queue.mutex:
                self.recorder.queue.queue.clear()
            log.exception("Nouzový režim: DNS přeposílá, ale databáze nejde otevřít - nic se nezaznamenává")

    @property
    def storage_ok(self) -> bool:
        return self.notifier is not None

    def _init_storage(self) -> None:
        from . import backup
        self.restored = backup.apply_pending_restore(self.cfg.db_path, self.cfg.home)
        self.db.init()
        seed_sources(self.db)
        with self.db.session() as conn:
            fix_self_device(conn, netutil.own_mac(), netutil.local_ip())
        with self.db.session() as conn:
            n = self.categorizer.load_lists(conn)
        log.info("Načteno %d domén ze seznamů", n)
        try:
            from .blocking import Blocker
            blocker = Blocker(self.categorizer)
            blocker.reload(self.db)
            self.blocker = blocker
            self.dns.resolver.blocker = blocker     # až s načtenými seznamy (bez nich by nic neblokoval)
        except Exception:
            # chyba blokování nesmí shodit zbytek Hlídače: jen se neblokuje
            log.exception("Blokování reklam se nespustilo – DNS přeposílá vše beze změny")
        if self.db.get_setting("categorizer_version") != CATEGORIZER_VERSION:
            try:
                changed = recategorize_all(self.db, self.categorizer)
            except Exception:
                # nevadí: verze se nezapíše a přepočet se zopakuje při dalším startu
                log.exception("Překategorizace domén selhala, zkusím to při dalším startu")
            else:
                self.db.set_setting("categorizer_version", CATEGORIZER_VERSION)
                log.info("Nová verze kategorizace: překategorizováno %d domén", changed)
        if self.db.get_setting("traffic_fix_version") != traffic.TRAFFIC_FIX_VERSION:
            # starší data mohla obsahovat nemožné skoky počítadla LTE (stovky GB za minutu)
            try:
                with self.db.session() as conn:
                    fixed = traffic.recompute_lte(conn)
            except Exception:
                log.exception("Přepočet spotřeby dat selhal, zkusím to při dalším startu")
            else:
                self.db.set_setting("traffic_fix_version", traffic.TRAFFIC_FIX_VERSION)
                if fixed:
                    log.info("Spotřeba dat přepočítána: opraveno %d měření", fixed)
        if self.cfg.trial:
            trial_safety(self.db)
        self.discovery = Discovery(self.db, self.cfg, self.recorder)
        self.lte = LteMonitor(self.db)
        from .health import HealthMonitor
        self.health = HealthMonitor(self.db, self.dns, trial=self.cfg.trial)
        from .notify import Notifier
        self.notifier = Notifier(self.db)
        from .ecowitt import Receiver
        # zkušební verze: příjem jen z tohoto počítače, jinak z místní sítě (kontroluje i handler)
        self.ecowitt = Receiver(self.db, host="127.0.0.1" if self.cfg.trial else "0.0.0.0")
        from .sensors import Hub
        self.sensors = Hub(self.db, host="127.0.0.1" if self.cfg.trial else "0.0.0.0")

    def _thread_crashed(self, args) -> None:
        """Poslední záchrana: vlákno spadlo na nezachycené výjimce. Dřív to šlo jen na stderr
        (pod systemd jen do žurnálu) a uživatel se nedozvěděl, že měření nebo upozornění stojí."""
        if issubclass(args.exc_type, SystemExit):
            return
        name = args.thread.name if args.thread else "?"
        log.critical("Vlákno %s spadlo", name, exc_info=(args.exc_type, args.exc_value, args.exc_traceback))
        if self.storage_ok:
            try:
                from .store import add_alert
                with self.db.session() as conn:
                    # jen typ chyby: text výjimky může obsahovat URL s tokenem a upozornění jde do mobilu
                    add_alert(conn, "health", "high", f"Část Hlídače přestala běžet ({name}) – restartuj Hlídač",
                              detail={"chyba": f"{args.exc_type.__name__} (podrobnosti v hlidac.log)"})
            except Exception:
                log.exception("Upozornění na spadlé vlákno nejde uložit")
        prev = self._prev_excepthook
        if prev and prev is not threading.__excepthook__:
            try:
                prev(args)
            except Exception:
                pass

    def start(self) -> None:
        if threading.excepthook != self._thread_crashed:
            self._prev_excepthook = threading.excepthook
            threading.excepthook = self._thread_crashed
        if not self.storage_ok:     # nouzový režim: jen DNS
            self.dns.start()
            return
        if not self.cfg.trial:      # zkušební verze běží jen občas - mezery nehlásit
            from .health import check_startup_gap
            try:
                check_startup_gap(self.db)
            except Exception:
                log.exception("Kontrola mezery v běhu selhala")
        try:
            self.db.hold()                  # méně zápisů na SD kartu
        except Exception:
            log.exception("Spojení s databází se nepodařilo podržet (jen víc zápisů na kartu)")
        self.health.start()
        self.recorder.start()
        self.dns.start()
        self.discovery.start()
        self.lte.start()
        self.notifier.start()
        from .weby import WebMonitor
        self.weby = WebMonitor(self.db)
        self.weby.start()
        try:
            self.ecowitt.apply()
        except Exception:
            log.exception("Příjem ze stanice Ecowitt se nespustil")
        try:
            self.sensors.apply()
        except Exception:
            log.exception("Příjem z čidel se nespustil")
        threading.Thread(target=self._maintenance, name="maintenance", daemon=True).start()

    def stop(self) -> None:
        if self._stop.is_set():
            return
        self._stop.set()
        if threading.excepthook == self._thread_crashed:
            threading.excepthook = self._prev_excepthook or threading.__excepthook__
        if self.health:
            self.health.stop(clean=True)
        self.dns.stop()
        for s in (self.ecowitt, self.sensors, self.discovery, self.lte, self.notifier, getattr(self, "weby", None)):
            if s:
                s.stop()
        self.recorder.stop()
        self.db.release()

    def _maintenance(self) -> None:
        # první údržba krátce po startu (po restartu či aktualizaci nemusí Hlídač běžet celou hodinu), pak každou hodinu
        delay = 120
        while not self._stop.wait(delay):
            delay = 3600
            try:
                from . import archiv
                archiv.run(self.db, stop=self._stop)       # nejdřív zapsat denní archiv, teprve pak se budou mazat staré údaje
            except Exception:
                log.exception("Denní archiv selhal")
            try:
                deleted = apply_retention(self.db, self.cfg.retention_days)
                if deleted:
                    log.info("Retence: smazáno %d starých DNS záznamů", deleted)
            except Exception:
                log.exception("Údržba selhala")
            try:
                # zaseknutá flashka nesmí zastavit údržbu; když se záloha teď nedělala, dohnat zmeškanou kopii
                if not self.backup_if_due(copy_wait=False):
                    self.copy_missed_backup(wait=False)
            except Exception:
                log.exception("Kontrola zálohy selhala")
            if not self.cfg.trial:      # zkušební verze běží jen občas a upozornění má vypnutá
                try:
                    from .backup import remind_offcard
                    remind_offcard(self.db, self.cfg.home)
                except Exception:
                    log.exception("Připomínka zálohy mimo kartu selhala")
            try:
                from . import domain_digest
                domain_digest.digest(self.db, self.cfg)
                domain_digest.ack_stale(self.db)
            except Exception:
                log.exception("Souhrn nových domén selhal")
            try:
                from .health import hourly as health_hourly
                health_hourly(self.db, list(self.cfg.dns_upstream), float(self.cfg.dns_timeout))
            except Exception:
                log.exception("Hodinová kontrola zdraví Hlídače selhala")
            if not self.cfg.trial:
                try:
                    from .update import daily_check
                    daily_check(self.db)
                except Exception:
                    log.exception("Kontrola nové verze selhala")
                try:
                    from .fwcheck import daily_check as fw_daily_check
                    fw_daily_check(self.db)
                except Exception:
                    log.exception("Kontrola firmwaru routeru selhala")
                try:
                    from .weather import hourly_update as weather_update
                    weather_update(self.db)
                except Exception:
                    log.exception("Stažení počasí selhalo")
                try:
                    from . import garden_notify
                    garden_notify.daily(self.db)
                except Exception:
                    log.exception("Upozornění na zahradu selhalo")
                try:
                    from . import frost
                    frost.check(self.db)
                except Exception:
                    log.exception("Varování před mrazem selhalo")
                try:
                    from . import ecowitt, forecast
                    if ecowitt.enabled(self.db):
                        ecowitt.aggregate(self.db)
                    ecowitt.clean(self.db)
                    forecast.learn(self.db)
                except Exception:
                    log.exception("Souhrny ze stanice nebo učení předpovědi selhaly")
                try:
                    from . import sensors
                    sensors.clean(self.db)
                except Exception:
                    log.exception("Úklid dat z čidel selhal")

    def backup_if_due(self, force: bool = False, copy_wait: bool = True):
        """Denní záloha databáze (při údržbě), nebo hned (force). Vrací cestu, nebo None.
        Po záloze volitelná kopie na flashku; copy_wait=False ji pustí ve vlastním vlákně."""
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
        self._copy_backup(path, copy_wait)
        return path

    def copy_missed_backup(self, wait: bool = True) -> None:
        """Cíl kopie nemusí být dostupný pořád (vypnuté PC, vytažená flashka): když v něm nejnovější
        záloha chybí, zkopíruje ji dodatečně."""
        from . import backup
        regular = [b for b in backup.list_backups(self.cfg.home) if b["kind"] == "hlidac"]
        if regular:
            self._copy_backup(self.cfg.home / backup.DIR_NAME / regular[0]["name"], wait, only_missing=True)

    def _copy_backup(self, path, wait: bool, only_missing: bool = False) -> None:
        """Volitelná šifrovaná kopie na flashku. Chyba jen do Stavu, záloha na kartě platí. Zaseknuté USB
        (zápis visí) drží jen vlákno kopie; další kopie se do té doby nespustí."""
        from . import backup
        if not (self.db.get_setting(backup.S_COPY_DIR) or "").strip():
            return
        if not self._copy_lock.acquire(blocking=False):
            if only_missing:        # kopie právě běží, není co hlásit
                return
            self.db.set_setting(backup.S_COPY_ERROR, "předchozí kopie ještě běží (zaseknutá flashka?)")
            return

        def run():
            try:
                # dotaz na cíl patří do vlákna: nedostupný síťový disk ho může na chvíli zdržet
                if only_missing and backup.has_copy(self.db, path):
                    return
                backup.copy_after_backup(self.db, path, self.cfg.db_path, self.cfg.backup_keep)
            except Exception:
                log.exception("Kopie zálohy do adresáře selhala")
            finally:
                self._copy_lock.release()
        if wait:
            run()
        else:
            threading.Thread(target=run, name="kopie-zalohy", daemon=True).start()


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


def setup_logging(svc_home) -> None:
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    console = logging.StreamHandler()
    console.setFormatter(fmt)
    root.addHandler(console)
    try:
        fileh = RotatingFileHandler(svc_home / "hlidac.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    except OSError:
        log.exception("Soubor s logem nejde otevřít - loguji jen do konzole")
        return
    fileh.setFormatter(fmt)
    root.addHandler(fileh)


def run(home: str | None = None, on_ready=None) -> None:
    """Spustí služby a webové GUI; skončí po Ctrl+C nebo SIGTERM (služby se čistě zastaví).

    Pořadí je kvůli internetu doma: nejdřív DNS, pak zbytek. Web běží ve vlákně, takže jeho
    chyba (obsazený port) DNS nezastaví - web se zkouší spustit znovu."""
    cfg = load_config(home)
    setup_logging(cfg.home)
    log.info("Hlídač %s, data v %s", version_label(), cfg.home)
    try:                               # při zaseknutí (SIGABRT od hlídacího psa) výpis všech vláken do logu
        import faulthandler
        faulthandler.enable()
    except Exception:                  # proces bez stderr
        pass
    from . import systemd
    systemd.forget_env()

    shutdown = threading.Event()
    try:
        signal.signal(signal.SIGTERM, lambda *_: shutdown.set())
    except (ValueError, OSError, AttributeError):
        pass  # mimo hlavní vlákno / platforma bez SIGTERM

    svc = Services(home, early_dns=True)
    web = WebServer(svc)
    svc.web = web
    try:
        svc.start()
        web.start()
        if svc.health:                 # nouzový režim (bez databáze): DNS přeposílá, hlídací pes se nezapíná
            systemd.watchdog.start(svc.health.watchdog_ok)
        if on_ready:
            on_ready(svc)
        else:
            print(f"\n  Hlídač {version_label()} běží:  http://{'localhost' if svc.cfg.web_host in ('127.0.0.1', '0.0.0.0') else svc.cfg.web_host}:{svc.cfg.web_port}\n")
        while not shutdown.wait(1):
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
    sub.add_parser("demo-data", parents=[home_opt], help="přidat ukázková DEMO zařízení a DNS dotazy")
    sub.add_parser("overit", parents=[home_opt],
                   help="kontrola po aktualizaci (jen čte): web, DNS, databáze, záloha, disk, služba")
    args = parser.parse_args(argv)

    if args.cmd == "overit":
        from .overeni import main as overit
        return overit(args.home)
    if args.cmd == "demo-data":
        from .demo import add_demo_data
        n = add_demo_data(Services(args.home))
        print(f"Přidáno {n} ukázkových DNS dotazů (DEMO)." if n else "Ukázková data už v databázi jsou.")
        return 0
    run(args.home)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
