"""SMS ze SIM karty v routeru: uložení, schránka v Hlídači a přeposlání do mobilu.

Router (Archer MR600) SMS sám přeposílat neumí. Hlídač je čte ve stejném přihlášení jako
měření LTE (knihovna tplinkrouterc6u, get_sms - první stránka schránky), ukládá je lokálně
a z každé nové vytvoří upozornění typu "sms", které notify.py pošle celé do Telegramu/ntfy.
Zprávy v routeru zůstávají beze změny (nic se neoznačuje ani nemaže).
"""
from __future__ import annotations

import hashlib
from datetime import datetime


def key(sender: str, received_at: str, content: str) -> str:
    """Stejný klíč jako v lte_monitor.py (sender|čas|text)."""
    return hashlib.sha1(f"{sender}|{received_at}|{content}".encode("utf-8")).hexdigest()[:16]


def read(client) -> list[dict]:
    out = []
    for m in client.get_sms():
        rec = m.received_at
        out.append({"sender": m.sender, "content": m.content, "unread": bool(m.unread),
                    "received_at": int(rec.timestamp()) if isinstance(rec, datetime) else None,
                    "key": key(m.sender, str(rec), m.content)})
    return out


def sync(conn, messages: list[dict], ts: int) -> int:
    """Uloží nové SMS a vytvoří upozornění. Při úplně prvním načtení jen souhrn. Vrací počet nových."""
    from .store import add_alert
    # "První načtení" je jen jednou: i když je schránka tehdy prázdná, další SMS už jsou nové.
    synced = conn.execute("SELECT 1 FROM settings WHERE key='sms_synced'").fetchone() is not None
    first = not synced and conn.execute("SELECT COUNT(*) FROM sms").fetchone()[0] == 0
    if not synced:
        conn.execute("INSERT OR IGNORE INTO settings(key, value) VALUES('sms_synced', '1')")
    new = []
    for m in sorted(messages, key=lambda x: x["received_at"] or 0):
        cur = conn.execute(
            "INSERT OR IGNORE INTO sms(key, sender, content, received_at, unread, first_seen) VALUES(?,?,?,?,?,?)",
            (m["key"], m["sender"], m["content"], m["received_at"], int(m["unread"]), ts))
        if cur.rowcount:
            new.append(m)
        else:
            conn.execute("UPDATE sms SET unread=? WHERE key=?", (int(m["unread"]), m["key"]))
    if first:
        if messages:
            unread = sum(1 for m in messages if m["unread"])
            add_alert(conn, "sms", "info", f"V routeru je {len(messages)} starších SMS ({unread} nepřečtených)",
                      detail={"summary": True}, ts=ts)
        return 0
    for m in new:
        when = datetime.fromtimestamp(m["received_at"]).strftime("%d.%m. %H:%M") if m["received_at"] else ""
        add_alert(conn, "sms", "info", f"SMS od {m['sender']}",
                  detail={"sender": m["sender"], "content": m["content"], "received": when}, ts=ts)
    return len(new)


def inbox(conn, limit: int = 30) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT * FROM sms ORDER BY COALESCE(received_at, first_seen) DESC LIMIT ?", (limit,))]
