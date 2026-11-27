CREATE TABLE IF NOT EXISTS devices (
    id            INTEGER PRIMARY KEY,
    key           TEXT NOT NULL UNIQUE,      -- MAC (aa:bb:..) nebo 'ip-<adresa>' pokud MAC neznáme
    mac           TEXT,
    vendor        TEXT,
    name          TEXT,                      -- jméno zadané uživatelem
    hostname      TEXT,                      -- zjištěné jméno (reverzní DNS)
    type          TEXT NOT NULL DEFAULT 'other',
    ip            TEXT,                      -- poslední známá IP
    is_self       INTEGER NOT NULL DEFAULT 0,
    random_mac    INTEGER NOT NULL DEFAULT 0,
    notes         TEXT,
    first_seen    INTEGER NOT NULL,
    last_seen     INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS device_ips (
    device_id     INTEGER NOT NULL REFERENCES devices(id) ON DELETE CASCADE,
    ip            TEXT NOT NULL,
    first_seen    INTEGER NOT NULL,
    last_seen     INTEGER NOT NULL,
    PRIMARY KEY (device_id, ip)
);

CREATE TABLE IF NOT EXISTS domains (
    id              INTEGER PRIMARY KEY,
    name            TEXT NOT NULL UNIQUE,
    etld1           TEXT NOT NULL,
    category        TEXT NOT NULL DEFAULT 'unknown',
    category_source TEXT,
    vendor          TEXT,
    first_seen      INTEGER NOT NULL,
    last_seen       INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_domains_etld1 ON domains(etld1);
CREATE INDEX IF NOT EXISTS ix_domains_first_seen ON domains(first_seen);

CREATE TABLE IF NOT EXISTS device_domains (
    device_id     INTEGER NOT NULL REFERENCES devices(id) ON DELETE CASCADE,
    domain_id     INTEGER NOT NULL REFERENCES domains(id) ON DELETE CASCADE,
    first_seen    INTEGER NOT NULL,
    last_seen     INTEGER NOT NULL,
    queries       INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (device_id, domain_id)
);

CREATE TABLE IF NOT EXISTS dns_queries (
    id            INTEGER PRIMARY KEY,
    ts            INTEGER NOT NULL,
    device_id     INTEGER REFERENCES devices(id) ON DELETE SET NULL,
    client_ip     TEXT NOT NULL,
    domain_id     INTEGER NOT NULL REFERENCES domains(id) ON DELETE CASCADE,
    qtype         TEXT NOT NULL,
    rcode         TEXT,
    latency_ms    INTEGER
);
CREATE INDEX IF NOT EXISTS ix_q_ts ON dns_queries(ts);
CREATE INDEX IF NOT EXISTS ix_q_dev_ts ON dns_queries(device_id, ts);

CREATE TABLE IF NOT EXISTS stats_hourly (
    bucket        INTEGER NOT NULL,          -- začátek hodiny (unix)
    device_id     INTEGER NOT NULL,
    category      TEXT NOT NULL,
    queries       INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (bucket, device_id, category)
);

CREATE TABLE IF NOT EXISTS alerts (
    id            INTEGER PRIMARY KEY,
    ts            INTEGER NOT NULL,
    device_id     INTEGER REFERENCES devices(id) ON DELETE CASCADE,
    type          TEXT NOT NULL,             -- new_device | new_domain | new_domain_device
    severity      TEXT NOT NULL,             -- info | warn | high
    title         TEXT NOT NULL,
    detail        TEXT,
    acknowledged  INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_alerts_ts ON alerts(ts);

CREATE TABLE IF NOT EXISTS list_sources (
    id            INTEGER PRIMARY KEY,
    name          TEXT NOT NULL UNIQUE,
    url           TEXT NOT NULL,
    category      TEXT NOT NULL,
    enabled       INTEGER NOT NULL DEFAULT 1,
    last_updated  INTEGER,
    entries       INTEGER NOT NULL DEFAULT 0,
    last_error    TEXT
);

CREATE TABLE IF NOT EXISTS list_entries (
    domain        TEXT NOT NULL,
    source_id     INTEGER NOT NULL REFERENCES list_sources(id) ON DELETE CASCADE,
    PRIMARY KEY (domain, source_id)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS settings (
    key           TEXT PRIMARY KEY,
    value         TEXT
);
