"""Denní souhrn nových domén: jedno upozornění na zařízení a den místo upozornění za každou doménu.

Škodlivé domény hlásí Recorder hned (store.py). Sem patří ostatní nové registrovatelné domény (eTLD+1),
které zařízení použilo poprvé - po době učení. Zdroj je ``device_domains.first_seen``, nic nového se neukládá.
Spouští se z hodinové údržby; souhrn vznikne nejvýš jednou za DIGEST_EVERY.
"""
from __future__ import annotations

import time

from .store import add_alert, device_label

DIGEST_EVERY = 24 * 3600
STALE_ACK_DAYS = 30            # nepřečtená upozornění starší než tohle se označí jako přečtená
LIST_MAX = 40                  # kolik domén vypsat v detailu
SKIP = ("local", "malware")    # místní nejsou zajímavé, škodlivé už přišly samostatně
ADS = ("ads", "tracking", "telemetry")
SETTING = "domain_digest_last"
MIGRATED = "domain_alerts_migrated"


def digest(db, cfg, now: float | None = None) -> int:
    """Vytvoří souhrny za období od posledního souhrnu. Vrací počet vytvořených upozornění."""
    now = int(now or time.time())
    last = int(db.get_setting(SETTING) or 0)
    if last and now - last < DIGEST_EVERY:
        return 0
    since = last or now - DIGEST_EVERY
    skip = SKIP + (() if cfg.notify_ads_tracking else ADS)
    marks = ",".join("?" * len(skip))
    made = 0
    with db.session() as conn:
        rows = conn.execute(
            f"SELECT dd.device_id, d.etld1, MIN(d.category) AS category, MIN(dd.first_seen) AS first "
            f"FROM device_domains dd JOIN domains d ON d.id = dd.domain_id "
            f"WHERE d.category NOT IN ({marks}) GROUP BY dd.device_id, d.etld1 "
            f"HAVING MIN(dd.first_seen) > ? AND MIN(dd.first_seen) <= ?",
            (*skip, since, now)).fetchall()
        by_dev: dict[int, list] = {}
        for r in rows:
            by_dev.setdefault(r["device_id"], []).append(r)
        for dev_id, items in by_dev.items():
            dev = conn.execute("SELECT * FROM devices WHERE id=?", (dev_id,)).fetchone()
            if dev is None or now - dev["first_seen"] < cfg.learning_days * 86400:
                continue                     # zařízení se teprve učí
            items.sort(key=lambda r: r["first"])
            unknown = sum(1 for r in items if r["category"] == "unknown")
            names = [r["etld1"] for r in items]
            detail = {"domény": ", ".join(names[:LIST_MAX]) + (" …" if len(names) > LIST_MAX else ""),
                      "z toho bez kategorie": str(unknown)}
            add_alert(conn, "new_domain_digest", "info",
                      f"{device_label(dev)}: {len(items)} nových domén za den", dev_id, detail, now)
            made += 1
    db.set_setting(SETTING, str(now))
    return made


def ack_stale(db, now: float | None = None) -> int:
    """Označí jako přečtená upozornění starší než STALE_ACK_DAYS (počet v menu ukazuje jen aktuální).
    Při prvním běhu označí i dřívější jednotlivá upozornění na nové domény (kromě škodlivých)."""
    now = int(now or time.time())
    with db.session() as conn:
        n = conn.execute("UPDATE alerts SET acknowledged=1 WHERE acknowledged=0 AND ts < ?",
                         (now - STALE_ACK_DAYS * 86400,)).rowcount
        if db.get_setting(MIGRATED) != "1":
            n += conn.execute("UPDATE alerts SET acknowledged=1 WHERE acknowledged=0 AND type='new_domain' "
                              "AND severity != 'high'").rowcount
    if db.get_setting(MIGRATED) != "1":
        db.set_setting(MIGRATED, "1")
    return n
