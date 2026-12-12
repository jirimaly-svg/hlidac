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
