"""Mapa pokrytí Wi-Fi na pozemku (wifimap.py, /mapa-wifi)."""
import io
import time

import pytest
from fastapi.testclient import TestClient

from hlidac import wifimap


def _png(w=40, h=20, exif_gps=False):
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (w, h), (30, 120, 30)).save(buf, "PNG")
    return buf.getvalue()


def _jpeg_with_gps():
    from PIL import Image
    im = Image.new("RGB", (3000, 1500), (200, 200, 200))
    exif = Image.Exif()
    exif[0x8825] = {2: (49.0, 30.0, 0.0), 1: "N"}      # GPSInfo
    buf = io.BytesIO()
    im.save(buf, "JPEG", exif=exif)
    return buf.getvalue()


def test_hodnoceni_a_legenda():
    assert wifimap.rate(-55)["key"] == "vyborny"
    assert wifimap.rate(-60)["key"] == "vyborny"
    assert wifimap.rate(-61)["key"] == "dobry"
    assert wifimap.rate(-70)["key"] == "pouzitelny"
    assert wifimap.rate(-80)["key"] == "slaby"
    assert wifimap.rate(-90)["key"] == "nefunguje" and "opakovač" in wifimap.rate(-90)["works"]
    assert wifimap.rate(None) is None
    lg = wifimap.legend()
    assert lg[0]["range"] == "od -60 dBm" and lg[1]["range"] == "-67 až -61 dBm" and lg[-1]["range"] == "pod -82 dBm"


def test_obrazek_kontrola_zmenseni_a_bez_gps(tmp_path):
    assert "JPEG, PNG" in wifimap.save_image(tmp_path, b"GIF89a....")
    assert "moc velký" in wifimap.save_image(tmp_path, b"\x89PNG\r\n\x1a\n" + b"0" * wifimap.IMAGE_MAX_BYTES)
    assert wifimap.save_image(tmp_path, b"") == "Vyber obrázek."
    assert wifimap.image(tmp_path) is None
    assert wifimap.save_image(tmp_path, _jpeg_with_gps()) == ""
    data, kind = wifimap.image(tmp_path)
    from PIL import Image
    im = Image.open(io.BytesIO(data))
    assert kind == "image/jpeg" and max(im.size) == wifimap.IMAGE_MAX_SIDE
    assert 0x8825 not in im.getexif()                  # poloha z fotky nezůstala
    assert "přečíst" in wifimap.save_image(tmp_path, b"\xff\xd8\xff" + b"nesmysl")


@pytest.fixture()
def svc(tmp_path):
    (tmp_path / "hlidac.toml").write_text('[dns]\nport=53533\n', encoding="utf-8")
    from hlidac.__main__ import Services
    return Services(str(tmp_path))


def test_body_kontrola_a_misto_pro_opakovac(svc):
    with svc.db.session() as conn:
        assert wifimap.add_point(conn, 1.2, 0.5, -60) is None
        assert wifimap.add_point(conn, 0.5, 0.5, -5) is None
        assert wifimap.add_point(conn, "x", 0.5, -60) is None
        r = wifimap.add_point(conn, 0.10, 0.10, -45, note="u routeru")
        far_good = wifimap.add_point(conn, 0.15, 0.10, -63)
        near_good = wifimap.add_point(conn, 0.60, 0.60, -65)
        wifimap.add_point(conn, 0.90, 0.90, -86, note="úly")
        s = wifimap.summary(wifimap.points(conn))
    assert s["total"] == 4 and s["weak"] == 1 and s["need_repeater"]
    assert s["repeater_ids"][0] == near_good and far_good in s["repeater_ids"] and r not in s["repeater_ids"]
    assert s["counts"]["nefunguje"] == 1 and s["counts"]["vyborny"] == 1


def _meter(svc, rssi, age):
    now = int(time.time())
    with svc.db.session() as conn:
        conn.execute("INSERT INTO sensors(key, name, token_hash, status, first_seen, last_seen) "
                     "VALUES('vaha-prijimac', 'Přijímač', 'x', 'ok', ?, ?)", (now, now))
        sid = conn.execute("SELECT id FROM sensors").fetchone()[0]
        conn.execute("INSERT INTO sensor_readings(sensor_id, ts, metric, value) VALUES(?,?,?,?)",
                     (sid, now - age - 100, "wifi_dbm", -40))
        conn.execute("INSERT INTO sensor_readings(sensor_id, ts, metric, value) VALUES(?,?,?,?)",
                     (sid, now - age, "wifi_dbm", rssi))
        conn.execute("INSERT INTO sensor_readings(sensor_id, ts, metric, value) VALUES(?,?,?,?)",
                     (sid, now, "uptime_h", 3))
    return sid


def test_meridlo_jen_cerstva_hodnota(svc):
    sid = _meter(svc, -71, age=10)
    with svc.db.session() as conn:
        m = wifimap.meters(conn)
        assert len(m) == 1 and m[0]["rssi"] == -71 and m[0]["fresh"]
        assert wifimap.meter_value(conn, sid) == (-71, "Přijímač")
        conn.execute("UPDATE sensor_readings SET ts = ts - 600 WHERE metric='wifi_dbm'")
        val, msg = wifimap.meter_value(conn, sid)
        assert val is None and "počkej" in msg
        assert wifimap.meter_value(conn, 999)[0] is None


def client(svc):
    from hlidac.web.app import create_app
    c = TestClient(create_app(svc))
    c.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    return c


def test_stranka_cely_postup(svc):
    from hlidac.web.app import create_app
    assert TestClient(create_app(svc)).get("/mapa-wifi", follow_redirects=False).status_code in (303, 307, 401)
    c = client(svc)
    r = c.get("/mapa-wifi")
    assert r.status_code == 200 and "Obrázek pozemku" in r.text and "Mapa Wi-Fi" in r.text
    assert c.get("/mapa-wifi/obrazek").status_code == 404
    r = c.post("/mapa-wifi/obrazek", files={"file": ("pozemek.png", _png(), "image/png")})
    assert "uložen" in r.text
    img = c.get("/mapa-wifi/obrazek")
    assert img.status_code == 200 and img.headers["content-type"] == "image/jpeg"
    r = c.post("/mapa-wifi/bod", data={"x": "0.5", "y": "0.5", "source": "manual", "rssi": "67",
                                       "note": "<script>alert(1)</script>"})
    assert "Uloženo: -67 dBm" in r.text and "použitelný" in r.text
    assert "<script>alert(1)</script>" not in r.text and "initWifiMap" in r.text
    r = c.post("/mapa-wifi/bod", data={"x": "0.9", "y": "0.9", "source": "manual", "rssi": "-88"})
    assert "opakovač" in r.text
    r = c.post("/mapa-wifi/bod", data={"x": "", "y": "", "source": "manual", "rssi": "-60"})
    assert "neuložil" in r.text
    r = c.post("/mapa-wifi/vymazat", data={})
    assert "zaškrtni" in r.text
    with svc.db.session() as conn:
        pid = wifimap.points(conn)[0]["id"]
    c.post(f"/mapa-wifi/bod/{pid}/smazat")
    with svc.db.session() as conn:
        assert len(wifimap.points(conn)) == 1
    c.post("/mapa-wifi/vymazat", data={"confirm": "ano"})
    with svc.db.session() as conn:
        assert wifimap.points(conn) == []


def test_bod_z_meridla_a_api(svc):
    c = client(svc)
    c.post("/mapa-wifi/obrazek", files={"file": ("pozemek.png", _png(), "image/png")})
    sid = _meter(svc, -58, age=5)
    d = c.get("/api/mapa-wifi/meridla").json()
    assert d["meters"][0]["rssi"] == -58 and d["max_age"] == wifimap.METER_MAX_AGE
    r = c.post("/mapa-wifi/bod", data={"x": "0.2", "y": "0.3", "source": "meter", "meter": str(sid)})
    assert "Uloženo: -58 dBm" in r.text and "výborný" in r.text
    with svc.db.session() as conn:
        assert wifimap.points(conn)[0]["source"] == "meter:Přijímač"


# ---------------------------------------------------------------- letecký snímek z ČÚZK
def test_souradnice_ruzne_zapisy():
    assert wifimap.parse_coords("49.3712, 15.3988") == (49.3712, 15.3988)
    assert wifimap.parse_coords("49.3712322N, 15.3987667E") == (49.3712322, 15.3987667)
    assert wifimap.parse_coords("15.3987667E, 49.3712322N") == (49.3712322, 15.3987667)
    assert wifimap.parse_coords("49,3712; 15,3988") == (49.3712, 15.3988)
    assert wifimap.parse_coords("Hlídač") is None and wifimap.parse_coords("49.37") is None
    assert wifimap.in_cz(49.37, 15.39) and not wifimap.in_cz(52.5, 13.4)


def test_vyrez_ma_spravnou_velikost_a_pevnou_adresu():
    import math
    x0, y0, x1, y1 = wifimap.ortho_bbox(49.37, 15.39, 400)
    assert abs((x1 - x0) * math.cos(math.radians(49.37)) - 400) < 0.5 and abs((x1 - x0) - (y1 - y0)) < 1e-6
    url = wifimap.ortho_url(49.37, 15.39, 400)
    assert url.startswith(wifimap.ORTHO_URL + "?") and "CRS=EPSG%3A3857" in url and "STYLES=default" in url


class _Resp:
    def __init__(self, data, ctype):
        self.data, self.headers = data, {"Content-Type": ctype}

    def read(self, n=-1):
        return self.data

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_stazeni_kontroluje_odpoved(monkeypatch):
    import urllib.error
    import urllib.request
    with pytest.raises(RuntimeError, match="v Česku"):
        wifimap.fetch_ortho(52.5, 13.4, 250)
    with pytest.raises(RuntimeError, match="velikost"):
        wifimap.fetch_ortho(49.37, 15.39, 333)
    seen = []
    monkeypatch.setattr(urllib.request, "urlopen",
                        lambda req, timeout: seen.append(req.full_url) or _Resp(b"<ServiceException/>", "text/xml"))
    with pytest.raises(RuntimeError, match="nevrátil obrázek"):
        wifimap.fetch_ortho(49.37, 15.39, 250)
    assert seen[0].startswith("https://ags.cuzk.gov.cz/")

    def http_err(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 503, "x", {}, None)
    monkeypatch.setattr(urllib.request, "urlopen", http_err)
    with pytest.raises(RuntimeError, match="503"):
        wifimap.fetch_ortho(49.37, 15.39, 250)
    jpg = _jpeg_with_gps()
    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout: _Resp(jpg, "image/jpeg"))
    assert wifimap.fetch_ortho(49.37, 15.39, 250) == jpg


def test_stranka_stazeni_snimku(svc, monkeypatch):
    c = client(svc)
    svc.db.set_setting("weather_lat", "49.4")
    svc.db.set_setting("weather_lon", "15.6")
    r = c.get("/mapa-wifi")
    assert "Letecký snímek z ČÚZK" in r.text and "49.40000, 15.60000" in r.text
    r = c.post("/mapa-wifi/ortofoto", data={"coords": "nesmysl", "side": "250"})
    assert "Zadej souřadnice" in r.text
    calls = []
    monkeypatch.setattr(wifimap, "fetch_ortho", lambda lat, lon, side: calls.append((lat, lon, side)) or _png(64, 64))
    r = c.post("/mapa-wifi/ortofoto", data={"coords": "49.3712322N, 15.3987667E", "side": "400"})
    assert calls == [(49.3712322, 15.3987667, 400)] and "Letecký snímek z ČÚZK uložen" in r.text
    assert "Ortofoto © ČÚZK" in r.text and "49.371232, 15.398767" in r.text
    assert c.get("/mapa-wifi/obrazek").status_code == 200
    monkeypatch.setattr(wifimap, "fetch_ortho", lambda *a: (_ for _ in ()).throw(RuntimeError("Server ČÚZK odpověděl chybou 503. Zkus to později.")))
    assert "503" in c.post("/mapa-wifi/ortofoto", data={"coords": "49.37, 15.39", "side": "250"}).text


# ---------------------------------------------------------------- vrstva LoRa (868 MHz)
def _lora_meter(svc, rssi, age=5):
    now = int(time.time())
    with svc.db.session() as conn:
        conn.execute("INSERT INTO sensors(key, name, token_hash, status, first_seen, last_seen) "
                     "VALUES('lora-meridlo', 'Měřidlo LoRa', 'y', 'ok', ?, ?)", (now, now))
        sid = conn.execute("SELECT id FROM sensors WHERE key='lora-meridlo'").fetchone()[0]
        conn.execute("INSERT INTO sensor_readings(sensor_id, ts, metric, value) VALUES(?,?,?,?)",
                     (sid, now - age, "lora_dbm", rssi))
    return sid


def test_lora_stupnice_je_jina_nez_wifi():
    assert wifimap.rate(-105)["key"] == "nefunguje"                 # pro Wi-Fi by to bylo bez šance
    assert wifimap.rate(-105, "lora")["key"] == "pouzitelny"
    assert wifimap.rate(-85, "lora")["key"] == "vyborny"
    assert wifimap.rate(-115, "lora")["key"] == "slaby"
    assert wifimap.rate(-125, "lora")["key"] == "nefunguje"
    assert wifimap.rate(-105, "neznama")["key"] == "nefunguje"      # neznámá vrstva = Wi-Fi
    assert wifimap.legend("lora")[1]["range"] == "-100 až -91 dBm"


def test_lora_body_jsou_oddelene_od_wifi(svc):
    with svc.db.session() as conn:
        assert wifimap.add_point(conn, 0.5, 0.5, -130) is None                    # Wi-Fi: mimo rozsah
        assert wifimap.add_point(conn, 0.5, 0.5, -130, band="lora") is not None
        assert wifimap.add_point(conn, 0.5, 0.5, -150, band="lora") is None       # pod citlivostí rádia
        wifimap.add_point(conn, 0.2, 0.2, -60)
        wifimap.add_point(conn, 0.3, 0.3, -112, band="lora")
        assert [p["rssi"] for p in wifimap.points(conn)] == [-60]
        lora = wifimap.points(conn, "lora")
        assert [p["rssi"] for p in lora] == [-130, -112] and lora[1]["rate"]["key"] == "slaby"
        s = wifimap.summary(lora, "lora")
        assert s["weak"] == 2 and s["need_repeater"] and s["repeater_ids"] == []
        wifimap.clear(conn, "lora")                                               # druhá vrstva zůstane
        assert wifimap.points(conn, "lora") == [] and len(wifimap.points(conn)) == 1


def test_lora_meridlo_je_jen_ve_sve_vrstve(svc):
    sid = _lora_meter(svc, -104)
    with svc.db.session() as conn:
        assert wifimap.meters(conn) == []
        m = wifimap.meters(conn, band="lora")
        assert len(m) == 1 and m[0]["rssi"] == -104 and m[0]["fresh"]
        assert wifimap.meter_value(conn, sid, band="lora") == (-104, "Měřidlo LoRa")
        assert wifimap.meter_value(conn, sid)[0] is None and "wifi_dbm" in wifimap.meter_value(conn, sid)[1]


def test_lora_stranka_a_formular(svc):
    c = client(svc)
    c.post("/mapa-wifi/obrazek", files={"file": ("pozemek.png", _png(), "image/png")})
    assert "Mapa pokrytí LoRa" in c.get("/mapa-wifi?vrstva=lora").text
    assert "Mapa pokrytí Wi-Fi" in c.get("/mapa-wifi?vrstva=nesmysl").text
    r = c.post("/mapa-wifi/bod", data={"x": "0.5", "y": "0.5", "source": "manual", "rssi": "105", "band": "lora"})
    assert "Uloženo: -105 dBm" in r.text and "použitelný" in r.text and "Mapa pokrytí LoRa" in r.text
    r = c.post("/mapa-wifi/bod", data={"x": "0.9", "y": "0.9", "source": "manual", "rssi": "-120", "band": "lora"})
    assert "slabší než −110" in r.text
    r = c.post("/mapa-wifi/bod", data={"x": "0.5", "y": "0.5", "source": "manual", "rssi": "-10", "band": "lora"})
    assert "neuložil" in r.text
    assert "Mapa pokrytí Wi-Fi" in c.get("/mapa-wifi").text and "Uloženo" not in c.get("/mapa-wifi").text
    with svc.db.session() as conn:
        assert wifimap.points(conn) == [] and len(wifimap.points(conn, "lora")) == 2
    sid = _lora_meter(svc, -99)
    assert c.get("/api/mapa-wifi/meridla?vrstva=lora").json()["meters"][0]["rssi"] == -99
    assert c.get("/api/mapa-wifi/meridla").json()["meters"] == []
    r = c.post("/mapa-wifi/bod", data={"x": "0.2", "y": "0.3", "source": "meter", "meter": str(sid), "band": "lora"})
    assert "Uloženo: -99 dBm" in r.text and "dobrý" in r.text
    c.post("/mapa-wifi/vymazat", data={"confirm": "ano", "band": "lora"})
    with svc.db.session() as conn:
        assert wifimap.points(conn, "lora") == []


def test_stara_databaze_dostane_sloupec_band(tmp_path):
    """Migrace jen přidá sloupec; staré body jsou Wi-Fi."""
    import sqlite3
    from hlidac.db import Database
    p = tmp_path / "stara.db"
    d = Database(p)
    d.init()
    with d.session() as conn:
        conn.execute("ALTER TABLE wifi_map_points RENAME TO nova")
        conn.execute("CREATE TABLE wifi_map_points(id INTEGER PRIMARY KEY, ts INTEGER NOT NULL, x REAL NOT NULL, "
                     "y REAL NOT NULL, rssi REAL NOT NULL, source TEXT NOT NULL DEFAULT 'manual', note TEXT)")
        conn.execute("DROP TABLE nova")
        conn.execute("INSERT INTO wifi_map_points(ts, x, y, rssi) VALUES(1, .1, .1, -70)")
        conn.execute("PRAGMA user_version=12")
    d.init()
    with d.session() as conn:
        assert wifimap.points(conn)[0]["rssi"] == -70 and wifimap.points(conn, "lora") == []


# ---------------------------------------------------------------- poloha podle GPS (jen snímek z ČÚZK)
G = {"lat": 49.37, "lon": 15.39, "side_m": 400}


def test_gps_na_polohu_v_obrazku():
    import math
    assert wifimap.gps_to_xy(G, 49.37, 15.39) == pytest.approx((0.5, 0.5), abs=1e-9)
    east = 15.39 + math.degrees(100 / (wifimap._EARTH_R * math.cos(math.radians(49.37))))      # 100 m na východ
    x, y = wifimap.gps_to_xy(G, 49.37, east)
    assert x == pytest.approx(0.75, abs=0.002) and y == pytest.approx(0.5, abs=0.002)
    north = 49.37 + math.degrees(100 / wifimap._EARTH_R)                                       # 100 m na sever
    x, y = wifimap.gps_to_xy(G, north, 15.39)
    assert x == pytest.approx(0.5, abs=0.002) and y == pytest.approx(0.25, abs=0.003)          # nahoře = menší y
    assert wifimap.gps_to_xy(G, 49.38, 15.39) is None and wifimap.gps_to_xy(G, 49.37, 15.40) is None   # mimo snímek
    assert wifimap.gps_to_xy({"lat": "x"}, 49.37, 15.39) is None and wifimap.gps_to_xy({}, 49.37, 15.39) is None


def test_bod_podle_gps_na_strance(svc, monkeypatch):
    c = client(svc)
    monkeypatch.setattr(wifimap, "fetch_ortho", lambda lat, lon, side: _png(64, 64))
    c.post("/mapa-wifi/ortofoto", data={"coords": "49.37, 15.39", "side": "400"})
    page = c.get("/mapa-wifi?vrstva=lora").text
    assert 'id="wm-coords"' in page and 'id="wm-gps"' in page
    r = c.post("/mapa-wifi/bod", data={"coords": "49.37, 15.39", "source": "manual", "rssi": "-104", "band": "lora"})
    assert "Uloženo: -104 dBm" in r.text
    with svc.db.session() as conn:
        p = wifimap.points(conn, "lora")[0]
    assert (p["x"], p["y"]) == pytest.approx((0.5, 0.5), abs=1e-4)
    assert "mimo stažený snímek" in c.post("/mapa-wifi/bod", data={
        "coords": "49.40, 15.39", "source": "manual", "rssi": "-104", "band": "lora"}).text
    assert "tvaru 49.37123" in c.post("/mapa-wifi/bod", data={
        "coords": "blbost", "source": "manual", "rssi": "-104", "band": "lora"}).text
    with svc.db.session() as conn:
        assert len(wifimap.points(conn, "lora")) == 1


def test_vlastni_obrazek_zrusi_gps(svc, monkeypatch):
    c = client(svc)
    monkeypatch.setattr(wifimap, "fetch_ortho", lambda lat, lon, side: _png(64, 64))
    c.post("/mapa-wifi/ortofoto", data={"coords": "49.37, 15.39", "side": "400"})
    assert wifimap.geo(svc.db) is not None
    c.post("/mapa-wifi/obrazek", files={"file": ("pozemek.png", _png(), "image/png")})
    assert wifimap.geo(svc.db) is None
    page = c.get("/mapa-wifi").text
    assert 'id="wm-coords"' not in page and "Ortofoto © ČÚZK" not in page
    r = c.post("/mapa-wifi/bod", data={"coords": "49.37, 15.39", "source": "manual", "rssi": "-60"})
    assert "jen u leteckého snímku" in r.text
    with svc.db.session() as conn:
        assert wifimap.points(conn) == []
