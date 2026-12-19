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

    def back(msg: str = "", band: str = "wifi") -> RedirectResponse:
        q = []
        if wifimap.band_of(band) != wifimap.DEFAULT_BAND:
            q.append(f"vrstva={wifimap.band_of(band)}")
        if msg:
            q.append(f"msg={quote(msg)}")
        return RedirectResponse("/mapa-wifi" + ("?" + "&".join(q) if q else ""), status_code=303)

    @app.get("/mapa-wifi", response_class=HTMLResponse)
    def wifimap_page(request: Request, msg: str | None = None, vrstva: str = "wifi"):
        with db.session() as conn:
            data = wifimap.page_data(conn, home, vrstva)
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
                      from_weather=bool(loc and not g))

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
        if not err:
            wifimap.forget_geo(db)          # souřadnice platí jen pro snímek z ČÚZK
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
                    rssi: str = Form(""), meter: str = Form(""), note: str = Form(""), band: str = Form("wifi"),
                    coords: str = Form("")):
        band = wifimap.band_of(band)
        if coords.strip():                       # poloha z GPS (z telefonu) místo klepnutí do obrázku
            g = wifimap.geo(db)
            c = wifimap.parse_coords(coords)
            if not g:
                return back("GPS jde použít jen u leteckého snímku z ČÚZK – u vlastního obrázku klepni do mapy.", band)
            if not c:
                return back("Souřadnice zadej ve tvaru 49.37123, 15.39876 (v Mapy.cz pravé tlačítko → Co je zde?).", band)
            xy = wifimap.gps_to_xy(g, c[0], c[1])
            if not xy:
                return back("Tyhle souřadnice leží mimo stažený snímek. Zkontroluj je, nebo stáhni větší výřez.", band)
            x, y = f"{xy[0]:.4f}", f"{xy[1]:.4f}"
        lo, hi = wifimap.BANDS[band]["min"], wifimap.BANDS[band]["max"]
        src = "manual"
        with db.session() as conn:
            if source == "meter":
                try:
                    mid = int(meter)
                except ValueError:
                    return back("Vyber měřidlo.", band)
                val, name = wifimap.meter_value(conn, mid, band=band)
                if val is None:
                    return back(name, band)
                src = f"meter:{name}"
            else:
                try:
                    val = float(rssi.replace(",", ".").replace("dBm", "").strip())
                except ValueError:
                    return back("Zadej sílu signálu v dBm, třeba −67." if band == "wifi"
                                else "Zadej sílu signálu v dBm, třeba −105.", band)
                if val > 0:
                    val = -val                     # „67“ místo „−67“: na mobilu se mínus píše špatně
            pid = wifimap.add_point(conn, x, y, val, source=src, note=note, band=band)
        if pid is None:
            return back(f"Bod se neuložil: klepni do obrázku a zadej sílu signálu mezi −{-lo} a −{-hi} dBm.", band)
        r = wifimap.rate(val, band)
        return back(f"Uloženo: {val:.0f} dBm – {r['label']} ({r['works']}).", band)

    @app.post("/mapa-wifi/bod/{point_id}/smazat")
    def wifimap_delete(point_id: int, band: str = Form("wifi")):
        with db.session() as conn:
            wifimap.delete_point(conn, point_id)
        return back("Bod smazán.", band)

    @app.post("/mapa-wifi/vymazat")
    def wifimap_clear(confirm: str = Form(""), band: str = Form("wifi")):
        if confirm != "ano":
            return back("Pro smazání všech bodů zaškrtni potvrzení.", band)
        with db.session() as conn:
            wifimap.clear(conn, band)
        return back("Všechny body vrstvy smazány.", band)

    @app.get("/api/mapa-wifi/meridla")
    def wifimap_meters(vrstva: str = "wifi"):
        """Pro stránku na mobilu: poslední hodnota z měřidel (obnovuje se každých pár sekund)."""
        with db.session() as conn:
            return JSONResponse({"meters": wifimap.meters(conn, band=vrstva), "max_age": wifimap.METER_MAX_AGE})
