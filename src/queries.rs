//! Čtecí dotazy pro GUI, API a (později) AI nástroje.
//!
//! Vše je jen SELECT. Stejné funkce budou ve fázi 4 vystaveny jako nástroje
//! pro lokální AI (Ollama), aby model pracoval s přesnými čísly.

use std::collections::BTreeMap;

use anyhow::Result;
use rusqlite::types::Value as SqlValue;
use rusqlite::{Connection, params, params_from_iter};
use serde_json::{Map, Value, json};

use crate::categorize::{is_privacy, privacy_sql};
use crate::db::{Row, now, row, rows, scalar};

fn round1(x: f64) -> f64 {
    (x * 10.0).round() / 10.0
}

fn pct(part: i64, total: i64) -> f64 {
    if total > 0 { round1(100.0 * part as f64 / total as f64) } else { 0.0 }
}

pub fn summary(conn: &Connection, hours: i64) -> Result<Value> {
    let since = now() - hours * 3600;
    let total = scalar(conn, "SELECT COUNT(*) FROM dns_queries WHERE ts>=?", [since])?;
    let priv_ = scalar(
        conn,
        &format!(
            "SELECT COUNT(*) FROM dns_queries q JOIN domains d ON d.id=q.domain_id \
             WHERE q.ts>=? AND d.category IN {}",
            privacy_sql()
        ),
        [since],
    )?;
    Ok(json!({
        "queries": total,
        "privacy_queries": priv_,
        "privacy_pct": pct(priv_, total),
        "devices": scalar(conn, "SELECT COUNT(*) FROM devices", [])?,
        "online": scalar(conn, "SELECT COUNT(*) FROM devices WHERE last_seen>=?", [now() - 900])?,
        "unread_alerts": scalar(conn, "SELECT COUNT(*) FROM alerts WHERE acknowledged=0", [])?,
        "new_domains": scalar(conn, "SELECT COUNT(DISTINCT etld1) FROM domains WHERE first_seen>=?", [since])?,
        "hours": hours,
    }))
}

/// Počet dotazů po hodinách, rozdělený na kategorie soukromí a ostatní.
pub fn timeline(conn: &Connection, hours: i64, device_id: Option<i64>) -> Result<Value> {
    let end_bucket = (now() / 3600) * 3600;
    let start = end_bucket - (hours - 1) * 3600;
    let mut p: Vec<SqlValue> = vec![start.into()];
    let mut dev_sql = "";
    if let Some(d) = device_id {
        dev_sql = " AND q.device_id=?";
        p.push(d.into());
    }
    let data = rows(
        conn,
        &format!(
            "SELECT (q.ts/3600)*3600 AS b, d.category AS c, COUNT(*) AS n \
             FROM dns_queries q JOIN domains d ON d.id=q.domain_id WHERE q.ts>=?{dev_sql} GROUP BY b, c"
        ),
        params_from_iter(p),
    )?;
    let buckets: Vec<i64> = (0..hours).map(|i| start + i * 3600).collect();
    let mut series: BTreeMap<String, Vec<i64>> = BTreeMap::new();
    for r in data {
        let c = r["c"].as_str().unwrap_or("");
        let cat = if is_privacy(c) { c.to_string() } else { "other".to_string() };
        let b = r["b"].as_i64().unwrap_or(0);
        let arr = series.entry(cat).or_insert_with(|| vec![0; hours as usize]);
        if b >= start && (b - start) % 3600 == 0 {
            let i = ((b - start) / 3600) as usize;
            if i < arr.len() {
                arr[i] += r["n"].as_i64().unwrap_or(0);
            }
        }
    }
    Ok(json!({"buckets": buckets, "series": series}))
}

pub fn top_devices(conn: &Connection, hours: i64, limit: i64) -> Result<Vec<Row>> {
    let since = now() - hours * 3600;
    let mut out = rows(
        conn,
        &format!(
            "SELECT v.id, v.name, v.hostname, v.vendor, v.ip, v.key, v.type, COUNT(*) AS n, \
             SUM(CASE WHEN d.category IN {} THEN 1 ELSE 0 END) AS p \
             FROM dns_queries q JOIN devices v ON v.id=q.device_id JOIN domains d ON d.id=q.domain_id \
             WHERE q.ts>=? GROUP BY v.id ORDER BY n DESC LIMIT ?",
            privacy_sql()
        ),
        params![since, limit],
    )?;
    for r in &mut out {
        let n = r["n"].as_i64().unwrap_or(0);
        let p = r["p"].as_i64().unwrap_or(0);
        r.insert("privacy_pct".into(), json!(pct(p, n)));
    }
    Ok(out)
}

pub fn top_domains(
    conn: &Connection,
    hours: i64,
    device_id: Option<i64>,
    category: Option<&str>,
    limit: i64,
) -> Result<Vec<Row>> {
    let since = now() - hours * 3600;
    let mut wh = vec!["q.ts>=?".to_string()];
    let mut p: Vec<SqlValue> = vec![since.into()];
    if let Some(d) = device_id {
        wh.push("q.device_id=?".into());
        p.push(d.into());
    }
    match category {
        Some("privacy") => wh.push(format!("d.category IN {}", privacy_sql())),
        Some(c) if !c.is_empty() => {
            wh.push("d.category=?".into());
            p.push(c.to_string().into());
        }
        _ => {}
    }
    p.push(limit.into());
    // seskupeno podle (eTLD+1, kategorie): samsung.com se může objevit jako
    // 'ads' (ads.samsung.com) i 'os' (ostatní subdomény) - to je správně
    rows(
        conn,
        &format!(
            "SELECT d.etld1, d.category, MAX(d.vendor) AS vendor, COUNT(*) AS n, \
             COUNT(DISTINCT q.device_id) AS devices, MIN(d.first_seen) AS first_seen, \
             COUNT(DISTINCT d.id) AS subdomains \
             FROM dns_queries q JOIN domains d ON d.id=q.domain_id \
             WHERE {} GROUP BY d.etld1, d.category ORDER BY n DESC LIMIT ?",
            wh.join(" AND ")
        ),
        params_from_iter(p),
    )
}

pub fn category_breakdown(conn: &Connection, hours: i64, device_id: Option<i64>) -> Result<Map<String, Value>> {
    let since = now() - hours * 3600;
    let mut p: Vec<SqlValue> = vec![since.into()];
    let mut dev_sql = "";
    if let Some(d) = device_id {
        dev_sql = " AND q.device_id=?";
        p.push(d.into());
    }
    let data = rows(
        conn,
        &format!(
            "SELECT d.category, COUNT(*) AS n FROM dns_queries q JOIN domains d ON d.id=q.domain_id \
             WHERE q.ts>=?{dev_sql} GROUP BY d.category ORDER BY n DESC"
        ),
        params_from_iter(p),
    )?;
    Ok(data
        .into_iter()
        .map(|r| (r["category"].as_str().unwrap_or("").to_string(), r["n"].clone()))
        .collect())
}

/// Registrovatelné domény, které se v síti (nebo u zařízení) objevily poprvé.
pub fn new_domains(conn: &Connection, hours: i64, device_id: Option<i64>, limit: i64) -> Result<Vec<Row>> {
    let since = now() - hours * 3600;
    match device_id {
        None => rows(
            conn,
            "SELECT etld1, MIN(first_seen) AS first_seen, MIN(category) AS category, MAX(vendor) AS vendor \
             FROM domains GROUP BY etld1 HAVING MIN(first_seen)>=? ORDER BY first_seen DESC LIMIT ?",
            params![since, limit],
        ),
        Some(d) => rows(
            conn,
            "SELECT d.etld1, MIN(dd.first_seen) AS first_seen, MIN(d.category) AS category, MAX(d.vendor) AS vendor \
             FROM device_domains dd JOIN domains d ON d.id=dd.domain_id WHERE dd.device_id=? \
             GROUP BY d.etld1 HAVING MIN(dd.first_seen)>=? ORDER BY first_seen DESC LIMIT ?",
            params![d, since, limit],
        ),
    }
}

pub fn recent_queries(conn: &Connection, device_id: Option<i64>, limit: i64) -> Result<Vec<Row>> {
    let mut p: Vec<SqlValue> = vec![];
    let mut wh = "";
    if let Some(d) = device_id {
        wh = "WHERE q.device_id=?";
        p.push(d.into());
    }
    p.push(limit.into());
    rows(
        conn,
        &format!(
            "SELECT q.ts, q.qtype, q.rcode, q.client_ip, d.name AS domain, d.category, v.id AS device_id, \
             COALESCE(v.name, v.hostname, v.vendor, v.ip) AS device \
             FROM dns_queries q JOIN domains d ON d.id=q.domain_id LEFT JOIN devices v ON v.id=q.device_id \
             {wh} ORDER BY q.id DESC LIMIT ?"
        ),
        params_from_iter(p),
    )
}

pub fn alerts(conn: &Connection, only_unread: bool, limit: i64, device_id: Option<i64>) -> Result<Vec<Row>> {
    let mut wh: Vec<&str> = vec![];
    let mut p: Vec<SqlValue> = vec![];
    if only_unread {
        wh.push("a.acknowledged=0");
    }
    if let Some(d) = device_id {
        wh.push("a.device_id=?");
        p.push(d.into());
    }
    p.push(limit.into());
    let w = if wh.is_empty() { String::new() } else { format!("WHERE {}", wh.join(" AND ")) };
    rows(
        conn,
        &format!(
            "SELECT a.*, COALESCE(v.name, v.hostname, v.vendor, v.ip) AS device FROM alerts a \
             LEFT JOIN devices v ON v.id=a.device_id {w} ORDER BY a.ts DESC, a.id DESC LIMIT ?"
        ),
        params_from_iter(p),
    )
}

/// Souhrn aktivity zařízení - základ pro AI dotaz 'Co dnes dělala televize?'.
pub fn device_activity(conn: &Connection, device_id: i64, hours: i64) -> Result<Option<Value>> {
    let Some(dev) = row(conn, "SELECT * FROM devices WHERE id=?", [device_id])? else {
        return Ok(None);
    };
    Ok(Some(json!({
        "device": dev,
        "categories": category_breakdown(conn, hours, Some(device_id))?,
        "top_domains": top_domains(conn, hours, Some(device_id), None, 15)?,
        "new_domains": new_domains(conn, hours, Some(device_id), 30)?,
        "alerts": alerts(conn, false, 30, Some(device_id))?,
        "hours": hours,
    })))
}
