//! Kategorizace domén.
//!
//! Priorita (první shoda vyhrává):
//!   1. ruční úprava v GUI (uložena přímo v tabulce domains, category_source='manual')
//!   2. nejspecifičtější shoda přípony domény; vlastní pravidla (data/rules.txt)
//!      a stažené seznamy podle pravidel v [`Categorizer::categorize`]
//!   3. 'unknown'

use std::collections::{HashMap, HashSet};
use std::sync::{Arc, RwLock};

use anyhow::Result;
use psl::Psl;
use rusqlite::Connection;

pub const CATEGORIES: &[(&str, &str)] = &[
    ("ads", "Reklama"),
    ("tracking", "Sledování"),
    ("telemetry", "Telemetrie"),
    ("malware", "Škodlivé"),
    ("social", "Sociální sítě"),
    ("streaming", "Streaming"),
    ("cloud", "Cloud"),
    ("cdn", "CDN"),
    ("update", "Aktualizace"),
    ("os", "Systémové služby"),
    ("local", "Místní síť"),
    ("unknown", "Neznámé"),
];

/// Kategorie, které považujeme za "nežádoucí" (sledování soukromí).
pub const PRIVACY_CATEGORIES: &[&str] = &["ads", "tracking", "telemetry", "malware"];

/// Zvýšit při změně logiky kategorizace -> při startu se domény překategorizují.
pub const CATEGORIZER_VERSION: &str = "2";

const TELEMETRY_WORDS: &[&str] = &["telemetry", "metrics", "metric", "diagnostics", "crashreport", "crashlytics"];
const TRACKING_WORDS: &[&str] = &["analytics", "tracking", "tracker", "pixel", "beacon"];
const ADS_WORDS: &[&str] = &["ads", "adserver", "adservice", "advertising", "adsystem"];

const RULES_TXT: &str = include_str!("../data/rules.txt");

pub fn is_category(c: &str) -> bool {
    CATEGORIES.iter().any(|(k, _)| *k == c)
}

pub fn is_privacy(c: &str) -> bool {
    PRIVACY_CATEGORIES.contains(&c)
}

/// SQL seznam pro `IN (...)`: ('ads','tracking',...)
pub fn privacy_sql() -> String {
    format!("('{}')", PRIVACY_CATEGORIES.join("','"))
}

fn list_priority(c: &str) -> u8 {
    match c {
        "malware" => 0,
        "telemetry" => 1,
        "tracking" => 2,
        "ads" => 3,
        _ => 9,
    }
}

pub fn normalize(name: &str) -> String {
    name.trim().trim_end_matches('.').to_lowercase()
}

/// Registrovatelná doména (eTLD+1): a.b.samsungacr.com -> samsungacr.com.
///
/// Používá jen ICANN část seznamu veřejných přípon (jako tldextract v Python
/// verzi), takže `x.cloudfront.net` -> `cloudfront.net`, ne `x.cloudfront.net`.
/// Neznámá přípona (např. `.local`) -> celé jméno.
pub fn etld1(name: &str) -> String {
    let labels: Vec<&str> = name.split('.').collect();
    if labels.len() < 2 || labels.iter().any(|l| l.is_empty()) {
        return name.to_string();
    }
    // Hledáme nejdelší ICANN příponu: začneme celou příponou podle seznamu
    // a soukromé (private) přípony zkracujeme, dokud nenarazíme na ICANN.
    let mut start = match psl::List.suffix(name.as_bytes()) {
        Some(s) if s.is_known() => labels.len() - s.as_bytes().split(|b| *b == b'.').count(),
        _ => return name.to_string(),
    };
    loop {
        let candidate = labels[start..].join(".");
        match psl::List.suffix(candidate.as_bytes()) {
            Some(s) if s.typ() == Some(psl::Type::Icann) && s.as_bytes() == candidate.as_bytes() => break,
            _ => {
                start += 1;
                if start >= labels.len() {
                    return name.to_string();
                }
            }
        }
    }
    if start == 0 {
        return name.to_string(); // jméno je samo veřejnou příponou
    }
    labels[start - 1..].join(".")
}

/// a.b.c.com -> a.b.c.com, b.c.com, c.com, com
pub fn suffixes(name: &str) -> impl Iterator<Item = &str> {
    let mut rest = Some(name);
    std::iter::from_fn(move || {
        let cur = rest?;
        rest = cur.split_once('.').map(|(_, r)| r);
        Some(cur)
    })
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Match {
    pub category: String,
    pub source: String,
    pub vendor: Option<String>,
}

impl Match {
    pub fn new(category: &str, source: &str, vendor: Option<String>) -> Self {
        Match { category: category.into(), source: source.into(), vendor }
    }
}

pub fn parse_rules(text: &str) -> HashMap<String, Match> {
    let mut rules = HashMap::new();
    for raw in text.lines() {
        let line = raw.split('#').next().unwrap_or("").trim();
        if line.is_empty() {
            continue;
        }
        let mut parts = line.splitn(2, char::is_whitespace);
        let cat = parts.next().unwrap_or("");
        let rest = parts.next().unwrap_or("").trim_start();
        let mut rest_parts = rest.splitn(2, char::is_whitespace);
        let domain = rest_parts.next().unwrap_or("");
        if domain.is_empty() || !is_category(cat) {
            continue;
        }
        let vendor = rest_parts.next().map(|v| v.trim().to_string()).filter(|v| !v.is_empty());
        rules.insert(normalize(domain), Match::new(cat, "rule", vendor));
    }
    rules
}

/// Drží pravidla a seznamy v paměti; seznamy jde za běhu přenačíst.
#[derive(Debug)]
pub struct Categorizer {
    rules: HashMap<String, Match>,
    lists: RwLock<Arc<HashMap<String, Match>>>,
}

impl Default for Categorizer {
    fn default() -> Self {
        Self::new()
    }
}

impl Categorizer {
    pub fn new() -> Self {
        Categorizer { rules: parse_rules(RULES_TXT), lists: RwLock::new(Arc::new(HashMap::new())) }
    }

    pub fn set_lists(&self, lists: HashMap<String, Match>) {
        *self.lists.write().unwrap() = Arc::new(lists);
    }

    pub fn load_lists(&self, conn: &Connection) -> Result<usize> {
        let mut lists: HashMap<String, Match> = HashMap::new();
        let mut stmt = conn.prepare(
            "SELECT e.domain, s.category, s.name FROM list_entries e \
             JOIN list_sources s ON s.id = e.source_id WHERE s.enabled = 1",
        )?;
        let mut q = stmt.query([])?;
        while let Some(r) = q.next()? {
            let domain: String = r.get(0)?;
            let category: String = r.get(1)?;
            let src: String = r.get(2)?;
            let replace = match lists.get(&domain) {
                None => true,
                Some(prev) => list_priority(&category) < list_priority(&prev.category),
            };
            if replace {
                lists.insert(domain, Match::new(&category, &format!("list:{src}"), None));
            }
        }
        let n = lists.len();
        self.set_lists(lists);
        Ok(n)
    }

    /// Pořadí rozhodování:
    ///   1. seznam říká malware -> malware (bezpečnost má přednost)
    ///   2. vlastní pravidlo s kategorií soukromí (reklama/sledování/telemetrie) -> pravidlo
    ///   3. přesnější shoda vyhrává: konkrétní záznam ze seznamu (ads.x.google.com)
    ///      přebije obecné pravidlo (google.com = os)
    ///   4. heuristika podle názvu (telemetry, metrics…) zpřesní seznamy,
    ///      které nerozlišují druh (StevenBlack = vše 'reklama')
    pub fn categorize(&self, name: &str) -> Match {
        let name = normalize(name);
        let lists = self.lists.read().unwrap().clone();
        let mut rule: Option<(&Match, usize)> = None;
        let mut lst: Option<(&Match, usize)> = None;
        for (depth, suf) in suffixes(&name).enumerate() {
            if rule.is_none() {
                if let Some(m) = self.rules.get(suf) {
                    rule = Some((m, depth));
                }
            }
            if lst.is_none() {
                if let Some(m) = lists.get(suf) {
                    lst = Some((m, depth));
                }
            }
        }
        if let Some((l, _)) = lst {
            if l.category == "malware" {
                return l.clone();
            }
        }
        if let Some((r, _)) = rule {
            if is_privacy(&r.category) {
                return r.clone();
            }
        }
        if let Some((l, ld)) = lst {
            if rule.map_or(true, |(_, rd)| ld < rd) {
                return refine(&name, l.clone());
            }
        }
        if let Some((r, _)) = rule {
            return r.clone();
        }
        refine(&name, Match::new("unknown", "none", None))
    }
}

/// Zpřesnění podle názvu domény - jen pro záznamy ze seznamů a neznámé.
fn refine(name: &str, m: Match) -> Match {
    if !["ads", "tracking", "unknown"].contains(&m.category.as_str()) {
        return m;
    }
    let labels: HashSet<&str> = name.split(['.', '-']).collect();
    let has = |words: &[&str]| words.iter().any(|w| labels.contains(w));
    let unknown = m.category == "unknown";
    if has(TELEMETRY_WORDS) {
        let source = if unknown { "heuristic".to_string() } else { m.source.clone() };
        return Match { category: "telemetry".into(), source, vendor: m.vendor };
    }
    if unknown && has(TRACKING_WORDS) {
        return Match::new("tracking", "heuristic", m.vendor);
    }
    if unknown && has(ADS_WORDS) {
        return Match::new("ads", "heuristic", m.vendor);
    }
    m
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn etld1_cases() {
        assert_eq!(etld1("a.b.samsungacr.com"), "samsungacr.com");
        assert_eq!(etld1("www.bbc.co.uk"), "bbc.co.uk");
        assert_eq!(etld1("api.seznam.cz"), "seznam.cz");
        assert_eq!(etld1("d1234.cloudfront.net"), "cloudfront.net");
        assert_eq!(etld1("user.github.io"), "github.io");
        assert_eq!(etld1("seznam.cz"), "seznam.cz");
        assert_eq!(etld1("printer.local"), "printer.local");
        assert_eq!(etld1("com"), "com");
    }

    #[test]
    fn suffix_iter() {
        let v: Vec<_> = suffixes("a.b.com").collect();
        assert_eq!(v, ["a.b.com", "b.com", "com"]);
    }

    #[test]
    fn rules_and_lists() {
        let c = Categorizer::new();
        assert_eq!(c.categorize("log-config.samsungacr.com").category, "telemetry");
        assert_eq!(c.categorize("ads.samsung.com").category, "ads");
        assert_eq!(c.categorize("www.google.com").category, "os");
        assert_eq!(c.categorize("adservice.google.com").category, "ads");
        assert_eq!(c.categorize("printer.local").category, "local");
        assert_eq!(c.categorize("something-random.example").category, "unknown");
        let mut l = HashMap::new();
        l.insert("weird.tracker.google.com".into(), Match::new("tracking", "list:test", None));
        l.insert("evil.example".into(), Match::new("malware", "list:test", None));
        c.set_lists(l);
        assert_eq!(c.categorize("weird.tracker.google.com").category, "tracking");
        assert_eq!(c.categorize("x.evil.example").category, "malware");
    }

    #[test]
    fn precedence_real_cases() {
        let c = Categorizer::new();
        let mut l = HashMap::new();
        l.insert("googleads.g.doubleclick.net".into(), Match::new("telemetry", "list:Perflyst – Smart TV", None));
        l.insert("incoming.telemetry.mozilla.org".into(), Match::new("ads", "list:StevenBlack", None));
        l.insert("eu-mobile.events.data.microsoft.com".into(), Match::new("tracking", "list:EasyPrivacy", None));
        l.insert("bad.google.com".into(), Match::new("malware", "list:URLhaus", None));
        c.set_lists(l);
        assert_eq!(c.categorize("googleads.g.doubleclick.net").category, "ads");
        assert_eq!(c.categorize("incoming.telemetry.mozilla.org").category, "telemetry");
        assert_eq!(c.categorize("eu-mobile.events.data.microsoft.com").category, "telemetry");
        assert_eq!(c.categorize("bad.google.com").category, "malware");
        assert_eq!(c.categorize("uploads.example.org").category, "unknown");
        assert_eq!(c.categorize("metrics.somevendor.example").category, "telemetry");
    }
}
