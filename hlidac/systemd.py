"""Hlídací pes systemd: restart Hlídače, když jeho DNS přestane odpovídat.

Unita hlidac.service nemá WatchdogSec (posudek poradce 6. 12. 2026): kdyby ho měla, starší verze
po návratu přes hlidac-guard.sh by WATCHDOG=1 neposílala a systemd by ji zabíjel každé 2 minuty.
Unita jen předá HLIDAC_WATCHDOG=<sekund> a NotifyAccess=main; tahle verze si hlídání zapne sama
zprávou WATCHDOG_USEC až po startu služeb (čas startu a převodu databáze se nepočítá). Starší
verze proměnnou ignoruje, takže se nic nerestartuje.

Vlákno pak posílá WATCHDOG=1 každou třetinu limitu, ale jen když ``gate()`` vrací True. Kontrola
stavu (health.py) vrací False, když DNS server běží, ale několik minut neodpovídá (zaseknutý),
nebo když se zasekne kontrola sama. systemd pak Hlídač restartuje (SIGABRT, výpis vláken do
journalu přes faulthandler). Bez systemd (zkušební verze, testy) nedělá nic.

Bez nových závislostí: zprávy jsou datagramy na unixový socket z $NOTIFY_SOCKET.
"""
from __future__ import annotations

import logging
import os
import socket
import threading

log = logging.getLogger(__name__)

ENV_KEYS = ("NOTIFY_SOCKET", "HLIDAC_WATCHDOG", "WATCHDOG_USEC", "WATCHDOG_PID")


def notify(message: str, env: dict | None = None) -> bool:
    """Pošle zprávu systemd (sd_notify). Vrací False, když systemd nic nečeká nebo to selže."""
    env = os.environ if env is None else env
    addr = env.get("NOTIFY_SOCKET")
    if not addr or not hasattr(socket, "AF_UNIX"):
        return False
    if addr.startswith("@"):
        addr = "\0" + addr[1:]                   # abstraktní jmenný prostor
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
            s.connect(addr)
            s.sendall(message.encode())
        return True
    except OSError:
        return False


def limit_seconds(env: dict | None = None) -> int | None:
    """Limit hlídacího psa z HLIDAC_WATCHDOG (10–3600 s), nebo None, když není zapnutý / chybí systemd."""
    env = os.environ if env is None else env
    if not env.get("NOTIFY_SOCKET"):
        return None
    try:
        sec = int(env.get("HLIDAC_WATCHDOG") or 0)
    except ValueError:
        return None
    return sec if 10 <= sec <= 3600 else None


class Watchdog:
    def __init__(self, env: dict | None = None):
        self.env = dict(os.environ if env is None else env)   # kopie: proměnné se z prostředí smažou
        self.limit = limit_seconds(self.env)
        self.gate = lambda: True
        self._stop = threading.Event()
        self.sent = 0
        self.started = False

    @property
    def enabled(self) -> bool:
        return self.limit is not None

    def start(self, gate=None) -> bool:
        """Zapne hlídání (WATCHDOG_USEC) a hned pošle první zprávu. Vrací True, když běží."""
        if not self.enabled or self.started:
            return self.started
        if gate is not None:
            self.gate = gate
        if not notify(f"WATCHDOG_USEC={self.limit * 1_000_000}", self.env):
            log.warning("Hlídací pes systemd se nepodařilo zapnout (NOTIFY_SOCKET nedostupný)")
            return False
        self.started = True
        self.beat()
        log.info("Hlídací pes systemd: limit %d s, zpráva každých %d s", self.limit, max(1, self.limit // 3))
        threading.Thread(target=self._run, name="systemd-watchdog", daemon=True).start()
        return True

    def beat(self) -> bool:
        try:
            ok = bool(self.gate())
        except Exception:
            log.exception("Kontrola pro hlídacího psa selhala")
            ok = False
        if ok and notify("WATCHDOG=1", self.env):
            self.sent += 1
        return ok

    def _run(self) -> None:
        while not self._stop.wait(max(1, self.limit // 3)):
            self.beat()

    def stop(self) -> None:
        self._stop.set()


watchdog = Watchdog()


def service_state(unit: str = "hlidac.service", run=None) -> str | None:
    """Stav služby podle `systemctl is-active` (active, inactive, failed …). Jen čte, nic
    nespouští. Bez systemd (zkušební verze, kontejner, chybí systemctl) None."""
    import shutil
    import subprocess
    if run is None:
        if not shutil.which("systemctl") or not os.path.isdir("/run/systemd/system"):
            return None
        run = subprocess.run
    try:
        out = run(["systemctl", "is-active", unit], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    state = (out.stdout or "").strip().splitlines()
    return state[0] if state else None


def forget_env() -> None:
    """Podprocesy (ping, ip …) proměnné systemd dědit nemají; Watchdog si drží kopii."""
    for k in ENV_KEYS:
        os.environ.pop(k, None)
