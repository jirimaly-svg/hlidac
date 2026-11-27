//! Discovery: pravidelně hledá zařízení v síti (ARP) a doplňuje jejich jména.

use std::sync::mpsc::{Receiver, Sender, channel};
use std::sync::{Arc, Mutex};
use std::time::Duration;

use anyhow::Result;
use rusqlite::params;
use serde::Serialize;

use crate::config::Config;
use crate::db::{Db, now};
use crate::netutil;
use crate::store::{Recorder, upsert_device};

#[derive(Default, Debug, Clone, Serialize)]
pub struct DiscoveryState {
    pub subnet: Option<String>,
    pub last_scan: Option<i64>,
    pub last_count: usize,
    pub error: Option<String>,
}

pub struct Discovery {
    pub state: Arc<Mutex<DiscoveryState>>,
    wake: Mutex<Sender<()>>,
}

impl Discovery {
    pub fn start(db: Db, cfg: Config, recorder: Arc<Recorder>) -> Discovery {
        let (tx, rx) = channel();
        let state = Arc::new(Mutex::new(DiscoveryState {
            subnet: (!cfg.discovery_subnet.is_empty()).then(|| cfg.discovery_subnet.clone()),
            ..Default::default()
        }));
        let st = state.clone();
        std::thread::Builder::new()
            .name("discovery".into())
            .spawn(move || run(db, cfg, recorder, st, rx))
            .expect("vlákno discovery");
        Discovery { state, wake: Mutex::new(tx) }
    }

    pub fn scan_now(&self) {
        let _ = self.wake.lock().unwrap().send(());
    }

    pub fn snapshot(&self) -> DiscoveryState {
        self.state.lock().unwrap().clone()
    }
}

fn run(db: Db, cfg: Config, recorder: Arc<Recorder>, state: Arc<Mutex<DiscoveryState>>, wake: Receiver<()>) {
    loop {
        match scan(&db, &cfg, &recorder, &state) {
            Ok(n) => {
                let mut s = state.lock().unwrap();
                s.last_scan = Some(now());
                s.last_count = n;
                s.error = None;
            }
            Err(e) => {
                tracing::error!("Sken sítě selhal: {e:#}");
                state.lock().unwrap().error = Some(format!("{e:#}"));
            }
        }
        match wake.recv_timeout(Duration::from_secs(cfg.discovery_interval)) {
            Err(std::sync::mpsc::RecvTimeoutError::Disconnected) => return,
            _ => while wake.try_recv().is_ok() {},
        }
    }
}

pub fn scan(db: &Db, cfg: &Config, recorder: &Recorder, state: &Mutex<DiscoveryState>) -> Result<usize> {
    let subnet = if cfg.discovery_subnet.is_empty() { netutil::default_subnet() } else { cfg.discovery_subnet.clone() };
    state.lock().unwrap().subnet = Some(subnet.clone());
    netutil::poke_subnet(&subnet)?;
    let table = netutil::read_arp_table();
    recorder.update_arp(table.clone());
    let own_ip = netutil::local_ip();
    let own_mac = netutil::own_mac();
    let ts = now();
    let gw = cfg.gateway();
    let (found, missing) = db.session(|conn| {
        // Při úplně prvním skenu nehlásíme "nové zařízení" - všechno je nové.
        let first_run: i64 = conn.query_row("SELECT COUNT(*) FROM devices WHERE is_self=0", [], |r| r.get(0))?;
        let mut found = 0;
        for (ip, mac) in &table {
            if !netutil::in_subnet(ip, &subnet) {
                continue;
            }
            upsert_device(conn, ip, Some(mac), ts, *ip == own_ip, first_run > 0)?;
            found += 1;
        }
        upsert_device(conn, &own_ip, Some(&own_mac), ts, true, false)?;
        // Router (upstream DNS / brána) pojmenujeme, pokud ho uživatel nepřejmenoval
        if let Some(gw) = &gw {
            conn.execute(
                "UPDATE devices SET name='Router', type='router' WHERE ip=? AND name IS NULL AND is_self=0",
                [gw],
            )?;
        }
        let mut stmt = conn.prepare(
            "SELECT id, ip FROM devices WHERE hostname IS NULL AND ip IS NOT NULL AND last_seen >= ?",
        )?;
        let missing: Vec<(i64, String)> =
            stmt.query_map([ts - 3600], |r| Ok((r.get(0)?, r.get(1)?)))?.collect::<Result<_, _>>()?;
        Ok((found, missing))
    })?;
    if let Some(server) = cfg.dns_upstream.first() {
        for (id, ip) in missing {
            if let Some(name) = netutil::reverse_dns(&ip, server, Duration::from_secs(1)) {
                db.session(|c| {
                    c.execute("UPDATE devices SET hostname=? WHERE id=?", params![name, id])?;
                    Ok(())
                })?;
            }
        }
    }
    tracing::info!("Sken {subnet}: {found} zařízení");
    Ok(found)
}
