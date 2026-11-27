//! Konfigurace aplikace.
//!
//! Hodnoty se čtou ze souboru `hlidac.toml` v datovém adresáři (`--home`,
//! proměnná `HLIDAC_HOME`, výchozí `./instance`). Chybějící klíče mají rozumné
//! výchozí hodnoty. Soubor je stejný jako u původní Python verze.

use std::path::{Path, PathBuf};

use anyhow::{Context, Result};
use serde::Serialize;

pub const DEFAULT_TOML: &str = r#"# Konfigurace Hlídače. Po změně aplikaci restartuj.

[dns]
# Na jaké adrese poslouchá DNS senzor. 0.0.0.0 = všechna rozhraní.
listen = "0.0.0.0"
port = 53
# Kam se dotazy přeposílají. Výchozí je router (Archer MR600 = 192.168.1.1),
# který je pošle dál DNS serveru operátora - chování sítě se tak nemění.
upstream = ["192.168.1.1"]
timeout = 3.0

[web]
# 127.0.0.1 = GUI jen z tohoto počítače. Pro přístup z jiných zařízení v síti
# nastav IP adresu počítače (např. "192.168.1.50") nebo "0.0.0.0".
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
"#;

#[derive(Debug, Clone, Serialize)]
pub struct Config {
    pub home: PathBuf,
    pub dns_listen: String,
    pub dns_port: u16,
    pub dns_upstream: Vec<String>,
    pub dns_timeout: f64,
    pub web_host: String,
    pub web_port: u16,
    pub discovery_subnet: String,
    pub discovery_interval: u64,
    pub learning_days: i64,
    pub notify_ads_tracking: bool,
    pub retention_days: i64,
}

impl Config {
    pub fn defaults(home: PathBuf) -> Self {
        Config {
            home,
            dns_listen: "0.0.0.0".into(),
            dns_port: 53,
            dns_upstream: vec!["192.168.1.1".into()],
            dns_timeout: 3.0,
            web_host: "127.0.0.1".into(),
            web_port: 8080,
            discovery_subnet: String::new(),
            discovery_interval: 300,
            learning_days: 3,
            notify_ads_tracking: false,
            retention_days: 30,
        }
    }

    pub fn db_path(&self) -> PathBuf {
        self.home.join("hlidac.db")
    }

    /// IP adresa prvního upstreamu (bez portu) - router.
    pub fn gateway(&self) -> Option<String> {
        self.dns_upstream.first().map(|u| split_host_port(u).0)
    }
}

/// "192.168.1.1" -> ("192.168.1.1", 53), "127.0.0.1:5353" -> ("127.0.0.1", 5353)
pub fn split_host_port(addr: &str) -> (String, u16) {
    if addr.matches(':').count() == 1 {
        if let Some((h, p)) = addr.split_once(':') {
            if let Ok(p) = p.parse() {
                return (h.to_string(), p);
            }
        }
    }
    (addr.to_string(), 53)
}

fn env_or<T: std::str::FromStr>(key: &str) -> Option<T> {
    std::env::var(key).ok().and_then(|v| v.parse().ok())
}

pub fn load_config(home: Option<&Path>) -> Result<Config> {
    let home = match home {
        Some(h) => h.to_path_buf(),
        None => std::env::var_os("HLIDAC_HOME").map(PathBuf::from).unwrap_or_else(|| "instance".into()),
    };
    std::fs::create_dir_all(&home).with_context(|| format!("Nelze vytvořit {}", home.display()))?;
    let home = std::fs::canonicalize(&home)?;
    let toml_path = home.join("hlidac.toml");
    if !toml_path.exists() {
        std::fs::write(&toml_path, DEFAULT_TOML)?;
    }
    let text = std::fs::read_to_string(&toml_path)?;
    let data: toml::Table = toml::from_str(&text).with_context(|| format!("Chyba v {}", toml_path.display()))?;
    let mut cfg = Config::defaults(home);
    apply(&mut cfg, &data);
    if let Some(p) = env_or("HLIDAC_DNS_PORT") {
        cfg.dns_port = p;
    }
    if let Some(p) = env_or("HLIDAC_WEB_PORT") {
        cfg.web_port = p;
    }
    Ok(cfg)
}

fn apply(cfg: &mut Config, data: &toml::Table) {
    let sect = |name: &str| data.get(name).and_then(|v| v.as_table()).cloned().unwrap_or_default();
    let dns = sect("dns");
    let web = sect("web");
    let disc = sect("discovery");
    let alerts = sect("alerts");
    let ret = sect("retention");

    let s = |t: &toml::Table, k: &str| t.get(k).and_then(|v| v.as_str()).map(str::to_string);
    let i = |t: &toml::Table, k: &str| t.get(k).and_then(|v| v.as_integer());
    let f = |t: &toml::Table, k: &str| t.get(k).and_then(|v| v.as_float().or(v.as_integer().map(|i| i as f64)));

    if let Some(v) = s(&dns, "listen") { cfg.dns_listen = v; }
    if let Some(v) = i(&dns, "port") { cfg.dns_port = v as u16; }
    if let Some(arr) = dns.get("upstream").and_then(|v| v.as_array()) {
        cfg.dns_upstream = arr.iter().filter_map(|v| v.as_str().map(str::to_string)).collect();
    } else if let Some(v) = s(&dns, "upstream") {
        cfg.dns_upstream = vec![v];
    }
    if let Some(v) = f(&dns, "timeout") { cfg.dns_timeout = v; }
    if let Some(v) = s(&web, "host") { cfg.web_host = v; }
    if let Some(v) = i(&web, "port") { cfg.web_port = v as u16; }
    if let Some(v) = s(&disc, "subnet") { cfg.discovery_subnet = v; }
    if let Some(v) = i(&disc, "interval_seconds") { cfg.discovery_interval = v.max(10) as u64; }
    if let Some(v) = i(&alerts, "learning_days") { cfg.learning_days = v; }
    if let Some(v) = alerts.get("notify_ads_tracking").and_then(|v| v.as_bool()) { cfg.notify_ads_tracking = v; }
    if let Some(v) = i(&ret, "raw_days") { cfg.retention_days = v; }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn default_toml_parses_to_defaults() {
        let data: toml::Table = toml::from_str(DEFAULT_TOML).unwrap();
        let mut cfg = Config::defaults("/x".into());
        apply(&mut cfg, &data);
        assert_eq!(cfg.dns_port, 53);
        assert_eq!(cfg.dns_upstream, vec!["192.168.1.1"]);
        assert_eq!(cfg.learning_days, 3);
    }

    #[test]
    fn host_port() {
        assert_eq!(split_host_port("127.0.0.1:5353"), ("127.0.0.1".into(), 5353));
        assert_eq!(split_host_port("192.168.1.1"), ("192.168.1.1".into(), 53));
    }
}
