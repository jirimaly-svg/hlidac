"""JSON API (/api/…) pro grafy, mobil a budoucí AI."""
from __future__ import annotations

from datetime import datetime

from fastapi import FastAPI, HTTPException

from .. import __version__, cause, lte, queries, sms, traffic, weather, wifi


def register(app: FastAPI, ctx) -> None:
    """Zaregistruje cesty do aplikace; ctx nese sdílený stav z create_app."""
    svc = ctx.svc
    db = ctx.db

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
