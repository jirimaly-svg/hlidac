//! Seznamy reklamních, trackingových a škodlivých domén.
//!
//! Stahují se POUZE na výslovný pokyn uživatele (tlačítko v Nastavení).
//! To je jediné odchozí spojení aplikace kromě přeposílání DNS dotazů.

use std::collections::HashSet;
use std::sync::LazyLock;
use std::time::Duration;

use anyhow::Result;
use regex::Regex;
use rusqlite::{OptionalExtension, params};
use serde::Deserialize;

use crate::categorize::Categorizer;
use crate::db::{Db, now};

const LISTS_JSON: &str = include_str!("../data/lists.json");

static DOMAIN_RE: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"^([a-z0-9_]([a-z0-9_-]{0,61}[a-z0-9_])?\.)+[a-z][a-z0-9-]{1,62}$").unwrap()
});
static IP_LIKE: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"^[\d.:]+$").unwrap());
const SKIP: &[&str] = &[
    "localhost", "localhost.localdomain", "local", "broadcasthost", "ip6-localhost", "ip6-loopback", "0.0.0.0",
];

/// Podporuje formát hosts, prostý seznam domén i Adblock (||domena^).
pub fn parse_list(text: &str) -> HashSet<String> {
    let mut out = HashSet::new();
    for raw in text.lines() {
        let line = raw.trim();
        if line.is_empty() || line.starts_with(['#', '!', ';', '[']) {
            continue;
        }
        let line = line.split('#').next().unwrap_or("").trim();
        let candidate = if let Some(rest) = line.strip_prefix("||") {
            rest.split('^').next().unwrap_or("")
        } else {
            let parts: Vec<&str> = line.split_whitespace().collect();
            match parts.as_slice() {
                [] => continue,
                [ip, dom, ..] if IP_LIKE.is_match(ip) => *dom,
                [first, ..] => *first,
            }
        };
        let dom = candidate.trim().trim_matches('.').to_lowercase();
        if dom.len() > 253 || SKIP.contains(&dom.as_str()) || !DOMAIN_RE.is_match(&dom) {
            continue;
        }
        out.insert(dom);
    }
    out
}

#[derive(Deserialize)]
struct SourceSeed {
    name: String,
    url: String,
    category: String,
}

pub fn seed_sources(db: &Db) -> Result<()> {
    let sources: Vec<SourceSeed> = serde_json::from_str(LISTS_JSON)?;
    db.session(|conn| {
        for s in &sources {
            // Při nové verzi aplikace se aktualizuje i URL/kategorie existujícího seznamu
            // (zapnutí/vypnutí uživatelem zůstává zachováno).
            conn.execute(
                "INSERT INTO list_sources(name, url, category) VALUES(?, ?, ?) \
                 ON CONFLICT(name) DO UPDATE SET url=excluded.url, category=excluded.category, \
                 last_error=CASE WHEN list_sources.url != excluded.url THEN NULL ELSE list_sources.last_error END",
                params![s.name, s.url, s.category],
            )?;
        }
        Ok(())
    })
}

pub async fn fetch(url: &str) -> Result<String> {
    let client = reqwest::Client::builder()
        .user_agent("hlidac-list-update")
        .timeout(Duration::from_secs(60))
        .build()?;
    let resp = client.get(url).send().await?.error_for_status()?;
    let bytes = resp.bytes().await?;
    Ok(String::from_utf8_lossy(&bytes).into_owned())
}

/// Stáhne a uloží jeden seznam. Vrací (počet domén, chyba).
pub async fn update_source(db: &Db, source_id: i64) -> (usize, Option<String>) {
    let src = db.session(|c| {
        Ok(c.query_row("SELECT name, url FROM list_sources WHERE id=?", [source_id], |r| {
            Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?))
        })
        .optional()?)
    });
    let (name, url) = match src {
        Ok(Some(x)) => x,
        Ok(None) => return (0, Some("Seznam neexistuje".into())),
        Err(e) => return (0, Some(e.to_string())),
    };
    let text = match fetch(&url).await {
        Ok(t) => t,
        Err(e) => {
            let err = format!("{e:#}");
            tracing::warn!("Aktualizace seznamu {name} selhala: {err}");
            let _ = db.session(|c| {
                c.execute("UPDATE list_sources SET last_error=? WHERE id=?", params![err, source_id])?;
                Ok(())
            });
            return (0, Some(err));
        }
    };
    match store_entries(db, source_id, &parse_list(&text)) {
        Ok(n) => {
            tracing::info!("Seznam {name}: {n} domén");
            (n, None)
        }
        Err(e) => (0, Some(e.to_string())),
    }
}

pub fn store_entries(db: &Db, source_id: i64, domains: &HashSet<String>) -> Result<usize> {
    db.session(|conn| {
        conn.execute("DELETE FROM list_entries WHERE source_id=?", [source_id])?;
        let mut stmt = conn.prepare("INSERT OR IGNORE INTO list_entries(domain, source_id) VALUES(?, ?)")?;
        for d in domains {
            stmt.execute(params![d, source_id])?;
        }
        conn.execute(
            "UPDATE list_sources SET last_updated=?, entries=?, last_error=NULL WHERE id=?",
            params![now(), domains.len() as i64, source_id],
        )?;
        Ok(domains.len())
    })
}

/// Přepočítá kategorie všech domén (kromě ručně nastavených). Vrací počet změněných.
pub fn recategorize_all(db: &Db, categorizer: &Categorizer) -> Result<usize> {
    db.session(|conn| {
        let mut changed = 0;
        let items: Vec<(i64, String, String)> = {
            let mut stmt = conn.prepare(
                "SELECT id, name, category FROM domains WHERE category_source IS NULL OR category_source != 'manual'",
            )?;
            stmt.query_map([], |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)))?.collect::<Result<_, _>>()?
        };
        let mut upd = conn.prepare(
            "UPDATE domains SET category=?, category_source=?, vendor=COALESCE(?, vendor) WHERE id=?",
        )?;
        for (id, name, category) in items {
            let m = categorizer.categorize(&name);
            if m.category != category {
                changed += 1;
            }
            upd.execute(params![m.category, m.source, m.vendor, id])?;
        }
        Ok(changed)
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parse_list_formats() {
        let text = "
# komentář
0.0.0.0 ads.example.com
127.0.0.1 tracker.example.net  # inline
0.0.0.0 localhost
plain.example.org
||adblock.example.io^
! adblock komentář
not a domain
192.168.1.1
";
        let got = parse_list(text);
        let want: HashSet<String> = ["ads.example.com", "tracker.example.net", "plain.example.org", "adblock.example.io"]
            .into_iter()
            .map(String::from)
            .collect();
        assert_eq!(got, want);
    }

    #[test]
    fn seed_sources_updates_url() {
        let dir = tempfile::tempdir().unwrap();
        let db = Db::new(dir.path().join("t.db"));
        db.init().unwrap();
        seed_sources(&db).unwrap();
        db.session(|c| {
            c.execute(
                "UPDATE list_sources SET url='https://old.example/x', last_error='HTTP 410', enabled=0 \
                 WHERE name LIKE 'URLhaus%'",
                [],
            )?;
            Ok(())
        })
        .unwrap();
        seed_sources(&db).unwrap();
        let (url, err, enabled): (String, Option<String>, i64) = db
            .session(|c| {
                Ok(c.query_row(
                    "SELECT url, last_error, enabled FROM list_sources WHERE name LIKE 'URLhaus%'",
                    [],
                    |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
                )?)
            })
            .unwrap();
        assert!(url.starts_with("https://malware-filter.gitlab.io/"));
        assert!(err.is_none());
        assert_eq!(enabled, 0);
    }
}
