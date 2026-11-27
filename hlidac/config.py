"""Konfigurace aplikace.

Hodnoty se čtou ze souboru ``hlidac.toml`` v datovém adresáři (HLIDAC_HOME,
výchozí ``./instance``). Chybějící klíče mají rozumné výchozí hodnoty.
"""
from __future__ import annotations

import os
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

[alerts]
# Kolik dní se po prvním výskytu zařízení jeho nové domény jen "učí"
# (ukládají se, ale neupozorňuje se na ně).
learning_days = 3
# Upozorňovat i na nové domény z kategorií reklama/tracking?
# (bývá jich hodně - výchozí je ne, objeví se ale ve statistikách)
notify_ads_tracking = false

[retention]
raw_days = 30
"""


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
    learning_days: int = 3
    notify_ads_tracking: bool = False
    retention_days: int = 30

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


def load_config(home: str | os.PathLike | None = None) -> Config:
    home_path = Path(home or os.environ.get("HLIDAC_HOME", "instance")).resolve()
    home_path.mkdir(parents=True, exist_ok=True)
    toml_path = home_path / "hlidac.toml"
    if not toml_path.exists():
        toml_path.write_text(DEFAULT_TOML, encoding="utf-8")
    secure_home(home_path)
    data = tomllib.loads(toml_path.read_text(encoding="utf-8"))

    dns = data.get("dns", {})
    web = data.get("web", {})
    disc = data.get("discovery", {})
    alerts = data.get("alerts", {})
    ret = data.get("retention", {})

    cfg = Config(home=home_path)
    cfg.dns_listen = dns.get("listen", cfg.dns_listen)
    cfg.dns_port = int(os.environ.get("HLIDAC_DNS_PORT", dns.get("port", cfg.dns_port)))
    cfg.dns_upstream = list(dns.get("upstream", cfg.dns_upstream))
    cfg.dns_timeout = float(dns.get("timeout", cfg.dns_timeout))
    cfg.web_host = web.get("host", cfg.web_host)
    cfg.web_port = int(os.environ.get("HLIDAC_WEB_PORT", web.get("port", cfg.web_port)))
    cfg.discovery_subnet = disc.get("subnet", cfg.discovery_subnet)
    cfg.discovery_interval = int(disc.get("interval_seconds", cfg.discovery_interval))
    cfg.learning_days = int(alerts.get("learning_days", cfg.learning_days))
    cfg.notify_ads_tracking = bool(alerts.get("notify_ads_tracking", cfg.notify_ads_tracking))
    cfg.retention_days = int(ret.get("raw_days", cfg.retention_days))
    return cfg
