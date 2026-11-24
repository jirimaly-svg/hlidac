"""Webové GUI a JSON API (FastAPI)."""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import threading
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware

from .. import __version__, queries
from ..categorize import CATEGORIES, PRIVACY_CATEGORIES
from ..lists import recategorize_all, update_source
from .. import lte

WEB_DIR = Path(__file__).parent
DEVICE_TYPES = {
    "tv": "Televize", "phone": "Telefon", "tablet": "Tablet", "laptop": "Notebook",
    "pc": "Počítač", "console": "Herní konzole", "speaker": "Reproduktor / asistent",
    "iot": "Chytrá domácnost", "printer": "Tiskárna", "router": "Síťový prvek", "other": "Jiné",
}
PUBLIC_PATHS = ("/login", "/setup", "/static")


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


def create_app(svc) -> FastAPI:
    """svc: objekt se službami (db, cfg, categorizer, recorder, dns, discovery)."""
    app = FastAPI(title="Hlídač", version=__version__, docs_url="/api/docs", redoc_url=None)
    db = svc.db

    secret = db.get_setting("session_secret")
    if not secret:
        secret = secrets.token_hex(32)
        db.set_setting("session_secret", secret)

    templates = Jinja2Templates(directory=str(WEB_DIR / "templates"))
    templates.env.filters["ts"] = fmt_ts
    templates.env.filters["ago"] = ago
    templates.env.filters["label"] = device_label
    templates.env.globals.update(CATEGORIES=CATEGORIES, DEVICE_TYPES=DEVICE_TYPES,
                                 PRIVACY=PRIVACY_CATEGORIES, version=__version__)
    app.mount("/static", StaticFiles(directory=str(WEB_DIR / "static")), name="static")

    list_job = {"running": False, "message": None}

    @app.middleware("http")
    async def auth_guard(request: Request, call_next):
        path = request.url.path
        if not path.startswith(PUBLIC_PATHS):
            if not db.get_setting("password_hash"):
                return RedirectResponse("/setup", status_code=303)
            if not request.session.get("auth"):
                if path.startswith("/api/"):
                    return JSONResponse({"detail": "Nepřihlášen"}, status_code=401)
                return RedirectResponse("/login", status_code=303)
        return await call_next(request)

    # Přidáno až po auth_guard => SessionMiddleware je vnější vrstva a session je k dispozici
    app.add_middleware(SessionMiddleware, secret_key=secret, same_site="strict",
                       max_age=14 * 86400, session_cookie="hlidac_session")

    def render(request: Request, name: str, **ctx):
        with db.session() as conn:
            unread = conn.execute("SELECT COUNT(*) FROM alerts WHERE acknowledged=0").fetchone()[0]
        ctx.setdefault("unread", unread)
        ctx.setdefault("dns_ok", svc.dns.running)
        ctx.setdefault("dns_error", svc.dns.error)
        return templates.TemplateResponse(request, name, ctx)

    # ------------------------------------------------------------ přihlášení
    @app.get("/setup", response_class=HTMLResponse)
    def setup_page(request: Request):
        if db.get_setting("password_hash"):
            return RedirectResponse("/login", status_code=303)
        return templates.TemplateResponse(request, "setup.html", {"error": None})

    @app.post("/setup")
    def setup_submit(request: Request, password: str = Form(...), password2: str = Form(...)):
        if db.get_setting("password_hash"):
            return RedirectResponse("/login", status_code=303)
        if len(password) < 8 or password != password2:
            return templates.TemplateResponse(
                request, "setup.html",
                {"error": "Heslo musí mít aspoň 8 znaků a obě hesla se musí shodovat."},
                status_code=400)
        db.set_setting("password_hash", hash_password(password))
        request.session["auth"] = True
        return RedirectResponse("/", status_code=303)

    @app.get("/login", response_class=HTMLResponse)
    def login_page(request: Request):
        return templates.TemplateResponse(request, "login.html", {"error": None})

    @app.post("/login")
    def login_submit(request: Request, password: str = Form(...)):
        stored = db.get_setting("password_hash")
        if stored and verify_password(password, stored):
            request.session["auth"] = True
            return RedirectResponse("/", status_code=303)
        return templates.TemplateResponse(request, "login.html", {"error": "Nesprávné heslo."},
                                          status_code=401)

    @app.post("/logout")
    def logout(request: Request):
        request.session.clear()
        return RedirectResponse("/login", status_code=303)

    # ------------------------------------------------------------ stránky
    @app.get("/", response_class=HTMLResponse)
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
                "SELECT v.*, (SELECT COUNT(*) FROM dns_queries q WHERE q.device_id=v.id AND q.ts>=?) AS q24 "
                "FROM devices v ORDER BY v.is_self DESC, v.last_seen DESC",
                (int(datetime.now().timestamp()) - 86400,),
            ).fetchall()
        return render(request, "devices.html", devices=[dict(r) for r in rows])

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
        return render(request, "device.html", a=act, d=act["device"], hours=hours,
                      ips=[dict(r) for r in ips], recent=recent)

    @app.post("/devices/{device_id}")
    def device_update(device_id: int, name: str = Form(""), type: str = Form("other"), notes: str = Form("")):
        if type not in DEVICE_TYPES:
            type = "other"
        with db.session() as conn:
            conn.execute("UPDATE devices SET name=?, type=?, notes=? WHERE id=?",
                         (name.strip() or None, type, notes.strip() or None, device_id))
        return RedirectResponse(f"/devices/{device_id}", status_code=303)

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
                      lte_on=db.get_setting("lte_enabled") == "1",
                      job=list_job, disc=svc.discovery, rec=svc.recorder, db_stats=db_stats,
                      size_mb=size_mb)

    def _run_list_update(ids: list[int]):
        list_job["running"] = True
        list_job["message"] = "Stahuji seznamy…"
        errors = []
        try:
            for sid in ids:
                _, err = update_source(db, sid)
                if err:
                    errors.append(err)
            with db.session() as conn:
                n = svc.categorizer.load_lists(conn)
            changed = recategorize_all(db, svc.categorizer)
            list_job["message"] = (f"Hotovo: {n} domén v seznamech, překategorizováno {changed}."
                                   + (f" Chyby: {len(errors)}" if errors else ""))
        finally:
            list_job["running"] = False

    @app.post("/settings/lists/update")
    def lists_update(source_id: int = Form(0)):
        if not list_job["running"]:
            with db.session() as conn:
                ids = ([source_id] if source_id else
                       [r[0] for r in conn.execute("SELECT id FROM list_sources WHERE enabled=1")])
            threading.Thread(target=_run_list_update, args=(ids,), daemon=True).start()
        return RedirectResponse("/settings", status_code=303)

    @app.post("/settings/lists/{source_id}/toggle")
    def lists_toggle(source_id: int):
        with db.session() as conn:
            conn.execute("UPDATE list_sources SET enabled=1-enabled WHERE id=?", (source_id,))
            svc.categorizer.load_lists(conn)
        recategorize_all(db, svc.categorizer)
        return RedirectResponse("/settings", status_code=303)

    @app.post("/settings/scan")
    def scan_now():
        svc.discovery.scan_now()
        return RedirectResponse("/settings?msg=Sken+sítě+spuštěn", status_code=303)

    @app.post("/settings/password")
    def change_password(request: Request, old: str = Form(...), new: str = Form(...)):
        if not verify_password(old, db.get_setting("password_hash") or "") or len(new) < 8:
            return RedirectResponse("/settings?msg=Heslo+nezměněno+(špatné+staré+nebo+krátké+nové)",
                                    status_code=303)
        db.set_setting("password_hash", hash_password(new))
        return RedirectResponse("/settings?msg=Heslo+změněno", status_code=303)

    # ------------------------------------------------------------ LTE signál
    def _redirect_lte(msg: str | None = None):
        from urllib.parse import quote
        return RedirectResponse("/lte" + (f"?msg={quote(msg)}" if msg else ""), status_code=303)

    @app.get("/lte", response_class=HTMLResponse)
    def lte_page(request: Request, hours: int = 24, msg: str | None = None):
        hours = max(1, min(hours, 24 * 30))
        st = lte.LteSettings.load(db)
        with db.session() as conn:
            ctx = dict(
                hours=hours, st=st, msg=msg, mon=svc.lte,
                client=db.get_setting("lte_client"),
                latest=queries.lte_latest(conn),
                s=queries.lte_summary(conn, hours),
                hourly=queries.lte_hourly(conn, 30),
                places=queries.lte_places(conn),
                known_places=queries.lte_known_places(conn),
                total=conn.execute("SELECT COUNT(*) FROM lte_samples").fetchone()[0],
            )
        return render(request, "lte.html", **ctx)

    @app.post("/lte/settings")
    def lte_settings(enabled: str = Form(""), router_url: str = Form(""), password: str = Form(""),
                     interval: int = Form(60), speed_every: int = Form(30), speed_mb: int = Form(10)):
        db.set_setting("lte_enabled", "1" if enabled else "0")
        url = lte.normalize_url(router_url)
        if url != db.get_setting("lte_router_url"):
            db.set_setting("lte_client", "")   # jiný router -> znovu rozpoznat model
        db.set_setting("lte_router_url", url)
        if password:
            db.set_setting("lte_password", lte.protect(password))
        db.set_setting("lte_interval", str(max(15, min(interval, 3600))))
        db.set_setting("lte_speed_every", str(max(0, min(speed_every, 1440))))
        db.set_setting("lte_speed_mb", str(max(1, min(speed_mb, 100))))
        svc.lte.wake(speedtest=True)
        return _redirect_lte("Nastavení uloženo" + (", měření běží" if enabled else ", měření je vypnuté"))

    @app.post("/lte/place")
    def lte_place(place: str = Form("")):
        place = place.strip()[:60]
        db.set_setting("lte_place", place)
        svc.lte.wake()
        return _redirect_lte(f"Měří se na místě: {place}" if place else "Místo zrušeno, měření je bez označení")

    @app.post("/lte/measure")
    def lte_measure():
        svc.lte.wake(speedtest=True)
        return _redirect_lte("Měřím… výsledek se objeví do minuty")

    @app.post("/lte/import")
    async def lte_import(file: UploadFile = File(...)):
        raw = await file.read()
        try:
            n = lte.import_csv(db, raw.decode("utf-8-sig", errors="replace"))
        except ValueError as e:
            return _redirect_lte(str(e))
        return _redirect_lte(f"Načteno {n} měření ze souboru")

    @app.get("/lte/export.csv")
    def lte_export():
        import csv
        import io
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["time", "place", "rsrp", "rsrq", "snr", "network", "latency_ms", "download_mbps", "error"])
        with db.session() as conn:
            for r in conn.execute("SELECT * FROM lte_samples ORDER BY ts"):
                vals = [r[c] for c in ("place", "rsrp", "rsrq", "snr", "network", "latency_ms",
                                       "download_mbps", "error")]
                w.writerow([datetime.fromtimestamp(r["ts"]).isoformat(timespec="seconds")]
                           + ["" if v is None else v for v in vals])
        return Response(buf.getvalue(), media_type="text/csv",
                        headers={"Content-Disposition": "attachment; filename=hlidac_lte.csv"})

    @app.get("/api/lte/latest")
    def api_lte_latest():
        with db.session() as conn:
            return queries.lte_latest(conn) or {}

    @app.get("/api/lte/series")
    def api_lte_series(hours: int = 24):
        with db.session() as conn:
            return queries.lte_series(conn, max(1, min(hours, 24 * 30)))

    @app.get("/api/lte/hourly")
    def api_lte_hourly(days: int = 30, place: str | None = None):
        with db.session() as conn:
            return queries.lte_hourly(conn, max(1, min(days, 365)), place)

    @app.get("/api/lte/places")
    def api_lte_places():
        with db.session() as conn:
            return queries.lte_places(conn)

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
        }

    return app
