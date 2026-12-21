"""Nové domény: škodlivá hned, ostatní jen v denním souhrnu; stará nepřečtená upozornění se označí jako přečtená."""
import time

from hlidac import domain_digest
from hlidac.config import Config
from hlidac.db import Database
from hlidac.store import add_alert


def _db(tmp_path):
    db = Database(tmp_path / "hlidac.db")
    db.init()
    return db


def _dev(conn, name, first_seen):
    return conn.execute("INSERT INTO devices(key, name, first_seen, last_seen) VALUES(?,?,?,?)",
                        (name, name, first_seen, first_seen)).lastrowid


def _dom(conn, dev, name, etld1, cat, ts):
    did = conn.execute("INSERT INTO domains(name, etld1, category, first_seen, last_seen) VALUES(?,?,?,?,?)",
                       (name, etld1, cat, ts, ts)).lastrowid
    conn.execute("INSERT INTO device_domains(device_id, domain_id, first_seen, last_seen) VALUES(?,?,?,?)",
                 (dev, did, ts, ts))


def test_souhrn_jedno_upozorneni_na_zarizeni(tmp_path):
    db, cfg, now = _db(tmp_path), Config(home=tmp_path), int(time.time())
    with db.session() as conn:
        dev = _dev(conn, "Telefon", now - 10 * 86400)
        _dom(conn, dev, "a.cdn.example", "cdn.example", "unknown", now - 3600)
        _dom(conn, dev, "b.cdn.example", "cdn.example", "unknown", now - 3500)   # stejná eTLD+1
        _dom(conn, dev, "app.example", "app.example", "other", now - 1800)
        _dom(conn, dev, "ads.example", "ads.example", "ads", now - 1800)          # reklamy vypnuté
        _dom(conn, dev, "lan.local", "lan.local", "local", now - 1800)
    assert domain_digest.digest(db, cfg, now) == 1
    with db.session() as conn:
        a = conn.execute("SELECT * FROM alerts").fetchall()
    assert len(a) == 1 and a[0]["type"] == "new_domain_digest" and a[0]["severity"] == "info"
    assert "2 nových domén" in a[0]["title"]
    # podruhé ve stejný den nic
    assert domain_digest.digest(db, cfg, now + 60) == 0


def test_zarizeni_v_dobe_uceni_se_nesumarizuje(tmp_path):
    db, cfg, now = _db(tmp_path), Config(home=tmp_path), int(time.time())
    with db.session() as conn:
        dev = _dev(conn, "Novy", now - 3600)
        _dom(conn, dev, "x.example", "x.example", "unknown", now - 600)
    assert domain_digest.digest(db, cfg, now) == 0


def test_stara_a_jednotliva_domenova_upozorneni_se_oznaci(tmp_path):
    db, now = _db(tmp_path), int(time.time())
    with db.session() as conn:
        add_alert(conn, "lte_outage", "warn", "stary vypadek", ts=now - 40 * 86400)
        add_alert(conn, "lte_outage", "warn", "novy vypadek", ts=now - 3600)
        add_alert(conn, "new_domain", "warn", "Nová doména x", ts=now - 3600)
        add_alert(conn, "new_domain", "high", "Nová doména malware", ts=now - 3600)
    domain_digest.ack_stale(db, now)
    with db.session() as conn:
        unread = {r["title"] for r in conn.execute("SELECT title FROM alerts WHERE acknowledged=0")}
    assert unread == {"novy vypadek", "Nová doména malware"}
