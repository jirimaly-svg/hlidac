"""Stránky: přehled, souhrny, trendy, síť, zařízení, domény, upozornění, stav systému."""
from __future__ import annotations

import json
import time
from datetime import datetime

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from .. import home, queries, store, sysinfo, traffic, wifi
from ..categorize import CATEGORIES, PRIVACY_CATEGORIES
from . import kontext, rejstrik
from .app import DEVICE_TYPES


def register(app: FastAPI, ctx) -> None:
    """Zaregistruje cesty do aplikace; ctx nese sdílený stav z create_app."""
    svc = ctx.svc
    db = ctx.db
    render = ctx.render

    @app.get("/", response_class=HTMLResponse)
    def home_page(request: Request):
        with db.session() as conn:
            h = home.build(conn, svc)
        # zablokováno za 24 h jen z mezipaměti (stejné číslo jako na stránce Blokování); stránka se
        # obnovuje po 60 s, proto žádný vlastní COUNT. Jen když je blokování zapnuté.
        b = getattr(svc, "blocker", None)
        blokovano = kontext.pro(svc).blokovano_24h() if b is not None and b.enabled else None
        return render(request, "home.html", h=h, unknown_devices=h["unknown_devices"], blokovano=blokovano)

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
    def device_page(request: Request, device_id: int, hours: int = 24, msg: str | None = None):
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
        return render(request, "device.html", a=act, d=act["device"], hours=hours, bypass=bypass, msg=msg,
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

    @app.post("/devices/{device_id}/wake")
    def device_wake(device_id: int):
        """Wake-on-LAN: magický paket na MAC zařízení (do internetu nic nejde)."""
        from urllib.parse import quote
        from .. import netutil, wol
        with db.session() as conn:
            d = conn.execute("SELECT mac, random_mac, is_self FROM devices WHERE id=?", (device_id,)).fetchone()
        if not d or not d["mac"] or d["is_self"]:
            msg = "Tohle zařízení probudit nejde (chybí MAC adresa)"
        else:
            try:
                wol.wake(d["mac"], netutil.local_ip())
                msg = ("Probouzecí paket odeslán – počítač by se měl do minuty zapnout. Když ne, zkontroluj "
                       "probouzení v BIOSu a v systému (README → Wake-on-LAN) a že je připojený kabelem.")
            except (ValueError, OSError) as exc:
                msg = f"Probuzení se nepovedlo: {exc}"
        return RedirectResponse(f"/devices/{device_id}?msg={quote(msg)}", status_code=303)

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
                      category=category, sort=sort, total=total, funkce=rejstrik.hledej(q))

    @app.get("/kde", response_class=HTMLResponse)
    def where_page(request: Request, q: str = ""):
        # Rejstřík „Kde co najdu“: jen názvy a odkazy, žádné hodnoty
        kotvy = {s: "-".join(rejstrik._norm(s).replace(",", " ").split()) for s in rejstrik.SKUPINY}
        return render(request, "kde.html", q=q, nalezeno=rejstrik.hledej(q, limit=20) if q.strip() else [],
                      skupiny=rejstrik.podle_skupin(), kotvy=kotvy,
                      skupiny_toc=[(kotvy[s], s) for s in rejstrik.SKUPINY])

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
        if getattr(svc, "blocker", None):
            svc.blocker.reload(db)          # ruční kategorie = výjimka nebo blokování
        return RedirectResponse(request.headers.get("referer") or "/domains", status_code=303)

    @app.get("/zmeny", response_class=HTMLResponse)
    def changes_page(request: Request):
        from .. import __version__, changelog
        return render(request, "zmeny.html", entries=changelog(), current=__version__)

    @app.get("/stav", response_class=HTMLResponse)
    def system_status(request: Request, msg: str | None = None):
        k = kontext.pro(svc)
        # zablokováno za 24 h: stejné číslo jako na Blokování a Přehledu (jedna funkce, mezipaměť 5 min)
        # 1.24.0: nahoře oddíl Stav Hlídače z Nastavení (verze, DNS, sken sítě), zálohy jen jedním řádkem
        from .. import health
        return render(request, "stav.html", info=sysinfo.collect(svc), db_stats=k.db_stats(),
                      blocked_24h=k.blokovano_24h(), cfg=svc.cfg, rec=svc.recorder, disc=svc.discovery,
                      zalohy=k.zalohy(), vypadky=health.power_outages(svc.db), msg=msg)

    @app.get("/overit", response_class=HTMLResponse)
    def verify_page(request: Request):
        # Kontrola po aktualizaci (stejné kontroly jako `python -m hlidac overit`); jen čte
        from .. import overeni
        results = overeni.run_checks(svc.cfg, svc)
        return render(request, "overit.html", results=results, summary=overeni.summary(results),
                      failed=overeni.exit_code(results) != 0)

    @app.get("/alerts", response_class=HTMLResponse)
    def alerts_page(request: Request, all: int = 0):
        with db.session() as conn:
            rows = queries.alerts(conn, only_unread=not all, limit=500)
        for r in rows:
            r["detail_obj"] = json.loads(r["detail"]) if r.get("detail") else {}
        return render(request, "alerts.html", alerts=rows, show_all=bool(all))

    @app.post("/alerts/{alert_id}/ack")
    def alert_ack(request: Request, alert_id: int, feedback: str = Form("")):
        from .. import archiv
        with db.session() as conn:
            row = conn.execute("SELECT type, feedback FROM alerts WHERE id=?", (alert_id,)).fetchone()
            fb = feedback if feedback in ("useful", "noise") else None
            conn.execute("UPDATE alerts SET acknowledged=1, feedback=COALESCE(?, feedback) WHERE id=?", (fb, alert_id))
            if row and fb and not row[1]:            # počítá se první reakce, ne opakované klikání
                archiv.count_feedback(conn, row[0], fb)
        return RedirectResponse(request.headers.get("referer") or "/alerts", status_code=303)

    @app.post("/alerts/ack-all")
    def alert_ack_all():
        with db.session() as conn:
            conn.execute("UPDATE alerts SET acknowledged=1 WHERE acknowledged=0")
        return RedirectResponse("/alerts", status_code=303)
