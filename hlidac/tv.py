"""Televizní signál (DVB-T2): měření přes USB tuner a odeslání do Hlídače jako čidla.

Běží jako SAMOSTATNÁ služba (``hlidac-tv``, skript ``scripts/linux/tv-install.sh``), ne uvnitř
Hlídače: potřebuje přístup k tuneru (/dev/dvb, skupina ``video``), který služba Hlídače záměrně
nemá (PrivateDevices). DNS ani Hlídač na ní nezávisí – když tuner nebo měření selže, chybí jen data.

Každé měření (časovač, výchozí 15 min) postupně naladí uložené multiplexy (kanály UHF), pár sekund
čte stav přijímače přes ``dvbv5-zap`` (balík dvb-tools; bez ``-m``/``-r``, tedy bez čtení samotného
vysílání – jen ladění a statistiky přijímače) a pošle za každý multiplex jedno měření
na příjem čidel Hlídače (``http://127.0.0.1:8092/cidla``): čidlo ``tv-k<kanál>``, hodnoty
``lock`` (1 = naladěno), ``signal_dbm`` (nebo ``signal_pct``), ``cn_db`` (odstup signálu od šumu),
``ucb`` (neopravitelné bloky za dobu měření), ``quality`` (0–3 podle ovladače).
Upozornění, grafy a vliv počasí pak dělá Hlídač stejně jako u ostatních čidel. Čidla ``tv-k…``
Hlídač přijímá jen z loopbacku (sensors.handle), takže tv.py musí běžet na stejném počítači.

Obraz se nedekóduje (jen ladění a stav přijímače), takže stačí i Raspberry Pi 3B+.

Jen standardní knihovna – spouští se interpretem z venvu Hlídače: ``python -m hlidac.tv``.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import secrets
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

DEFAULT_CONFIG = "/var/lib/hlidac-tv/tv.json"
DEFAULT_URL = "http://127.0.0.1:8092/cidla"
UHF_FIRST, UHF_LAST = 21, 48        # v ČR vysílá DVB-T2 v kanálech 21–48 (pásmo 700 MHz je pro mobilní sítě)
MEASURE_S = 8                       # jak dlouho číst stav jednoho multiplexu
SCAN_S = 7                          # při hledání: zámek DVB-T2 trvá 1–3 s, rezerva na pomalejší tuner
QUALITY = {"poor": 1, "ok": 2, "good": 3}

_NUM = r"(-?\d+(?:[.,]\d+)?)"
_RE = {
    "signal_dbm": re.compile(r"Signal\s*=\s*" + _NUM + r"\s*dBm", re.I),
    "signal_pct": re.compile(r"Signal\s*=\s*" + _NUM + r"\s*%", re.I),
    "cn_db": re.compile(r"C/N\s*=\s*" + _NUM + r"\s*dB", re.I),
    "cn_pct": re.compile(r"C/N\s*=\s*" + _NUM + r"\s*%", re.I),
    "ucb": re.compile(r"UCB\s*=\s*(\d+)", re.I),
    "quality": re.compile(r"Quality\s*=\s*(Poor|Ok|Good)", re.I),
}


def channel_freq(ch: int) -> int:
    """Kmitočet středu kanálu UHF v Hz (Evropa, 8 MHz): K21 = 474 MHz."""
    return (306 + 8 * int(ch)) * 1_000_000


def channel_conf(ch: int) -> str:
    """Záznam pro ``dvbv5-zap -c`` – jen ladění multiplexu, bez konkrétní stanice."""
    return (f"[K{int(ch)}]\n\tDELIVERY_SYSTEM = DVBT2\n\tFREQUENCY = {channel_freq(ch)}\n"
            f"\tBANDWIDTH_HZ = 8000000\n\tINVERSION = AUTO\n")


def _f(s: str) -> float:
    return float(s.replace(",", "."))


def parse_zap(text: str, any_lock: bool = False) -> dict:
    """Výstup ``dvbv5-zap`` → jedno měření. Řádky se stavem se průměrují (medián),
    ``ucb`` je nárůst za dobu měření. Bez řádku se zámkem (Lock) je ``lock`` = 0 a nic dalšího.
    Řádky před prvním zámkem jsou ladění a nepočítají se; když zámek PAK víc ztrácel, než držel,
    je ``lock`` = 0 (obraz by se rozpadal). ``any_lock``: stačí jakýkoli zámek (hledání multiplexů)."""
    rows = []
    for line in text.splitlines():
        if not re.search(r"\b(Lock|Signal|C/N)\b", line, re.I):
            continue
        r = {"locked": bool(re.match(r"\s*Lock\b", line))}
        for key, rx in _RE.items():
            m = rx.search(line)
            if m:
                r[key] = QUALITY[m.group(1).lower()] if key == "quality" else _f(m.group(1))
        rows.append(r)
    first = next((i for i, r in enumerate(rows) if r["locked"]), None)
    if first is None:
        return {"lock": 0}
    rows = rows[first:]                      # před prvním zámkem se teprve ladí
    locked = [r for r in rows if r["locked"]]
    out: dict = {"lock": 1}
    for key in ("signal_dbm", "signal_pct", "cn_db", "cn_pct", "quality"):
        vals = [r[key] for r in locked if key in r]
        if vals:
            out[key] = round(statistics.median(vals), 1)
    ucb = [r["ucb"] for r in locked if "ucb" in r]
    if ucb:
        out["ucb"] = max(0, int(max(ucb) - min(ucb)))
    if not any_lock and len(locked) < len(rows) / 2:     # zámek během měření víc ztrácel, než držel
        out["lock"] = 0
    return out


def _text(x) -> str:
    """Výstup procesu: při vypršení času jsou to bajty nebo None (i s text=True)."""
    return x.decode(errors="replace") if isinstance(x, bytes) else (x or "")


def raw_output(ch: int, adapter: int = 0, seconds: int = MEASURE_S, zap: str | None = None) -> tuple[str, int | None]:
    """Spustí ``dvbv5-zap`` a vrátí (stdout + stderr, návratový kód; None = vypršel čas)."""
    zap = zap or shutil.which("dvbv5-zap")
    if not zap:
        raise FileNotFoundError("chybí dvbv5-zap (sudo apt install dvb-tools)")
    env = {**os.environ, "LC_ALL": "C", "LANG": "C"}      # anglický výstup a desetinná tečka
    with tempfile.TemporaryDirectory(prefix="hlidac-tv-") as tmp:
        conf = Path(tmp) / "kanaly.conf"
        conf.write_text(channel_conf(ch), encoding="utf-8")
        cmd = [zap, "-a", str(int(adapter)), "-c", str(conf), "-t", str(int(seconds)), f"K{int(ch)}"]
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=seconds + 15, errors="replace",
                               stdin=subprocess.DEVNULL, env=env)
        except subprocess.TimeoutExpired as exc:
            return _text(exc.stdout) + "\n" + _text(exc.stderr), None
    return _text(p.stdout) + "\n" + _text(p.stderr), p.returncode


def measure(ch: int, adapter: int = 0, seconds: int = MEASURE_S, zap: str | None = None,
            any_lock: bool = False) -> dict:
    """Naladí multiplex a vrátí ``parse_zap``. Chyba nástroje = ``{"lock": 0, "error": …}``."""
    try:
        out, code = raw_output(ch, adapter, seconds, zap)
    except FileNotFoundError as exc:
        return {"lock": 0, "error": str(exc) if "dvb-tools" in str(exc) else f"nelze spustit: {exc}"}
    except OSError as exc:
        return {"lock": 0, "error": str(exc)}
    res = parse_zap(out, any_lock)
    if not res.get("lock") and code not in (0, None):
        err = [line for line in out.strip().splitlines() if line.strip()]
        if err and not re.search(r"\b(Signal|C/N)\b", err[-1]):
            res["error"] = err[-1][:200]
    return res


def scan(adapter: int = 0, first: int = UHF_FIRST, last: int = UHF_LAST, zap: str | None = None,
         log=print) -> list[int]:
    """Projde kanály a vrátí ty, kde se tuner chytil (jednou při instalaci, ~2 min)."""
    found = []
    for ch in range(first, last + 1):
        r = measure(ch, adapter, SCAN_S, zap, any_lock=True)
        if r.get("error") and "chybí dvbv5-zap" in r["error"]:
            raise RuntimeError(r["error"])
        if r.get("lock"):
            found.append(ch)
            log(f"K{ch} ({channel_freq(ch) // 1_000_000} MHz): naladěno"
                + (f", C/N {r['cn_db']:g} dB" if "cn_db" in r else ""))
    return found


# ------------------------------------------------------------------ konfigurace a odeslání
def load_config(path: str) -> dict:
    p = Path(path)
    try:
        cfg = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cfg = {}
    if not isinstance(cfg, dict):
        cfg = {}
    changed = False
    if not isinstance(cfg.get("token"), str) or len(cfg["token"]) < 16:
        cfg["token"] = secrets.token_urlsafe(24)          # vlastní token; Hlídač ukládá jen jeho otisk
        changed = True
    for key, default in (("url", DEFAULT_URL), ("adapter", 0), ("channels", []), ("seconds", MEASURE_S)):
        if key not in cfg:
            cfg[key] = default
            changed = True
    cfg["channels"] = sorted({int(c) for c in cfg.get("channels") or [] if str(c).isdigit()
                              and UHF_FIRST <= int(c) <= 69})
    for key, default, lo, hi in (("adapter", 0, 0, 15), ("seconds", MEASURE_S, 2, 60)):   # poškozený soubor
        try:
            cfg[key] = min(hi, max(lo, int(cfg[key])))
        except (TypeError, ValueError):
            cfg[key] = default
    if changed:
        save_config(path, cfg)
    return cfg


def save_config(path: str, cfg: dict) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)     # obsahuje token
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    os.replace(tmp, p)


def send(url: str, token: str, ch: int, values: dict, timeout: float = 10) -> str:
    """Pošle jedno měření; vrací odpověď Hlídače ('ok', 'pending' = čeká na přijetí v GUI …)."""
    body = json.dumps({"sensor": f"tv-k{int(ch)}", "token": token,
                       "values": {k: v for k, v in values.items() if k != "error"},
                       "ts": int(time.time())}).encode()
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:      # noqa: S310 (adresa z konfigurace)
            return r.read(64).decode(errors="replace").strip()
    except urllib.error.HTTPError as exc:
        return f"HTTP {exc.code}"
    except (urllib.error.URLError, OSError) as exc:
        return f"nedostupné ({getattr(exc, 'reason', exc)})"


def run(cfg: dict, zap: str | None = None, log=print) -> int:
    """Jedno kolo měření všech multiplexů. Vrací počet odeslaných měření. Chyba u jednoho
    multiplexu nezastaví ostatní."""
    sent = 0
    for ch in cfg["channels"]:
        try:
            r = measure(ch, cfg["adapter"], cfg["seconds"], zap)
            if r.get("error"):
                log(f"K{ch}: {r['error']}")
            res = send(cfg["url"], cfg["token"], ch, r)
        except Exception as exc:              # noqa: BLE001 - jeden kanál nesmí shodit ostatní
            log(f"K{ch}: měření selhalo ({exc!r})")
            continue
        log(f"K{ch}: {json.dumps({k: v for k, v in r.items() if k != 'error'})} → {res}")
        sent += res in ("ok", "pending")
    return sent


@contextlib.contextmanager
def tuner_lock(config_path: str):
    """Jen jedno měření nebo hledání najednou (tuner by byl obsazený a hledání nic nenašlo)."""
    try:
        import fcntl
    except ImportError:                       # systém bez fcntl (ne Linux)
        yield
        return
    path = Path(config_path).with_name("tv.lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m hlidac.tv", description="Měření televizního signálu DVB-T2 pro Hlídač")
    ap.add_argument("prikaz", nargs="?", default="run", choices=("run", "scan", "show", "vypis"),
                    help="run = změřit a odeslat (výchozí), scan = najít multiplexy, show = vypsat nastavení, "
                         "vypis = surový výstup tuneru pro jeden kanál (--kanaly 21) k odladění")
    ap.add_argument("--config", default=os.environ.get("HLIDAC_TV_CONFIG", DEFAULT_CONFIG))
    ap.add_argument("--kanaly", help="ručně zadané kanály UHF, např. 21,34,40 (místo hledání)")
    a = ap.parse_args(argv)
    cfg = load_config(a.config)
    if a.prikaz == "show":
        print(json.dumps({k: v for k, v in cfg.items() if k != "token"}, ensure_ascii=False, indent=2))
        return 0
    if a.prikaz == "vypis":
        ch = int((re.findall(r"\d+", a.kanaly or "") or cfg["channels"] or [UHF_FIRST])[0])
        with tuner_lock(a.config):
            try:
                out, code = raw_output(ch, cfg["adapter"], cfg["seconds"])
            except OSError as exc:
                print(exc, file=sys.stderr)
                return 2
        print(f"# K{ch}, návratový kód {code}\n{out}\n# rozbor: {json.dumps(parse_zap(out))}")
        return 0
    if a.prikaz == "scan":
        if a.kanaly:
            chans = [int(x) for x in re.split(r"[,\s]+", a.kanaly) if x.isdigit()]
        else:
            print("Hledám multiplexy v kanálech 21–48 (asi 3–4 minuty)…")
            try:
                with tuner_lock(a.config):
                    chans = scan(cfg["adapter"])
            except RuntimeError as exc:
                print(exc, file=sys.stderr)
                return 2
        if not chans:                         # nic nenalezeno (obsazený tuner, odpojená anténa): nic nemazat
            print("Žádný multiplex se nenaladil – uložené kanály zůstávají: "
                  + (", ".join(f"K{c}" for c in cfg["channels"]) or "žádné") + ". Je tuner připojený k anténě?")
            return 1
        cfg["channels"] = sorted(set(chans))
        save_config(a.config, cfg)
        print("Uloženo kanálů: " + ", ".join(f"K{c}" for c in cfg["channels"]))
        return 0
    if not cfg["channels"]:
        print("Nejsou nastavené žádné multiplexy – spusť: python -m hlidac.tv scan", file=sys.stderr)
        return 1
    with tuner_lock(a.config):
        return 0 if run(cfg) else 1


if __name__ == "__main__":
    sys.exit(main())
