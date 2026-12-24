"""Připojení (LTE), počasí, meteostanice a vlastní čidla."""
from __future__ import annotations

import json
import logging
import threading
import time
from datetime import datetime
from urllib.parse import quote

from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from .. import cause, fwcheck, health, lte, outbound, queries, routercheck, sms, traffic, weather, weather_deep, weather_path
from .app import verify_password
from .presun import z_stranky, zpet

log = logging.getLogger(__name__)

# „Pustit mě do routeru“ se vrací na stránku, ze které tlačítko přišlo. Jen pevné hodnoty,
# žádná volná adresa (nešlo by z toho udělat přesměrování jinam); cokoli jiného = /connection.
ROUTER_BREAK_BACK = {"router": "/router", "connection": "/connection"}


def router_adresa(url: str) -> str:
    """Jen jméno nebo IP routeru pro zobrazení – bez schématu, cesty a hlavně bez případného
    „uživatel:heslo@“ v adrese (lte.router_host by z takové adresy vrátil uživatele)."""
    from urllib.parse import urlsplit
    try:
        return urlsplit(url if "://" in url else "http://" + url).hostname or ""
    except ValueError:
        return ""


def _bez_hesla(st: lte.LteSettings) -> lte.LteSettings:
    """Nastavení měření pro šablonu: místo hesla jen „je / není uložené“. Skutečné heslo
    se do šablony vůbec nedostane, takže ho žádná stránka nemůže omylem vypsat."""
    from dataclasses import replace
    return replace(st, password="uloženo" if st.password else "")


def register(app: FastAPI, ctx) -> None:
    """Zaregistruje cesty do aplikace; ctx nese sdílený stav z create_app."""
    svc = ctx.svc
    db = ctx.db
    render = ctx.render

    # ------------------------------------------------------------ připojení (LTE)
    @app.get("/porovnani", response_class=HTMLResponse)
    def compare_page(request: Request, msg: str | None = None):
        """Zůstat na LTE, nebo Starlink – vyhodnocení z vlastních měření."""
        from .. import porovnani

        def num(key):
            try:
                v = float(db.get_setting(key) or "")
                return v if v >= 0 else None
            except ValueError:
                return None
        with db.session() as conn:
            c = porovnani.compare(conn, num(porovnani.SET_LTE_PRICE), num(porovnani.SET_SL_PRICE))
        return render(request, "porovnani.html", c=c, msg=msg)

    @app.post("/porovnani")
    def compare_save(lte_price: str = Form(""), sl_price: str = Form("")):
        from .. import porovnani
        for key, val in ((porovnani.SET_LTE_PRICE, lte_price), (porovnani.SET_SL_PRICE, sl_price)):
            try:
                v = float(val.replace(",", ".").replace("Kč", "").strip()) if val.strip() else None
            except ValueError:
                v = None
            db.set_setting(key, "" if v is None or not 0 <= v <= 100000 else f"{v:g}")
        return RedirectResponse("/porovnani?msg=" + quote("Ceny uloženy"), status_code=303)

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
                causes=cause.analyze(conn, hours),
                heat=queries.lte_heatmap(conn),
            )
        with db.session() as conn:
            ctx["wx"] = weather.lte_effect(conn)
        ctx["wx_status"] = weather.status(db)
        ctx["wx_verdicts"] = weather.VERDICTS
        ctx["warn_on"] = weather.warnings_enabled(db)
        st = lte.load_settings(db)
        return render(request, "connection.html", st=_bez_hesla(st), mon=svc.lte, msg=msg,
                      presunuto=z_stranky("/connection"), **ctx)

    def _json_setting(key: str) -> dict:
        try:
            return json.loads(db.get_setting(key) or "{}")
        except ValueError:
            return {}

    @app.get("/router", response_class=HTMLResponse)
    def router_page(request: Request, msg: str | None = None):
        """Router (od 1.22.0): přístup do správy routeru, nastavení měření s přihlášením k routeru
        (formulář vcelku, POST /connection/settings beze změny), SMS, buňka LTE, síla Wi-Fi u zařízení
        a zabezpečení routeru (dřív v Nastavení). Jen data z databáze a stavu – router se tu nečte."""
        st = lte.load_settings(db)
        week = 24 * 7
        with db.session() as conn:
            sms_inbox = sms.inbox(conn, 20)
            cells = queries.lte_cells(conn, week) if st.password else []
            rsrp_jumps = queries.lte_rsrp_jumps(conn, week) if st.password else []
            # poslední měření se signálem z routeru; jen za 7 dní (index na ts), ať se neprochází celá tabulka
            row = conn.execute("SELECT ts FROM lte_measurements WHERE ts>=? AND rsrp IS NOT NULL "
                               "ORDER BY ts DESC LIMIT 1", (int(datetime.now().timestamp()) - week * 3600,)).fetchone()
        rc = routercheck.load(db)
        findings = routercheck.evaluate(rc) if rc else []
        return render(request, "router.html", st=_bez_hesla(st), mon=svc.lte, msg=msg,
                      sms_inbox=sms_inbox, cells=cells, rsrp_jumps=rsrp_jumps,
                      cell_probe=_json_setting("lte_cell_probe"), wifi_probe=_json_setting("wifi_signal_probe"),
                      last_read=row[0] if row else None,
                      rcfg=rc, findings=findings, lte_on=st.enabled,
                      sec_ok=sum(1 for f in findings if f["level"] == "ok"),
                      sec_check=sum(1 for f in findings if f["level"] != "ok"),
                      fw_on=fwcheck.enabled(db), fws=fwcheck.load_state(db),
                      router_model=svc.lte.router_model or db.get_setting("router_model") or "",
                      router_adresa=router_adresa(st.router_url))

    @app.post("/connection/settings")
    def connection_settings(enabled: str = Form(""), router_url: str = Form("http://192.168.1.1"),
                            password: str = Form(""), clear_password: str = Form(""),
                            interval: int = Form(60), speedtest_minutes: int = Form(180),
                            speedtest_mb: int = Form(10)):
        if password and verify_password(password, db.get_setting("password_hash") or ""):
            # správce hesel umí do pole doplnit heslo do Hlídače – to by pak odcházelo routeru.
            # Nic se neuloží (žádný polovičatý stav), hláška bez zadané hodnoty.
            return zpet("/connection", "nastaveni", "Nic se neuložilo: heslo k routeru je stejné jako heslo do Hlídače "
                                                    "– zvol jiné")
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
        msg = "Nastavení uloženo"
        db.set_setting("lte_router_url", new_url)
        if clear_password:
            db.set_setting("lte_router_password", "")
        elif password:
            db.set_setting("lte_router_password", password)
        elif _where(new_url) != _where(old_url) and db.get_setting("lte_router_password"):
            # Uložené heslo k routeru se na novou adresu neposílá (posudek S3): kdo zná heslo
            # do GUI, nesmí si ho takhle nechat poslat na svůj server. Heslo zadej znovu.
            db.set_setting("lte_router_password", "")
            msg = "Adresa routeru změněna – zadej znovu heslo k routeru"
        db.set_setting("lte_interval", str(max(30, min(interval, 3600))))
        db.set_setting("lte_speedtest_minutes", str(max(0, min(speedtest_minutes, 1440))))
        db.set_setting("lte_speedtest_mb", str(max(1, min(speedtest_mb, 100))))
        svc.lte.reload(resume_auth=True)  # uložení nastavení obnoví i čtení pozastavené kvůli heslu
        return zpet("/connection", "nastaveni", msg)     # od 1.22.0 na stránce Router; hláška bez zadaných hodnot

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
            ctx["tv"] = weather.tv_effect(conn)
        with db.session() as conn:
            ctx["cell"] = weather_path.current_cell(conn)
        ctx["fmodel"] = forecast.load_model(db)
        ctx["astro"] = None
        wx_status = weather.status(db)           # jednou: poloha pro Slunce a Měsíc i pro šablonu
        loc = wx_status["location"]
        if loc:
            try:
                from .. import astro
                ctx["astro"] = astro.today(loc["lat"], loc["lon"])
            except Exception:
                log.exception("Výpočet slunce a Měsíce selhal")
        ctx["eco"] = ecowitt.status(db)
        ctx["eco"]["running"] = bool(getattr(svc, "ecowitt", None) and svc.ecowitt.running)
        from .. import netutil
        ctx["my_ip"] = netutil.local_ip()
        ctx["my_net"] = ".".join(ctx["my_ip"].split(".")[:3]) + ".0/24" if ctx["my_ip"] else "192.168.1.0/24"
        ctx["wpath"] = weather_path.path_status(db)
        ctx["deep"] = weather_deep.deep_cached(db, force=bool(request.query_params.get("prepocitat")))
        ctx["deep_verdicts"] = weather_deep.DEEP_VERDICTS
        from .. import garden
        ctx["garden_on"], ctx["garden_crops"] = garden.page_settings(db)
        try:
            now_ts = time.time()
            ctx["garden"] = garden.evaluate(db, now_ts, fresh=garden.is_fresh(
                wx_status["enabled"], wx_status["fetched"], now_ts), calendar=ctx["garden_crops"])
        except Exception:
            log.exception("Vyhodnocení zahrady selhalo")
            ctx["garden"] = None
        ctx["garden_log"] = garden.log_list(db)
        ctx["garden_kinds"] = garden.KIND_LABELS
        return render(request, "pocasi.html", days=days, msg=msg, now=weather.current(db),
                      wx_status=wx_status, wx_verdicts=weather.VERDICTS, tv_verdicts=weather.TV_VERDICTS,
                      warn_on=weather.warnings_enabled(db), **ctx)

    @app.post("/pocasi/zahrada")
    def weather_garden(enabled: str = Form("")):
        """Zapnutí upozornění na zahradu a včelín."""
        from urllib.parse import quote
        db.set_setting("garden_enabled", "1" if enabled else "0")
        msg = "Upozornění na zahradu a včelín zapnuto." if enabled else "Upozornění na zahradu a včelín vypnuto."
        return RedirectResponse("/pocasi?msg=" + quote(msg) + "#zahrada", status_code=303)

    @app.post("/pocasi/plodina")
    def weather_garden_crop(crop: str = Form(""), action: str = Form("save"), earliest: str = Form(""),
                            latest: str = Form(""), soil: str = Form(""), night: str = Form("")):
        """Vlastní sezóna a prahy plodiny, nebo návrat k výchozím."""
        from .. import garden
        try:
            if action == "reset":
                msg = f"{garden.reset_crop(db, crop)['name']}: platí výchozí hodnoty."
            else:
                msg = f"{garden.save_crop(db, crop, earliest, latest, soil, night)['name']}: uloženo."
        except ValueError as exc:
            msg = f"Neuloženo – {exc}."
        return RedirectResponse("/pocasi?msg=" + quote(msg) + "#zahrada", status_code=303)

    @app.post("/pocasi/denik")
    def weather_garden_log(kind: str = Form(""), subject: str = Form(""), note: str = Form("")):
        """Nový záznam do deníku zahrady a včelína (jen přidání)."""
        from urllib.parse import quote
        from .. import garden
        try:
            garden.log_add(db, kind, subject, note)
            msg = "Záznam přidán do deníku."
        except ValueError:
            msg = "Neznámý druh záznamu."
        return RedirectResponse("/pocasi?msg=" + quote(msg) + "#zahrada", status_code=303)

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
    def sensors_page(request: Request, msg: str | None = None, graf: int = 24):
        from .. import netutil, sensors
        st = sensors.status(db)
        st["running"] = bool(getattr(svc, "sensors", None) and svc.sensors.running)
        rows = sensors.listing(db)
        charts, notes = {}, {}
        graf = graf if graf in (24, 48, 168) else 24   # výchozí 24 h; 7 dní byl dřívější výchozí stav, víc ne (Pi)
        with db.session() as conn:
            for r in rows:
                if r["status"] == "ok":
                    notes[r["id"]] = sensors.notes(conn, r["id"])
                    charts[r["id"]] = sensors.chart_series(conn, r["id"], r["values"], graf)
        my_ip = netutil.local_ip()
        my_net = ".".join(my_ip.split(".")[:3]) + ".0/24" if my_ip else "192.168.1.0/24"
        return render(request, "cidla.html", msg=msg, st=st, rows=rows, charts=charts, notes=notes,
                      outages=health.outage_spans(db),
                      graf=graf, quick_notes=sensors.QUICK_NOTES, my_ip=my_ip, my_net=my_net, metrics=sensors.METRICS)

    @app.get("/cidla/{sensor_id}/export.csv")
    def sensors_export(sensor_id: int, hours: int = 24 * 7):
        from .. import sensors
        with db.session() as conn:
            if not conn.execute("SELECT 1 FROM sensors WHERE id=? AND status='ok'", (sensor_id,)).fetchone():
                return Response("Čidlo neexistuje.", status_code=404, media_type="text/plain; charset=utf-8")
            text = sensors.export_csv(conn, sensor_id, hours)
        return Response("\ufeff" + text, media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="cidlo-{sensor_id}.csv"',
                                 "Cache-Control": "no-store"})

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
            weather_path.clear_tower(db)
            msg = "Poloha vysílače smazána"
        else:
            try:
                lat, lon = weather_path.parse_coords(coords)
                tw = weather_path.set_tower(db, lat, lon, name)
            except ValueError as exc:
                msg = str(exc)
            else:
                msg = f"Vysílač uložen: {tw['km']:.1f} km směrem {tw['dir']}".replace(".", ",")
                if weather.enabled(db):
                    threading.Thread(target=weather_path.fetch_path, args=(db,), name="weather-path", daemon=True).start()
                    msg += " – stahuji srážky na trase, obnov stránku za chvíli"
        return RedirectResponse("/pocasi?msg=" + quote(msg) + "#mapa", status_code=303)

    @app.get("/api/weather/deep")
    def api_weather_deep():
        """Hlubší rozbor: zpoždění po dešti, námraza, sezóna, přepínání buněk (cache 1 h)."""
        return weather_deep.deep_cached(db)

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
        return zpet("/connection", "nastaveni", "Měřím – obnov stránku za chvíli")   # tlačítko je ve formuláři měření

    @app.post("/connection/router-break")
    def connection_router_break(action: str = Form("start"), back: str = Form("")):
        """„Pustit mě do routeru“: router pustí do správy jen jedno přihlášení, Hlídač se proto
        na pár minut nepřihlašuje. „Číst router hned“ přestávku ukončí."""
        if action == "end":
            svc.lte.router_break_end()
            msg = "Hlídač zase čte router"
        else:
            svc.lte.router_break()
            until = datetime.fromtimestamp(svc.lte.router_break_until).strftime("%H:%M")
            msg = (f"Hlídač se do {until} k routeru nepřihlásí – za pár vteřin se do jeho správy dostaneš. "
                   "Až budeš hotový, z routeru se odhlas.")
        path = ROUTER_BREAK_BACK.get(back, "/connection")
        return RedirectResponse(f"{path}?msg={quote(msg)}", status_code=303)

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
