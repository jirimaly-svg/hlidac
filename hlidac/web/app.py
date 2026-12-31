"""Webové GUI a JSON API (FastAPI)."""
from __future__ import annotations

import logging
import re

import hashlib
import mimetypes
import hmac
import json
import os
import secrets
import threading
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import quote, urlsplit

from fastapi import FastAPI, Form, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware

from .. import __version__, hubtoken, version_label, lte, traffic, wifi, zaloha_pc
from ..categorize import CATEGORIES, PRIVACY_CATEGORIES

WEB_DIR = Path(__file__).parent
DEVICE_TYPES = {
    "tv": "Televize", "phone": "Telefon", "tablet": "Tablet", "laptop": "Notebook",
    "pc": "Počítač", "console": "Herní konzole", "speaker": "Reproduktor / asistent",
    "iot": "Chytrá domácnost", "printer": "Tiskárna", "router": "Síťový prvek", "other": "Jiné",
}
PUBLIC_PATHS = ("/login", "/setup", "/static")
# Heslo při prvním spuštění jde nastavit jen z počítače, kde Hlídač běží
# ("testclient" je adresa testovacího klienta, ze sítě nikdy nepřijde).
LOCAL_CLIENTS = {"127.0.0.1", "::1", "localhost", "testclient"}
SESSION_DAYS = 14
# Přihlášení a první nastavení jsou dostupné bez hesla: větší tělo by se jinak celé odložilo do /tmp
# (na Raspberry Pi karta nebo RAM) ještě před ověřením hesla.
LOGIN_BODY_MAX = 64 * 1024
LOGIN_BODY_PATHS = ("/login", "/setup")


class LoginBodyLimit:
    """Strop těla POSTu na /login a /setup podle skutečně přijatých bajtů (ne jen Content-Length)."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if (scope["type"] != "http" or scope.get("method") != "POST"
                or scope.get("path", "").rstrip("/") not in LOGIN_BODY_PATHS):
            return await self.app(scope, receive, send)
        parts, size, more = [], 0, True
        while more:
            message = await receive()
            if message["type"] != "http.request":
                return None                     # klient se odpojil
            chunk = message.get("body", b"")
            size += len(chunk)
            if size > LOGIN_BODY_MAX:
                response = PlainTextResponse("Příliš velký požadavek.", status_code=413)
                return await response(scope, receive, send)
            parts.append(chunk)
            more = message.get("more_body", False)
        body, sent = b"".join(parts), False

        async def replay():
            nonlocal sent
            if sent:
                return await receive()
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}

        return await self.app(scope, replay, send)

log = logging.getLogger(__name__)
LOGIN_WINDOW = 15 * 60          # okno pro počítání neúspěšných pokusů (s)
LOGIN_MAX_PER_CLIENT = 5        # pokusů z jedné adresy v okně
LOGIN_MAX_TOTAL = 20            # pokusů celkem v okně: pak se každý pokus zpomalí (ne zablokuje)
LOGIN_SLOW_S = 3                # zpomalení pokusu po překročení celkového limitu
FIELD_LABELS = {
    "interval": "interval měření", "outage_min": "délka výpadku", "speedtest_minutes": "test rychlosti",
    "speedtest_mb": "velikost testu", "data_limit_gb": "datový limit", "hours": "období",
    "minutes": "doba pozastavení", "source_id": "seznam",
}


class Sessions:
    """Seznam platných přihlášení v databázi. Cookie nese jen náhodné ID, takže odhlášení
    nebo změna hesla stará přihlášení opravdu zneplatní (ne jen smaže cookie v prohlížeči)."""

    KEY = "web_sessions"

    def __init__(self, db):
        self.db = db
        self._lock = threading.Lock()

    def _load(self) -> dict[str, int]:
        try:
            return {k: int(v) for k, v in json.loads(self.db.get_setting(self.KEY) or "{}").items()}
        except (ValueError, AttributeError, TypeError):
            return {}

    def _save(self, data: dict[str, int]) -> None:
        t = int(time.time())
        data = {k: v for k, v in data.items() if v > t}
        if len(data) > 30:  # nejvýš 30 zařízení; nejstarší přihlášení vypadnou
            data = dict(sorted(data.items(), key=lambda kv: kv[1])[-30:])
        self.db.set_setting(self.KEY, json.dumps(data))

    def create(self) -> str:
        sid = secrets.token_urlsafe(24)
        with self._lock:
            data = dict(self._load())
            data[sid] = int(time.time()) + SESSION_DAYS * 86400
            self._save(data)
        return sid

    def valid(self, sid) -> bool:
        if not isinstance(sid, str):
            return False
        with self._lock:
            return self._load().get(sid, 0) > time.time()

    def drop(self, sid) -> None:
        with self._lock:
            data = dict(self._load())
            if data.pop(sid, None) is not None:
                self._save(data)

    def drop_others(self, keep) -> None:
        with self._lock:
            data = self._load()
            self._save({k: v for k, v in data.items() if k == keep})


class LoginLimiter:
    """Omezení hádání hesla: po 5 chybách z jedné adresy za 15 minut se přihlášení z ní zablokuje.
    Po 20 chybách celkem se každý pokus jen zpomalí - celkové zablokování by umožnilo jakémukoli
    zařízení v síti zamknout uživatele z jeho vlastního počítače (bezpečnostní audit 22. 12. 2026)."""

    def __init__(self):
        self._fails: list[tuple[float, str]] = []
        self._lock = threading.Lock()
        self.slow_lock = threading.Lock()   # při zpomalení spí nejvýš jedno vlákno (jinak by šlo obsadit všechna)

    def gate(self) -> bool:
        """Před ověřením hesla: False = je zpomaleno a jiný pokus právě čeká, odmítnout hned (429).
        True = pokračovat; když je zpomaleno, drží se slow_lock a volající ho po ověření uvolní (done())."""
        slow = self.slow_seconds()
        if not slow:
            return True
        if not self.slow_lock.acquire(blocking=False):
            return False
        time.sleep(slow)
        return True

    def done(self) -> None:
        if self.slow_lock.locked():
            try:
                self.slow_lock.release()
            except RuntimeError:
                pass

    def _recent(self) -> list[tuple[float, str]]:
        cut = time.time() - LOGIN_WINDOW
        self._fails = [f for f in self._fails if f[0] > cut]
        return self._fails

    def wait_seconds(self, client: str) -> int:
        with self._lock:
            fails = self._recent()
            mine = [t for t, c in fails if c == client]
            if len(mine) < LOGIN_MAX_PER_CLIENT:
                return 0
            return max(1, int(mine[-1] + LOGIN_WINDOW - time.time()))

    def slow_seconds(self) -> float:
        """Zpomalení pokusu, když je v okně hodně chyb z různých adres."""
        with self._lock:
            return LOGIN_SLOW_S if len(self._recent()) >= LOGIN_MAX_TOTAL else 0

    def failed(self, client: str) -> None:
        with self._lock:
            self._recent().append((time.time(), client))

    def reset(self, client: str) -> None:
        with self._lock:
            self._fails = [f for f in self._recent() if f[1] != client]


def client_addr(request: Request) -> str:
    return request.client.host if request.client else "?"


def _bearer(request: Request) -> str | None:
    """Token z hlavičky Authorization: Bearer ..., nebo None, když ji požadavek nemá.
    Token se nikdy nepřijímá z adresy (?token=), ta by skončila v historii a v logu."""
    auth = request.headers.get("authorization", "")
    if auth[:7].lower() != "bearer ":
        return None
    return auth[7:].strip()


def _host_name(host: str) -> str:
    host = host.strip().lower()
    if host.startswith("["):                       # [IPv6] nebo [IPv6]:port, nic jiného
        end = host.find("]")
        rest = host[end + 1:] if end > 0 else "x"
        if rest and not (rest.startswith(":") and rest[1:].isdigit()):
            return ""
        return host[1:end]
    if host.count(":") == 1:
        host, port = host.split(":", 1)
        if not port.isdigit():
            return ""
    return host.rstrip(".")


def host_allowed(request: Request, extra: list[str]) -> bool:
    """Ochrana proti DNS rebindingu (posudek S2): cizí stránka si přesměruje vlastní doménu
    na IP Hlídače a posílá mu požadavky s Host = svoje doména (Origin pak sedí s Host).
    Proto se pouští jen IP adresa (ta se podvrhnout nedá), localhost, jméno tohoto počítače
    a jména z [web] allowed_hosts."""
    import ipaddress
    import socket
    name = _host_name(request.headers.get("host", ""))
    if not name:
        return False
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        pass
    full = socket.gethostname().lower().rstrip(".")
    allowed = {"localhost", full, *extra}
    for me in {full, full.split(".")[0]}:          # gethostname může vrátit i pc.domena
        allowed |= {me, f"{me}.local", f"{me}.lan", f"{me}.home"}
    return name in allowed or name.endswith(".localhost")


TG_TOKEN_RE = re.compile(r"\d{5,}:[A-Za-z0-9_-]{30,}")
TG_CHAT_RE = re.compile(r"-?\d{1,20}|@[A-Za-z][A-Za-z0-9_]{4,31}")  # číslo chatu, nebo @kanal


def same_origin(request: Request) -> bool:
    """Formuláře (POST) smí posílat jen stránky samotného Hlídače. Prohlížeč posílá Origin
    nebo Referer; když chybí oba (starší klienti, curl), požadavek se pustí – cookie je
    navíc SameSite=Strict."""
    host = request.headers.get("host", "")
    for name in ("origin", "referer"):
        val = request.headers.get(name)
        if val:
            if val == "null":
                return False
            return urlsplit(val).netloc == host
    return True


# ---------------------------------------------------------------- hesla

def hash_password(password: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 300_000)
    return f"pbkdf2_sha256$300000${salt.hex()}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _, iters, salt_hex, dk_hex = stored.split("$")
        dk = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt_hex), int(iters))
        return hmac.compare_digest(dk.hex(), dk_hex)
    except ValueError:
        return False


# ---------------------------------------------------------------- šablony

def running_as_service() -> bool:
    """Běží Hlídač jako služba systemd hlidac.service? Samotné INVOCATION_ID nestačí: nastavuje ho
    systemd každé službě, třeba i runneru GitHub Actions - test obnovy zálohy tam pak ukončil celý
    pytest (os._exit). Rozhoduje cgroup procesu."""
    if not os.environ.get("INVOCATION_ID"):
        return False
    try:
        with open("/proc/self/cgroup", encoding="utf-8") as f:
            return any(line.rstrip().endswith("/hlidac.service") for line in f)
    except OSError:
        return False


def fmt_ts(ts: int | None, fmt: str = "%d.%m. %H:%M") -> str:
    return datetime.fromtimestamp(ts).strftime(fmt) if ts else "—"


def ago(ts: int | None) -> str:
    if not ts:
        return "—"
    s = int(datetime.now().timestamp()) - ts
    if s < 60:
        return "právě teď"
    if s < 3600:
        return f"před {s // 60} min"
    if s < 86400:
        return f"před {s // 3600} h"
    return f"před {s // 86400} d"


def device_label(d: dict) -> str:
    return d.get("name") or d.get("hostname") or d.get("vendor") or d.get("ip") or d.get("key") or "?"


def asset_version() -> str:
    import hashlib
    h = hashlib.sha256()
    for name in ("app.css", "app.js"):
        try:
            h.update((WEB_DIR / "static" / name).read_bytes())
        except OSError:
            pass
    return h.hexdigest()[:10]


def create_app(svc) -> FastAPI:
    """svc: objekt se službami (db, cfg, categorizer, recorder, dns, discovery)."""
    app = FastAPI(title="Hlídač", version=__version__, docs_url=None, redoc_url=None)
    from ..webserver import mark_app
    mark_app(app)
    db = svc.db

    secret = db.get_setting("session_secret")
    if not secret:
        secret = secrets.token_hex(32)
        db.set_setting("session_secret", secret)

    templates = Jinja2Templates(directory=str(WEB_DIR / "templates"))
    templates.env.filters["ts"] = fmt_ts
    templates.env.filters["ago"] = ago

    def _fromjson(v):
        try:
            d = json.loads(v) if v else {}
        except ValueError:
            return {}
        return d if isinstance(d, dict) else {}
    templates.env.filters["fromjson"] = _fromjson
    templates.env.filters["label"] = device_label
    templates.env.filters["grade_of"] = lambda v, kind: lte.grade(kind, v)
    templates.env.filters["cell_summary"] = lte.cell_summary
    templates.env.globals["jump_db"] = lte.RSRP_JUMP_DB
    templates.env.globals["CONN_LABELS"] = wifi.CONN_LABELS
    templates.env.filters["bytes"] = traffic.fmt_bytes
    templates.env.globals["VERSION"] = version_label()
    templates.env.globals["VERSION_SHORT"] = version_label(short=True)
    # Otisk app.css a app.js v adrese: po aktualizaci si prohlížeč stáhne nové styly místo
    # starých z mezipaměti (jinak se nová stránka zobrazila s původním CSS rozházená).
    templates.env.globals["ASSET_V"] = asset_version()
    templates.env.filters["rate"] = lambda bps: "—" if bps is None else (
        f"{bps * 8 / 1e6:.1f} Mbit/s" if bps * 8 >= 1e6 else f"{bps * 8 / 1e3:.0f} kbit/s").replace(".", ",")
    templates.env.globals["EVENT_LABELS"] = wifi.EVENT_LABELS
    templates.env.filters["num"] = lambda v, d=0: "—" if v is None else (f"{v:.{d}f}".replace(".", ","))
    templates.env.globals.update(CATEGORIES=CATEGORIES, DEVICE_TYPES=DEVICE_TYPES,
                                 PRIVACY=PRIVACY_CATEGORIES, version=__version__)
    trial = bool(getattr(getattr(svc, "cfg", None), "trial", False))
    templates.env.globals["trial"] = trial
    mimetypes.add_type("application/manifest+json", ".webmanifest")   # ikona na plochu telefonu (5g)
    app.mount("/static", StaticFiles(directory=str(WEB_DIR / "static")), name="static")

    sessions = Sessions(db)
    limiter = LoginLimiter()

    @app.exception_handler(RequestValidationError)
    async def bad_input(request: Request, exc: RequestValidationError):
        """Neplatná hodnota ve formuláři: místo holého JSON zpět na stránku s hláškou."""
        if request.url.path.startswith("/api/") or request.method == "GET":
            return JSONResponse({"detail": exc.errors()}, status_code=422)
        fields = []
        for err in exc.errors():
            name = str(err.get("loc", ["", "?"])[-1])
            fields.append(FIELD_LABELS.get(name, name))
        msg = "Neplatná hodnota: " + ", ".join(dict.fromkeys(fields)) + " – zadej číslo"
        ref = request.headers.get("referer") or "/settings"
        parts = urlsplit(ref)
        if parts.netloc and parts.netloc != request.headers.get("host", ""):
            parts = urlsplit("/settings")
        path = parts.path or "/settings"
        if not path.startswith("/") or path.startswith("//"):
            path = "/settings"
        anchor = f"#{parts.fragment}" if parts.fragment else ""
        if parts.fragment:                  # oddíl se mezitím přestěhoval na jinou stránku
            from .presun import stranka
            path = stranka(path, parts.fragment)
        return RedirectResponse(f"{path}?msg={quote(msg)}{anchor}", status_code=303)

    allowed_hosts = list(getattr(getattr(svc, "cfg", None), "web_allowed_hosts", []) or [])

    @app.middleware("http")
    async def auth_guard(request: Request, call_next):
        path = request.url.path
        if not host_allowed(request, allowed_hosts):
            raw = "".join(ch for ch in request.headers.get("host", "")[:80] if ch.isprintable())
            log.warning("Odmítnut požadavek s neznámým jménem (Host: %r) – ochrana proti DNS rebindingu", raw)
            from .. import netutil
            port = getattr(getattr(svc, "cfg", None), "web_port", 8080)
            ip = netutil.local_ip()
            # odeslané jméno se do stránky nevypisuje (mohlo by obsahovat cokoli)
            return HTMLResponse(
                "<!doctype html><meta charset='utf-8'><title>Hlídač</title>"
                "<body style='font-family:sans-serif;max-width:640px;margin:40px auto;line-height:1.5'>"
                "<h1>Tuto adresu Hlídač nezná</h1>"
                "<p>Kvůli bezpečnosti se Hlídač otevírá jen přes IP adresu počítače, localhost nebo jméno "
                "tohoto počítače. Otevři ho takto:</p><ul>"
                f"<li><a href='http://{ip}:{port}/'>http://{ip}:{port}/</a> (z celé domácí sítě)</li>"
                f"<li><a href='http://localhost:{port}/'>http://localhost:{port}/</a> (na tomto počítači)</li>"
                "</ul><p>Záložku v prohlížeči si pak ulož na novou adresu.</p></body>", status_code=400)
        if request.method not in ("GET", "HEAD", "OPTIONS") and not same_origin(request):
            return JSONResponse({"detail": "Požadavek nepřišel ze stránky Hlídače"}, status_code=403)
        bearer = _bearer(request)
        if bearer is not None and path == zaloha_pc.PATH:
            return await zaloha_guard(request, call_next, bearer)
        if bearer is not None and not path.startswith(PUBLIC_PATHS):
            return await hub_token_guard(request, call_next, bearer)
        if not path.startswith(PUBLIC_PATHS):
            if not db.get_setting("password_hash"):
                return RedirectResponse("/setup", status_code=303)
            if not sessions.valid(request.session.get("sid")):
                request.session.clear()
                if path.startswith("/api/"):
                    return JSONResponse({"detail": "Nepřihlášen"}, status_code=401)
                return RedirectResponse("/login", status_code=303)
        return await call_next(request)

    hub_limiter = LoginLimiter()      # samostatné počítadlo: Hub se špatným tokenem nezablokuje přihlášení do GUI

    async def hub_token_guard(request: Request, call_next, token: str):
        """Token Hubu (hlavička Authorization: Bearer): jen GET/HEAD na /api/hub/ z domácí sítě.
        Cokoli jiného s tokenem je zamítnuto; session se tu nikdy nevytváří ani nečte."""
        client = client_addr(request)
        try:
            wait = hub_limiter.wait_seconds(client)
            if wait:
                return JSONResponse({"detail": "Příliš mnoho chybných pokusů"}, status_code=429,
                                    headers={"Retry-After": str(wait)})
            if not hubtoken.client_ok(db, client):
                log.warning("Token Hubu odmítnut: adresa %s není z domácí sítě", client)
                return JSONResponse({"detail": "Z této adresy token neplatí"}, status_code=403)
            if not hubtoken.verify(db, token):
                hub_limiter.failed(client)
                log.warning("Neplatný token Hubu z adresy %s", client)
                return JSONResponse({"detail": "Neplatný token"}, status_code=401)
            if request.method not in ("GET", "HEAD") or not request.url.path.startswith("/api/hub/"):
                return JSONResponse({"detail": "Token Hubu dovoluje jen čtení z /api/hub/"}, status_code=403)
            hubtoken.touch(db)
        except Exception:                     # chyba v ověření nikdy nesmí skončit výjimkou v middleware
            log.exception("Ověření tokenu Hubu selhalo")
            return JSONResponse({"detail": "Ověření tokenu se nepodařilo"}, status_code=503)
        return await call_next(request)

    zaloha_limiter = LoginLimiter()   # vlastní: špatný token Hubu (stejná IP) nezablokuje zálohy

    async def zaloha_guard(request: Request, call_next, token: str):
        """Token pro stahování zálohy na PC: jen GET na jedinou cestu, z domácí sítě nebo Tailscale."""
        client = client_addr(request)
        try:
            wait = zaloha_limiter.wait_seconds(client)
            if wait:
                return JSONResponse({"detail": "Příliš mnoho chybných pokusů"}, status_code=429,
                                    headers={"Retry-After": str(wait)})
            if not hubtoken.client_ok(db, client, key_ip=None):
                return JSONResponse({"detail": "Z této adresy token neplatí"}, status_code=403)
            if not zaloha_pc.verify(db, token):
                zaloha_limiter.failed(client)
                log.warning("Neplatný token zálohy z adresy %s", client)
                return JSONResponse({"detail": "Neplatný token"}, status_code=401)
            if request.method != "GET":
                return JSONResponse({"detail": "Token zálohy dovoluje jen stažení"}, status_code=403)
            request.state.zaloha_ok = True
        except Exception:                     # chyba v ověření nikdy nesmí skončit výjimkou v middleware
            log.exception("Ověření tokenu zálohy selhalo")
            return JSONResponse({"detail": "Ověření tokenu se nepodařilo"}, status_code=503)
        return await call_next(request)

    # Přidáno až po auth_guard => SessionMiddleware je vnější vrstva a session je k dispozici
    # Zkušební verze má vlastní cookie, aby se na localhostu nepřepisovala s plnou instalací
    app.add_middleware(SessionMiddleware, secret_key=secret, same_site="strict",
                       max_age=SESSION_DAYS * 86400, session_cookie="hlidac_zkusebni" if trial else "hlidac_session")
    app.add_middleware(LoginBodyLimit)

    def render(request: Request, name: str, **ctx):
        with db.session() as conn:
            unread = conn.execute("SELECT COUNT(*) FROM alerts WHERE acknowledged=0").fetchone()[0]
        ctx.setdefault("unread", unread)
        if "unknown_devices" not in ctx:
            with db.session() as conn:
                ctx["unknown_devices"] = conn.execute(
                    "SELECT COUNT(*) FROM devices d WHERE d.known=0 AND d.is_self=0 AND NOT EXISTS ("
                    "SELECT 1 FROM router_clients rc WHERE rc.device_id=d.id AND rc.conn LIKE 'guest%')").fetchone()[0]
        ctx.setdefault("dns_ok", svc.dns.running)
        ctx.setdefault("dns_error", svc.dns.error)
        ctx.setdefault("config_errors", svc.cfg.errors)
        ctx.setdefault("demo", trial and db.get_setting("demo_data") == "1")
        return templates.TemplateResponse(request, name, ctx)

    # ------------------------------------------------------------ přihlášení
    REMOTE_SETUP = ("Heslo se při prvním spuštění nastavuje na počítači, kde Hlídač běží: "
                    "otevři tam v prohlížeči http://localhost:" + str(getattr(getattr(svc, "cfg", None), "web_port", 8080))
                    + ". Pak už se přihlásíš odkudkoli z domácí sítě.")

    @app.get("/setup", response_class=HTMLResponse)
    def setup_page(request: Request):
        if db.get_setting("password_hash"):
            return RedirectResponse("/login", status_code=303)
        error = None if client_addr(request) in LOCAL_CLIENTS else REMOTE_SETUP
        return templates.TemplateResponse(request, "setup.html", {"error": error})

    @app.post("/setup")
    def setup_submit(request: Request, password: str = Form(...), password2: str = Form(...)):
        if db.get_setting("password_hash"):
            return RedirectResponse("/login", status_code=303)
        if client_addr(request) not in LOCAL_CLIENTS:
            return templates.TemplateResponse(request, "setup.html", {"error": REMOTE_SETUP}, status_code=403)
        if len(password) < 8 or password != password2:
            return templates.TemplateResponse(
                request, "setup.html",
                {"error": "Heslo musí mít aspoň 8 znaků a obě hesla se musí shodovat."},
                status_code=400)
        db.set_setting("password_hash", hash_password(password))
        # heslo nastavené znovu (po resetu): klíč kopie na flashku je ze starého hesla a nový bez hesla
        # odvodit nejde - kopie se musí nastavit znovu (do té doby se nic nekopíruje, Stav to ukáže)
        if db.get_setting("backup_copy_key"):
            db.set_setting("backup_copy_key", "")
            db.set_setting("backup_copy_error", "nastav kopii znovu s heslem (heslo do Hlídače bylo nastaveno znovu)")
        zaloha_pc.revoke(db)    # totéž pro stahování na PC: nový token se vydá na stránce Zálohy
        request.session.clear()
        request.session["sid"] = sessions.create()
        return RedirectResponse("/", status_code=303)

    @app.get("/login", response_class=HTMLResponse)
    def login_page(request: Request):
        return templates.TemplateResponse(request, "login.html", {"error": None})

    @app.post("/login")
    def login_submit(request: Request, password: str = Form(...)):
        client = client_addr(request)
        wait = limiter.wait_seconds(client)
        if wait:
            return templates.TemplateResponse(
                request, "login.html",
                {"error": f"Příliš mnoho chybných pokusů. Zkus to znovu za {max(1, round(wait / 60))} min."},
                status_code=429)
        if not limiter.gate():
            return templates.TemplateResponse(
                request, "login.html", {"error": "Příliš mnoho chybných pokusů v síti. Zkus to za chvíli znovu."},
                status_code=429)
        try:
            stored = db.get_setting("password_hash")
            ok = bool(stored and verify_password(password, stored))
            if not ok:
                limiter.failed(client)
        finally:
            limiter.done()
        if ok:
            limiter.reset(client)
            request.session.clear()
            request.session["sid"] = sessions.create()
            return RedirectResponse("/", status_code=303)
        return templates.TemplateResponse(request, "login.html", {"error": "Nesprávné heslo."},
                                          status_code=401)

    def check_password(request: Request, password: str) -> str | None:
        """Ověření hesla do GUI uvnitř aplikace (stažení zálohy, změna hesla) se stejným limitem
        pokusů jako přihlášení - jinak by šlo heslo hádat zevnitř (posudek S3). Vrací chybu."""
        if not password:
            return "Zadej heslo do Hlídače."        # zapomenuté pole se nepočítá jako pokus
        client = client_addr(request)
        wait = limiter.wait_seconds(client)
        if wait:
            return f"Příliš mnoho chybných pokusů. Zkus to znovu za {max(1, round(wait / 60))} min."
        if not limiter.gate():
            return "Příliš mnoho chybných pokusů v síti. Zkus to za chvíli znovu."
        try:
            if verify_password(password, db.get_setting("password_hash") or ""):
                return None                 # úspěch počítadlo nenuluje (nejde ho tím obejít)
            limiter.failed(client)
        finally:
            limiter.done()
        return "Nesprávné heslo."

    @app.post("/logout")
    def logout(request: Request):
        sessions.drop(request.session.get("sid"))
        request.session.clear()
        return RedirectResponse("/login", status_code=303)

    from types import SimpleNamespace
    from . import api, connection_routes, hub_api, pages, settings_routes, wifimap_routes
    # Cesty jsou rozdělené do modulů podle stránek; sdílejí jen tento stav.
    ctx = SimpleNamespace(svc=svc, db=db, render=render, check_password=check_password,
                          sessions=sessions, trial=trial)
    for module in (pages, settings_routes, connection_routes, wifimap_routes, api, hub_api):
        module.register(app, ctx)
    return app
