//! DNS senzor: malý přeposílací DNS server, který si zapíše každý dotaz.
//!
//! Zařízení v síti se ptají Hlídače (router jim ho přidělí v DHCP jako DNS),
//! Hlídač dotaz zaznamená a beze změny přepošle na upstream (výchozí router).
//! Odpověď se vrací tak, jak přišla - monitoring nic neblokuje ani nemění.

use std::net::{IpAddr, SocketAddr};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use hickory_proto::op::{Message, ResponseCode};
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::{TcpListener, TcpStream, UdpSocket};
use tokio::time::timeout;

use crate::config::{Config, split_host_port};
use crate::db::now;
use crate::store::{QueryEvent, Recorder};

#[derive(Default, Debug)]
pub struct DnsStatus {
    pub running: AtomicBool,
    pub error: Mutex<Option<String>>,
    pub upstream_errors: AtomicU64,
}

impl DnsStatus {
    pub fn running(&self) -> bool {
        self.running.load(Ordering::Relaxed)
    }
    pub fn error(&self) -> Option<String> {
        self.error.lock().unwrap().clone()
    }
}

struct Forwarder {
    upstreams: Vec<SocketAddr>,
    timeout: Duration,
    recorder: Arc<Recorder>,
    status: Arc<DnsStatus>,
}

pub fn rcode_name(rc: ResponseCode) -> String {
    match u16::from(rc) {
        0 => "NOERROR".into(),
        1 => "FORMERR".into(),
        2 => "SERVFAIL".into(),
        3 => "NXDOMAIN".into(),
        4 => "NOTIMP".into(),
        5 => "REFUSED".into(),
        n => n.to_string(),
    }
}

fn resolve_upstreams(cfg: &Config) -> Vec<SocketAddr> {
    cfg.dns_upstream
        .iter()
        .filter_map(|u| {
            let (h, p) = split_host_port(u);
            h.parse::<IpAddr>().ok().map(|ip| SocketAddr::new(ip, p))
        })
        .collect()
}

fn client_ip(addr: SocketAddr) -> String {
    match addr.ip() {
        IpAddr::V6(v6) => v6.to_ipv4_mapped().map(|v4| v4.to_string()).unwrap_or_else(|| v6.to_string()),
        IpAddr::V4(v4) => v4.to_string(),
    }
}

impl Forwarder {
    async fn forward_udp(&self, req: &[u8], id: u16) -> Option<Vec<u8>> {
        for up in &self.upstreams {
            let bind: SocketAddr = if up.is_ipv4() { "0.0.0.0:0" } else { "[::]:0" }.parse().unwrap();
            let Ok(sock) = UdpSocket::bind(bind).await else { continue };
            if sock.send_to(req, up).await.is_err() {
                continue;
            }
            let mut buf = vec![0u8; 65535];
            let deadline = Instant::now() + self.timeout;
            loop {
                let left = deadline.saturating_duration_since(Instant::now());
                match timeout(left, sock.recv_from(&mut buf)).await {
                    Ok(Ok((n, from))) if from == *up && n >= 2 && u16::from_be_bytes([buf[0], buf[1]]) == id => {
                        buf.truncate(n);
                        return Some(buf);
                    }
                    Ok(Ok(_)) => continue, // cizí paket, čekáme dál
                    _ => break,
                }
            }
            tracing::debug!("Upstream {up} neodpověděl");
        }
        None
    }

    async fn forward_tcp(&self, req: &[u8]) -> Option<Vec<u8>> {
        for up in &self.upstreams {
            let fut = async {
                let mut s = TcpStream::connect(up).await?;
                s.write_all(&(req.len() as u16).to_be_bytes()).await?;
                s.write_all(req).await?;
                let len = s.read_u16().await? as usize;
                let mut buf = vec![0u8; len];
                s.read_exact(&mut buf).await?;
                Ok::<_, std::io::Error>(buf)
            };
            if let Ok(Ok(buf)) = timeout(self.timeout, fut).await {
                return Some(buf);
            }
        }
        None
    }

    /// Přepošle dotaz, zaznamená ho a vrátí odpověď pro klienta.
    async fn handle(&self, req: &[u8], client: SocketAddr, tcp: bool) -> Option<Vec<u8>> {
        let msg = Message::from_vec(req).ok()?;
        let t0 = Instant::now();
        let reply = if tcp { self.forward_tcp(req).await } else { self.forward_udp(req, msg.metadata.id).await };
        let (reply, rcode) = match reply {
            Some(r) => {
                let rc = Message::from_vec(&r).map(|m| rcode_name(m.metadata.response_code)).ok();
                (r, rc)
            }
            None => {
                self.status.upstream_errors.fetch_add(1, Ordering::Relaxed);
                let mut fail = Message::error_msg(msg.metadata.id, msg.metadata.op_code, ResponseCode::ServFail);
                fail.metadata.recursion_desired = msg.metadata.recursion_desired;
                fail.add_queries(msg.queries.iter().cloned());
                (fail.to_vec().ok()?, Some("SERVFAIL".into()))
            }
        };
        let latency = t0.elapsed().as_millis() as i64;
        let ip = client_ip(client);
        for q in &msg.queries {
            self.recorder.submit(QueryEvent {
                ts: now(),
                client_ip: ip.clone(),
                qname: q.name().to_ascii(),
                qtype: q.query_type().to_string(),
                rcode: rcode.clone(),
                latency_ms: Some(latency),
            });
        }
        Some(reply)
    }
}

/// Spustí DNS server (UDP + TCP). Chybu otevření portu uloží do stavu,
/// aplikace běží dál (GUI ukáže, co je špatně).
pub async fn start(cfg: &Config, recorder: Arc<Recorder>, status: Arc<DnsStatus>) {
    let addr = format!("{}:{}", cfg.dns_listen, cfg.dns_port);
    let udp = UdpSocket::bind(&addr).await;
    let tcp = TcpListener::bind(&addr).await;
    let (udp, tcp) = match (udp, tcp) {
        (Ok(u), Ok(t)) => (Arc::new(u), t),
        (Err(e), _) | (_, Err(e)) => {
            let msg = format!(
                "Nelze otevřít port {}: {e}. Má aplikace oprávnění pro port 53 (systemd služba / \
                 setcap)? Neobsazuje port jiný program (např. systemd-resolved, dnsmasq)?",
                cfg.dns_port
            );
            tracing::error!("{msg}");
            *status.error.lock().unwrap() = Some(msg);
            return;
        }
    };
    let fwd = Arc::new(Forwarder {
        upstreams: resolve_upstreams(cfg),
        timeout: Duration::from_secs_f64(cfg.dns_timeout.max(0.2)),
        recorder,
        status: status.clone(),
    });
    status.running.store(true, Ordering::Relaxed);
    tracing::info!("DNS senzor poslouchá na {addr} (upstream {})", cfg.dns_upstream.join(", "));

    // UDP
    {
        let fwd = fwd.clone();
        let udp = udp.clone();
        tokio::spawn(async move {
            let mut buf = vec![0u8; 4096];
            loop {
                let (n, client) = match udp.recv_from(&mut buf).await {
                    Ok(x) => x,
                    Err(e) => {
                        // Windows hlásí ICMP "port unreachable" jako chybu recv - ignorujeme
                        tracing::debug!("UDP recv: {e}");
                        continue;
                    }
                };
                let req = buf[..n].to_vec();
                let fwd = fwd.clone();
                let udp = udp.clone();
                tokio::spawn(async move {
                    if let Some(reply) = fwd.handle(&req, client, false).await {
                        let _ = udp.send_to(&reply, client).await;
                    }
                });
            }
        });
    }
    // TCP
    tokio::spawn(async move {
        loop {
            let Ok((mut stream, client)) = tcp.accept().await else { continue };
            let fwd = fwd.clone();
            tokio::spawn(async move {
                let work = async {
                    loop {
                        let len = stream.read_u16().await? as usize;
                        let mut req = vec![0u8; len];
                        stream.read_exact(&mut req).await?;
                        let Some(reply) = fwd.handle(&req, client, true).await else { break };
                        stream.write_all(&(reply.len() as u16).to_be_bytes()).await?;
                        stream.write_all(&reply).await?;
                    }
                    Ok::<_, std::io::Error>(())
                };
                let _ = timeout(Duration::from_secs(30), work).await;
            });
        }
    });
}
