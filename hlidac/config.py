"""Konfigurace aplikace.

Hodnoty se čtou ze souboru ``hlidac.toml`` v datovém adresáři (HLIDAC_HOME,
výchozí ``./instance``). Chybějící klíče mají rozumné výchozí hodnoty.

Proměnné prostředí mají přednost před souborem:
  HLIDAC_DNS_LISTEN, HLIDAC_DNS_PORT  - adresa a port DNS senzoru
  HLIDAC_WEB_HOST, HLIDAC_WEB_PORT    - adresa a port webového GUI
  HLIDAC_DISCOVERY=0                  - nevyhledávat zařízení v síti (ping/ARP sken)
  HLIDAC_ZKUSEBNI=1                   - zkušební verze (python -m hlidac.zkusebni): upozornění v GUI,
                                        měření LTE a upozornění do mobilu se při startu vypnou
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
# Když router do 1 s neodpoví, pošle se mu tentýž dotaz znovu (a po 2 s ještě jednou) - ztracený
# paket tak nečeká celé 3 s. Celkový čas na odpověď (timeout) se tím neprodlužuje. false = vypnuto.
opakovat = true

[web]
# 127.0.0.1 = GUI jen z tohoto počítače. Pro přístup z jiných zařízení v síti
# nastav IP adresu tohoto počítače (Raspberry Pi s Hlídačem má "192.168.1.101").
host = "127.0.0.1"
port = 8080
# Jména, přes která GUI otevíráš (kromě IP adresy a localhost), např. ["hlidac.lan"].
# Stránka otevřená přes jiné jméno se odmítne (ochrana proti DNS rebindingu).
allowed_hosts = []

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
    dns_resend: bool = True        # [dns] opakovat: znovu poslat UDP dotaz po 1 a 2 s (uvnitř timeoutu)
    web_host: str = "127.0.0.1"
    web_port: int = 8080
    web_allowed_hosts: list[str] = field(default_factory=list)   # jména navíc k IP adresám a localhost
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
    """Datový adresář jen pro vlastníka (0700), soubory 0600 - databáze obsahuje heslo
    k routeru a token Telegramu."""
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


def _read_toml(home_path: Path, errors: list[str]) -> tuple[dict, str | None, dict]:
    """Načte hlidac.toml. Chyba v souboru (překlep při ruční úpravě) nesmí zastavit start -
    na Hlídači visí DNS celé domácnosti. Vrací (data, text souboru nebo None, poslední funkční
    verzi). Když soubor nejde načíst, data = poslední funkční verze, jinak {} (výchozí hodnoty).
    Chyba se zapíše do ``errors`` (ukáže se v GUI)."""
    toml_path = home_path / "hlidac.toml"
    try:
        last_good = tomllib.loads((home_path / LAST_GOOD).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
        last_good = {}
    try:
        if not toml_path.exists():
            toml_path.write_text(DEFAULT_TOML, encoding="utf-8")
        text = toml_path.read_text(encoding="utf-8")
        return tomllib.loads(text), text, last_good
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        errors.append(f"Soubor {toml_path.name} nejde načíst ({' '.join(str(exc).split())[:200]})")
        if last_good:
            errors.append("Hlídač běží s poslední funkční verzí konfigurace. Oprav soubor a restartuj Hlídač.")
        else:
            errors.append("Hlídač běží s výchozím nastavením. Oprav soubor a restartuj Hlídač.")
        return last_good, None, last_good


def _save_last_good(home_path: Path, text: str) -> None:
    """Pojistka pro příští start: jen soubor, který se načetl BEZ jediné chyby."""
    last_good = home_path / LAST_GOOD
    try:
        if not last_good.exists() or last_good.read_text(encoding="utf-8") != text:
            tmp = home_path / (LAST_GOOD + ".tmp")
            tmp.write_text(text, encoding="utf-8")
            os.replace(tmp, last_good)
    except OSError:
        pass


def load_config(home: str | os.PathLike | None = None) -> Config:
    home_path = Path(home or os.environ.get("HLIDAC_HOME", "instance")).resolve()
    home_path.mkdir(parents=True, exist_ok=True)
    errors: list[str] = []
    data, text, last_good = _read_toml(home_path, errors)
    secure_home(home_path)

    def section(name: str, src: dict | None = None) -> dict:
        v = (data if src is None else src).get(name, {})
        return v if isinstance(v, dict) else {}

    dns, web, disc = section("dns"), section("web"), section("discovery")
    alerts, ret, bak = section("alerts"), section("retention"), section("backup")

    cfg = Config(home=home_path)
    if not data:
        cfg.dns_listen = "auto"   # bez konfigurace: 0.0.0.0 by na Linuxu kolidovalo se systemd-resolved

    def val(key: str, raw, conv, default):
        """Převod jedné hodnoty. Vadná hodnota = hodnota z poslední funkční konfigurace
        (na Linuxu tam je skutečná brána, ne obecné 192.168.1.1), jinak výchozí + hláška."""
        if raw is None:
            return default
        try:
            return conv(raw)
        except (TypeError, ValueError, OverflowError):
            sec, _, name = key.partition(".")
            fb = section(sec, last_good).get(name)
            try:
                if fb is not None:
                    v = conv(fb)
                    errors.append(f"Vadná hodnota {key} = {str(raw)[:40]!r}, použita poslední funkční {v!r}.")
                    return v
            except (TypeError, ValueError, OverflowError):
                pass
            errors.append(f"Vadná hodnota {key} = {str(raw)[:40]!r}, použita výchozí {default!r}.")
            return default

    env = os.environ.get
    cfg.dns_listen = env("HLIDAC_DNS_LISTEN") or val("dns.listen", dns.get("listen"), _text, cfg.dns_listen)
    cfg.dns_port = val("dns.port", env("HLIDAC_DNS_PORT") or dns.get("port"), _port, cfg.dns_port)
    cfg.dns_upstream = val("dns.upstream", dns.get("upstream"), _upstreams, cfg.dns_upstream)
    cfg.dns_timeout = val("dns.timeout", dns.get("timeout"), _positive_float, cfg.dns_timeout)
    cfg.dns_resend = val("dns.opakovat", dns.get("opakovat"), _toml_bool, cfg.dns_resend)
    cfg.web_host = env("HLIDAC_WEB_HOST") or val("web.host", web.get("host"), _text, cfg.web_host)
    cfg.web_port = val("web.port", env("HLIDAC_WEB_PORT") or web.get("port"), _port, cfg.web_port)
    hosts = env("HLIDAC_WEB_ALLOWED_HOSTS")
    cfg.web_allowed_hosts = val("web.allowed_hosts", hosts.split(",") if hosts else web.get("allowed_hosts"),
                                _hostnames, [])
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
    if text is not None and not errors:
        _save_last_good(home_path, text)
    if cfg.trial:
        # Zkušební verze nesmí zasáhnout do sítě: bez proměnných prostředí jen lokálně,
        # na nestandardních portech (bez práv správce a firewallu) a bez skenu sítě.
        env = os.environ.get
        cfg.dns_listen = env("HLIDAC_DNS_LISTEN") or "127.0.0.1"
        cfg.dns_port = val("HLIDAC_DNS_PORT", env("HLIDAC_DNS_PORT") or TRIAL_DNS_PORT, _port, TRIAL_DNS_PORT)
        cfg.web_host = env("HLIDAC_WEB_HOST") or "127.0.0.1"
        cfg.web_port = val("HLIDAC_WEB_PORT", env("HLIDAC_WEB_PORT") or TRIAL_WEB_PORT, _port, TRIAL_WEB_PORT)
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


def _toml_bool(v) -> bool:
    """true/false z TOML (ne text, ne číslo) - jinak výchozí hodnota s hláškou."""
    if isinstance(v, bool):
        return v
    raise ValueError("čekám true nebo false")


def _positive_float(v) -> float:
    f = float(v)
    if not f > 0:
        raise ValueError(v)
    return f


def split_upstream(addr: str) -> tuple[str, int]:
    """'1.2.3.4' / '1.2.3.4:5353' / 'dns.example' -> (host, port). Stejné čtení jako DNS senzor,
    takže co projde tady, nemůže DNS senzor při startu shodit."""
    addr = _text(addr)
    if addr.count(":") == 1:
        host, port = addr.split(":")
        host = host.strip()
        if not host:
            raise ValueError(addr)
        return host, _port(port)
    if any(c.isspace() for c in addr):
        raise ValueError(addr)
    return addr, 53


def _hostnames(v) -> list[str]:
    items = [v] if isinstance(v, str) else list(v)
    out = []
    for x in items:
        x = _text(x).lower().rstrip(".")
        if any(c.isspace() or c in "/:@" for c in x):
            raise ValueError(x)
        out.append(x)
    return out


def _upstreams(v) -> list[str]:
    items = [v] if isinstance(v, str) else list(v)
    out = [_text(x) for x in items]
    if not out:
        raise ValueError(v)
    for x in out:
        split_upstream(x)
    return out


def _flag(env: str | None, default) -> bool:
    if env is None or env.strip() == "":
        return bool(default)
    return env.strip().lower() not in ("0", "false", "no", "ne", "off")
