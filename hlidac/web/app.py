"""Webové GUI a JSON API (FastAPI)."""
from __future__ import annotations

import logging
import re

import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import quote, urlsplit

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware

from .. import __version__, backup, cause, fwcheck, home, version_label, lte, notify, outbound, queries, routercheck, sms, store, traffic, weather, wifi
from ..categorize import CATEGORIES, PRIVACY_CATEGORIES
from ..lists import recategorize_all, update_source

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
log = logging.getLogger(__name__)
LOGIN_WINDOW = 15 * 60          # okno pro počítání neúspěšných pokusů (s)
LOGIN_MAX_PER_CLIENT = 5        # pokusů z jedné adresy v okně
LOGIN_MAX_TOTAL = 20            # pokusů celkem v okně (ochrana proti zkoušení z více adres)
FIELD_LABELS = {
    "interval": "interval měření", "outage_min": "délka výpadku", "speedtest_minutes": "test rychlosti",
    "speedtest_mb": "velikost testu", "data_limit_gb": "datový limit", "hours": "období",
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
    """Omezení hádání hesla: po 5 chybách z jedné adresy (nebo 20 celkem) za 15 minut
    se přihlášení na chvíli zablokuje."""

    def __init__(self):
        self._fails: list[tuple[float, str]] = []
        self._lock = threading.Lock()

    def _recent(self) -> list[tuple[float, str]]:
        cut = time.time() - LOGIN_WINDOW
        self._fails = [f for f in self._fails if f[0] > cut]
        return self._fails

    def wait_seconds(self, client: str) -> int:
        with self._lock:
            fails = self._recent()
            mine = [t for t, c in fails if c == client]
            blocking = mine if len(mine) >= LOGIN_MAX_PER_CLIENT else (
                [t for t, _ in fails] if len(fails) >= LOGIN_MAX_TOTAL else [])
            if not blocking:
                return 0
            return max(1, int(blocking[-1] + LOGIN_WINDOW - time.time()))

    def failed(self, client: str) -> None:
        with self._lock:
            self._recent().append((time.time(), client))

    def reset(self, client: str) -> None:
        with self._lock:
            self._fails = [f for f in self._recent() if f[1] != client]


def client_addr(request: Request) -> str:
    return request.client.host if request.client else "?"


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
    app = FastAPI(title="Hlídač", version=__version__, docs_url="/api/docs", redoc_url=None)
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
    app.mount("/static", StaticFiles(directory=str(WEB_DIR / "static")), name="static")

    list_job = {"running": False, "message": None}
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
        if not path.startswith(PUBLIC_PATHS):
            if not db.get_setting("password_hash"):
                return RedirectResponse("/setup", status_code=303)
            if not sessions.valid(request.session.get("sid")):
                request.session.clear()
                if path.startswith("/api/"):
                    return JSONResponse({"detail": "Nepřihlášen"}, status_code=401)
                return RedirectResponse("/login", status_code=303)
        return await call_next(request)

    # Přidáno až po auth_guard => SessionMiddleware je vnější vrstva a session je k dispozici
    # Zkušební verze má vlastní cookie, aby se na localhostu nepřepisovala s plnou instalací
    app.add_middleware(SessionMiddleware, secret_key=secret, same_site="strict",
                       max_age=SESSION_DAYS * 86400, session_cookie="hlidac_zkusebni" if trial else "hlidac_session")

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
        stored = db.get_setting("password_hash")
        if stored and verify_password(password, stored):
            limiter.reset(client)
            request.session.clear()
            request.session["sid"] = sessions.create()
            return RedirectResponse("/", status_code=303)
        limiter.failed(client)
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
        if verify_password(password, db.get_setting("password_hash") or ""):
            return None                     # úspěch počítadlo nenuluje (nejde ho tím obejít)
        limiter.failed(client)
        return "Nesprávné heslo."

    @app.post("/logout")
    def logout(request: Request):
        sessions.drop(request.session.get("sid"))
        request.session.clear()
        return RedirectResponse("/login", status_code=303)

    # ------------------------------------------------------------ stránky
    @app.get("/", response_class=HTMLResponse)
    def home_page(request: Request):
        with db.session() as conn:
            h = home.build(conn, svc)
        return render(request, "home.html", h=h, unknown_devices=h["unknown_devices"])

    @app.get("/souhrny", response_class=HTMLResponse)
    def weekly_page(request: Request, weeks: int = 8):
        from .. import summary
        weeks = max(1, min(weeks, 52))
        with db.session() as conn:
            items = [summary.week(conn, *summary.week_bounds(weeks_back=i)) for i in range(0, weeks)]
        for w in items:
            w["text"] = summary.text(w)
        return render(request, "souhrny.html", weeks=items)

    @app.get("/trendy", response_class=HTMLResponse)
    def trends_page(request: Request, days: int = 90):
        days = max(7, min(days, 730))
        since = int(time.time()) - days * 86400
        with db.session() as conn:
            dns = queries.history_daily(conn, days)
            lte_days = [dict(r) for r in conn.execute(
                "SELECT date(ts, 'unixepoch', 'localtime') AS day, ROUND(AVG(latency_ms)) AS latency, "
                "SUM(verdict='VÝPADEK') AS outages, COUNT(*) AS n FROM lte_measurements WHERE ts>=? "
                "GROUP BY day ORDER BY day", (since,))]
            data = traffic.daily(conn, min(days, 366))
        cats = sorted({r["category"] for r in dns})
        days_list = sorted({r["day"] for r in dns} | {r["day"] for r in lte_days})
        by = {(r["day"], r["category"]): r["queries"] for r in dns}
        chart = {
            "days": days_list,
            "dns": {c: [by.get((d, c), 0) for d in days_list] for c in cats},
            "latency": [next((r["latency"] for r in lte_days if r["day"] == d), None) for d in days_list],
            "data_days": [r["date"] for r in data],
            "data": [round(r["household"] / 1e9, 2) for r in data],
        }
        return render(request, "trendy.html", chart=chart, days=days, empty=not days_list)

    @app.get("/sit", response_class=HTMLResponse)
    def dashboard(request: Request, hours: int = 24):
        hours = max(1, min(hours, 24 * 30))
        with db.session() as conn:
            ctx = dict(
                hours=hours,
                s=queries.summary(conn, hours),
                devices=queries.top_devices(conn, hours, 15),
                domains=queries.top_domains(conn, hours, limit=15),
                privacy_domains=queries.top_domains(conn, hours, category="privacy", limit=10),
                new_domains=queries.new_domains(conn, hours, limit=15),
                alerts=queries.alerts(conn, only_unread=True, limit=8),
                categories=queries.category_breakdown(conn, hours),
            )
        return render(request, "dashboard.html", **ctx)

    @app.get("/devices", response_class=HTMLResponse)
    def devices_page(request: Request):
        with db.session() as conn:
            rows = conn.execute(
                "SELECT v.*, (SELECT COUNT(*) FROM dns_queries q WHERE q.device_id=v.id AND q.ts>=?) AS q24, "
                "rc.conn AS rc_conn, rc.online AS rc_online, rc.since AS rc_since, rc.last_seen AS rc_last "
                "FROM devices v LEFT JOIN router_clients rc ON rc.device_id = v.id "
                "ORDER BY v.is_self DESC, v.known ASC, COALESCE(rc.online, 0) DESC, v.last_seen DESC",
                (int(datetime.now().timestamp()) - 86400,),
            ).fetchall()
            online = wifi.current(conn)
            events = wifi.events(conn, 40)
            has_router = conn.execute("SELECT COUNT(*) FROM router_clients").fetchone()[0] > 0
            bypass = queries.dns_bypass(conn)
        devices = [dict(r) | {"bypass": bypass.get(r["id"])} for r in rows]
        return render(request, "devices.html", devices=devices, online=online,
                      events=events, has_router=has_router,
                      unknown=len({d["id"] for d in devices if not d["known"] and not d["is_self"]}),
                      shown_at=int(time.time()))

    @app.get("/devices/{device_id}", response_class=HTMLResponse)
    def device_page(request: Request, device_id: int, hours: int = 24):
        hours = max(1, min(hours, 24 * 30))
        with db.session() as conn:
            act = queries.device_activity(conn, device_id, hours)
            if not act:
                raise HTTPException(404, "Zařízení nenalezeno")
            ips = conn.execute("SELECT * FROM device_ips WHERE device_id=? ORDER BY last_seen DESC",
                               (device_id,)).fetchall()
            recent = queries.recent_queries(conn, device_id, 100)
            rc = conn.execute("SELECT * FROM router_clients WHERE device_id=? ORDER BY last_seen DESC LIMIT 1",
                              (device_id,)).fetchone()
            wev = wifi.events(conn, 30, device_id=device_id)
            usage = traffic.device_usage(conn, device_id)
            has_usage = conn.execute("SELECT 1 FROM device_traffic WHERE device_id=? LIMIT 1",
                                     (device_id,)).fetchone() is not None
            bypass = queries.dns_bypass(conn).get(device_id)
        return render(request, "device.html", a=act, d=act["device"], hours=hours, bypass=bypass,
                      ips=[dict(r) for r in ips], recent=recent, rc=dict(rc) if rc else None, wifi_events=wev,
                      usage=usage if has_usage else None)

    @app.post("/devices/{device_id}")
    def device_update(device_id: int, name: str = Form(""), type: str = Form("other"), notes: str = Form("")):
        if type not in DEVICE_TYPES:
            type = "other"
        with db.session() as conn:
            conn.execute("UPDATE devices SET name=?, type=?, notes=? WHERE id=?",
                         (name.strip() or None, type, notes.strip() or None, device_id))
            if name.strip():
                store.mark_known(conn, device_id)   # pojmenované = tvoje
        return RedirectResponse(f"/devices/{device_id}", status_code=303)

    @app.post("/devices/{device_id}/known")
    def device_known(device_id: int, known: str = Form("1"), next: str = Form("")):
        with db.session() as conn:
            if known == "1":
                store.mark_known(conn, device_id)
            else:
                conn.execute("UPDATE devices SET known=0 WHERE id=? AND is_self=0", (device_id,))
        # zpět jen na hlavní stránku (pevná hodnota, žádné přesměrování kamkoli podle formuláře)
        return RedirectResponse("/" if next == "/" else f"/devices/{device_id}", status_code=303)

    @app.post("/known-devices")
    def devices_known_all(shown_at: int = Form(0)):
        # jen zařízení, která byla na stránce vidět - ne to, co se připojilo mezitím
        with db.session() as conn:
            for (dev_id,) in conn.execute("SELECT id FROM devices WHERE known=0 AND first_seen<=?",
                                          (shown_at,)).fetchall():
                store.mark_known(conn, dev_id)
        return RedirectResponse("/devices", status_code=303)

    @app.post("/devices/{device_id}/delete")
    def device_delete(device_id: int):
        with db.session() as conn:
            conn.execute("DELETE FROM devices WHERE id=? AND is_self=0", (device_id,))
        return RedirectResponse("/devices", status_code=303)

    @app.get("/domains", response_class=HTMLResponse)
    def domains_page(request: Request, q: str = "", category: str = "", sort: str = "last"):
        where, params = [], []
        if q:
            where.append("d.name LIKE ?")
            params.append(f"%{q.strip().lower()}%")
        if category == "privacy":
            where.append("d.category IN ('" + "','".join(PRIVACY_CATEGORIES) + "')")
        elif category in CATEGORIES:
            where.append("d.category=?")
            params.append(category)
        order = {"last": "d.last_seen DESC", "first": "d.first_seen DESC", "count": "queries DESC",
                 "name": "d.name"}.get(sort, "d.last_seen DESC")
        w = ("WHERE " + " AND ".join(where)) if where else ""
        with db.session() as conn:
            rows = conn.execute(
                "SELECT d.*, COALESCE(SUM(dd.queries),0) AS queries, COUNT(dd.device_id) AS devices "
                f"FROM domains d LEFT JOIN device_domains dd ON dd.domain_id=d.id {w} "
                f"GROUP BY d.id ORDER BY {order} LIMIT 300", params,
            ).fetchall()
            total = conn.execute("SELECT COUNT(*) FROM domains").fetchone()[0]
        return render(request, "domains.html", domains=[dict(r) for r in rows], q=q,
                      category=category, sort=sort, total=total)

    @app.post("/domains/{domain_id}/category")
    def domain_set_category(request: Request, domain_id: int, category: str = Form(...)):
        with db.session() as conn:
            if category == "auto":
                name = conn.execute("SELECT name FROM domains WHERE id=?", (domain_id,)).fetchone()
                if name:
                    m = svc.categorizer.categorize(name[0])
                    conn.execute("UPDATE domains SET category=?, category_source=? WHERE id=?",
                                 (m.category, m.source, domain_id))
            elif category in CATEGORIES:
                conn.execute("UPDATE domains SET category=?, category_source='manual' WHERE id=?",
                             (category, domain_id))
        return RedirectResponse(request.headers.get("referer") or "/domains", status_code=303)

    @app.get("/alerts", response_class=HTMLResponse)
    def alerts_page(request: Request, all: int = 0):
        with db.session() as conn:
            rows = queries.alerts(conn, only_unread=not all, limit=500)
        for r in rows:
            r["detail_obj"] = json.loads(r["detail"]) if r.get("detail") else {}
        return render(request, "alerts.html", alerts=rows, show_all=bool(all))

    @app.post("/alerts/{alert_id}/ack")
    def alert_ack(request: Request, alert_id: int):
        with db.session() as conn:
            conn.execute("UPDATE alerts SET acknowledged=1 WHERE id=?", (alert_id,))
        return RedirectResponse(request.headers.get("referer") or "/alerts", status_code=303)

    @app.post("/alerts/ack-all")
    def alert_ack_all():
        with db.session() as conn:
            conn.execute("UPDATE alerts SET acknowledged=1 WHERE acknowledged=0")
        return RedirectResponse("/alerts", status_code=303)

    @app.get("/settings", response_class=HTMLResponse)
    def settings_page(request: Request, msg: str | None = None):
        with db.session() as conn:
            sources = [dict(r) for r in conn.execute("SELECT * FROM list_sources ORDER BY id")]
            db_stats = {
                "queries": conn.execute("SELECT COUNT(*) FROM dns_queries").fetchone()[0],
                "domains": conn.execute("SELECT COUNT(*) FROM domains").fetchone()[0],
            }
        size_mb = round(Path(db.path).stat().st_size / 1e6, 1) if Path(db.path).exists() else 0
        return render(request, "settings.html", sources=sources, cfg=svc.cfg, msg=msg,
                      job=list_job, disc=svc.discovery, rec=svc.recorder, db_stats=db_stats,
                      size_mb=size_mb, ns=notify.load_settings(db), notifier=svc.notifier,
                      health_url=db.get_setting("health_ping_url") or "", health=getattr(svc, "health", None),
                      upd=_update_ctx(),
                      rcfg=(rc := routercheck.load(db)), findings=routercheck.evaluate(rc) if rc else [],
                      fw_on=fwcheck.enabled(db), fws=fwcheck.load_state(db),
                      lte_on=lte.load_settings(db).enabled,
                      backups=backup.list_backups(svc.cfg.home),
                      bak_last=int(db.get_setting("backup_last") or 0),
                      bak_error=db.get_setting("backup_error") or "",
                      restore_pending=backup.has_pending(svc.cfg.home),
                      restored=getattr(svc, "restored", False),
                      under_systemd=running_as_service(), oui=_oui_info())

    def _oui_info() -> dict:
        from .. import oui
        return oui.info()

    # ------------------------------------------------------------ aktualizace
    def _update_ctx() -> dict:
        from .. import update
        try:
            latest = json.loads(db.get_setting("update_latest") or "null")
        except ValueError:
            latest = None
        return {
            "has_token": bool(db.get_setting("update_github_token")),
            "latest": latest, "latest_date": update.fmt_date(latest["date"]) if latest else "",
            "newer": update.is_newer(latest) if latest else None,
            "error": db.get_setting("update_error") or "",
            "checked": int(float(db.get_setting("update_checked") or 0)),
            "can_update": update.can_update(svc.cfg.home), "pending": update.pending(svc.cfg.home),
            "state": update.last_state(), "commit": update.current_commit(),
            "previous": update.previous_release(), "branch": (latest or {}).get("branch", update.BRANCH),
        }

    def _upd(msg: str):
        return RedirectResponse("/settings?msg=" + quote(msg) + "#update", status_code=303)

    def _check_now() -> str:
        from .. import update
        db.set_setting("update_checked", str(int(time.time())))
        try:
            latest = update.check_latest(db.get_setting("update_github_token") or "")
        except RuntimeError as exc:
            db.set_setting("update_error", str(exc))
            return f"Kontrola selhala: {exc}"
        db.set_setting("update_error", "")
        db.set_setting("update_latest", json.dumps(latest))
        newer = update.is_newer(latest)
        if newer is None:
            return f"Na GitHubu je verze z {update.fmt_date(latest['date'])} ({latest['sha']}); tahle kopie verzi nezná"
        return (f"Je k dispozici nová verze z {update.fmt_date(latest['date'])}: {latest['message']}" if newer
                else "Máš nejnovější verzi")

    @app.post("/settings/update/token")
    def update_token(token: str = Form(""), clear: str = Form("")):
        from .. import update
        if clear:
            db.set_setting("update_github_token", "")
            return _upd("Token smazán")
        token = token.strip()
        if not update.valid_token(token):
            return _upd("Tohle nevypadá jako token GitHubu (github_pat_… nebo ghp_…)")
        db.set_setting("update_github_token", token)
        return _upd("Token uložen. " + _check_now())

    @app.post("/settings/update/check")
    def update_check():
        return _upd(_check_now())

    @app.post("/settings/update/run")
    def update_run():
        from .. import update
        if trial or not update.can_update(svc.cfg.home):
            return _upd("Aktualizace z webu jde jen v instalaci na Linuxu")
        if not db.get_setting("update_github_token"):
            return _upd("Nejdřív vlož token GitHubu")
        update.request_update(svc.cfg.home)
        return _upd("Aktualizace spuštěna – Hlídač se za chvíli na pár desítek sekund vypne. "
                    "Stránka se sama obnoví.")

    @app.post("/settings/update/rollback")
    def update_rollback():
        from .. import update
        if trial or not update.can_update(svc.cfg.home):
            return _upd("Návrat na předchozí verzi jde jen v instalaci na Linuxu")
        st = update.last_state() or {}
        if update.pending(svc.cfg.home) or st.get("state") == "running":
            return _upd("Právě běží aktualizace nebo návrat – počkej, až doběhne")
        if not update.previous_release():
            return _upd("Starší verze není k dispozici")
        update.request_rollback(svc.cfg.home)
        return _upd("Návrat na předchozí verzi spuštěn – Hlídač se za chvíli na pár sekund vypne. "
                    "Stránka se sama obnoví.")

    # ------------------------------------------------------------ zálohy
    def _bak(msg: str):
        return RedirectResponse("/settings?msg=" + quote(msg) + "#backup", status_code=303)

    @app.post("/settings/backup/now")
    def backup_now():
        path = svc.backup_if_due(force=True)
        if not path:
            return _bak("Záloha se nepodařila: " + (db.get_setting("backup_error") or "neznámá chyba"))
        return _bak(f"Záloha vytvořena: {path.name}")

    @app.post("/settings/backup/download")
    def backup_download(request: Request, name: str = Form(...), password: str = Form("")):
        # Záloha obsahuje i heslo k routeru a tokeny (posudek S3): stažení chce heslo do GUI
        # znovu, i když je uživatel přihlášený (otevřený prohlížeč, sdílený počítač).
        err = check_password(request, password)
        if err:
            return _bak(f"Záloha se nestáhla: {err} Pro stažení zálohy zadej heslo do Hlídače.")
        path = backup.backup_path(svc.cfg.home, name)
        if not path:
            raise HTTPException(404, "Záloha nenalezena")
        return FileResponse(path, media_type="application/gzip", filename=name)

    @app.post("/settings/backup/restore")
    def backup_restore(request: Request, file: UploadFile = File(...), gui_password: str = Form("")):
        # Obnova nahradí všechno včetně hesla do Hlídače a kanálu upozornění - bez hesla by si
        # kdokoli s přihlášenou relací nahrál vlastní databázi a Hlídač převzal.
        err = check_password(request, gui_password)
        if err:
            return _bak(f"Obnova nepřipravena: {err} Obnova ze zálohy chce heslo do Hlídače.")
        err = backup.stage_restore(file.file, svc.cfg.home)
        if err:
            return _bak(f"Obnova nepřipravena: {err}")
        if running_as_service():                # služba systemd: po ukončení ji systemd spustí znovu
            def _restart():
                time.sleep(1.5)
                try:
                    svc.stop()
                finally:
                    os._exit(75)                # nenulový kód -> Restart=on-failure
            threading.Thread(target=_restart, daemon=True).start()
            return _bak("Záloha nahrána. Hlídač se teď restartuje a obnoví ji – za 10–20 s obnov stránku "
                        "a přihlas se heslem, které platilo v době zálohy.")
        return _bak("Záloha nahrána. Obnova proběhne při příštím spuštění: ukonči Hlídač (ikona vedle hodin → "
                    "Ukončit) a spusť ho znovu. Pak se přihlas heslem, které platilo v době zálohy.")

    @app.post("/settings/backup/cancel-restore")
    def backup_cancel_restore():
        backup.cancel_pending(svc.cfg.home)
        return _bak("Čekající obnova zrušena")

    @app.post("/settings/router-check")
    def router_check_now():
        svc.lte.check_config_now()
        return RedirectResponse("/settings?msg=Kontrola+routeru+proběhne+při+nejbližším+měření+(do+minuty)#router",
                                status_code=303)

    @app.post("/settings/router-firmware")
    def router_firmware(enabled: str = Form(""), action: str = Form("save")):
        if action == "check" and fwcheck.enabled(db):
            threading.Thread(target=fwcheck.check, args=(db,), name="fwcheck", daemon=True).start()
            msg = "Kontrola firmwaru běží – obnov stránku za pár vteřin"
        else:
            db.set_setting("fwcheck_enabled", "1" if enabled else "0")
            if enabled:
                db.set_setting("fwcheck_checked", "0")   # první kontrola při nejbližší údržbě
            msg = "Kontrola nového firmwaru zapnuta" if enabled else "Kontrola nového firmwaru vypnuta"
        return RedirectResponse("/settings?msg=" + quote(msg) + "#router", status_code=303)

    def _back(msg: str):
        from urllib.parse import quote
        return RedirectResponse("/settings?msg=" + quote(msg) + "#notify", status_code=303)

    @app.post("/settings/notify")
    def notify_settings(request: Request, channel: str = Form(""), ntfy_url: str = Form(""), ntfy_token: str = Form(""),
                        tg_token: str = Form(""), tg_chat: str = Form(""), detail: str = Form("full"),
                        new_device: str = Form(""), malware: str = Form(""), domains: str = Form(""),
                        router: str = Form(""), sms_fwd: str = Form(""), health: str = Form(""),
                        health_url: str = Form(""), weekly: str = Form(""), upload: str = Form(""),
                        activity: str = Form(""), daily: str = Form(""), daily_hour: int = Form(20),
                        info_digest: str = Form(""), sensors: str = Form(""),
                        outage_min: int = Form(3), data_daily_mb: int = Form(0),
                        gui_password: str = Form("")):
        old = notify.load_settings(db)
        channel = channel if channel in ("ntfy", "telegram") else ""
        # Kam upozornění chodí (a zapnutí přeposílání SMS s ověřovacími kódy) mění jen ten, kdo
        # zná heslo: jinak by si kdokoli s otevřeným přihlášeným Hlídačem přesměroval zprávy k sobě.
        tg_token = tg_token.strip()
        if tg_token and (not TG_TOKEN_RE.fullmatch(tg_token)
                         or verify_password(tg_token, db.get_setting("password_hash") or "")):
            # správce hesel umí do pole tokenu vyplnit heslo do Hlídače - to by pak odcházelo
            # v adrese na api.telegram.org
            return _back("Nic se neuložilo: token bota nemá správný tvar (číslo:znaky od @BotFather).")
        old_health = db.get_setting("health_ping_url") or ""
        sensitive = (channel != old.channel
                     or health_url.strip() != old_health
                     or (ntfy_url.strip() and ntfy_url.strip() != old.ntfy_url)
                     or (tg_chat.strip() and tg_chat.strip() != old.tg_chat)
                     or bool(ntfy_token.strip()) or bool(tg_token.strip())
                     or (bool(sms_fwd) and not old.sms))
        if sensitive:
            err = check_password(request, gui_password)
            if err:
                return _back(f"Nic se neuložilo: {err} Změna kanálu, adresy upozornění nebo zapnutí "
                             "přeposílání SMS chce heslo do Hlídače.")
        if channel == "ntfy" and not (ntfy_url.strip() or old.ntfy_url):
            ntfy_url = notify.new_ntfy_url()
        sets = {
            "notify_channel": channel,
            "notify_ntfy_url": ntfy_url.strip() or old.ntfy_url,
            "notify_tg_chat": tg_chat.strip() or old.tg_chat,
            "notify_detail": "short" if detail == "short" else "full",
            "notify_new_device": "1" if new_device else "0",
            "notify_malware": "1" if malware else "0",
            "notify_domains": "1" if domains else "0",
            "notify_router": "1" if router else "0",
            "notify_sms": "1" if sms_fwd else "0",
            "notify_health": "1" if health else "0",
            "notify_weekly": "1" if weekly else "0",
            "notify_upload": "1" if upload else "0",
            "notify_activity": "1" if activity else "0",
            "notify_daily": "1" if daily else "0",
            "notify_daily_hour": str(max(0, min(daily_hour, 23))),
            "notify_info_digest": "1" if info_digest else "0",
            "notify_sensors": "1" if sensors else "0",
            "notify_outage_min": str(max(0, min(outage_min, 1440))),
            "notify_data_daily_mb": str(max(0, min(data_daily_mb, 1_000_000))),
        }
        from ..health import valid_ping_url
        if not health_url.strip() or valid_ping_url(health_url):
            sets["health_ping_url"] = health_url.strip()
        if ntfy_token.strip():
            sets["notify_ntfy_token"] = ntfy_token.strip()
        if tg_token.strip():
            sets["notify_tg_token"] = tg_token.strip()
        for k, v in sets.items():
            db.set_setting(k, v)
        if channel and not old.channel:
            svc.notifier.mark_current()   # starší upozornění už neposílat
        if daily and not old.daily and datetime.now().hour >= max(0, min(daily_hour, 23)):
            # zapnuto po nastavené hodině: dnešní souhrn už nechodí zpětně, první přijde zítra
            from ..summary import DAILY_SENT_KEY
            db.set_setting(DAILY_SENT_KEY, datetime.now().strftime("%Y-%m-%d"))
        return _back("Nastavení upozornění uloženo")

    @app.post("/settings/notify/test")
    def notify_test():
        st = notify.load_settings(db)
        if not st.ready:
            return _back("Nejdřív vyber a vyplň kanál upozornění")
        try:
            notify.send(st, "Hlídač: zkušební upozornění", "Upozornění do mobilu fungují.", "info")
        except Exception as exc:
            return _back(f"Zkušební upozornění se nepodařilo odeslat: {notify.describe_error(exc, st.channel)}")
        return _back("Zkušební upozornění odesláno – zkontroluj mobil")

    @app.post("/settings/notify/telegram-chat")
    def notify_tg_chat(request: Request, tg_token: str = Form(""), gui_password: str = Form("")):
        if tg_token.strip() and not TG_TOKEN_RE.fullmatch(tg_token.strip()):
            return _back("Token bota nemá správný tvar (číslo:znaky od @BotFather).")
        # chat ID = poslední, kdo botovi napsal - bez hesla by si ho mohl „najít“ kdokoli
        err = check_password(request, gui_password)
        if err:
            return _back(f"Chat se nehledal: {err} Hledání chatu chce heslo do Hlídače.")
        token = tg_token.strip() or notify.load_settings(db).tg_token
        if not token:
            return _back("Vlož nejdřív token bota")
        try:
            chat = notify.telegram_chat_id(token)
        except Exception as exc:
            return _back(f"Chat se nepodařilo načíst: {notify.describe_error(exc, 'telegram')}")
        if not chat:
            return _back("Chat nenalezen – pošli svému botovi v Telegramu libovolnou zprávu a zkus to znovu")
        db.set_setting("notify_tg_token", token)
        db.set_setting("notify_tg_chat", chat)
        return _back(f"Chat nalezen ({chat})")

    @app.post("/settings/notify/show-topic", response_class=HTMLResponse)
    def notify_show_topic(request: Request, gui_password: str = Form("")):
        # celé téma = kdo ho zná, dostává všechna upozornění (i SMS) - proto jen s heslem
        err = check_password(request, gui_password)
        if err:
            return _back(f"Téma se nezobrazilo: {err}")
        url = db.get_setting("notify_ntfy_url") or ""
        from html import escape
        return HTMLResponse("<!doctype html><meta charset='utf-8'><title>Téma ntfy · Hlídač</title>"
                            "<link rel='stylesheet' href='/static/app.css'><main style='max-width:640px;margin:40px auto'>"
                            "<h1>Téma ntfy</h1><p>V aplikaci ntfy se přihlas k odběru tohoto tématu:</p>"
                            f"<p class='mono' style='font-size:16px;word-break:break-all'>{escape(url) or '–'}</p>"
                            "<p class='small muted'>Kdo téma zná, dostává všechna upozornění Hlídače. Nikomu ho neposílej."
                            "</p><p><a class='btn' href='/settings#notify'>Zpět do nastavení</a></p></main>",
                            headers={"Cache-Control": "no-store"})

    @app.post("/settings/notify/new-topic")
    def notify_new_topic(request: Request, gui_password: str = Form("")):
        err = check_password(request, gui_password)
        if err:
            return _back(f"Téma se nezměnilo: {err} Nové téma ntfy chce heslo do Hlídače.")
        db.set_setting("notify_ntfy_url", notify.new_ntfy_url())
        return _back("Vytvořeno nové téma ntfy – v aplikaci ntfy se přihlas k novému")

    list_lock = threading.Lock()   # jen jedna aktualizace / přepnutí seznamů najednou

    def _run_list_update(source_id: int):
        errors = []
        try:
            with db.session() as conn:
                ids = ([source_id] if source_id else
                       [r[0] for r in conn.execute("SELECT id FROM list_sources WHERE enabled=1")])
            for sid in ids:
                _, err = update_source(db, sid)
                if err:
                    errors.append(err)
            with db.session() as conn:
                n = svc.categorizer.load_lists(conn)
            changed = recategorize_all(db, svc.categorizer)
            list_job["message"] = (f"Hotovo: {n} domén v seznamech, překategorizováno {changed}."
                                   + (f" Chyby: {len(errors)}" if errors else ""))
        except Exception:
            log.exception("Aktualizace seznamů selhala")
            list_job["message"] = "Aktualizace seznamů selhala – podrobnosti v hlidac.log."
        finally:
            list_job["running"] = False
            list_lock.release()

    def _run_list_toggle():
        try:
            with db.session() as conn:
                svc.categorizer.load_lists(conn)
            changed = recategorize_all(db, svc.categorizer)
            list_job["message"] = f"Hotovo: překategorizováno {changed} domén."
        except Exception:
            log.exception("Přepočet kategorií selhal")
            list_job["message"] = "Přepočet kategorií selhal – podrobnosti v hlidac.log."
        finally:
            list_job["running"] = False
            list_lock.release()

    def _start_list_job(target, args, message) -> bool:
        """Spustí úlohu se seznamy na pozadí, jen když žádná jiná neběží. Zámek uvolňuje
        úloha sama; když se vlákno nepodaří spustit, uvolní se hned (jinak by zůstal navždy)."""
        if not list_lock.acquire(blocking=False):
            return False
        try:
            list_job["running"] = True
            list_job["message"] = message
            threading.Thread(target=target, args=args, daemon=True).start()
        except BaseException:
            list_job["running"] = False
            list_lock.release()
            raise
        return True

    def _lists_busy():
        from urllib.parse import quote
        return RedirectResponse("/settings?msg=" + quote("Právě běží aktualizace nebo přepočet seznamů, "
                                                         "zkus to za chvíli.") + "#lists", status_code=303)

    @app.post("/settings/lists/update")
    def lists_update(source_id: int = Form(0)):
        if not _start_list_job(_run_list_update, (source_id,), "Stahuji seznamy…"):
            return _lists_busy()
        return RedirectResponse("/settings", status_code=303)

    def _run_oui_update():
        from .. import oui
        try:
            list_job["message"] = oui.update(db)
        except Exception as exc:
            log.warning("Aktualizace databáze výrobců selhala: %s", exc)
            list_job["message"] = "Databázi výrobců se nepodařilo stáhnout – podrobnosti v hlidac.log."
        finally:
            list_job["running"] = False
            list_lock.release()

    @app.post("/settings/oui/update")
    def oui_update():
        if not _start_list_job(_run_oui_update, (), "Stahuji databázi výrobců…"):
            return _lists_busy()
        return RedirectResponse("/settings", status_code=303)   # nahoru: tam je zpráva o průběhu

    @app.post("/settings/lists/{source_id}/toggle")
    def lists_toggle(source_id: int):
        # nejdřív zámek, pak změna: přepnutí během jiné úlohy by se jinak tiše ztratilo
        # (GUI by ukazovalo seznam vypnutý, ale kategorie by se podle něj dál počítaly)
        if not list_lock.acquire(blocking=False):
            return _lists_busy()
        try:
            with db.session() as conn:
                conn.execute("UPDATE list_sources SET enabled=1-enabled WHERE id=?", (source_id,))
            list_job["running"] = True
            list_job["message"] = "Přepočítávám kategorie…"
            threading.Thread(target=_run_list_toggle, daemon=True).start()
        except BaseException:
            list_job["running"] = False
            list_lock.release()
            raise
        return RedirectResponse("/settings", status_code=303)

    @app.post("/settings/scan")
    def scan_now():
        svc.discovery.scan_now()
        return RedirectResponse("/settings?msg=Sken+sítě+spuštěn", status_code=303)

    @app.post("/settings/password")
    def change_password(request: Request, old: str = Form(...), new: str = Form(...)):
        from urllib.parse import quote
        if len(new) < 8:
            return RedirectResponse("/settings?msg=Heslo+nezměněno+(nové+je+kratší+než+8+znaků)", status_code=303)
        err = check_password(request, old)
        if err:
            return RedirectResponse("/settings?msg=" + quote(f"Heslo nezměněno: {err}"), status_code=303)
        db.set_setting("password_hash", hash_password(new))
        sessions.drop_others(request.session.get("sid"))  # ostatní zařízení se musí přihlásit znovu
        return RedirectResponse("/settings?msg=Heslo+změněno+(ostatní+zařízení+byla+odhlášena)",
                                status_code=303)

    # ------------------------------------------------------------ připojení (LTE)
    @app.get("/connection", response_class=HTMLResponse)
    def connection_page(request: Request, hours: int = 24, msg: str | None = None):
        hours = max(1, min(hours, 24 * 30))
        with db.session() as conn:
            ctx = dict(
                hours=hours,
                s=queries.lte_summary(conn, hours),
                outages=queries.lte_outages(conn, hours, limit=20),
                recent=queries.lte_recent(conn, 30),
                u=traffic.summary(conn),
                u_devices=traffic.by_device(conn, int(datetime.now().timestamp()) - 7 * 86400, 15),
                u_now=traffic.now_by_device(conn)[:6],
                u_down=outbound.download_field(conn),
                sms_inbox=sms.inbox(conn, 20),
                causes=cause.analyze(conn, hours),
                cells=queries.lte_cells(conn, max(hours, 24 * 7)),
                rsrp_jumps=queries.lte_rsrp_jumps(conn, max(hours, 24 * 7)),
            )
        with db.session() as conn:
            ctx["wx"] = weather.lte_effect(conn)
        ctx["wx_status"] = weather.status(db)
        ctx["wx_verdicts"] = weather.VERDICTS
        ctx["warn_on"] = weather.warnings_enabled(db)
        st = lte.load_settings(db)
        try:
            ctx["cell_probe"] = json.loads(db.get_setting("lte_cell_probe") or "{}")
        except ValueError:
            ctx["cell_probe"] = {}
        return render(request, "connection.html", st=st, mon=svc.lte, msg=msg, **ctx)

    @app.post("/connection/settings")
    def connection_settings(enabled: str = Form(""), router_url: str = Form("http://192.168.1.1"),
                            password: str = Form(""), clear_password: str = Form(""),
                            interval: int = Form(60), speedtest_minutes: int = Form(180),
                            speedtest_mb: int = Form(10)):
        db.set_setting("lte_enabled", "1" if enabled else "0")
        new_url = router_url.strip() or lte.DEFAULTS["lte_router_url"]
        old_url = db.get_setting("lte_router_url") or lte.DEFAULTS["lte_router_url"]

        def _where(u: str):
            """Kam heslo opravdu půjde: (schéma, host, port) - '/' na konci ani velikost písmen nevadí."""
            from urllib.parse import urlsplit
            p = urlsplit(u if "://" in u else "http://" + u)
            try:
                port = p.port
            except ValueError:
                port = -1
            scheme = (p.scheme or "http").lower()
            return scheme, (p.hostname or "").lower(), port or {"http": 80, "https": 443}.get(scheme)
        msg = "Nastavení+uloženo"
        db.set_setting("lte_router_url", new_url)
        if clear_password:
            db.set_setting("lte_router_password", "")
        elif password:
            db.set_setting("lte_router_password", password)
        elif _where(new_url) != _where(old_url) and db.get_setting("lte_router_password"):
            # Uložené heslo k routeru se na novou adresu neposílá (posudek S3): kdo zná heslo
            # do GUI, nesmí si ho takhle nechat poslat na svůj server. Heslo zadej znovu.
            db.set_setting("lte_router_password", "")
            msg = "Adresa+routeru+změněna+–+zadej+znovu+heslo+k+routeru"
        db.set_setting("lte_interval", str(max(30, min(interval, 3600))))
        db.set_setting("lte_speedtest_minutes", str(max(0, min(speedtest_minutes, 1440))))
        db.set_setting("lte_speedtest_mb", str(max(1, min(speedtest_mb, 100))))
        svc.lte.reload(resume_auth=True)  # uložení nastavení obnoví i čtení pozastavené kvůli heslu
        return RedirectResponse(f"/connection?msg={msg}#nastaveni", status_code=303)

    @app.post("/connection/weather")
    def connection_weather(enabled: str = Form(""), place: str = Form(""), warn: str = Form(""),
                           back: str = Form("")):
        """Počasí u měření LTE: obec (najde se přes Open-Meteo) a zapnutí stahování."""
        from urllib.parse import quote
        place = " ".join(place.split())
        loc = weather.location(db)
        msg = ""
        if place and (not loc or place != loc["place"]):
            if not enabled:     # vypnuté = žádné spojení ven, ani hledání obce
                msg = "Obec se hledá přes internet (Open-Meteo) – zaškrtni nejdřív stahování počasí"
            else:
                try:
                    found = weather.geocode(place)
                except RuntimeError as exc:
                    msg = str(exc)
                else:
                    if loc and (found["lat"], found["lon"]) != (loc["lat"], loc["lon"]):
                        with db.session() as conn:      # jiné místo: stará data k němu nepatří
                            conn.execute("DELETE FROM weather WHERE source='open-meteo'")
                        db.set_setting("weather_backfilled", "0")
                    db.set_setting("weather_place", found["place"])
                    db.set_setting("weather_lat", str(found["lat"]))
                    db.set_setting("weather_lon", str(found["lon"]))
                    msg = f"Obec nastavena: {found['place']}"
        db.set_setting("weather_enabled", "1" if enabled else "0")
        db.set_setting("weather_warn", "1" if warn else "0")
        if enabled and weather.location(db):
            db.set_setting("weather_fetched", "0")
            threading.Thread(target=weather.fetch, args=(db,), name="weather", daemon=True).start()
            msg = msg or "Počasí zapnuto – stahuji, obnov stránku za chvíli"
        elif enabled:
            msg = msg or "Zadej obec, pro kterou se má počasí stahovat"
        else:
            msg = msg or "Stahování počasí vypnuto"
        page = "/pocasi" if back == "pocasi" else "/connection"
        return RedirectResponse(page + "?msg=" + quote(msg) + "#pocasi", status_code=303)

    @app.get("/pocasi", response_class=HTMLResponse)
    def weather_page(request: Request, days: int = 7, msg: str | None = None):
        days = days if days in (1, 3, 7, 30, 90) else 7
        from .. import ecowitt, forecast
        with db.session() as conn:
            fc = forecast.correct(weather.forecast_rows(conn), forecast.load_model(db))
            ctx = dict(wx=weather.lte_effect(conn), hist=weather.history(conn, days),
                       fc_days=weather.forecast_days(fc), fc_count=len(fc))
            ctx["outlook"] = forecast.outlook(fc, ctx["wx"])
            ctx["acc"] = forecast.accuracy(conn)
            ctx["ptrend"] = ecowitt.pressure_trend(conn)
        with db.session() as conn:
            ctx["cell"] = weather.current_cell(conn)
        ctx["fmodel"] = forecast.load_model(db)
        ctx["eco"] = ecowitt.status(db)
        ctx["eco"]["running"] = bool(getattr(svc, "ecowitt", None) and svc.ecowitt.running)
        from .. import netutil
        ctx["my_ip"] = netutil.local_ip()
        ctx["my_net"] = ".".join(ctx["my_ip"].split(".")[:3]) + ".0/24" if ctx["my_ip"] else "192.168.1.0/24"
        ctx["wpath"] = weather.path_status(db)
        ctx["deep"] = weather.deep_cached(db, force=bool(request.query_params.get("prepocitat")))
        ctx["deep_verdicts"] = weather.DEEP_VERDICTS
        return render(request, "pocasi.html", days=days, msg=msg, now=weather.current(db),
                      wx_status=weather.status(db), wx_verdicts=weather.VERDICTS,
                      warn_on=weather.warnings_enabled(db), **ctx)

    @app.post("/pocasi/ecowitt")
    def weather_ecowitt(action: str = Form("save"), enabled: str = Form(""), port: str = Form(""),
                        fp: str = Form("")):
        """Vlastní meteostanice Ecowitt: zapnutí příjmu, port, schválení / odebrání stanice."""
        from .. import ecowitt
        if action == "approve":
            msg = "Stanice přijata – data se začnou ukládat s dalším odesláním." if ecowitt.approve(db, fp) \
                else "Mezitím se ozvala jiná stanice (nebo už žádná nečeká) – zkontroluj a zkus znovu."
        elif action == "forget":
            ecowitt.forget(db)
            msg = "Stanice odebrána. Naměřená data zůstala; nová se neukládají, dokud stanici znovu nepřijmeš."
        else:
            try:
                p = int(port or ecowitt.DEFAULT_PORT)
            except ValueError:
                p = 0
            if not 1024 <= p <= 65535 or p in (svc.cfg.web_port, svc.cfg.dns_port):
                return RedirectResponse("/pocasi?msg=" + quote("Port musí být 1024–65535 a jiný než port webu a DNS.")
                                        + "#stanice", status_code=303)
            db.set_setting("ecowitt_port", str(p))
            db.set_setting("ecowitt_enabled", "1" if enabled else "0")
            msg = f"Příjem ze stanice zapnut na portu {p}." if enabled else "Příjem ze stanice vypnut."
        if getattr(svc, "sensors", None):
            svc.sensors.apply()           # kontrola upozornění pro přídavná čidla stanice
        if getattr(svc, "ecowitt", None):
            svc.ecowitt.apply()
            err = db.get_setting("ecowitt_error") or ""
            if err and action == "save" and enabled:
                msg = err
        return RedirectResponse("/pocasi?msg=" + quote(msg) + "#stanice", status_code=303)

    # ------------------------------------------------------------ vlastní čidla (fáze 5a)
    @app.get("/cidla", response_class=HTMLResponse)
    def sensors_page(request: Request, msg: str | None = None):
        from .. import netutil, sensors
        st = sensors.status(db)
        st["running"] = bool(getattr(svc, "sensors", None) and svc.sensors.running)
        rows = sensors.listing(db)
        charts, notes = {}, {}
        with db.session() as conn:
            for r in rows:
                if r["status"] == "ok":
                    notes[r["id"]] = sensors.notes(conn, r["id"])
                    metrics = [m for m in r["values"]
                                    if not (m == "raw" and "weight_kg" in r["values"])]   # kg místo surové hodnoty
                    charts[r["id"]] = {m: sensors.history(conn, r["id"], m, 24 * 7) for m in metrics}
        my_ip = netutil.local_ip()
        my_net = ".".join(my_ip.split(".")[:3]) + ".0/24" if my_ip else "192.168.1.0/24"
        return render(request, "cidla.html", msg=msg, st=st, rows=rows, charts=charts, notes=notes,
                      quick_notes=sensors.QUICK_NOTES, my_ip=my_ip, my_net=my_net, metrics=sensors.METRICS)

    @app.post("/cidla")
    def sensors_action(action: str = Form("save"), enabled: str = Form(""), port: str = Form(""),
                       sensor_id: int = Form(0), name: str = Form(""), limits: str = Form(""),
                       silent_min: int = Form(120), battery_min: str = Form(""), hours: float = Form(0),
                       cal: str = Form(""), known_kg: str = Form(""), note: str = Form(""),
                       note_id: int = Form(0)):
        from .. import ecowitt, sensors
        if action == "approve":
            msg = "Čidlo přijato – data se ukládají od dalšího odeslání." if sensors.approve(db, sensor_id, name) \
                else "Čidlo už nečeká na přijetí."
        elif action == "forget":
            sensors.forget(db, sensor_id)
            msg = "Čidlo i jeho data odebrány."
        elif action == "mute":
            sensors.mute(db, sensor_id, hours)
            msg = f"Upozornění na hodnoty ztlumena na {hours:g} h." if hours else "Ztlumení zrušeno."
        elif action == "update":
            sensors.update(db, sensor_id, name, limits, silent_min, battery_min)
            msg = "Nastavení čidla uloženo."
        elif action == "calibrate":
            msg = sensors.calibrate(db, sensor_id, cal, known_kg)
        elif action == "note":
            msg = "Poznámka uložena." if sensors.add_note(db, sensor_id, note) else "Poznámka je prázdná."
        elif action == "note_delete":
            sensors.delete_note(db, note_id)
            msg = "Poznámka smazána."
        else:
            try:
                p = int(port or sensors.DEFAULT_PORT)
            except ValueError:
                p = 0
            if not 1024 <= p <= 65535 or p in (svc.cfg.web_port, svc.cfg.dns_port) or \
                    (p == ecowitt.port(db) and ecowitt.enabled(db)):
                return RedirectResponse("/cidla?msg=" + quote("Port musí být 1024–65535 a jiný než port webu, DNS "
                                                              "a meteostanice."), status_code=303)
            db.set_setting("sensors_port", str(p))
            db.set_setting("sensors_enabled", "1" if enabled else "0")
            msg = f"Příjem z čidel zapnut na portu {p}." if enabled else "Příjem z čidel vypnut."
            if getattr(svc, "sensors", None):
                svc.sensors.apply()
                err = db.get_setting("sensors_error") or ""
                if err and enabled:
                    msg = err
        return RedirectResponse("/cidla?msg=" + quote(msg), status_code=303)

    @app.post("/pocasi/vysilac")
    def weather_tower(coords: str = Form(""), name: str = Form(""), action: str = Form("save")):
        """Poloha vysílače LTE: klik do mapy (vyplní souřadnice) nebo ruční zadání."""
        from urllib.parse import quote
        if action == "clear":
            weather.clear_tower(db)
            msg = "Poloha vysílače smazána"
        else:
            try:
                lat, lon = weather.parse_coords(coords)
                tw = weather.set_tower(db, lat, lon, name)
            except ValueError as exc:
                msg = str(exc)
            else:
                msg = f"Vysílač uložen: {tw['km']:.1f} km směrem {tw['dir']}".replace(".", ",")
                if weather.enabled(db):
                    threading.Thread(target=weather.fetch_path, args=(db,), name="weather-path", daemon=True).start()
                    msg += " – stahuji srážky na trase, obnov stránku za chvíli"
        return RedirectResponse("/pocasi?msg=" + quote(msg) + "#mapa", status_code=303)

    @app.get("/api/weather/deep")
    def api_weather_deep():
        """Hlubší rozbor: zpoždění po dešti, námraza, sezóna, přepínání buněk (cache 1 h)."""
        return weather.deep_cached(db)

    @app.get("/api/weather/history")
    def api_weather_history(days: int = 7):
        with db.session() as conn:
            return weather.history(conn, max(1, min(days, 365)))

    @app.get("/api/weather/forecast")
    def api_weather_forecast():
        with db.session() as conn:
            rows = weather.forecast_rows(conn)
        return {"hours": rows, "days": weather.forecast_days(rows), "current": weather.current(db)}

    @app.post("/connection/measure")
    def connection_measure():
        svc.lte.reload()
        return RedirectResponse("/connection?msg=Měřím+–+obnov+stránku+za+chvíli", status_code=303)

    @app.post("/connection/import")
    async def connection_import(file: UploadFile = File(...)):
        raw = await file.read()
        try:
            added, skipped = lte.import_csv(db, raw.decode("utf-8", errors="replace"))
            msg = f"Importováno {added} měření" + (f", přeskočeno {skipped} (duplicitní nebo vadné)" if skipped else "")
        except ValueError as exc:
            msg = f"Import selhal: {exc}"
        from urllib.parse import quote
        return RedirectResponse("/connection?hours=720&msg=" + quote(msg), status_code=303)

    @app.get("/api/router/clients")
    def api_router_clients():
        with db.session() as conn:
            return wifi.current(conn)

    @app.get("/api/router/events")
    def api_router_events(limit: int = 100):
        with db.session() as conn:
            return wifi.events(conn, max(1, min(limit, 1000)))

    @app.get("/api/sms")
    def api_sms(limit: int = 50):
        with db.session() as conn:
            return sms.inbox(conn, max(1, min(limit, 500)))

    @app.get("/api/history/daily")
    def api_history_daily(days: int = 90, device_id: int | None = None):
        with db.session() as conn:
            return queries.history_daily(conn, max(1, min(days, 730)), device_id)

    @app.get("/api/history/domains")
    def api_history_domains(days: int = 30, device_id: int | None = None, limit: int = 30):
        with db.session() as conn:
            return queries.history_top_domains(conn, max(1, min(days, 366)), device_id, max(1, min(limit, 500)))

    @app.get("/api/traffic/summary")
    def api_traffic_summary():
        with db.session() as conn:
            return traffic.summary(conn)

    @app.get("/api/traffic/daily")
    def api_traffic_daily(days: int = 30):
        with db.session() as conn:
            return traffic.daily(conn, max(1, min(days, 366)))

    @app.get("/api/traffic/hourly")
    def api_traffic_hourly(hours: int = 48):
        with db.session() as conn:
            return traffic.hourly(conn, max(1, min(hours, 24 * 31)))

    @app.get("/api/traffic/devices")
    def api_traffic_devices(days: int = 7):
        since = int(datetime.now().timestamp()) - max(1, min(days, 366)) * 86400
        with db.session() as conn:
            return {"devices": traffic.by_device(conn, since, 100), "now": traffic.now_by_device(conn)}

    @app.get("/api/lte/summary")
    def api_lte_summary(hours: int = 24):
        with db.session() as conn:
            return queries.lte_summary(conn, max(1, min(hours, 24 * 30)))

    @app.get("/api/lte/series")
    def api_lte_series(hours: int = 24):
        with db.session() as conn:
            return queries.lte_series(conn, max(1, min(hours, 24 * 30)))

    @app.get("/api/lte/causes")
    def api_lte_causes(hours: int = 24):
        """Příčiny problémových měření: plná linka doma / síť operátora / signál / výpadek."""
        with db.session() as conn:
            return cause.analyze(conn, max(1, min(hours, 24 * 30)))

    @app.get("/api/lte/by-hour")
    def api_lte_by_hour(days: int = 30):
        with db.session() as conn:
            return queries.lte_by_hour(conn, max(1, min(days, 365)))

    @app.get("/api/lte/weather")
    def api_lte_weather(days: int = 90):
        """Vliv počasí na LTE: problémová měření a signál za deště, sněžení, větru a mrazu."""
        with db.session() as conn:
            return weather.lte_effect(conn, max(1, min(days, 365)))

    @app.get("/api/lte/outages")
    def api_lte_outages(hours: int = 24 * 30):
        with db.session() as conn:
            return queries.lte_outages(conn, max(1, min(hours, 24 * 365)))

    # ------------------------------------------------------------ JSON API
    @app.get("/api/summary")
    def api_summary(hours: int = 24):
        with db.session() as conn:
            return queries.summary(conn, hours)

    @app.get("/api/timeline")
    def api_timeline(hours: int = 24, device_id: int | None = None):
        with db.session() as conn:
            return queries.timeline(conn, max(1, min(hours, 24 * 30)), device_id)

    @app.get("/api/devices")
    def api_devices():
        with db.session() as conn:
            return [dict(r) for r in conn.execute("SELECT * FROM devices ORDER BY last_seen DESC")]

    @app.get("/api/devices/{device_id}/activity")
    def api_device_activity(device_id: int, hours: int = 24):
        with db.session() as conn:
            act = queries.device_activity(conn, device_id, hours)
        if not act:
            raise HTTPException(404, "Zařízení nenalezeno")
        return act

    @app.get("/api/top-domains")
    def api_top_domains(hours: int = 24, device_id: int | None = None, category: str | None = None,
                        limit: int = 20):
        with db.session() as conn:
            return queries.top_domains(conn, hours, device_id, category, min(limit, 200))

    @app.get("/api/new-domains")
    def api_new_domains(hours: int = 24, device_id: int | None = None):
        with db.session() as conn:
            return queries.new_domains(conn, hours, device_id)

    @app.get("/api/alerts")
    def api_alerts(unread: bool = False, limit: int = 50):
        with db.session() as conn:
            return queries.alerts(conn, only_unread=unread, limit=min(limit, 500))

    @app.get("/api/alerts/latest")
    def api_alerts_latest(after_id: int = 0):
        """Pro upozornění v prohlížeči: nová nepřečtená upozornění od daného ID."""
        with db.session() as conn:
            unread = conn.execute("SELECT COUNT(*) FROM alerts WHERE acknowledged=0").fetchone()[0]
            rows = conn.execute(
                "SELECT id, title, severity FROM alerts WHERE id>? AND acknowledged=0 ORDER BY id DESC LIMIT 5",
                (after_id,),
            ).fetchall()
            max_id = conn.execute("SELECT COALESCE(MAX(id),0) FROM alerts").fetchone()[0]
        return {"unread": unread, "max_id": max_id, "new": [dict(r) for r in rows]}

    @app.get("/api/status")
    def api_status():
        return {
            "version": __version__,
            "dns": {"running": svc.dns.running, "error": svc.dns.error,
                    "port": svc.cfg.dns_port, "upstream": svc.cfg.dns_upstream,
                    "upstream_errors": svc.dns.resolver.errors},
            "recorder": {"processed": svc.recorder.processed, "dropped": svc.recorder.dropped,
                         "queue": svc.recorder.queue.qsize()},
            "discovery": {"subnet": svc.discovery.subnet, "last_scan": svc.discovery.last_scan,
                          "devices": svc.discovery.last_count, "error": svc.discovery.error},
            "lte": {"enabled": lte.load_settings(db).enabled, "router_model": svc.lte.router_model,
                    "last": svc.lte.last, "error": svc.lte.last_error},
        }

    return app
