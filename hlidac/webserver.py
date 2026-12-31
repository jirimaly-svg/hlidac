"""Webové GUI ve vlastním vlákně.

Web je pro DNS jen doplněk: když nejde spustit (port drží jiný program, zaseknutá stará
instance) nebo spadne, DNS senzor běží dál a web se zkouší spustit znovu s rostoucí pauzou.
Dřív běžel web v hlavním vlákně a jeho konec zastavil celý Hlídač - a tím internet doma.
"""
from __future__ import annotations

import logging
import threading
import time

log = logging.getLogger(__name__)


class WebServer:
    FIRST_RETRY = 5        # s
    MAX_RETRY = 300        # s
    STABLE_AFTER = 60      # běžel-li server aspoň tak dlouho, pauza se vrací na začátek

    def __init__(self, svc, app_factory=None):
        self.svc = svc
        self._factory = app_factory
        self._app = None
        self.server = None
        self._error: str | None = None
        self.restarts = 0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def started(self) -> bool:
        return bool(self.server is not None and self.server.started)

    @property
    def error(self) -> str | None:
        return None if self.started else self._error

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="web", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5) -> None:
        self._stop.set()
        if self.server is not None:
            self.server.should_exit = True
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(timeout)

    def _make_app(self):
        if self._app is None:
            factory = self._factory
            if factory is None:
                if getattr(self.svc, "storage_ok", True):
                    from .web.app import create_app as factory
                else:
                    factory = emergency_app
            self._app = factory(self.svc)
        return self._app

    def _run(self) -> None:
        import uvicorn

        delay = self.FIRST_RETRY
        cfg = self.svc.cfg
        while not self._stop.is_set():
            t0 = time.monotonic()
            reason = "server skončil"
            try:
                config = uvicorn.Config(self._make_app(), host=cfg.web_host, port=cfg.web_port,
                                        log_level="warning", log_config=None,
                                        proxy_headers=False)   # X-Forwarded-For nesmí obejít limit pokusů
                self.server = uvicorn.Server(config)
                if self._stop.is_set():
                    break
                self.server.run()   # mimo hlavní vlákno uvicorn neinstaluje obsluhu signálů
            except SystemExit:      # uvicorn při chybě startu (obsazený port) volá sys.exit
                reason = f"nelze otevřít {cfg.web_host}:{cfg.web_port} (port je obsazený?)"
            except Exception as exc:
                reason = " ".join(str(exc).split())[:300] or type(exc).__name__
                log.exception("Webové rozhraní spadlo")
            if self._stop.is_set():
                break
            if time.monotonic() - t0 >= self.STABLE_AFTER:
                delay = self.FIRST_RETRY
            self.restarts += 1
            self._error = f"Webové rozhraní neběží: {reason}. Další pokus za {delay} s. DNS běží dál."
            log.error(self._error)
            self._stop.wait(delay)
            delay = min(delay * 2, self.MAX_RETRY)
        self.server = None


def mark_app(app) -> None:
    """Hlavička X-Hlidac: 1 - podle ní se pozná, že na portu běží Hlídač, ne jiný program."""
    @app.middleware("http")
    async def _mark(request, call_next):
        response = await call_next(request)
        response.headers["X-Hlidac"] = "1"
        # bezpečnostní hlavičky: prohlížeč nehádá typ souboru a stránku nejde vložit do cizího rámu
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        return response


def emergency_app(svc):
    """Nouzový režim (databáze nejde otevřít): jen stavová stránka, žádná data ani nastavení.
    Podrobnosti chyby jsou v hlidac.log - na stránku nejdou, je vidět z celé sítě."""
    from fastapi import FastAPI
    from fastapi.responses import HTMLResponse

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    mark_app(app)

    @app.get("/{path:path}", response_class=HTMLResponse)
    def status(path: str = ""):
        dns = "běží a přeposílá dotazy" if svc.dns.running else "NEBĚŽÍ"
        return HTMLResponse(
            "<!doctype html><meta charset='utf-8'><title>Hlídač – nouzový režim</title>"
            "<body style='font-family:sans-serif;max-width:640px;margin:40px auto'>"
            "<h1>Hlídač běží v nouzovém režimu</h1>"
            f"<p>DNS: <strong>{dns}</strong>. Internet doma funguje, ale nic se nezaznamenává.</p>"
            "<p>Databázi Hlídače nejde otevřít. Příčina je v souboru <code>hlidac.log</code> "
            "v datovém adresáři. Po opravě (nebo obnově zálohy) Hlídač restartuj.</p></body>",
            status_code=503)

    return app
