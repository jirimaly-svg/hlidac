"""Mapa pokrytí Wi-Fi na pozemku (wifimap.py)."""
from __future__ import annotations

from urllib.parse import quote

from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from .. import wifimap


def register(app: FastAPI, ctx) -> None:
    db = ctx.db
    render = ctx.render
    home = ctx.svc.cfg.home

    def back(msg: str = "") -> RedirectResponse:
        return RedirectResponse("/mapa-wifi" + (f"?msg={quote(msg)}" if msg else ""), status_code=303)

    @app.get("/mapa-wifi", response_class=HTMLResponse)
    def wifimap_page(request: Request, msg: str | None = None):
        with db.session() as conn:
            data = wifimap.page_data(conn, home)
        try:
            import json
            probe = json.loads(db.get_setting("wifi_signal_probe") or "{}")
        except ValueError:
            probe = {}
        from .. import weather
        g = wifimap.geo(db)
        loc = weather.location(db)
        default_coords = (f"{g['lat']:.6f}, {g['lon']:.6f}" if g else
                          f"{loc['lat']:.5f}, {loc['lon']:.5f}" if loc else "")
        return render(request, "mapa_wifi.html", m=data, msg=msg, probe=probe, geo=g,
                      meter_max_age=wifimap.METER_MAX_AGE, ortho_sizes=wifimap.ORTHO_SIZES,
                      default_coords=default_coords, default_side=(g or {}).get("side_m", 250),
                      from_weather=bool(loc and not g), attribution=wifimap.ORTHO_ATTRIBUTION)

    @app.get("/mapa-wifi/obrazek")
    def wifimap_image():
        img = wifimap.image(home)
        if not img:
            return Response(status_code=404)
        return Response(img[0], media_type=img[1], headers={"Cache-Control": "private, max-age=86400"})

    @app.post("/mapa-wifi/obrazek")
    async def wifimap_upload(file: UploadFile = File(...)):
        data = await file.read(wifimap.IMAGE_MAX_BYTES + 1)
        err = wifimap.save_image(home, data)
        return back(err or "Obrázek pozemku uložen. Klepni do něj tam, kde stojíš, a ulož sílu signálu.")

    @app.post("/mapa-wifi/ortofoto")
    def wifimap_ortho(coords: str = Form(""), side: int = Form(250)):
        c = wifimap.parse_coords(coords)
        if not c:
            return back("Zadej souřadnice ve tvaru 49.37123, 15.39876 (v Mapy.cz pravé tlačítko → Co je zde?, "
                        "v Google Mapách podržet prst na místě).")
        err = wifimap.save_ortho(db, home, c[0], c[1], side)
        return back(err or "Letecký snímek z ČÚZK uložen. Zkontroluj, že je na něm celý pozemek, a pak začni měřit.")

    @app.post("/mapa-wifi/bod")
    def wifimap_add(x: str = Form(""), y: str = Form(""), source: str = Form("manual"),
                    rssi: str = Form(""), meter: str = Form(""), note: str = Form("")):
        src = "manual"
        with db.session() as conn:
            if source == "meter":
                try:
                    mid = int(meter)
                except ValueError:
                    return back("Vyber měřidlo.")
                val, name = wifimap.meter_value(conn, mid)
                if val is None:
                    return back(name)
                src = f"meter:{name}"
            else:
                try:
                    val = float(rssi.replace(",", ".").replace("dBm", "").strip())
                except ValueError:
                    return back("Zadej sílu signálu v dBm, třeba −67.")
                if val > 0:
                    val = -val                     # „67“ místo „−67“: na mobilu se mínus píše špatně
            pid = wifimap.add_point(conn, x, y, val, source=src, note=note)
        if pid is None:
            return back("Bod se neuložil: klepni do obrázku a zadej sílu signálu mezi −100 a −20 dBm.")
        r = wifimap.rate(val)
        return back(f"Uloženo: {val:.0f} dBm – {r['label']} ({r['works']}).")

    @app.post("/mapa-wifi/bod/{point_id}/smazat")
    def wifimap_delete(point_id: int):
        with db.session() as conn:
            wifimap.delete_point(conn, point_id)
        return back("Bod smazán.")

    @app.post("/mapa-wifi/vymazat")
    def wifimap_clear(confirm: str = Form("")):
        if confirm != "ano":
            return back("Pro smazání všech bodů zaškrtni potvrzení.")
        with db.session() as conn:
            wifimap.clear(conn)
        return back("Všechny body smazány.")

    @app.get("/api/mapa-wifi/meridla")
    def wifimap_meters():
        """Pro stránku na mobilu: poslední hodnota z měřidel (obnovuje se každých pár sekund)."""
        with db.session() as conn:
            return JSONResponse({"meters": wifimap.meters(conn), "max_age": wifimap.METER_MAX_AGE})
