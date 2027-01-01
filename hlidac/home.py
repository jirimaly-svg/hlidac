"""Hlavní stránka: odpověď na otázku „je to v pořádku?“ a co s tím udělat.

Z dat, která Hlídač už sbírá, sestaví:
  - issues: věci k vyřešení, nejdůležitější první (high = hned, warn = stojí za pozornost),
  - checks: čtyři krátké kontroly (internet, signál, zařízení, Hlídač),
  - events: posledních pár událostí, které stojí za zmínku,
  - week: souhrn posledních 7 dní.
Grafy a tabulky zůstávají na podstránkách (levé menu).
"""
from __future__ import annotations

import time

from . import activity, queries, traffic
from .wifi import CONN_LABELS

MEASURE_FRESH = 15 * 60       # s; starší měření LTE už neříká nic o „teď“
WEATHER_STALE = 3 * 3600      # s; předpověď se stahuje zhruba po hodině - po třech hodinách je stará


def _fmt_time(ts: int) -> str:
    t = time.localtime(ts)
    today = time.localtime()
    if (t.tm_year, t.tm_yday) == (today.tm_year, today.tm_yday):
        return time.strftime("%H:%M", t)
    return time.strftime("%d.%m. %H:%M", t)


def _minutes(sec: int) -> str:
    m = max(1, round(sec / 60))
    return f"{m} min" if m < 90 else f"{m // 60} h {m % 60} min"


def _device_label(r) -> str:
    return r["name"] or r["hostname"] or r["vendor"] or r["mac"] or r["ip"] or "zařízení"


def _lte(conn, svc, now: int, issues: list, checks: list) -> None:
    row = conn.execute("SELECT value FROM settings WHERE key='lte_enabled'").fetchone()
    enabled = bool(row and row[0] == "1")
    last = conn.execute("SELECT * FROM lte_measurements ORDER BY ts DESC LIMIT 1").fetchone()
    if not enabled or not last or now - last["ts"] > MEASURE_FRESH:
        note = "Měření je vypnuté – zapni ho v Nastavení routeru" if not enabled else "Zatím žádné čerstvé měření"
        checks.append({"label": "Internet", "icon": "globe", "value": "Neměří se", "tone": "muted", "note": note})
        checks.append({"label": "Signál LTE", "icon": "signal", "value": "–", "tone": "muted", "note": note})
        return
    v = last["verdict"]
    # od kdy trvá současný stav (souvislá řada stejně špatných měření)
    since = last["ts"]
    if v != "OK":
        row = conn.execute("SELECT MAX(ts) FROM lte_measurements WHERE ts<? AND verdict='OK'", (last["ts"],)).fetchone()
        first_bad = conn.execute("SELECT MIN(ts) FROM lte_measurements WHERE ts>?", (row[0] or 0,)).fetchone()[0]
        since = first_bad or last["ts"]
    lat = last["latency_ms"]
    usual = conn.execute(
        "SELECT AVG(latency_ms) FROM lte_measurements WHERE verdict='OK' AND ts>=? AND latency_ms IS NOT NULL",
        (now - 7 * 86400,)).fetchone()[0]
    usual_txt = f" místo obvyklých {round(usual)} ms" if usual else ""
    if v in ("VÝPADEK", "BEZ SÍTĚ"):
        issues.append({"key": "internet", "level": "high", "icon": "globe",
                       "title": f"Internet nefunguje od {_fmt_time(since)}",
                       "badge": f"trvá {_minutes(now - since)}",
                       "text": "Hlídač se nedostane na internet. Hlídač se ozve, až se připojení vrátí.",
                       "actions": [{"label": "Výpadky", "href": "/connection#vypadky"}]})
        checks.append({"label": "Internet", "icon": "globe", "value": "Nefunguje", "tone": "bad",
                       "note": f"od {_fmt_time(since)}"})
    elif v in ("ZHORŠENÉ", "POMALÉ"):
        lat_txt = f"Odezva {round(lat)} ms{usual_txt}. " if lat else ""
        issues.append({"key": "signal", "level": "warn", "icon": "signal",
                       "title": f"Připojení je {'pomalé' if v == 'POMALÉ' else 'zhoršené'} od {_fmt_time(since)}",
                       "badge": f"trvá {_minutes(now - since)}",
                       "text": lat_txt + "Hlídač se ozve, až to přejde.",
                       "actions": [{"label": "Průběh signálu", "href": "/connection#signal"}]})
        checks.append({"label": "Internet", "icon": "globe", "value": "Funguje", "tone": "ok",
                       "note": f"Odezva {round(lat)} ms" if lat else ""})
    else:
        outages = queries.lte_outages(conn, hours=24 * 30, limit=1)
        note = f"Odezva {round(lat)} ms" if lat else ""
        if outages:
            note += (" · " if note else "") + f"poslední výpadek {_fmt_time(outages[0]['start'])}"
        checks.append({"label": "Internet", "icon": "globe", "value": "Funguje", "tone": "ok", "note": note})
    if svc.lte.router_auth_paused:
        checks.append({"label": "Signál LTE", "icon": "signal", "value": "Nečte se", "tone": "warn",
                       "note": "Router odmítl heslo"})
    elif last["rsrp"] is None and last["snr"] is None:
        checks.append({"label": "Signál LTE", "icon": "signal", "value": "–", "tone": "muted",
                       "note": "Router se nečte (není zadané heslo?)"})
    else:
        good = v == "OK"
        checks.append({"label": "Signál LTE", "icon": "signal", "value": "Dobrý" if good else "Slabší",
                       "tone": "ok" if good else "warn",
                       "note": " · ".join(x for x in (
                           f"RSRP {round(last['rsrp'])} dBm" if last["rsrp"] is not None else "",
                           f"SNR {round(last['snr'])} dB" if last["snr"] is not None else "") if x)})


def build(conn, svc, now: int | None = None) -> dict:
    now = now or int(time.time())
    issues: list[dict] = []
    checks: list[dict] = []

    # --- Hlídač sám (DNS = internet celé domácnosti)
    if not svc.dns.running:
        issues.append({"key": "dns", "level": "high", "icon": "shield", "title": "DNS senzor neběží",
                       "text": (svc.dns.error or "Zařízení v síti se nedostanou na internet přes Hlídač.")[:300],
                       "actions": [{"label": "Stav Hlídače", "href": "/stav#stav-hlidace"}]})

    # --- VPN: DNS zůstalo v LAN, ale VPN s „kill switch“ může místní síť blokovat
    from . import netutil
    if netutil.vpn_active and svc.dns.running:
        issues.append({"key": "vpn", "level": "warn", "icon": "shield", "title": "Na tomto počítači je zapnutá VPN",
                       "text": f"DNS pro domácnost běží dál na {svc.dns.address or 'adrese v místní síti'}. "
                               "Pokud VPN blokuje místní síť (kill switch), zařízení doma nemají internet – "
                               "zapni ve VPN povolení místní sítě (LAN).",
                       "actions": []})

    # --- neznámá zařízení (podrobnosti v PR „Známá zařízení“)
    unknown = conn.execute(
        "SELECT d.*, (SELECT rc.conn FROM router_clients rc WHERE rc.device_id=d.id "
        "             ORDER BY rc.last_seen DESC LIMIT 1) AS rconn, "
        "       (SELECT rc.online FROM router_clients rc WHERE rc.device_id=d.id "
        "             ORDER BY rc.last_seen DESC LIMIT 1) AS ronline "
        "FROM devices d WHERE d.known=0 AND d.is_self=0 ORDER BY d.first_seen DESC").fetchall()
    main_net = [r for r in unknown if not (r["rconn"] or "").startswith("guest")]
    guests_unknown = len(unknown) - len(main_net)
    if len(main_net) == 1:
        r = main_net[0]
        where = CONN_LABELS.get(r["rconn"], "") if r["rconn"] else ""
        issues.append({"key": "device", "level": "high", "icon": "device",
                       "title": "Neznámé zařízení v síti" + (f" ({where})" if where else ""),
                       "badge": "důležité",
                       "text": " · ".join(x for x in (_device_label(r), f"IP {r['ip']}" if r["ip"] else "",
                                                      f"poprvé {_fmt_time(r['first_seen'])}") if x),
                       "actions": [{"label": "Je to moje zařízení", "post": f"/devices/{r['id']}/known",
                                    "fields": {"known": "1"}, "primary": True},
                                   {"label": "Podrobnosti", "href": f"/devices/{r['id']}"}]})
    elif main_net:
        issues.append({"key": "device", "level": "high", "icon": "device",
                       "title": f"{len(main_net)} neznámá zařízení v síti", "badge": "důležité",
                       "text": ", ".join(_device_label(r) for r in main_net[:4]) + ("…" if len(main_net) > 4 else ""),
                       "actions": [{"label": "Projít zařízení", "href": "/devices", "primary": True}]})
    known_n = conn.execute("SELECT COUNT(*) FROM devices WHERE known=1 AND is_self=0").fetchone()[0]
    guests_online = conn.execute("SELECT COUNT(*) FROM router_clients WHERE online=1 AND conn LIKE 'guest%'").fetchone()[0]
    dev_note = "Žádné neznámé" if not main_net else f"{len(main_net)} neznámé"
    bypass_n = len(queries.dns_bypass(conn, now))
    if bypass_n:
        dev_note += f" · {bypass_n} obchází DNS"
    if guests_online:
        dev_note += f" · {guests_online} v síti pro hosty"
    elif guests_unknown:
        dev_note += f" · {guests_unknown} nových v síti pro hosty"
    checks_dev = {"label": "Zařízení v síti", "icon": "device", "value": f"{known_n} známých",
                  "tone": "bad" if main_net else "", "note": dev_note}

    # --- neobvyklé odesílání dat (nepotvrzené upozornění za poslední den)
    up = conn.execute(
        "SELECT a.*, COALESCE(v.name, v.hostname, v.vendor, v.ip, v.mac) AS who FROM alerts a "
        "LEFT JOIN devices v ON v.id = a.device_id WHERE a.type='upload' AND a.acknowledged=0 AND a.ts>=? "
        "ORDER BY a.ts DESC", (now - 86400,)).fetchall()
    if up:
        r = up[0]
        actions = [{"label": "Podrobnosti zařízení", "href": f"/devices/{r['device_id']}", "primary": True}] \
            if r["device_id"] else []
        actions.append({"label": "Upozornění", "href": "/alerts"})
        issues.append({"key": "upload", "level": "high" if r["severity"] == "high" else "warn", "icon": "device",
                       "title": "Neobvyklý tok dat ven" + (f" ({len(up)}×)" if len(up) > 1 else ""),
                       "badge": _fmt_time(r["ts"]),
                       "text": f"{r['who'] or 'Zařízení'}: {r['title']}. Pokud nevíš o záloze nebo nahrávání "
                               "videa, zkontroluj, co to zařízení dělá.",
                       "actions": actions})

    # --- neobvyklá aktivita: provoz v noci, ztichlé zařízení (nepotvrzené za poslední den)
    act = conn.execute(
        "SELECT a.*, COALESCE(v.name, v.hostname, v.vendor, v.ip, v.mac) AS who FROM alerts a "
        "LEFT JOIN devices v ON v.id = a.device_id WHERE a.type IN ('night_activity', 'device_silent') "
        "AND a.acknowledged=0 AND a.ts>=? ORDER BY a.ts DESC", (now - 86400,)).fetchall()
    for kind, title, hint in (
            ("night_activity", "Neobvyklá aktivita v noci",
             "Pokud nevíš o noční aktualizaci nebo záloze, podívej se, kam zařízení v noci komunikovalo."),
            ("device_silent", "Zařízení přestalo komunikovat",
             "Je zapnuté a v síti? U kamery nebo čidla to může znamenat výpadek.")):
        rows = [r for r in act if r["type"] == kind]
        if not rows:
            continue
        r = rows[0]
        actions = [{"label": "Podrobnosti zařízení", "href": f"/devices/{r['device_id']}", "primary": True}] \
            if r["device_id"] else []
        actions.append({"label": "Upozornění", "href": "/alerts"})
        issues.append({"key": kind, "level": "warn", "icon": "device",
                       "title": title + (f" ({len(rows)}×)" if len(rows) > 1 else ""),
                       "badge": _fmt_time(r["ts"]),
                       "text": f"{r['who'] or 'Zařízení'}: {r['title']}. {hint}",
                       "actions": actions})

    # --- router odmítl heslo
    if svc.lte.router_auth_paused:
        issues.append({"key": "router", "level": "warn", "icon": "lock", "title": "Router odmítl heslo",
                       "text": "Aby router nezablokoval přihlášení i tobě, Hlídač se k němu přestal přihlašovat. "
                               "Signál a spotřeba dat se proto teď nečtou.",
                       "actions": [{"label": "Zadat nové heslo", "href": "/router#nastaveni", "primary": True}]})

    prefs = dict(conn.execute(
        "SELECT key, value FROM settings WHERE key IN ('notify_channel', 'backup_last', 'backup_error', "
        "'weather_enabled', 'weather_fetched', 'weather_error', 'lte_enabled', 'activity_dns_quiet_on')").fetchall())

    # --- domácnost se přestala ptát na DNS: hlásí se, dokud příznak platí; hned po novém provozu mizí
    # (provoz za posledních 10 min = DB už ho má, i když kontrola v údržbě ještě příznak nesmazala)
    if prefs.get("activity_dns_quiet_on") == "1" and not activity._household_queries(conn, now - 600, now + 1):
        issues.append({"key": "dns_quiet", "level": "warn", "icon": "device",
                       "title": f"Domácnost se už {activity.DNS_QUIET_HOURS} h neptá na DNS",
                       "text": "Od žádného zařízení nepřišel dotaz přes Hlídač, ačkoli dřív přicházely. "
                               "Zkontroluj DNS nastavení v routeru.",
                       "actions": [{"label": "Upozornění", "href": "/alerts", "primary": True}]})

    # --- router se nedaří číst (jen když je měření zapnuté; odmítnuté heslo řeší níž)
    lte = getattr(svc, "lte", None)
    if (prefs.get("lte_enabled") == "1" and lte is not None and not lte.router_auth_paused
            and getattr(lte, "last_router_error", None)):
        recent = conn.execute("SELECT rsrp, snr FROM lte_measurements ORDER BY ts DESC LIMIT 3").fetchall()
    else:
        recent = []
    if len(recent) == 3 and all(r["rsrp"] is None and r["snr"] is None for r in recent):   # 3× za sebou bez signálu
        issues.append({"key": "router_read", "level": "warn", "icon": "signal", "title": "Router se nedaří číst",
                       "text": "Internet funguje, ale z routeru se nepřečetl signál LTE ani spotřeba dat. "
                               "Zkontroluj adresu a heslo v nastavení routeru.",
                       "actions": [{"label": "Nastavení routeru", "href": "/router#nastaveni", "primary": True}]})

    # --- čidla (váha úlu, teploměry): nepřečtené upozornění, že čidlo mlčí nebo má slabou baterii
    sens = conn.execute("SELECT type, title, ts FROM alerts WHERE acknowledged=0 AND ts>? "
                        "AND type IN ('sensor_silent','sensor_battery') ORDER BY ts DESC", (now - 3 * 86400,)).fetchall()
    if sens:
        silent = [r for r in sens if r["type"] == "sensor_silent"]
        r = silent[0] if silent else sens[0]
        issues.append({"key": "sensor", "level": "warn", "icon": "device",
                       "title": "Čidlo nehlásí" if silent else "Slabá baterie čidla",
                       "badge": _fmt_time(r["ts"]), "text": r["title"],
                       "actions": [{"label": "Čidla", "href": "/cidla", "primary": True}, {"label": "Upozornění", "href": "/alerts"}]})

    # --- záloha: poslední pokus selhal, nebo je poslední úspěšná starší než týden
    last_bak = int(prefs.get("backup_last") or 0) if (prefs.get("backup_last") or "").isdigit() else 0
    bak_on = bool(getattr(getattr(svc, "cfg", None), "backup_enabled", True))
    if prefs.get("backup_error") and bak_on:
        issues.append({"key": "backup", "level": "warn", "icon": "lock", "title": "Poslední záloha selhala",
                       "text": (f"Poslední úspěšná záloha je z {_fmt_time(last_bak)}. " if last_bak
                                else "Záloha zatím nevyšla. ")
                               + "Důvod je na stránce Zálohy.",
                       "actions": [{"label": "Zálohy", "href": "/zalohy", "primary": True}]})
    elif last_bak and now - last_bak > 7 * 86400:
        issues.append({"key": "backup", "level": "warn", "icon": "lock", "title": "Záloha je stará",
                       "text": f"Poslední záloha je z {_fmt_time(last_bak)}. Záloha je jediná pojistka proti smrti SD karty.",
                       "actions": [{"label": "Zálohy", "href": "/zalohy", "primary": True}]})

    # --- odesílání upozornění (Telegram / ntfy): chyba zmizí až po úspěšně odeslané zprávě
    send_err = getattr(getattr(svc, "notifier", None), "last_error", None)
    chan = prefs.get("notify_channel") or ""
    if send_err and chan in ("telegram", "ntfy"):
        kanal = "Telegram" if chan == "telegram" else "ntfy"
        issues.append({"key": "notify", "level": "warn", "icon": "device",
                       "title": f"Upozornění na {kanal} se neodesílají",
                       "text": f"Poslední pokus selhal: {send_err}. Upozornění zůstávají v Hlídači a pošlou se, "
                               "až spojení projde.",
                       "actions": [{"label": "Upozornění do mobilu", "href": "/settings#notify", "primary": True}]})

    # --- připojení
    _lte(conn, svc, now, issues, checks)
    checks.append(checks_dev)

    # --- předpověď počasí (jen když je počasí zapnuté): stará nebo nestažená
    internet_down = any(i["key"] == "internet" for i in issues)     # výpadek = předpověď teď neřeší nic
    if prefs.get("weather_enabled") == "1" and not internet_down:
        f_raw = prefs.get("weather_fetched") or ""
        fetched = int(f_raw) if f_raw.isdigit() else 0
        if not fetched or now - fetched > WEATHER_STALE:
            text = (f"Předpověď se naposledy stáhla {_fmt_time(fetched)}." if fetched
                    else "Předpověď se zatím nestáhla.")
            if prefs.get("weather_error"):
                text += " Poslední pokus selhal."
            issues.append({"key": "weather", "level": "warn", "icon": "globe",
                           "title": "Předpověď počasí je stará" if fetched else "Předpověď počasí chybí",
                           "text": text, "actions": [{"label": "Počasí", "href": "/pocasi", "primary": True}]})

    # --- Hlídač
    channel = prefs.get("notify_channel") or ""
    storage = getattr(svc, "storage_ok", True)
    web_err = getattr(getattr(svc, "web", None), "error", None)
    if not svc.dns.running:
        h = {"value": "DNS neběží", "tone": "bad", "note": "Viz výše"}
    elif not storage:
        h = {"value": "Nouzový režim", "tone": "warn", "note": "DNS běží, nic se nezaznamenává"}
    else:
        h = {"value": "Běží", "tone": "ok",
             "note": {"telegram": "Upozornění chodí na Telegram", "ntfy": "Upozornění chodí přes ntfy"}.get(
                 channel, "Upozornění do mobilu nejsou nastavená")}
        if not channel:
            h["tone"] = "warn"
    if web_err:
        h["note"] = web_err[:120]
    checks.append({"label": "Hlídač", "icon": "shield", **h})

    order = {"high": 0, "warn": 1}
    issues.sort(key=lambda i: order.get(i["level"], 2))

    # --- události: posledních pár upozornění za 2 dny
    events = [{"time": _fmt_time(r["ts"]), "title": r["title"], "severity": r["severity"],
               "acknowledged": bool(r["acknowledged"]), "id": r["id"]}
              for r in conn.execute("SELECT id, ts, title, severity, acknowledged FROM alerts WHERE ts>=? "
                                    "ORDER BY ts DESC LIMIT 6", (now - 2 * 86400,))]

    # --- týden
    tr = traffic.summary(conn, now)
    top = traffic.by_device(conn, now - 7 * 86400, 1)
    cats = queries.category_breakdown(conn, 24 * 7)
    tele = conn.execute(
        "SELECT COALESCE(v.name, v.hostname, v.vendor, v.ip) AS who, COUNT(*) AS n FROM dns_queries q "
        "JOIN domains d ON d.id=q.domain_id LEFT JOIN devices v ON v.id=q.device_id "
        "WHERE q.ts>=? AND d.category='telemetry' GROUP BY q.device_id ORDER BY n DESC LIMIT 1",
        (now - 7 * 86400,)).fetchone()
    outages = [o for o in queries.lte_outages(conn, hours=24 * 7) if o["start"] >= now - 7 * 86400]
    week = {
        "data": tr["week"]["household"] if tr["counting_since"] else None,
        "top": ({"who": top[0]["name"] or top[0]["hostname"] or top[0]["vendor"] or top[0]["ip"] or top[0]["mac"],
                 "bytes": top[0]["total"]} if top else None),
        "telemetry": cats.get("telemetry", 0),
        "telemetry_top": dict(tele) if tele else None,
        "outages": len(outages),
        "outage_minutes": sum(o["minutes"] for o in outages),
    }

    n = len(issues)
    if n == 0:
        headline = "Vše v pořádku"
    elif n == 1:
        headline = "1 věc k vyřešení"
    elif n < 5:
        headline = f"{n} věci k vyřešení"
    else:
        headline = f"{n} věcí k vyřešení"
    try:
        from . import dnes
        today = dnes.build(svc.db, now)
    except Exception:
        today = []
    return {"today": today, "issues": issues, "checks": checks, "events": events, "week": week, "headline": headline,
            "ok": n == 0, "internet_ok": not any(i["key"] in ("internet", "dns") for i in issues),
            "internet_measured": not any(c["label"] == "Internet" and c["tone"] == "muted" for c in checks),
            "checked": _fmt_time(now), "unknown_devices": len(main_net)}
