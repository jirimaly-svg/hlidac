"""Hlídač jako aplikace: ikona v oznamovací oblasti (vedle hodin), bez okna konzole.

Spuštění: pythonw -m hlidac.tray [--home ADRESÁŘ]
(instalátor vytvoří zástupce "Hlídač" na ploše a v nabídce Start)

- server (DNS senzor + webové GUI) běží na pozadí
- dvojklik / "Otevřít Hlídač" otevře přehled v prohlížeči
- nová upozornění se zobrazí jako systémová notifikace Windows
- "Spouštět po přihlášení" přidá/odebere zástupce ve složce Po spuštění
"""
from __future__ import annotations

import argparse
import logging
import os
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from logging.handlers import RotatingFileHandler
from pathlib import Path

from hlidac import version_label

log = logging.getLogger("hlidac.tray")

APP_NAME = "Hlídač"
ICON_BLUE = (37, 99, 235)
OK_GREEN = (43, 138, 62)
BAD_RED = (201, 42, 42)


# ---------------------------------------------------------------- ikona

def make_icon(status_color=None, size: int = 64):
    """Ikona: modrý zaoblený čtverec s bílým okem, vpravo dole barevná tečka stavu."""
    from PIL import Image, ImageDraw

    s = size * 4  # kreslíme větší a zmenšíme = vyhlazené hrany
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((0, 0, s - 1, s - 1), radius=s // 5, fill=ICON_BLUE)
    # oko: dva oblouky + zornice
    m = s // 8
    d.ellipse((m, s * 0.28, s - m, s * 0.72), fill="white")
    d.ellipse((s * 0.36, s * 0.36, s * 0.64, s * 0.64), fill=ICON_BLUE)
    d.ellipse((s * 0.44, s * 0.44, s * 0.56, s * 0.56), fill="white")
    if status_color:
        r = s * 0.2
        d.ellipse((s - 2 * r - 4, s - 2 * r - 4, s - 4, s - 4), fill=status_color, outline="white", width=s // 32)
    return img.resize((size, size), Image.LANCZOS)


def write_ico(path: str | os.PathLike) -> None:
    img = make_icon(size=256)
    img.save(path, format="ICO", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])


# ---------------------------------------------------------------- autostart (Windows)

def _startup_lnk() -> Path | None:
    appdata = os.environ.get("APPDATA")
    if not appdata:
        return None
    return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / f"{APP_NAME}.lnk"


def autostart_enabled() -> bool:
    lnk = _startup_lnk()
    return bool(lnk and lnk.exists())


def create_shortcut(lnk: Path, target: str, args: str, workdir: str, icon: str | None) -> None:
    """Vytvoří .lnk zástupce přes WScript.Shell (bez dalších knihoven)."""
    def q(v: str) -> str:
        return v.replace("'", "''")
    ps = (
        "$s=(New-Object -ComObject WScript.Shell).CreateShortcut('" + q(str(lnk)) + "');"
        "$s.TargetPath='" + q(target) + "';$s.Arguments='" + q(args) + "';"
        "$s.WorkingDirectory='" + q(workdir) + "';"
        + ("$s.IconLocation='" + q(icon) + "';" if icon else "")
        + "$s.Description='Hlídač – monitor domácí sítě';$s.Save()"
    )
    subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
                   check=True, capture_output=True,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def set_autostart(enabled: bool, home: Path) -> None:
    lnk = _startup_lnk()
    if not lnk:
        return
    if enabled:
        exe = Path(sys.executable)
        pythonw = exe.with_name("pythonw.exe") if exe.name.lower() == "python.exe" else exe
        ico = home / "hlidac.ico"
        if not ico.exists():
            write_ico(ico)
        create_shortcut(lnk, str(pythonw), f'-m hlidac.tray --home "{home}"',
                        str(Path(__file__).resolve().parent.parent), str(ico))
    elif lnk.exists():
        lnk.unlink()


# ---------------------------------------------------------------- server ve vlákně

def port_in_use(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=0.5):
            return True
    except OSError:
        return False


def hlidac_answers(host: str, port: int) -> bool:
    """Odpovídá na portu opravdu Hlídač (hlavička X-Hlidac), ne jiný program?"""
    import urllib.error
    import urllib.request
    try:
        with urllib.request.urlopen(f"http://{host}:{port}/login", timeout=2) as r:
            return r.headers.get("X-Hlidac") == "1"
    except urllib.error.HTTPError as e:       # nouzový režim vrací 503
        return e.headers.get("X-Hlidac") == "1"
    except Exception:
        return False


def setup_logging(home: Path) -> None:
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    try:
        fh = RotatingFileHandler(home / "hlidac.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8")
        fh.setFormatter(fmt)
        root.addHandler(fh)
    except OSError:
        pass  # bez souboru s logem, Hlídač poběží i tak
    if sys.stderr is not None:  # pythonw nemá konzoli
        sh = logging.StreamHandler()
        sh.setFormatter(fmt)
        root.addHandler(sh)


class App:
    def __init__(self, home: str | None):
        from .__main__ import Services
        from .webserver import WebServer

        self.svc = Services(home, early_dns=True)   # DNS jako první, chyby zbytku ho neshodí
        self.home = self.svc.cfg.home
        host = "127.0.0.1" if self.svc.cfg.web_host in ("0.0.0.0", "::") else self.svc.cfg.web_host
        self.url = f"http://{'localhost' if host == '127.0.0.1' else host}:{self.svc.cfg.web_port}"
        self.svc.start()
        self.web = WebServer(self.svc)
        self.svc.web = self.web
        self.web.start()
        self.icon = None
        self._stop = threading.Event()
        self.last_alert_id = 0
        try:
            with self.svc.db.session() as conn:
                self.last_alert_id = conn.execute("SELECT COALESCE(MAX(id),0) FROM alerts").fetchone()[0]
        except Exception:
            log.exception("Upozornění nejde načíst (nouzový režim?)")

    def wait_ready(self, timeout: float = 15) -> bool:
        end = time.time() + timeout
        while time.time() < end:
            if self.web.started:
                return True
            time.sleep(0.1)
        return False

    def open_ui(self, *_):
        webbrowser.open(self.url)

    def status_text(self) -> str:
        if not self.svc.dns.running:
            return "DNS senzor NEBĚŽÍ – otevři Hlídač"
        if not self.svc.storage_ok:
            return "Nouzový režim: DNS běží, nic se nezaznamenává (viz hlidac.log)"
        return f"DNS běží · zpracováno {self.svc.recorder.processed} dotazů"

    def quit(self, icon, _item=None):
        self._stop.set()
        self.web.stop()
        try:
            self.svc.stop()
        finally:
            icon.stop()

    def toggle_autostart(self, _icon, _item):
        try:
            set_autostart(not autostart_enabled(), self.home)
        except Exception:
            log.exception("Nastavení automatického spuštění selhalo")

    def _watch(self):
        """Každých 15 s: barva ikony podle stavu + notifikace nových upozornění."""
        last_ok = None
        while not self._stop.wait(15):
            ok = self.svc.dns.running
            if ok != last_ok and self.icon:
                self.icon.icon = make_icon(OK_GREEN if ok else BAD_RED)
                last_ok = ok
            if self.icon:
                self.icon.title = f"{APP_NAME} – {self.status_text()}"[:127]
            if not self.svc.storage_ok:
                continue      # nouzový režim: databáze nejde otevřít, nehlásit to každých 15 s
            try:
                with self.svc.db.session() as conn:
                    rows = conn.execute(
                        "SELECT a.id, a.title, COALESCE(v.name, v.hostname, v.vendor, v.ip) AS device "
                        "FROM alerts a LEFT JOIN devices v ON v.id=a.device_id "
                        "WHERE a.id>? AND a.acknowledged=0 ORDER BY a.id", (self.last_alert_id,)
                    ).fetchall()
                if rows:
                    self.last_alert_id = rows[-1]["id"]
                    if len(rows) == 1:
                        r = rows[0]
                        msg = f"{r['device']}: {r['title']}" if r["device"] else r["title"]
                    else:
                        msg = f"{len(rows)} nových upozornění – otevři Hlídač"
                    if self.icon and getattr(self.icon, "HAS_NOTIFICATION", True):
                        self.icon.notify(msg[:250], APP_NAME)
            except Exception:
                log.exception("Kontrola upozornění selhala")

    def run(self):
        import pystray

        menu = pystray.Menu(
            pystray.MenuItem("Otevřít Hlídač", self.open_ui, default=True),
            pystray.MenuItem(lambda _i: self.status_text(), None, enabled=False),
            pystray.MenuItem("Verze " + version_label(), None, enabled=False),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Spouštět po přihlášení", self.toggle_autostart,
                             checked=lambda _i: autostart_enabled(),
                             visible=sys.platform == "win32"),
            pystray.MenuItem("Otevřít složku s daty", lambda *_: _open_folder(self.home)),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Ukončit Hlídač", self.quit),
        )
        ok = self.svc.dns.running
        self.icon = pystray.Icon("hlidac", make_icon(OK_GREEN if ok else BAD_RED),
                                 f"{APP_NAME} – {self.status_text()}"[:127], menu)
        threading.Thread(target=self._watch, name="tray-watch", daemon=True).start()

        def on_ready(icon):
            icon.visible = True
            if self.wait_ready():
                self.open_ui()
                if not self.svc.dns.running:
                    icon.notify(self.svc.dns.error or "DNS senzor neběží", APP_NAME)
        self.icon.run(setup=on_ready)


def _open_folder(path: Path) -> None:
    if sys.platform == "win32":
        os.startfile(path)  # type: ignore[attr-defined]
    else:
        subprocess.Popen(["xdg-open", str(path)])


def main() -> None:
    parser = argparse.ArgumentParser(prog="hlidac.tray")
    parser.add_argument("--home", help="datový adresář")
    parser.add_argument("--write-icon", metavar="SOUBOR.ico", help="jen uloží ikonu a skončí")
    parser.add_argument("--autostart", choices=["on", "off"], help="jen zapne/vypne spouštění po přihlášení")
    args = parser.parse_args()

    if args.write_icon:
        write_ico(args.write_icon)
        return

    from .config import load_config
    cfg = load_config(args.home)
    if args.autostart:
        set_autostart(args.autostart == "on", cfg.home)
        return

    setup_logging(cfg.home)
    # Druhé spuštění: Hlídač už běží -> jen otevřeme prohlížeč
    host = "127.0.0.1" if cfg.web_host in ("0.0.0.0", "::") else cfg.web_host
    if port_in_use(host, cfg.web_port):
        if hlidac_answers(host, cfg.web_port):
            log.info("Hlídač už běží, otevírám prohlížeč")
            webbrowser.open(f"http://localhost:{cfg.web_port}")
            return
        # Port drží jiný program: DNS musí běžet i tak, web se bude zkoušet spustit znovu
        log.warning("Port %s drží jiný program než Hlídač - spouštím Hlídač, web počká", cfg.web_port)

    log.info("Spouštím Hlídač jako aplikaci v oznamovací oblasti")
    try:
        App(args.home).run()
    except Exception:
        log.exception("Hlídač spadl")
        raise


if __name__ == "__main__":
    main()
