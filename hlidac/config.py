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
    errors: list[str] = field(default_factory=list)   # problémy s hlidac.toml (zobrazí GUI)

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


LAST_GOOD = "hlidac.toml.posledni-funkcni"


def _read_toml(home_path: Path, errors: list[str]) -> dict:
    """Načte hlidac.toml. Chyba v souboru (překlep při ruční úpravě) nesmí zastavit start -
    na Hlídači visí DNS celé domácnosti. Pak se použije poslední funkční verze souboru,
    a když ani ta není, výchozí hodnoty. Chyba se zapíše do ``errors`` (ukáže se v GUI)."""
    toml_path = home_path / "hlidac.toml"
    last_good = home_path / LAST_GOOD
    try:
        if not toml_path.exists():
            toml_path.write_text(DEFAULT_TOML, encoding="utf-8")
        text = toml_path.read_text(encoding="utf-8")
        data = tomllib.loads(text)
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        errors.append(f"Soubor {toml_path.name} nejde načíst ({' '.join(str(exc).split())[:200]})")
        try:
            data = tomllib.loads(last_good.read_text(encoding="utf-8"))
            errors.append("Hlídač běží s poslední funkční verzí konfigurace. Oprav soubor a restartuj Hlídač.")
        except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
            errors.append("Hlídač běží s výchozím nastavením. Oprav soubor a restartuj Hlídač.")
            data = {}
        return data if isinstance(data, dict) else {}
    try:
        if not last_good.exists() or last_good.read_text(encoding="utf-8") != text:
            tmp = last_good.with_suffix(".tmp")
            tmp.write_text(text, encoding="utf-8")
            os.replace(tmp, last_good)
    except OSError:
        pass  # záloha konfigurace je jen pojistka
    return data


def load_config(home: str | os.PathLike | None = None) -> Config:
    home_path = Path(home or os.environ.get("HLIDAC_HOME", "instance")).resolve()
    home_path.mkdir(parents=True, exist_ok=True)
    errors: list[str] = []
    data = _read_toml(home_path, errors)
    secure_home(home_path)

    def section(name: str) -> dict:
        v = data.get(name, {})
        return v if isinstance(v, dict) else {}

    dns, web, disc = section("dns"), section("web"), section("discovery")
    alerts, ret, bak = section("alerts"), section("retention"), section("backup")

    cfg = Config(home=home_path)
    if not data and sys.platform.startswith("linux"):
        cfg.dns_listen = "auto"   # bez konfigurace: 0.0.0.0 by na Linuxu kolidovalo se systemd-resolved

    def val(key: str, raw, conv, default):
        """Převod jedné hodnoty; vadná hodnota = výchozí + hláška (ne pád celé aplikace)."""
        if raw is None:
            return default
        try:
            return conv(raw)
        except (TypeError, ValueError, OverflowError):
            errors.append(f"Vadná hodnota {key} = {str(raw)[:40]!r}, použita výchozí {default!r}.")
            return default

    env = os.environ.get
    cfg.dns_listen = env("HLIDAC_DNS_LISTEN") or val("dns.listen", dns.get("listen"), _text, cfg.dns_listen)
    cfg.dns_port = val("dns.port", env("HLIDAC_DNS_PORT") or dns.get("port"), _port, cfg.dns_port)
    cfg.dns_upstream = val("dns.upstream", dns.get("upstream"), _upstreams, cfg.dns_upstream)
    cfg.dns_timeout = val("dns.timeout", dns.get("timeout"), _positive_float, cfg.dns_timeout)
    cfg.web_host = env("HLIDAC_WEB_HOST") or val("web.host", web.get("host"), _text, cfg.web_host)
    cfg.web_port = val("web.port", env("HLIDAC_WEB_PORT") or web.get("port"), _port, cfg.web_port)
    cfg.discovery_subnet = val("discovery.subnet", disc.get("subnet"), str, cfg.discovery_subnet)
    cfg.discovery_interval = val("discovery.interval_seconds", disc.get("interval_seconds"),
                                 _positive_int, cfg.discovery_interval)
    cfg.discovery_enabled = _flag(env("HLIDAC_DISCOVERY"), disc.get("enabled", True))
    cfg.learning_days = val("alerts.learning_days", alerts.get("learning_days"), _nonneg_int, cfg.learning_days)
    cfg.notify_ads_tracking = bool(alerts.get("notify_ads_tracking", cfg.notify_ads_tracking))
    cfg.retention_days = val("retention.raw_days", ret.get("raw_days"), _positive_int, cfg.retention_days)
    cfg.backup_enabled = bool(bak.get("enabled", cfg.backup_enabled))
    cfg.backup_keep = max(1, val("backup.keep", bak.get("keep"), int, cfg.backup_keep))
    cfg.trial = _flag(env("HLIDAC_ZKUSEBNI"), False)
    cfg.errors = errors
    if cfg.trial:
        # Zkušební verze nesmí zasáhnout do sítě: bez proměnných prostředí jen lokálně,
        # na nestandardních portech (bez práv správce a firewallu) a bez skenu sítě.
        env = os.environ.get
        cfg.dns_listen = env("HLIDAC_DNS_LISTEN") or "127.0.0.1"
        cfg.dns_port = int(env("HLIDAC_DNS_PORT") or TRIAL_DNS_PORT)
        cfg.web_host = env("HLIDAC_WEB_HOST") or "127.0.0.1"
        cfg.web_port = int(env("HLIDAC_WEB_PORT") or TRIAL_WEB_PORT)
        cfg.discovery_enabled = _flag(env("HLIDAC_DISCOVERY"), False)
    return cfg


def _text(v) -> str:
    if not isinstance(v, str) or not v.strip():
        raise ValueError(v)
    return v.strip()


def _port(v) -> int:
    p = int(v)
    if not 1 <= p <= 65535:
        raise ValueError(v)
    return p


def _positive_int(v) -> int:
    n = int(v)
    if n <= 0:
        raise ValueError(v)
    return n


def _nonneg_int(v) -> int:
    n = int(v)
    if n < 0:
        raise ValueError(v)
    return n


def _positive_float(v) -> float:
    f = float(v)
    if not f > 0:
        raise ValueError(v)
    return f


def _upstreams(v) -> list[str]:
    items = [v] if isinstance(v, str) else list(v)
    out = [_text(x) for x in items]
    if not out:
        raise ValueError(v)
    return out


def _flag(env: str | None, default) -> bool:
    if env is None or env.strip() == "":
        return bool(default)
    return env.strip().lower() not in ("0", "false", "no", "ne", "off")
