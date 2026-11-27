//! Síťové pomůcky: ARP tabulka, lokální IP, výrobce podle MAC.
//!
//! Nepotřebuje pcap ani práva správce: zařízení "probudíme" malým UDP
//! paketem (systém kvůli tomu sám udělá ARP dotaz) a pak čteme ARP tabulku
//! systému (`ip neigh` na Linuxu, `arp -a` na Windows).

use std::collections::HashMap;
use std::net::{IpAddr, Ipv4Addr, SocketAddr, UdpSocket};
use std::process::Command;
use std::sync::LazyLock;
use std::time::Duration;

use hickory_proto::op::{Message, MessageType, OpCode, Query};
use hickory_proto::rr::{Name, RData, RecordType};
use ipnet::Ipv4Net;
use regex::Regex;

static IP_RE: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"\b(\d{1,3}(?:\.\d{1,3}){3})\b").unwrap());
static MAC_RE: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"\b([0-9a-fA-F]{2}(?:[:-][0-9a-fA-F]{2}){5})\b").unwrap());

pub fn normalize_mac(mac: &str) -> String {
    mac.replace('-', ":").to_lowercase()
}

pub fn is_mac(s: &str) -> bool {
    s.len() == 17 && MAC_RE.is_match(s)
}

/// Vrátí {ip: mac}. Funguje pro `arp -a` (Windows v libovolném jazyce),
/// `arp -an` i `ip neigh` - hledá na řádku IP a MAC adresu.
pub fn parse_arp_output(text: &str) -> HashMap<String, String> {
    let mut table = HashMap::new();
    for line in text.lines() {
        let (Some(ip_m), Some(mac_m)) = (IP_RE.captures(line), MAC_RE.captures(line)) else {
            continue;
        };
        let ip = &ip_m[1];
        let mac = normalize_mac(&mac_m[1]);
        if mac == "ff:ff:ff:ff:ff:ff" || mac == "00:00:00:00:00:00" {
            continue;
        }
        let Ok(addr) = ip.parse::<Ipv4Addr>() else { continue };
        if addr.is_multicast() || ip.ends_with(".255") {
            continue;
        }
        table.insert(ip.to_string(), mac);
    }
    table
}

fn run(cmd: &str, args: &[&str]) -> Option<String> {
    let mut c = Command::new(cmd);
    c.args(args);
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        c.creation_flags(0x0800_0000); // CREATE_NO_WINDOW
    }
    let out = c.output().ok()?;
    Some(String::from_utf8_lossy(&out.stdout).into_owned())
}

pub fn read_arp_table() -> HashMap<String, String> {
    let cmds: &[(&str, &[&str])] =
        if cfg!(windows) { &[("arp", &["-a"])] } else { &[("ip", &["neigh"]), ("arp", &["-an"])] };
    for (cmd, args) in cmds {
        if let Some(out) = run(cmd, args) {
            return parse_arp_output(&out);
        }
    }
    HashMap::new()
}

/// IP rozhraní, přes které vede výchozí cesta. Nic se neodesílá
/// (UDP "connect" jen vybere trasu).
pub fn local_ip() -> String {
    UdpSocket::bind("0.0.0.0:0")
        .and_then(|s| {
            s.connect("192.0.2.1:9")?; // TEST-NET
            s.local_addr()
        })
        .map(|a| a.ip().to_string())
        .unwrap_or_else(|_| "127.0.0.1".into())
}

/// MAC adresa síťové karty, která má danou IP (Wi-Fi vs. Ethernet vs. virtuální).
pub fn mac_for_local_ip(ip: &str) -> Option<String> {
    let ip: IpAddr = ip.parse().ok()?;
    let ifaces = if_addrs::get_if_addrs().ok()?;
    let iface = ifaces.into_iter().find(|i| i.ip() == ip)?;
    let mac = mac_address::mac_address_by_name(&iface.name).ok().flatten()?;
    let mac = normalize_mac(&mac.to_string());
    (is_mac(&mac) && mac != "00:00:00:00:00:00").then_some(mac)
}

/// MAC karty, přes kterou jde provoz do sítě (tu vidí i router).
pub fn own_mac() -> String {
    if let Some(m) = mac_for_local_ip(&local_ip()) {
        return m;
    }
    mac_address::get_mac_address()
        .ok()
        .flatten()
        .map(|m| normalize_mac(&m.to_string()))
        .unwrap_or_else(|| "00:00:00:00:00:00".into())
}

pub fn subnet_hosts(subnet: &str) -> anyhow::Result<Vec<Ipv4Addr>> {
    let net: Ipv4Net = subnet.parse::<Ipv4Net>().or_else(|_| {
        subnet.parse::<Ipv4Addr>().map(|a| Ipv4Net::new(a, 32).unwrap())
    })?;
    let net = net.trunc();
    if net.prefix_len() < 22 {
        anyhow::bail!("Rozsah {subnet} je pro sken příliš velký (max /22)");
    }
    Ok(net.hosts().collect())
}

pub fn default_subnet() -> String {
    let ip: Ipv4Addr = local_ip().parse().unwrap_or(Ipv4Addr::LOCALHOST);
    Ipv4Net::new(ip, 24).unwrap().trunc().to_string()
}

pub fn in_subnet(ip: &str, subnet: &str) -> bool {
    match (ip.parse::<Ipv4Addr>(), subnet.parse::<Ipv4Net>()) {
        (Ok(a), Ok(n)) => n.contains(&a),
        _ => false,
    }
}

/// Pošle na každou adresu v rozsahu jeden UDP bajt na port 9 (discard).
/// Cílem je jen vyvolat ARP dotaz systému.
pub fn poke_subnet(subnet: &str) -> anyhow::Result<()> {
    let hosts = subnet_hosts(subnet)?;
    let sock = UdpSocket::bind("0.0.0.0:0")?;
    for h in hosts {
        let _ = sock.send_to(&[0u8], SocketAddr::from((h, 9)));
    }
    std::thread::sleep(Duration::from_millis(1500)); // čas na ARP odpovědi
    Ok(())
}

/// Lokálně spravovaná (náhodná/soukromá) MAC - telefony, novější Windows.
pub fn is_random_mac(mac: &str) -> bool {
    mac.split(':')
        .next()
        .and_then(|b| u8::from_str_radix(b, 16).ok())
        .is_some_and(|b| b & 0x02 != 0)
}

pub fn vendor_for_mac(mac: &str) -> Option<String> {
    if is_random_mac(mac) {
        return Some("Soukromá (náhodná) MAC".into());
    }
    oui_data::lookup(mac).map(|r| r.organization().to_string())
}

/// Jméno z reverzního DNS - ptáme se přímo routeru (zná jména z DHCP).
/// Dotaz jde rovnou na router, ne přes systém, aby se nelogoval jako provoz.
pub fn reverse_dns(ip: &str, server: &str, timeout: Duration) -> Option<String> {
    let addr: Ipv4Addr = ip.parse().ok()?;
    let o = addr.octets();
    let name = Name::from_ascii(format!("{}.{}.{}.{}.in-addr.arpa.", o[3], o[2], o[1], o[0])).ok()?;
    let mut msg = Message::new(rand::random(), MessageType::Query, OpCode::Query);
    msg.metadata.recursion_desired = true;
    msg.add_query(Query::query(name, RecordType::PTR));
    let sock = UdpSocket::bind("0.0.0.0:0").ok()?;
    sock.set_read_timeout(Some(timeout)).ok()?;
    let (host, port) = crate::config::split_host_port(server);
    sock.send_to(&msg.to_vec().ok()?, (host.as_str(), port)).ok()?;
    let mut buf = [0u8; 4096];
    let n = sock.recv(&mut buf).ok()?;
    let reply = Message::from_vec(&buf[..n]).ok()?;
    if reply.metadata.id != msg.metadata.id {
        return None;
    }
    reply.answers.iter().find_map(|rr| match &rr.data {
        RData::PTR(p) => {
            let s = p.0.to_ascii();
            let s = s.trim_end_matches('.');
            (!s.is_empty()).then(|| s.to_string())
        }
        _ => None,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    const WIN_ARP_CS: &str = "
Rozhraní: 192.168.1.50 --- 0x7
  Internetová adresa    Fyzická adresa        Typ
  192.168.1.1           50-c7-bf-11-22-33     dynamická
  192.168.1.23          7a-11-22-33-44-55     dynamická
  192.168.1.255         ff-ff-ff-ff-ff-ff     statická
  224.0.0.22            01-00-5e-00-00-16     statická
";
    const LINUX_NEIGH: &str = "
192.168.1.1 dev wlp2s0 lladdr 50:c7:bf:11:22:33 REACHABLE
192.168.1.40 dev wlp2s0 lladdr 00:1a:11:aa:bb:cc STALE
192.168.1.41 dev wlp2s0  FAILED
";

    fn map(pairs: &[(&str, &str)]) -> HashMap<String, String> {
        pairs.iter().map(|(a, b)| (a.to_string(), b.to_string())).collect()
    }

    #[test]
    fn arp_windows_czech() {
        assert_eq!(
            parse_arp_output(WIN_ARP_CS),
            map(&[("192.168.1.1", "50:c7:bf:11:22:33"), ("192.168.1.23", "7a:11:22:33:44:55")])
        );
    }

    #[test]
    fn arp_linux() {
        assert_eq!(
            parse_arp_output(LINUX_NEIGH),
            map(&[("192.168.1.1", "50:c7:bf:11:22:33"), ("192.168.1.40", "00:1a:11:aa:bb:cc")])
        );
    }

    #[test]
    fn random_mac_and_vendor() {
        assert!(is_random_mac("7a:11:22:33:44:55"));
        assert!(!is_random_mac("00:1a:11:aa:bb:cc"));
        assert_eq!(vendor_for_mac("00:1a:11:aa:bb:cc").as_deref(), Some("Google, Inc."));
        assert!(vendor_for_mac("7a:11:22:33:44:55").unwrap().starts_with("Soukromá"));
    }

    #[test]
    fn subnets() {
        assert_eq!(subnet_hosts("192.168.1.0/24").unwrap().len(), 254);
        assert!(subnet_hosts("10.0.0.0/8").is_err());
        assert!(in_subnet("192.168.1.7", "192.168.1.0/24"));
        assert!(!in_subnet("192.168.2.7", "192.168.1.0/24"));
    }

    #[test]
    fn own_mac_is_mac() {
        assert!(is_mac(&own_mac()));
    }
}
