"""Konfigurace aplikace.

Hodnoty se čtou ze souboru ``hlidac.toml`` v datovém adresáři (HLIDAC_HOME,
výchozí ``./instance``). Chybějící klíče mají rozumné výchozí hodnoty.

Proměnné prostředí mají přednost před souborem:
  HLIDAC_DNS_LISTEN, HLIDAC_DNS_PORT  - adresa a port DNS senzoru
  HLIDAC_WEB_HOST, HLIDAC_WEB_PORT    - adresa a port webového GUI
  HLIDAC_DISCOVERY=0                  - nevyhledávat zařízení v síti (ping/ARP sken)
  HLIDAC_ZKUSEBNI=1                   - zkušební verze (Vyzkouset.bat): upozornění v GUI,
                                        měření LTE a upozornění do mobilu se při startu vypnou
"""
from __future__ import annotations

import os
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_TOML = """\
# Konfigurace Hlídače. Po změně aplikaci restartuj.

[dns]
# Na jaké adrese poslouchá DNS senzor. 0.0.0.0 = všechna rozhraní,
# "auto" = IP adresa tohoto počítače v místní síti (na Linuxu nutné kvůli systemd-resolved).
listen = "0.0.0.0"
port = 53
# Kam se dotazy přeposílají. Výchozí je router (Archer MR600 = 192.168.1.1),
# který je pošle dál DNS serveru operátora - chování sítě se tak nemění.
upstream = ["192.168.1.1"]
timeout = 3.0

[web]
# 127.0.0.1 = GUI jen z tohoto počítače. Pro přístup z jiných zařízení v síti
# nastav IP adresu notebooku (např. "192.168.1.50").
host = "127.0.0.1"
port = 8080

[discovery]
# Prázdné = automaticky podle IP tohoto počítače (předpoklad masky /24).
subnet = ""
interval_seconds = 300
# false = nehledat zařízení v síti (žádné pingy na okolní adresy)
enabled = true

[alerts]
# Kolik dní se po prvním výskytu zařízení jeho nové domény jen "učí"
# (ukládají se, ale neupozorňuje se na ně).
learning_days = 3
# Upozorňovat i na nové domény z kategorií reklama/tracking?
# (bývá jich hodně - výchozí je ne, objeví se ale ve statistikách)
notify_ads_tracking = false

[retention]
raw_days = 30

[backup]
# Denní záloha databáze do složky "zalohy" v datovém adresáři; kolik posledních nechat.
enabled = true
keep = 7
"""


TRIAL_DNS_PORT = 53530
TRIAL_WEB_PORT = 8088


@dataclass
class Config:
    home: Path
    dns_listen: str = "0.0.0.0"
    dns_port: int = 53
    dns_upstream: list[str] = field(default_factory=lambda: ["192.168.1.1"])
    dns_timeout: float = 3.0
    web_host: str = "127.0.0.1"
    web_port: int = 8080
    discovery_subnet: str = ""
    discovery_interval: int = 300
    discovery_enabled: bool = True
    learning_days: int = 3
    notify_ads_tracking: bool = False
    retention_days: int = 30
    backup_enabled: bool = True
    backup_keep: int = 7
    trial: bool = False
    config_error: str | None = None  # vadný hlidac.toml: běží se s výchozími hodnotami

    @property
    def db_path(self) -> Path:
        return self.home / "hlidac.db"


def secure_home(home: Path) -> None:
    """Na Linuxu/macOS: datový adresář jen pro vlastníka (0700), soubory 0600.
    Databáze obsahuje heslo k routeru a token Telegramu - Windows verze spoléhá na to,
    že je v profilu uživatele (%LOCALAPPDATA%), tady to zajistí práva souborů."""
    if os.name != "posix":
        return
    try:
        if home.stat().st_uid != os.geteuid():
            return  # cizí adresář (např. root spouští import) - práva neměníme
        home.chmod(0o700)
        for f in home.iterdir():
            if f.is_file() and not f.is_symlink():
                f.chmod(0o600)
    except OSError:
        pass


LAST_GOOD = "hlidac.toml.posledni-platny"


def load_config(home: str | os.PathLike | None = None) -> Config:
    """Načte konfiguraci. Nikdy nevyhodí výjimku kvůli obsahu souboru ani proměnným prostředí:
    DNS celé domácnosti nesmí stát kvůli překlepu. Vadný soubor = poslední platná kopie
    (hlidac.toml.posledni-platny), jinak výchozí hodnoty; vadná hodnota = výchozí jen pro ten klíč.
    Chyby jsou v cfg.config_error."""
    home_path = Path(home or os.environ.get("HLIDAC_HOME", "instance")).resolve()
    errors: list[str] = []
    try:
        home_path.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        errors.append(f"datový adresář: {exc}")
    toml_path = home_path / "hlidac.toml"
    try:
        if not toml_path.exists():
            toml_path.write_text(DEFAULT_TOML, encoding="utf-8")
    except OSError as exc:
        errors.append(f"nelze zapsat {toml_path.name}: {exc}")
    secure_home(home_path)
    data: dict = {}
    try:
        text = toml_path.read_text(encoding="utf-8")
        data = tomllib.loads(text)
        try:
            (home_path / LAST_GOOD).write_text(text, encoding="utf-8")
        except OSError:
            pass
    except FileNotFoundError:
        pass
    except Exception as exc:
        errors.append(f"{toml_path.name}: {exc}")
        try:
            data = tomllib.loads((home_path / LAST_GOOD).read_text(encoding="utf-8"))
            errors.append("použita poslední platná konfigurace")
        except Exception:
            errors.append("použity výchozí hodnoty")
    cfg = _build(home_path, data, errors)
    cfg.config_error = "; ".join(errors)[:500] or None
    return cfg


def _valid_upstream(v) -> bool:
    if not isinstance(v, list) or not v:
        return False
    for item in v:
        if not isinstance(item, str) or not item.strip():
            return False
        host, _, port = item.strip().rpartition(":") if item.count(":") == 1 else (item, "", "")
        if port and not (port.isdigit() and 1 <= int(port) <= 65535):
            return False
    return True


def _port(v) -> int:
    v = int(v)
    if not 1 <= v <= 65535:
        raise ValueError(f"port {v} mimo rozsah 1–65535")
    return v


def _build(home_path: Path, data: dict, errors: list[str]) -> Config:
    cfg = Config(home=home_path)
    if sys.platform.startswith("linux"):
        cfg.dns_listen = "auto"  # 0.0.0.0:53 na Linuxu koliduje se systemd-resolved

    def sect(name: str) -> dict:
        v = data.get(name, {})
        if not isinstance(v, dict):
            errors.append(f"[{name}] není sekce")
            return {}
        return v

    def get(section: dict, sname: str, key: str, default, conv, env: str | None = None):
        raw = os.environ.get(env) if env else None
        src = f"proměnná {env}" if raw not in (None, "") else f"[{sname}] {key}"
        if raw in (None, ""):
            if key not in section:
                return default
            raw = section[key]
        try:
            return conv(raw)
        except Exception as exc:
            errors.append(f"{src}: {exc}")
            return default

    def text(v) -> str:
        if not isinstance(v, str) or not v.strip():
            raise ValueError("musí být text")
        return v.strip()

    def upstream(v) -> list[str]:
        if not _valid_upstream(v):
            raise ValueError("musí být neprázdný seznam adres, např. [\"192.168.1.1\"]")
        return [x.strip() for x in v]

    def positive(v) -> float:
        v = float(v)
        if v <= 0:
            raise ValueError("musí být kladné číslo")
        return v

    def boolean(v) -> bool:
        if not isinstance(v, bool):
            raise ValueError("musí být true nebo false")
        return v

    dns, web, disc = sect("dns"), sect("web"), sect("discovery")
    alerts, ret, bak = sect("alerts"), sect("retention"), sect("backup")
    cfg.dns_listen = get(dns, "dns", "listen", cfg.dns_listen, text, "HLIDAC_DNS_LISTEN")
    cfg.dns_port = get(dns, "dns", "port", cfg.dns_port, _port, "HLIDAC_DNS_PORT")
    cfg.dns_upstream = get(dns, "dns", "upstream", cfg.dns_upstream, upstream)
    cfg.dns_timeout = get(dns, "dns", "timeout", cfg.dns_timeout, positive)
    cfg.web_host = get(web, "web", "host", cfg.web_host, text, "HLIDAC_WEB_HOST")
    cfg.web_port = get(web, "web", "port", cfg.web_port, _port, "HLIDAC_WEB_PORT")
    cfg.discovery_subnet = get(disc, "discovery", "subnet", cfg.discovery_subnet, str)
    cfg.discovery_interval = get(disc, "discovery", "interval_seconds", cfg.discovery_interval, int)
    cfg.discovery_enabled = _flag(os.environ.get("HLIDAC_DISCOVERY"),
                                  get(disc, "discovery", "enabled", True, boolean))
    cfg.learning_days = get(alerts, "alerts", "learning_days", cfg.learning_days, int)
    cfg.notify_ads_tracking = get(alerts, "alerts", "notify_ads_tracking", cfg.notify_ads_tracking, boolean)
    cfg.retention_days = get(ret, "retention", "raw_days", cfg.retention_days, int)
    cfg.backup_enabled = get(bak, "backup", "enabled", cfg.backup_enabled, boolean)
    cfg.backup_keep = max(1, get(bak, "backup", "keep", cfg.backup_keep, int))
    cfg.trial = _flag(os.environ.get("HLIDAC_ZKUSEBNI"), False)
    if cfg.trial:
        # Zkušební verze nesmí zasáhnout do sítě: bez proměnných prostředí jen lokálně,
        # na nestandardních portech (bez práv správce a firewallu) a bez skenu sítě.
        cfg.dns_listen = get({}, "", "", "127.0.0.1", text, "HLIDAC_DNS_LISTEN")
        cfg.dns_port = get({}, "", "", TRIAL_DNS_PORT, _port, "HLIDAC_DNS_PORT")
        cfg.web_host = get({}, "", "", "127.0.0.1", text, "HLIDAC_WEB_HOST")
        cfg.web_port = get({}, "", "", TRIAL_WEB_PORT, _port, "HLIDAC_WEB_PORT")
        cfg.discovery_enabled = _flag(os.environ.get("HLIDAC_DISCOVERY"), False)
    return cfg


def _flag(env: str | None, default) -> bool:
    if env is None or env.strip() == "":
        return bool(default)
    return env.strip().lower() not in ("0", "false", "no", "ne", "off")
