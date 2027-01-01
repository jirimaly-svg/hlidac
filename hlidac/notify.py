"""Upozornění do mobilu přes ntfy nebo Telegram.

Na Linuxu běží Hlídač jako služba bez ikony v oznamovací oblasti, takže upozornění
by jinak nikdo neviděl. Odesílá se jen to, co je v nastavení zapnuté, a jen když je
nějaký kanál nastavený - jinak Hlídač nic navenek neposílá.

Jak to funguje: vlákno každých pár sekund projde nová upozornění v tabulce `alerts`
(od posledního odeslaného id), vybere ta, která mají jít do mobilu, a pošle je.
Při prvním zapnutí se starší upozornění neposílají.
"""
from __future__ import annotations

import json
import logging
import secrets
import threading
import time
import urllib.request
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import urlsplit

from .db import Database, now

log = logging.getLogger(__name__)

DEFAULTS = {
    "notify_channel": "",              # "" | ntfy | telegram
    "notify_ntfy_url": "",             # https://ntfy.sh/<tajné-téma>
    "notify_ntfy_token": "",
    "notify_tg_token": "",
    "notify_tg_chat": "",
    "notify_detail": "full",           # full | short (bez jmen zařízení a domén)
    "notify_new_device": "1",
    "notify_malware": "1",
    "notify_domains": "0",             # ostatní nové domény (bývá jich hodně)
    "notify_router": "1",              # změny nastavení routeru (zabezpečení Wi-Fi, vzdálená správa...)
    "notify_sms": "1",                 # přeposílat SMS z routeru
    "notify_health": "1",              # Hlídač neběžel / DNS senzor neběží (vážné chodí vždy)
    "notify_outage_min": "3",          # výpadek internetu delší než N minut (0 = vypnuto)
    "notify_data_daily_mb": "0",       # denní spotřeba nad X MB (0 = vypnuto)
    "notify_weekly": "1",              # týdenní souhrn v pondělí ráno
    "notify_daily": "0",               # denní souhrn (výchozí vypnuto)
    "notify_daily_hour": "20",         # v kolik hodin místního času
    "notify_daily_night": "0",         # v denním souhrnu i noční výhled (noční minimum, srážky, vítr, námraza)
    "notify_info_digest": "0",         # méně důležitá (info) jen v denním souhrnu, ne jednotlivě
    "notify_upload": "1",              # neobvykle mnoho odeslaných dat (neznámé zařízení chodí vždy)
    "notify_activity": "1",            # neobvyklá aktivita v noci, zařízení přestalo komunikovat
    "notify_sensors": "1",             # vlastní čidla: nehlásí, baterie, hodnota mimo rozsah, náhlá změna
    "notify_lte_degraded": "1",        # signál LTE horší než obvykle (signal_horsi.py)
    "notify_lte_rsrp_db": "6",         # ... o víc než tolik dB RSRP
    "notify_lte_snr_db": "4",          # ... nebo o víc než tolik dB SNR
    "notify_quiet": "0",               # noční klid (výchozí vypnutý)
    "notify_quiet_from": "22:00",
    "notify_quiet_to": "07:00",
}
QUIET_PENDING_KEY = "notify_quiet_pending"   # {"counts": {typ: počet}, "max_id": id, "since": ts} – přežije restart
MAX_PER_HOUR = 20
BATCH_SUMMARY = 5                       # víc upozornění najednou -> jedna souhrnná zpráva
PRIORITY = {"high": 5, "warn": 4, "info": 3}


@dataclass
class NotifySettings:
    channel: str
    ntfy_url: str
    ntfy_token: str
    tg_token: str
    tg_chat: str
    detail: str
    new_device: bool
    malware: bool
    domains: bool
    router: bool
    sms: bool
    health: bool
    outage_min: int
    data_daily_mb: int
    weekly: bool = True
    upload: bool = True
    activity: bool = True
    daily: bool = False
    daily_hour: int = 20
    daily_night: bool = False       # noční výhled v denním souhrnu (platí, jen když je souhrn zapnutý)
    info_digest: bool = False       # info upozornění jen v denním souhrnu (platí, jen když je souhrn zapnutý)
    sensors: bool = True
    lte_degraded: bool = True
    lte_rsrp_db: int = 6
    lte_snr_db: int = 4
    quiet: bool = False
    quiet_from: str = "22:00"
    quiet_to: str = "07:00"

    @property
    def ready(self) -> bool:
        if self.channel == "ntfy":
            return self.ntfy_url.startswith(("http://", "https://")) and len(urlsplit(self.ntfy_url).path) > 1
        if self.channel == "telegram":
            return bool(self.tg_token and self.tg_chat)
        return False


def load_settings(db: Database) -> NotifySettings:
    def g(k):
        v = db.get_setting(k)
        return DEFAULTS[k] if v is None else v

    def num(k):
        try:
            return max(0, int(float(g(k))))
        except ValueError:
            return int(DEFAULTS[k])
    return NotifySettings(
        channel=g("notify_channel"), ntfy_url=g("notify_ntfy_url").strip(), ntfy_token=g("notify_ntfy_token").strip(),
        tg_token=g("notify_tg_token").strip(), tg_chat=g("notify_tg_chat").strip(), detail=g("notify_detail"),
        new_device=g("notify_new_device") == "1", malware=g("notify_malware") == "1", domains=g("notify_domains") == "1",
        router=g("notify_router") == "1",
        sms=g("notify_sms") == "1",
        health=g("notify_health") == "1",
        outage_min=num("notify_outage_min"), data_daily_mb=num("notify_data_daily_mb"),
        weekly=g("notify_weekly") == "1",
        upload=g("notify_upload") == "1",
        activity=g("notify_activity") == "1",
        daily=g("notify_daily") == "1",
        daily_hour=min(23, num("notify_daily_hour")),
        daily_night=g("notify_daily_night") == "1",
        info_digest=g("notify_info_digest") == "1",
        sensors=g("notify_sensors") == "1",
        lte_degraded=g("notify_lte_degraded") == "1",
        lte_rsrp_db=max(1, num("notify_lte_rsrp_db")),
        lte_snr_db=max(1, num("notify_lte_snr_db")),
        quiet=g("notify_quiet") == "1",
        quiet_from=hhmm(g("notify_quiet_from"), DEFAULTS["notify_quiet_from"]),
        quiet_to=hhmm(g("notify_quiet_to"), DEFAULTS["notify_quiet_to"]),
    )


def hhmm(v: str, default: str) -> str:
    """Čas „HH:MM“ z nastavení; nesmysl = výchozí hodnota."""
    try:
        h, m = (int(x) for x in str(v).strip().split(":"))
    except ValueError:
        return default
    return f"{h:02d}:{m:02d}" if 0 <= h <= 23 and 0 <= m <= 59 else default


def _minutes(v: str) -> int:
    h, m = v.split(":")
    return int(h) * 60 + int(m)


def in_quiet(st: NotifySettings, ts: float | None = None) -> bool:
    """Je teď noční klid? Úsek může jít přes půlnoc (22:00–07:00). Stejný začátek a konec = žádný klid."""
    if not st.quiet:
        return False
    a, b = _minutes(st.quiet_from), _minutes(st.quiet_to)
    if a == b:
        return False
    t = datetime.fromtimestamp(ts if ts is not None else time.time())
    m = t.hour * 60 + t.minute
    return a <= m < b if a < b else (m >= a or m < b)


# Co jde do mobilu i během nočního klidu: výpadek internetu, nové zařízení v síti, neobvyklé odesílání
# dat, SMS (ověřovací kódy) a všechno vážné (úroveň „high“: škodlivá doména, DNS/Hlídač neběží,
# podpětí, vážná změna routeru). Ostatní počká na ranní souhrn.
QUIET_EXCEPT = ("lte_outage", "new_device", "upload", "sms", "frost")


def quiet_exception(alert: dict) -> bool:
    return alert["type"] in QUIET_EXCEPT or alert["severity"] == "high"


def new_ntfy_url() -> str:
    """Náhodné téma - kdo ho nezná, zprávy neuvidí (ntfy.sh je veřejný server)."""
    return "https://ntfy.sh/hlidac-" + secrets.token_urlsafe(12).replace("_", "").replace("-", "")[:16].lower()


def wanted(alert: dict, st: NotifySettings) -> bool:
    t = alert["type"]
    if st.daily and st.info_digest and alert["severity"] == "info" and t != "sms":
        return False    # méně důležité jen v denním souhrnu (SMS jdou vždy)
    if t == "new_device":
        return st.new_device and alert["severity"] != "info"   # síť pro hosty jen v seznamu
    if t == "new_domain":
        return st.malware if alert["severity"] == "high" else st.domains
    if t == "new_domain_digest":
        return st.domains     # souhrn nových domén do mobilu jen podle volby „nové domény“
    if t == "lte_outage":
        return st.outage_min > 0
    if t == "data_usage":
        return st.data_daily_mb > 0
    if t == "sms":
        return st.sms
    if t == "router_config":
        return st.router or alert["severity"] == "high"
    if t == "router_password":
        return True     # na Linuxu (služba bez ikony) je mobil jediná cesta, jak se to dozvědět
    if t == "router_firmware":
        return True     # kontrolu firmwaru si uživatel výslovně zapnul, chodí jednou na verzi
    if t == "frost":
        return True     # mráz hlídá jen ten, kdo si zapnul upozornění na zahradu (frost.py)
    if t == "weather_warning":
        return True     # varování z předpovědi si uživatel výslovně zapnul (stránka Počasí)
    if t == "health":
        return st.health or alert["severity"] == "high"
    if t == "power_outage":
        return st.health or alert["severity"] == "high"    # výpadek proudu = součást „Stav Hlídače“ (výchozí zapnuto)
    if t == "upload":
        return st.upload or alert["severity"] == "high"
    if t in ("web_down", "web_up"):
        return True     # hlídání webů si uživatel výslovně zapnul (zadal adresy)
    if t in ("night_activity", "device_silent", "dns_quiet"):
        return st.activity
    if t in SENSOR_TYPES:
        return st.sensors
    if t == "lte_degraded":
        return st.lte_degraded
    return alert["severity"] == "high"


SENSOR_TYPES = ("sensor_silent", "sensor_back", "sensor_battery", "sensor_range", "sensor_step")

SHORT_TITLES = {
    "new_device": "Nové zařízení v síti",
    "new_domain": "Nová doména",
    "new_domain_digest": "Nové domény za den",
    "lte_outage": "Výpadek internetu",
    "data_usage": "Spotřeba dat",
    "router_config": "Změna nastavení routeru",
    "sms": "SMS z routeru",
    "health": "Stav Hlídače",
    "power_outage": "Výpadek proudu",
    "router_password": "Router odmítl heslo",
    "router_firmware": "Nový firmware pro router",
    "weather_warning": "Počasí",
    "frost": "Mráz",
    "upload": "Neobvyklé odesílání dat",
    "night_activity": "Aktivita v noci",
    "device_silent": "Zařízení přestalo komunikovat",
    "dns_quiet": "Domácnost se neptá na DNS",
    "web_down": "Web neběží",
    "web_up": "Web zase běží",
    "sensor_silent": "Čidlo nehlásí",
    "sensor_back": "Čidlo zase hlásí",
    "sensor_battery": "Slabá baterie čidla",
    "sensor_range": "Čidlo: hodnota mimo rozsah",
    "sensor_step": "Čidlo: náhlá změna",
    "lte_degraded": "Signál LTE horší než obvykle",
}


def format_alert(a: dict, st: NotifySettings) -> tuple[str, str]:
    """(nadpis, text). V režimu 'short' bez jmen zařízení, IP a domén."""
    when = datetime.fromtimestamp(a["ts"]).strftime("%d.%m. %H:%M")
    if a["type"] == "sms":
        try:
            d = json.loads(a.get("detail") or "{}")
        except ValueError:
            d = {}
        if d.get("summary"):
            return "Hlídač: SMS", a["title"] + ". Najdeš je v Hlídači (Připojení → SMS). Nové budu přeposílat."
        if st.detail == "short":
            return "Hlídač", f"Nová SMS z routeru ({when}). Text najdeš v Hlídači."
        return f"SMS od {d.get('sender', '?')} ({d.get('received') or when})", d.get("content", "")
    if st.detail == "short":
        return "Hlídač", f"{SHORT_TITLES.get(a['type'], 'Upozornění')} ({when}). Podrobnosti v Hlídači."
    body = a["title"]
    if a.get("device"):
        body += f"\nZařízení: {a['device']}"
    try:
        d = json.loads(a.get("detail") or "{}")
    except ValueError:
        d = {}
    if d.get("vendor"):
        body += f"\nVýrobce: {d['vendor']}"
    if d.get("category"):
        body += f"\nKategorie: {d['category']}"
    if a["type"] == "night_activity" and d.get("top"):
        body += "\nNejvíc: " + ", ".join(f"{t['domain']} ({t['queries']})" for t in d["top"][:3])
    if a["type"] == "upload":
        body += upload_context_text(d)
    if a["type"] in ("health", "power_outage", "router_firmware", "weather_warning", "lte_degraded") + SENSOR_TYPES:
        body += "".join(f"\n{k.capitalize()}: {v}" for k, v in d.items())
    return f"Hlídač: {SHORT_TITLES.get(a['type'], 'upozornění')}", f"{body}\n{when}"


def upload_context_text(d: dict) -> str:
    """Řádek(y) k upozornění na odesílání: na které domény se zařízení v té hodině ptalo nejvíc.
    Starší upozornění bez kontextu nedostanou nic."""
    from .categorize import CATEGORIES
    if d.get("top"):
        return "\nV té hodině se ptalo hlavně na: " + ", ".join(
            f"{t['domain']} ({CATEGORIES.get(t.get('category'), t.get('category') or '?')}, {t['queries']}×)"
            for t in d["top"][:3])
    if d.get("dns") is False:
        return "\nDotazy z té hodiny nejsou: zařízení asi nepoužívá Hlídač jako DNS."
    return ""


# ---------------------------------------------------------------- odeslání

def _post(url: str, data: bytes, headers: dict, timeout: float = 15) -> None:
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 (URL z nastavení)
        r.read()


def send(st: NotifySettings, title: str, message: str, severity: str = "warn") -> None:
    """Odešle jednu zprávu. Při chybě vyhodí výjimku."""
    if st.channel == "ntfy":
        parts = urlsplit(st.ntfy_url)
        payload = {"topic": parts.path.strip("/"), "title": title, "message": message,
                   "priority": PRIORITY.get(severity, 3), "tags": ["shield"]}
        headers = {"Content-Type": "application/json"}
        if st.ntfy_token:
            headers["Authorization"] = f"Bearer {st.ntfy_token}"
        _post(f"{parts.scheme}://{parts.netloc}/", json.dumps(payload).encode(), headers)
    elif st.channel == "telegram":
        payload = {"chat_id": st.tg_chat, "text": f"{title}\n{message}", "disable_web_page_preview": True}
        _post(f"https://api.telegram.org/bot{st.tg_token}/sendMessage", json.dumps(payload).encode(),
              {"Content-Type": "application/json"})
    else:
        raise RuntimeError("Není nastavený kanál upozornění")


def describe_error(exc: BaseException, channel: str = "") -> str:
    """Chyba odeslání česky a srozumitelně (místo surového textu z urllib)."""
    import socket
    import urllib.error
    who = {"telegram": "Telegram", "ntfy": "Server ntfy"}.get(channel, "Server")
    if isinstance(exc, urllib.error.HTTPError):
        code = exc.code
        if channel == "telegram":
            msg = {401: "Telegram nezná tento token bota – zkontroluj token od @BotFather",
                   404: "Telegram nezná tento token bota – zkontroluj token od @BotFather",
                   400: "Telegram odmítl chat ID – pošli botovi zprávu a chat ID načti znovu",
                   403: "Bot nemůže psát do tohoto chatu – nezablokoval jsi ho?",
                   429: "Telegram dočasně omezil počet zpráv, zkusí se to znovu později"}.get(code)
        else:
            msg = {401: "Server ntfy odmítl přístup – zkontroluj přístupový token",
                   403: "Server ntfy odmítl přístup k tématu – zkontroluj token a adresu",
                   404: "Server ntfy adresu nezná – zkontroluj adresu tématu",
                   429: "Server ntfy dočasně omezil počet zpráv, zkusí se to znovu později"}.get(code)
        return msg or f"{who} vrátil chybu {code}"
    reason = getattr(exc, "reason", exc)
    if isinstance(reason, (socket.timeout, TimeoutError)) or isinstance(exc, (socket.timeout, TimeoutError)):
        return f"{who} neodpověděl včas – je počítač připojený k internetu?"
    if isinstance(reason, socket.gaierror):
        return f"{who} nejde najít (DNS) – je počítač připojený k internetu?"
    if isinstance(reason, ConnectionResetError) or isinstance(exc, ConnectionResetError):
        return "Spojení se serverem bylo přerušeno – zkus to znovu; opakovaně to dělá firemní firewall"
    if isinstance(reason, ConnectionRefusedError) or isinstance(exc, urllib.error.URLError):
        return f"{who} není dostupný – je počítač připojený k internetu?"
    import re
    if not isinstance(exc, OSError):
        # neznámá výjimka (HTTPException, InvalidURL, ValueError…) může nést URL nebo token: jen typ
        return f"neočekávaná chyba ({exc.__class__.__name__})"
    text = str(exc) or exc.__class__.__name__
    return re.sub(r"bot\d+:[A-Za-z0-9_-]+", "bot***", text)   # token bota nikdy do logu ani na stránku


def telegram_chat_id(token: str) -> str | None:
    """Najde chat ID z poslední zprávy, kterou uživatel poslal svému botovi."""
    with urllib.request.urlopen(f"https://api.telegram.org/bot{token}/getUpdates", timeout=15) as r:  # noqa: S310
        data = json.loads(r.read().decode())
    for upd in reversed(data.get("result", [])):
        msg = upd.get("message") or upd.get("channel_post") or {}
        if msg.get("chat", {}).get("id") is not None:
            return str(msg["chat"]["id"])
    return None


# ---------------------------------------------------------------- vlákno

class Notifier:
    def __init__(self, db: Database):
        self.db = db
        self._weekly_retry = 0.0
        self._daily_retry = 0.0
        self._quiet_retry = 0.0
        self._stop = threading.Event()
        self._sent: list[float] = []
        self._retry_after = 0.0
        self.last_sent: int | None = None
        self.last_error: str | None = None

    def start(self) -> None:
        threading.Thread(target=self._run, name="notify", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()

    def mark_current(self) -> None:
        """Při zapnutí: starší upozornění už neposílat."""
        with self.db.session() as conn:
            last = conn.execute("SELECT COALESCE(MAX(id), 0) FROM alerts").fetchone()[0]
        self.db.set_setting("notify_last_id", str(last))

    def _run(self) -> None:
        while not self._stop.wait(15):
            try:
                from .store import check_unknown_devices
                with self.db.session() as conn:
                    check_unknown_devices(conn)
            except Exception:
                log.exception("Kontrola neznámých zařízení selhala")
            try:
                from . import outbound
                with self.db.session() as conn:
                    outbound.check(conn)
            except Exception:
                log.exception("Kontrola odesílání dat selhala")
            try:
                from . import activity
                with self.db.session() as conn:
                    activity.check(conn)
            except Exception:
                log.exception("Kontrola aktivity zařízení selhala")
            try:
                from . import signal_horsi
                with self.db.session() as conn:
                    signal_horsi.check(conn)
            except Exception:
                log.exception("Kontrola signálu LTE selhala")
            try:
                self.process()
            except Exception:
                log.exception("Odesílání upozornění selhalo")
            try:
                self.quiet_summary()
            except Exception:
                log.exception("Souhrn po nočním klidu selhal")
            try:
                self.weekly()
            except Exception:
                log.exception("Týdenní souhrn selhal")
            try:
                self.daily()
            except Exception:
                log.exception("Denní souhrn selhal")

    def weekly(self, ts: float | None = None) -> bool:
        """Týdenní souhrn (pondělí od 8:00). Chyba sítě = další pokus za 30 min, nic se neztratí."""
        if time.time() < self._weekly_retry:
            return False
        st = load_settings(self.db)
        if not (st.ready and st.weekly):
            return False
        from . import summary
        try:
            return summary.maybe_send(self.db, lambda t, m: self._send(st, t, m, "info"),
                                      short=st.detail == "short", ts=ts)
        except Exception as exc:
            self._weekly_retry = time.time() + 1800
            self._fail(exc, st)
            log.warning("Týdenní souhrn nejde odeslat: %s", describe_error(exc, st.channel))
            return False

    def daily(self, ts: float | None = None) -> bool:
        """Denní souhrn (v nastavenou hodinu, výchozí vypnutý). Chyba sítě = další pokus za 30 min."""
        if time.time() < self._daily_retry:
            return False
        st = load_settings(self.db)
        if not (st.ready and st.daily):
            return False
        from . import summary
        try:
            return summary.maybe_send_daily(self.db, lambda t, m: self._send(st, t, m, "info"),
                                            short=st.detail == "short", hour=st.daily_hour,
                                            info_digest=st.info_digest, night=st.daily_night, ts=ts)
        except Exception as exc:
            self._daily_retry = time.time() + 1800
            self._fail(exc, st)
            log.warning("Denní souhrn nejde odeslat: %s", describe_error(exc, st.channel))
            return False

    def _quiet_pending(self) -> dict:
        try:
            p = json.loads(self.db.get_setting(QUIET_PENDING_KEY) or "{}")
            return p if isinstance(p, dict) else {}
        except ValueError:
            return {}

    def _quiet_hold(self, alerts: list[dict], ts: float) -> None:
        """Upozornění z nočního klidu: nepošlou se, jen se započítají do ranního souhrnu (stav v DB,
        přežije restart). Podle id se nic nezapočítá dvakrát, ani když se odeslání zbytku nepovede."""
        p = self._quiet_pending()
        max_id = int(p.get("max_id") or 0)
        new = [a for a in alerts if a["id"] > max_id]
        if not new:
            return
        counts = p.get("counts") or {}
        for a in new:
            counts[a["type"]] = int(counts.get(a["type"], 0)) + 1
        self.db.set_setting(QUIET_PENDING_KEY, json.dumps(
            {"counts": counts, "max_id": max(a["id"] for a in new), "since": int(p.get("since") or ts)}))

    def quiet_summary(self, ts: float | None = None) -> bool:
        """Po skončení nočního klidu jedna zpráva „Během noci: …“ s počty podle typu. Jen jednou:
        po odeslání se stav smaže; při chybě sítě další pokus za 5 minut."""
        ts = time.time() if ts is None else ts
        if ts < self._quiet_retry:
            return False
        st = load_settings(self.db)
        if not st.ready or in_quiet(st, ts):
            return False
        p = self._quiet_pending()
        counts = {k: int(v) for k, v in (p.get("counts") or {}).items() if int(v) > 0}
        if not counts:
            return False
        items = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
        lines = [f"{n}× {SHORT_TITLES.get(t, t)}" for t, n in items[:5]]
        if len(items) > 5:
            lines.append(f"… a další ({sum(n for _, n in items[5:])})")
        total = sum(counts.values())
        msg = "Během noci: " + ("1 upozornění" if total == 1 else f"{total} upozornění") + "\n" + \
            "\n".join(lines) + "\nPodrobnosti v Hlídači (Upozornění)."
        try:
            self._send(st, "Hlídač: během noci", msg, "info")
        except Exception as exc:
            self._quiet_retry = ts + 300
            self._fail(exc, st)
            log.warning("Souhrn po nočním klidu nejde odeslat: %s", describe_error(exc, st.channel))
            return False
        # max_id zůstává: upozornění, která už jsou v souhrnu, se nezapočítají znovu
        self.db.set_setting(QUIET_PENDING_KEY, json.dumps({"counts": {}, "max_id": int(p.get("max_id") or 0)}))
        return True

    def process(self, ts: float | None = None) -> int:
        """Projde nová upozornění a pošle vybraná. Vrací počet odeslaných zpráv.
        V nočním klidu pošle jen výjimky (QUIET_EXCEPT, vážná), ostatní nechá na ranní souhrn."""
        ts = time.time() if ts is None else ts
        st = load_settings(self.db)
        if not st.ready or time.time() < self._retry_after:
            return 0
        last_id = int(self.db.get_setting("notify_last_id") or 0)
        with self.db.session() as conn:
            rows = [dict(r) for r in conn.execute(
                "SELECT a.*, COALESCE(v.name, v.hostname, v.vendor, v.ip) AS device FROM alerts a "
                "LEFT JOIN devices v ON v.id = a.device_id WHERE a.id > ? ORDER BY a.id LIMIT 200", (last_id,))]
        if not rows:
            return 0
        todo = [a for a in rows if wanted(a, st)]
        if in_quiet(st, ts):
            self._quiet_hold([a for a in todo if not quiet_exception(a)], ts)
            todo = [a for a in todo if quiet_exception(a)]
        sms_todo = [a for a in todo if a["type"] == "sms"]       # SMS jdou vždy celé, zvlášť
        todo = [a for a in todo if a["type"] != "sms"]
        self._sent = [t for t in self._sent if t > time.time() - 3600]
        sent = 0
        # id upozornění odeslaných při předchozím (přerušeném) pokusu - po chybě se neposílají znovu
        done = set(json.loads(self.db.get_setting("notify_sms_sent") or "[]"))
        try:
            try:
                for a in sms_todo:
                    if a["id"] in done:
                        continue
                    title, msg = format_alert(a, st)
                    self._send(st, title, msg, "info")
                    done.add(a["id"])
                    sent += 1
                todo = [a for a in todo if a["id"] not in done]
                if len(todo) > BATCH_SUMMARY:
                    lines = [format_alert(a, st)[1].split("\n")[0] for a in todo[:10]]
                    more = f"\n… a dalších {len(todo) - 10}" if len(todo) > 10 else ""
                    sev = "high" if any(a["severity"] == "high" for a in todo) else "warn"
                    self._send(st, f"Hlídač: {len(todo)} upozornění", "\n".join(lines) + more, sev)
                    done.update(a["id"] for a in todo)
                    sent += 1
                else:
                    for a in todo:
                        if len(self._sent) >= MAX_PER_HOUR and a["severity"] != "high":
                            continue  # limit za hodinu (škodlivé jdou vždy); upozornění zůstanou v Hlídači
                        title, msg = format_alert(a, st)
                        self._send(st, title, msg, a["severity"])
                        done.add(a["id"])
                        sent += 1
            finally:
                self.db.set_setting("notify_sms_sent", json.dumps(sorted(done)[-200:]))
        except Exception as exc:
            self._fail(exc, st)
            self._retry_after = time.time() + 300   # zkusíme znovu za 5 minut, nic se neztratí
            log.warning("Upozornění nejde odeslat: %s", describe_error(exc, st.channel))   # bez tokenu v logu
            return sent
        self.db.set_setting("notify_last_id", str(rows[-1]["id"]))
        return sent

    def _send(self, st, title, msg, severity) -> None:
        send(st, title, msg, severity)
        self._sent.append(time.time())
        self.last_sent = now()
        self.last_error = None          # chyba zmizí až po skutečně odeslané zprávě, ne po prázdném průchodu

    def _fail(self, exc: BaseException, st) -> None:
        """Poznamená chybu odeslání pro hlavní stránku a mobil (bez tokenu: describe_error ho maže)."""
        self.last_error = f"{datetime.now():%d.%m. %H:%M}: {describe_error(exc, st.channel)}"


# ---------------------------------------------------------------- upozornění z měření

def check_measure(conn, mon, ts: int, verdict: str, st: NotifySettings | None = None) -> None:
    """Volá se z měření LTE: zapíše upozornění na delší výpadek (po jeho skončení -
    během výpadku se stejně nic odeslat nedá) a na překročení denní spotřeby."""
    from .store import add_alert
    if verdict == "VÝPADEK":
        if getattr(mon, "_outage_start", None) is None:
            mon._outage_start = ts
        return
    if verdict == "BEZ SÍTĚ":
        return
    start = getattr(mon, "_outage_start", None)
    mon._outage_start = None
    limit = st.outage_min if st else int(DEFAULTS["notify_outage_min"])
    if start is not None and limit > 0:
        minutes = max(1, round((ts - start) / 60))
        if minutes >= limit:
            from .health import power_related
            text = f"Výpadek internetu {minutes} min (od {datetime.fromtimestamp(start):%H:%M})"
            if not power_related(conn, "Výpadek internetu", text, ts, since=start):   # navazuje na výpadek proudu
                add_alert(conn, "lte_outage", "warn", text,
                          detail={"start": start, "end": ts, "minutes": minutes}, ts=ts)
    if st and st.data_daily_mb > 0:
        from .traffic import _midnight, _sum
        today = datetime.fromtimestamp(ts).strftime("%Y-%m-%d")
        used = _sum(conn, _midnight(ts))["household"]
        done = conn.execute("SELECT value FROM settings WHERE key='notify_data_alerted'").fetchone()
        if used >= st.data_daily_mb * 1_000_000 and (not done or done[0] != today):
            from .traffic import fmt_bytes
            add_alert(conn, "data_usage", "warn",
                      f"Dnešní spotřeba dat {fmt_bytes(used)} (hranice {st.data_daily_mb} MB)",
                      detail={"bytes": used, "limit_mb": st.data_daily_mb}, ts=ts)
            conn.execute("INSERT INTO settings(key, value) VALUES('notify_data_alerted', ?) "
                         "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (today,))
