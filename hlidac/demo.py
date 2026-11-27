"""Ukázková (DEMO) data pro zkušební verzi: pár vymyšlených zařízení a jejich DNS dotazy.

Zařízení mají jméno začínající „DEMO –“, falešné IP 10.99.0.x a lokálně spravované MAC
02:de:…, takže se nepletou se skutečnými. Smazat jdou jen spolu s datovou složkou.
Spuštění: python -m hlidac demo-data [--home ADRESÁŘ]
"""
from __future__ import annotations

import random

from .db import now
from .store import QueryEvent, upsert_device

DEMO_DEVICES = [
    ("02:de:00:00:00:01", "10.99.0.11", "DEMO – Televize", "tv",
     ["samsungacr.com", "log-config.samsungacr.com", "samsungcloudsolution.com", "netflix.com",
      "occ-0-1234.nflxvideo.net", "youtube.com", "rr3---sn-2gb7.googlevideo.com", "doubleclick.net"]),
    ("02:de:00:00:00:02", "10.99.0.12", "DEMO – Telefon", "phone",
     ["google.com", "www.gstatic.com", "graph.facebook.com", "instagram.com", "app-measurement.com",
      "www.seznam.cz", "g.whatsapp.net", "api.telegram.org", "connectivitycheck.gstatic.com"]),
    ("02:de:00:00:00:03", "10.99.0.13", "DEMO – Notebook", "laptop",
     ["www.microsoft.com", "login.microsoftonline.com", "update.windowsupdate.com", "github.com",
      "www.seznam.cz", "www.novinky.cz", "www.google-analytics.com", "outlook.office365.com"]),
    ("02:de:00:00:00:04", "10.99.0.14", "DEMO – Chytrá zásuvka", "iot",
     ["a1.tuyaeu.com", "m1.tuyaeu.com", "pool.ntp.org"]),
]
QUERIES_PER_DEVICE = 150


def add_demo_data(svc) -> int:
    """Vloží DEMO zařízení a jejich dotazy za posledních 24 h. Vrací počet dotazů (0 = už tam jsou)."""
    db = svc.db
    if db.get_setting("demo_data") == "1":
        return 0
    ts_now = now()
    rnd = random.Random(42)
    with db.session() as conn:
        for mac, ip, name, typ, _ in DEMO_DEVICES:
            dev_id = upsert_device(conn, ip, mac, ts_now - 7 * 86400, alert_new=False)
            conn.execute("UPDATE devices SET name=?, type=?, notes=?, first_seen=? WHERE id=?",
                         (name, typ, "Ukázková data zkušební verze", ts_now - 7 * 86400, dev_id))
    svc.recorder.update_arp({ip: mac for mac, ip, *_ in DEMO_DEVICES})
    events = []
    for _, ip, _, _, domains in DEMO_DEVICES:
        for _ in range(QUERIES_PER_DEVICE):
            events.append(QueryEvent(ts=ts_now - rnd.randint(0, 86400), client_ip=ip,
                                     qname=rnd.choice(domains), qtype=rnd.choice(("A", "A", "AAAA")),
                                     rcode="NOERROR", latency_ms=rnd.randint(8, 120)))
    events.sort(key=lambda e: e.ts)
    svc.recorder.process(events)
    db.set_setting("demo_data", "1")
    return len(events)
