//! Zápis do databáze: zařízení, domény, DNS dotazy a upozornění.
//!
//! DNS dotazy zapisuje jedno vlákno (Recorder) v dávkách; discovery volá
//! `upsert_device` ve vlastní transakci.

use std::collections::HashMap;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::mpsc::{Receiver, RecvTimeoutError, SyncSender, TrySendError, sync_channel};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use anyhow::Result;
use rusqlite::{Connection, OptionalExtension, params};
use serde_json::json;

use crate::categorize::{Categorizer, etld1, normalize};
use crate::config::Config;
use crate::db::{Db, now};
use crate::netutil;

const SELF_IPS: &[&str] = &["127.0.0.1", "::1"];
const MAX_DOMAIN_ALERTS_PER_HOUR: u32 = 20;
const QUEUE_SIZE: usize = 100_000;
const SELF_NAME: &str = "Tento počítač (Hlídač)";

// ---------------------------------------------------------------- upozornění

pub fn add_alert(
    conn: &Connection,
    type_: &str,
    severity: &str,
    title: &str,
    device_id: Option<i64>,
    detail: Option<serde_json::Value>,
    ts: i64,
) -> Result<i64> {
    conn.execute(
        "INSERT INTO alerts(ts, device_id, type, severity, title, detail) VALUES(?,?,?,?,?,?)",
        params![ts, device_id, type_, severity, title, detail.map(|d| d.to_string())],
    )?;
    Ok(conn.last_insert_rowid())
}

// ---------------------------------------------------------------- zařízení

/// Najde nebo založí zařízení podle MAC (případně podle IP, když MAC neznáme).
pub fn upsert_device(
    conn: &Connection,
    ip: &str,
    mac: Option<&str>,
    ts: i64,
    is_self: bool,
    alert_new: bool,
) -> Result<i64> {
    let key = mac.map(str::to_string).unwrap_or_else(|| format!("ip-{ip}"));
    let existing: Option<i64> =
        conn.query_row("SELECT id FROM devices WHERE key=?", [&key], |r| r.get(0)).optional()?;
    let dev_id = match existing {
        Some(id) => {
            conn.execute("UPDATE devices SET ip=?, last_seen=MAX(last_seen, ?) WHERE id=?", params![ip, ts, id])?;
            id
        }
        None => {
            let vendor = mac.and_then(netutil::vendor_for_mac);
            let random = mac.is_some_and(netutil::is_random_mac);
            conn.execute(
                "INSERT INTO devices(key, mac, vendor, ip, is_self, random_mac, first_seen, last_seen, name) \
                 VALUES(?,?,?,?,?,?,?,?,?)",
                params![key, mac, vendor, ip, is_self as i64, random as i64, ts, ts, is_self.then_some(SELF_NAME)],
            )?;
            let id = conn.last_insert_rowid();
            if alert_new && !is_self {
                add_alert(
                    conn,
                    "new_device",
                    "warn",
                    &format!("Nové zařízení v síti ({ip})"),
                    Some(id),
                    Some(json!({"ip": ip, "mac": mac, "vendor": vendor})),
                    ts,
                )?;
            }
            id
        }
    };
    conn.execute(
        "INSERT INTO device_ips(device_id, ip, first_seen, last_seen) VALUES(?,?,?,?) \
         ON CONFLICT(device_id, ip) DO UPDATE SET last_seen=excluded.last_seen",
        params![dev_id, ip, ts, ts],
    )?;
    if mac.is_some() {
        merge_ip_placeholder(conn, ip, dev_id)?;
    }
    Ok(dev_id)
}

/// Starší verze mohla u 'Tento počítač' uložit MAC jiné síťové karty - opravíme ji.
pub fn fix_self_device(conn: &Connection, mac: &str, ip: &str) -> Result<()> {
    let row: Option<(i64, String)> = conn
        .query_row("SELECT id, key FROM devices WHERE is_self=1 ORDER BY id LIMIT 1", [], |r| {
            Ok((r.get(0)?, r.get(1)?))
        })
        .optional()?;
    let Some((id, key)) = row else { return Ok(()) };
    if key == mac {
        return Ok(());
    }
    let exists: Option<i64> = conn.query_row("SELECT 1 FROM devices WHERE key=?", [mac], |r| r.get(0)).optional()?;
    if exists.is_some() {
        return Ok(()); // záznam se správnou MAC už existuje, nic nepřepisujeme
    }
    conn.execute(
        "UPDATE devices SET key=?, mac=?, vendor=?, ip=?, random_mac=? WHERE id=?",
        params![mac, mac, netutil::vendor_for_mac(mac), ip, netutil::is_random_mac(mac) as i64, id],
    )?;
    Ok(())
}

/// Pokud jsme dřív zařízení znali jen podle IP, převedeme jeho data na MAC záznam.
fn merge_ip_placeholder(conn: &Connection, ip: &str, real_id: i64) -> Result<()> {
    let ph: Option<(i64, i64)> = conn
        .query_row("SELECT id, first_seen FROM devices WHERE key=?", [format!("ip-{ip}")], |r| {
            Ok((r.get(0)?, r.get(1)?))
        })
        .optional()?;
    let Some((pid, first_seen)) = ph else { return Ok(()) };
    if pid == real_id {
        return Ok(());
    }
    conn.execute("UPDATE dns_queries SET device_id=? WHERE device_id=?", params![real_id, pid])?;
    conn.execute("UPDATE alerts SET device_id=? WHERE device_id=?", params![real_id, pid])?;
    conn.execute(
        "INSERT INTO device_domains(device_id, domain_id, first_seen, last_seen, queries) \
         SELECT ?, domain_id, first_seen, last_seen, queries FROM device_domains WHERE device_id=? \
         ON CONFLICT(device_id, domain_id) DO UPDATE SET \
         first_seen=MIN(first_seen, excluded.first_seen), last_seen=MAX(last_seen, excluded.last_seen), \
         queries=queries+excluded.queries",
        params![real_id, pid],
    )?;
    conn.execute("UPDATE devices SET first_seen=MIN(first_seen, ?) WHERE id=?", params![first_seen, real_id])?;
    conn.execute("DELETE FROM devices WHERE id=?", [pid])?;
    Ok(())
}

// ---------------------------------------------------------------- DNS dotazy

#[derive(Debug, Clone)]
pub struct QueryEvent {
    pub ts: i64,
    pub client_ip: String,
    pub qname: String,
    pub qtype: String,
    pub rcode: Option<String>,
    pub latency_ms: Option<i64>,
}

#[derive(Default, Debug)]
pub struct RecorderStats {
    pub processed: AtomicU64,
    pub dropped: AtomicU64,
    pub queued: AtomicU64,
}

/// Fronta DNS událostí + zapisovací vlákno (dávkový zápis do SQLite).
pub struct Recorder {
    tx: SyncSender<QueryEvent>,
    pub stats: Arc<RecorderStats>,
    arp: Arc<Mutex<(HashMap<String, String>, Option<Instant>)>>,
}

struct Writer {
    db: Db,
    cfg: Config,
    categorizer: Arc<Categorizer>,
    stats: Arc<RecorderStats>,
    arp: Arc<Mutex<(HashMap<String, String>, Option<Instant>)>>,
    own_ip: String,
    own_mac: String,
    alert_budget: HashMap<(i64, i64), u32>,
}

impl Recorder {
    pub fn start(db: Db, cfg: Config, categorizer: Arc<Categorizer>) -> Recorder {
        let (tx, rx) = sync_channel(QUEUE_SIZE);
        let stats = Arc::new(RecorderStats::default());
        let arp = Arc::new(Mutex::new((HashMap::new(), None)));
        let mut w = Writer {
            db,
            cfg,
            categorizer,
            stats: stats.clone(),
            arp: arp.clone(),
            own_ip: netutil::local_ip(),
            own_mac: netutil::own_mac(),
            alert_budget: HashMap::new(),
        };
        std::thread::Builder::new()
            .name("recorder".into())
            .spawn(move || w.run(rx))
            .expect("vlákno recorder");
        Recorder { tx, stats, arp }
    }

    pub fn submit(&self, ev: QueryEvent) {
        match self.tx.try_send(ev) {
            Ok(()) => {
                self.stats.queued.fetch_add(1, Ordering::Relaxed);
            }
            Err(TrySendError::Full(_)) | Err(TrySendError::Disconnected(_)) => {
                self.stats.dropped.fetch_add(1, Ordering::Relaxed);
            }
        }
    }

    pub fn update_arp(&self, table: HashMap<String, String>) {
        *self.arp.lock().unwrap() = (table, Some(Instant::now()));
    }

    pub fn queue_len(&self) -> u64 {
        self.stats.queued.load(Ordering::Relaxed)
    }
}

impl Writer {
    fn run(&mut self, rx: Receiver<QueryEvent>) {
        loop {
            let first = match rx.recv_timeout(Duration::from_secs(1)) {
                Ok(ev) => ev,
                Err(RecvTimeoutError::Timeout) => continue,
                Err(RecvTimeoutError::Disconnected) => return,
            };
            let mut batch = vec![first];
            while batch.len() < 5000 {
                match rx.try_recv() {
                    Ok(ev) => batch.push(ev),
                    Err(_) => break,
                }
            }
            let n = batch.len() as u64;
            if let Err(e) = self.process(&batch) {
                tracing::error!("Zápis dávky DNS dotazů selhal: {e:#}");
            }
            self.stats.queued.fetch_sub(n, Ordering::Relaxed);
        }
    }

    fn mac_for(&self, ip: &str) -> Option<String> {
        let mut arp = self.arp.lock().unwrap();
        if let Some(m) = arp.0.get(ip) {
            return Some(m.clone());
        }
        let stale = arp.1.is_none_or(|t| t.elapsed() > Duration::from_secs(30));
        if stale {
            *arp = (netutil::read_arp_table(), Some(Instant::now()));
            return arp.0.get(ip).cloned();
        }
        None
    }

    fn process(&mut self, batch: &[QueryEvent]) -> Result<()> {
        let db = self.db.clone();
        db.session(|conn| {
            let mut dev_cache: HashMap<String, i64> = HashMap::new();
            for ev in batch {
                let is_self = SELF_IPS.contains(&ev.client_ip.as_str()) || ev.client_ip == self.own_ip;
                let dev_id = match dev_cache.get(&ev.client_ip) {
                    Some(id) => *id,
                    None => {
                        let (ip, mac) = if is_self {
                            (self.own_ip.clone(), Some(self.own_mac.clone()))
                        } else {
                            (ev.client_ip.clone(), self.mac_for(&ev.client_ip))
                        };
                        let id = upsert_device(conn, &ip, mac.as_deref(), ev.ts, is_self, true)?;
                        dev_cache.insert(ev.client_ip.clone(), id);
                        id
                    }
                };
                self.record(conn, dev_id, ev)?;
                self.stats.processed.fetch_add(1, Ordering::Relaxed);
            }
            Ok(())
        })
    }

    fn record(&mut self, conn: &Connection, device_id: i64, ev: &QueryEvent) -> Result<()> {
        let name = normalize(&ev.qname);
        if name.is_empty() {
            return Ok(());
        }
        let row: Option<(i64, String, String)> = conn
            .query_row("SELECT id, etld1, category FROM domains WHERE name=?", [&name], |r| {
                Ok((r.get(0)?, r.get(1)?, r.get(2)?))
            })
            .optional()?;
        let (dom_id, dom_etld1, category) = match row {
            Some((id, e, c)) => {
                conn.execute("UPDATE domains SET last_seen=? WHERE id=?", params![ev.ts, id])?;
                (id, e, c)
            }
            None => {
                let m = self.categorizer.categorize(&name);
                let e = etld1(&name);
                conn.execute(
                    "INSERT INTO domains(name, etld1, category, category_source, vendor, first_seen, last_seen) \
                     VALUES(?,?,?,?,?,?,?)",
                    params![name, e, m.category, m.source, m.vendor, ev.ts, ev.ts],
                )?;
                (conn.last_insert_rowid(), e, m.category)
            }
        };

        let known: Option<i64> = conn
            .query_row(
                "SELECT 1 FROM device_domains WHERE device_id=? AND domain_id=?",
                params![device_id, dom_id],
                |r| r.get(0),
            )
            .optional()?;
        if known.is_some() {
            conn.execute(
                "UPDATE device_domains SET last_seen=?, queries=queries+1 WHERE device_id=? AND domain_id=?",
                params![ev.ts, device_id, dom_id],
            )?;
        } else {
            // Je to pro zařízení nová *registrovatelná* doména (samsungacr.com)?
            let known_etld1: Option<i64> = conn
                .query_row(
                    "SELECT 1 FROM device_domains dd JOIN domains d ON d.id = dd.domain_id \
                     WHERE dd.device_id=? AND d.etld1=? LIMIT 1",
                    params![device_id, dom_etld1],
                    |r| r.get(0),
                )
                .optional()?;
            conn.execute(
                "INSERT INTO device_domains(device_id, domain_id, first_seen, last_seen, queries) VALUES(?,?,?,?,1)",
                params![device_id, dom_id, ev.ts, ev.ts],
            )?;
            if known_etld1.is_none() {
                self.maybe_alert_new_domain(conn, device_id, &name, &dom_etld1, &category, ev.ts)?;
            }
        }
        conn.execute(
            "INSERT INTO dns_queries(ts, device_id, client_ip, domain_id, qtype, rcode, latency_ms) \
             VALUES(?,?,?,?,?,?,?)",
            params![ev.ts, device_id, ev.client_ip, dom_id, ev.qtype, ev.rcode, ev.latency_ms],
        )?;
        Ok(())
    }

    fn maybe_alert_new_domain(
        &mut self,
        conn: &Connection,
        device_id: i64,
        name: &str,
        dom_etld1: &str,
        category: &str,
        ts: i64,
    ) -> Result<()> {
        if category == "local" {
            return Ok(());
        }
        let first_seen: i64 = conn.query_row("SELECT first_seen FROM devices WHERE id=?", [device_id], |r| r.get(0))?;
        let learning = ts - first_seen < self.cfg.learning_days * 86400;
        let severity = match category {
            "malware" => "high", // škodlivé hlásíme vždy, i v době učení
            _ if learning => return Ok(()),
            "ads" | "tracking" | "telemetry" => {
                if !self.cfg.notify_ads_tracking {
                    return Ok(());
                }
                "info"
            }
            "unknown" => "warn",
            _ => "info",
        };
        let hour = ts / 3600;
        let used = *self.alert_budget.get(&(device_id, hour)).unwrap_or(&0);
        if used >= MAX_DOMAIN_ALERTS_PER_HOUR && severity != "high" {
            return Ok(());
        }
        self.alert_budget.insert((device_id, hour), used + 1);
        if self.alert_budget.len() > 1000 {
            self.alert_budget.retain(|k, _| k.1 >= hour - 1);
        }
        add_alert(
            conn,
            "new_domain",
            severity,
            &format!("Nová doména {dom_etld1}"),
            Some(device_id),
            Some(json!({"domain": name, "etld1": dom_etld1, "category": category})),
            ts,
        )?;
        Ok(())
    }
}

// ---------------------------------------------------------------- údržba

pub fn apply_retention(db: &Db, days: i64) -> Result<usize> {
    let cutoff = now() - days * 86400;
    db.session(|conn| {
        let n = conn.execute("DELETE FROM dns_queries WHERE ts < ?", [cutoff])?;
        conn.execute("DELETE FROM alerts WHERE ts < ? AND acknowledged = 1", [cutoff])?;
        Ok(n)
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fix_self() {
        let dir = tempfile::tempdir().unwrap();
        let db = Db::new(dir.path().join("t.db"));
        db.init().unwrap();
        db.session(|c| {
            upsert_device(c, "192.168.1.100", Some("00:e0:4c:68:36:9a"), 1, true, true)?;
            fix_self_device(c, "ec:4c:8c:75:97:2f", "192.168.1.100")?;
            let (mac, name): (String, String) =
                c.query_row("SELECT mac, name FROM devices WHERE is_self=1", [], |r| Ok((r.get(0)?, r.get(1)?)))?;
            assert_eq!(mac, "ec:4c:8c:75:97:2f");
            assert_eq!(name, SELF_NAME);
            Ok(())
        })
        .unwrap();
    }

    #[test]
    fn placeholder_merges_into_mac_device() {
        let dir = tempfile::tempdir().unwrap();
        let db = Db::new(dir.path().join("t.db"));
        db.init().unwrap();
        db.session(|c| {
            let ph = upsert_device(c, "192.168.1.9", None, 10, false, false)?;
            c.execute("INSERT INTO alerts(ts, device_id, type, severity, title) VALUES(1, ?, 'x', 'info', 't')", [ph])?;
            let real = upsert_device(c, "192.168.1.9", Some("00:1a:11:aa:bb:cc"), 20, false, false)?;
            assert_ne!(ph, real);
            let n: i64 = c.query_row("SELECT COUNT(*) FROM devices", [], |r| r.get(0))?;
            assert_eq!(n, 1);
            let (fs, vendor): (i64, String) =
                c.query_row("SELECT first_seen, vendor FROM devices WHERE id=?", [real], |r| Ok((r.get(0)?, r.get(1)?)))?;
            assert_eq!(fs, 10);
            assert_eq!(vendor, "Google, Inc.");
            let a: i64 = c.query_row("SELECT device_id FROM alerts", [], |r| r.get(0))?;
            assert_eq!(a, real);
            Ok(())
        })
        .unwrap();
    }
}
