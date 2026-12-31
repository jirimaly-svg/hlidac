"""SQLite databáze: schéma a pomocné funkce.

Časy jsou ukládány jako unixové sekundy (UTC). Každé vlákno si otevírá
vlastní spojení; WAL režim umožňuje souběžné čtení GUI a zápis senzorů.
"""
from __future__ import annotations

import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

SCHEMA_VERSION = 15

SCHEMA = """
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
    last_seen     INTEGER NOT NULL,
    known         INTEGER NOT NULL DEFAULT 0,  -- 1 = uživatel ho zná (schválil/pojmenoval) nebo bylo v síti od začátku
    unknown_alerted INTEGER                    -- kdy přišlo upozornění „neznámé zařízení“ (jen jednou)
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
CREATE INDEX IF NOT EXISTS ix_dd_domain ON device_domains(domain_id);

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
CREATE INDEX IF NOT EXISTS ix_q_domain ON dns_queries(domain_id);   -- mazání domén (kaskáda, úklid)

CREATE TABLE IF NOT EXISTS stats_hourly (
    bucket        INTEGER NOT NULL,          -- začátek hodiny (unix)
    device_id     INTEGER NOT NULL,          -- 0 = zařízení neznámé
    category      TEXT NOT NULL,
    queries       INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (bucket, device_id, category)
);

CREATE TABLE IF NOT EXISTS stats_domains_daily (  -- kam zařízení komunikuje: dotazy za den (místní čas)
    day           TEXT NOT NULL,             -- 'YYYY-MM-DD'
    device_id     INTEGER NOT NULL,          -- 0 = zařízení neznámé
    etld1         TEXT NOT NULL,
    category      TEXT NOT NULL,
    queries       INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (day, device_id, etld1)
);

CREATE TABLE IF NOT EXISTS alerts (
    id            INTEGER PRIMARY KEY,
    ts            INTEGER NOT NULL,
    device_id     INTEGER REFERENCES devices(id) ON DELETE CASCADE,
    type          TEXT NOT NULL,             -- new_device | new_domain | new_domain_device
    severity      TEXT NOT NULL,             -- info | warn | high
    title         TEXT NOT NULL,
    detail        TEXT,
    acknowledged  INTEGER NOT NULL DEFAULT 0,
    feedback      TEXT                       -- useful | noise (reakce uživatele, od verze 15)
);
CREATE INDEX IF NOT EXISTS ix_alerts_ts ON alerts(ts);
CREATE INDEX IF NOT EXISTS ix_alerts_device ON alerts(device_id);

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

CREATE TABLE IF NOT EXISTS lte_measurements (
    ts            INTEGER NOT NULL UNIQUE,   -- čas měření (unix)
    rsrp          REAL,                      -- síla signálu (dBm)
    rsrq          REAL,                      -- kvalita signálu (dB)
    snr           REAL,                      -- signál/šum (dB)
    latency_ms    REAL,                      -- odezva na internet (medián)
    loss_pct      REAL,                      -- ztráta paketů (%)
    jitter_ms     REAL,                      -- kolísání odezvy
    router_ms     REAL,                      -- odezva routeru (Wi-Fi/LAN)
    dns_ms        REAL,                      -- dotaz DNS přes router
    download_mbps REAL,                      -- rychlost stahování (jen občas)
    verdict       TEXT NOT NULL,             -- OK | ZHORŠENÉ | POMALÉ | VÝPADEK
    error         TEXT,
    source        TEXT NOT NULL,             -- hlidac | lte_monitor (import)
    place         TEXT                       -- označení místa z lte_monitor.py
);

CREATE TABLE IF NOT EXISTS lte_cells (         -- buňka LTE podle routeru; nový řádek při každém přepnutí
    id       INTEGER PRIMARY KEY,
    first_ts INTEGER NOT NULL,                 -- poprvé viděna (unix)
    last_ts  INTEGER NOT NULL,                 -- naposledy viděna
    key      TEXT NOT NULL,                    -- identita buňky (pásmo, kanál, PCI, Cell ID – co router vydá)
    info     TEXT NOT NULL                     -- JSON s údaji o buňce
);

CREATE TABLE IF NOT EXISTS router_clients (   -- kdo je podle routeru připojený
    mac              TEXT PRIMARY KEY,
    device_id        INTEGER REFERENCES devices(id) ON DELETE SET NULL,
    ip               TEXT,
    hostname         TEXT,                  -- jméno, které zařízení poslalo routeru (DHCP)
    conn             TEXT,                  -- wifi_2g | wifi_5g | guest_* | wired | unknown
    online           INTEGER NOT NULL DEFAULT 0,
    since            INTEGER,               -- připojeno od (podle prvního měření, kdy bylo vidět)
    first_seen       INTEGER NOT NULL,
    last_seen        INTEGER NOT NULL,
    packets_sent     INTEGER,
    packets_received INTEGER
);

CREATE TABLE IF NOT EXISTS wifi_events (       -- historie připojení/odpojení
    id        INTEGER PRIMARY KEY,
    ts        INTEGER NOT NULL,
    mac       TEXT NOT NULL,
    device_id INTEGER REFERENCES devices(id) ON DELETE SET NULL,
    event     TEXT NOT NULL,                  -- connect | disconnect | present | band
    conn      TEXT,
    ip        TEXT,
    hostname  TEXT
);
CREATE INDEX IF NOT EXISTS idx_wifi_events_ts ON wifi_events(ts);
CREATE INDEX IF NOT EXISTS idx_wifi_events_dev ON wifi_events(device_id, ts);

CREATE TABLE IF NOT EXISTS lte_traffic (       -- počítadlo dat LTE z routeru (každé měření)
    ts          INTEGER PRIMARY KEY,
    total_bytes INTEGER NOT NULL,             -- stav počítadla routeru
    delta_bytes INTEGER,                      -- přírůstek od předchozího měření
    span        INTEGER,                      -- za kolik sekund (dlouhý = Hlídač neběžel)
    rx_speed    INTEGER,                      -- okamžitá rychlost stahování (B/s)
    tx_speed    INTEGER,                      -- okamžitá rychlost odesílání (B/s)
    own_bytes   INTEGER NOT NULL DEFAULT 0    -- z toho vlastní testy rychlosti Hlídače
);

CREATE TABLE IF NOT EXISTS traffic_counters (  -- poslední stav počítadel zařízení v routeru
    mac      TEXT PRIMARY KEY,
    rx_total INTEGER NOT NULL,
    tx_total INTEGER NOT NULL,
    ts       INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS device_traffic (    -- přírůstky provozu zařízení (jen když nějaký byl)
    id        INTEGER PRIMARY KEY,
    ts        INTEGER NOT NULL,
    mac       TEXT NOT NULL,
    device_id INTEGER REFERENCES devices(id) ON DELETE SET NULL,
    rx_bytes  INTEGER NOT NULL,               -- Rx/Tx tak, jak je hlásí router
    tx_bytes  INTEGER NOT NULL,
    span      INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_device_traffic_ts ON device_traffic(ts);
CREATE INDEX IF NOT EXISTS idx_device_traffic_dev ON device_traffic(device_id, ts);

CREATE TABLE IF NOT EXISTS sms (               -- SMS ze SIM karty v routeru (kopie, router se nemění)
    key         TEXT PRIMARY KEY,             -- hash odesílatel|čas|text
    sender      TEXT,
    content     TEXT,
    received_at INTEGER,
    unread      INTEGER,
    first_seen  INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS weather (           -- počasí po hodinách (weather.py); ts = KONEC hodiny
    ts          INTEGER NOT NULL,             -- unix, celá hodina; údaj platí pro hodinu před ním
    source      TEXT NOT NULL,                -- open-meteo | ecowitt (vlastní stanice, později)
    temp_c      REAL,
    humidity    REAL,                         -- %
    precip_mm   REAL,                         -- srážky za hodinu
    snow_cm     REAL,                         -- nový sníh za hodinu
    code        INTEGER,                      -- kód počasí WMO
    wind_kmh    REAL,
    gust_kmh    REAL,                         -- nejsilnější náraz za hodinu
    pressure_hpa REAL,                        -- jen z vlastní stanice
    PRIMARY KEY (ts, source)
);

CREATE TABLE IF NOT EXISTS weather_path (      -- srážky na trase dům -> vysílač LTE (body podél spojnice)
    ts          INTEGER PRIMARY KEY,          -- konec hodiny, jako u weather
    precip_max  REAL,                         -- nejvíc srážek v některém bodě trasy (mm/h)
    precip_mean REAL,
    gust_max    REAL,
    points      INTEGER                       -- z kolika bodů
);

CREATE TABLE IF NOT EXISTS weather_forecast (  -- poslední stažená předpověď (při stažení se nahradí celá)
    ts          INTEGER PRIMARY KEY,          -- konec hodiny, jako u weather
    temp_c      REAL,
    humidity    REAL,
    precip_mm   REAL,
    snow_cm     REAL,
    code        INTEGER,
    wind_kmh    REAL,
    gust_kmh    REAL,
    precip_prob REAL,                         -- pravděpodobnost srážek (%)
    fetched     INTEGER NOT NULL,
    soil_temp_c REAL,                         -- teplota půdy v 6 cm (od 1.39.0, zahrada)
    soil_moisture REAL                        -- vlhkost půdy 3–9 cm, m³/m³ (od 1.39.0)
);

CREATE TABLE IF NOT EXISTS weather_forecast_archive (  -- archiv předpovědí (forecast.py) pro učení
    ts          INTEGER NOT NULL,             -- konec hodiny, na kterou předpověď platí
    lead_h      INTEGER NOT NULL,             -- s jakým předstihem (h) byla vydána: 1, 3, 6, 12, 24, 48
    issued      INTEGER NOT NULL,             -- kdy byla stažena
    temp_c      REAL,
    humidity    REAL,
    precip_mm   REAL,
    snow_cm     REAL,
    wind_kmh    REAL,
    gust_kmh    REAL,
    precip_prob REAL,
    PRIMARY KEY (ts, lead_h)
);

CREATE TABLE IF NOT EXISTS ecowitt_raw (      -- surová data z vlastní meteostanice (ecowitt.py), drží se 30 dní
    ts            INTEGER NOT NULL,
    temp_c        REAL,
    humidity      REAL,
    pressure_hpa  REAL,                       -- relativní tlak (přepočtený na hladinu moře), jinak absolutní
    wind_kmh      REAL,
    gust_kmh      REAL,
    rain_rate_mm  REAL,                       -- intenzita srážek mm/h
    rain_total_mm REAL,                       -- celkový úhrn od vynulování (pro přírůstky po hodinách)
    rain_hour_mm  REAL,                       -- úhrn za poslední hodinu podle stanice (záloha)
    wind_dir      REAL,                       -- směr větru ve stupních 0-360 (od verze 10)
    uv            REAL,                       -- UV index (od verze 10)
    solar_wm2     REAL                        -- sluneční záření W/m2 (od verze 10)
);
CREATE INDEX IF NOT EXISTS ix_ecowitt_raw_ts ON ecowitt_raw(ts);

CREATE TABLE IF NOT EXISTS sensors (          -- vlastní čidla (sensors.py): včelí váha, udírna, ... (od verze 8)
    id            INTEGER PRIMARY KEY,
    key           TEXT NOT NULL UNIQUE,       -- jméno čidla, jak ho posílá zařízení ("ul-1")
    name          TEXT,                       -- jméno zadané uživatelem
    token_hash    TEXT NOT NULL,              -- SHA-256 tokenu zařízení (token sám se neukládá)
    status        TEXT NOT NULL DEFAULT 'pending',   -- pending (čeká na přijetí) | ok
    ip            TEXT,                       -- odkud data naposledy přišla
    first_seen    INTEGER NOT NULL,
    last_seen     INTEGER NOT NULL,
    battery_v     REAL,
    rssi          REAL,
    last_values   TEXT,                       -- JSON {veličina: hodnota} z posledního odeslání
    limits        TEXT,                       -- JSON {veličina: {min, max, step}} pro upozornění
    silent_min    INTEGER NOT NULL DEFAULT 120,  -- bez dat déle = upozornění „čidlo nehlásí“ (0 = nehlídat)
    battery_min   REAL,                       -- napětí pod tímhle = slabá baterie (NULL = nehlídat)
    muted_until   INTEGER NOT NULL DEFAULT 0, -- údržba („jsem u úlů“): do té doby žádná upozornění na hodnoty
    alert_state   TEXT,                       -- JSON: co je právě hlášené a kdy (hystereze, opakování)
    calibration   TEXT                        -- JSON {offset, scale}: raw -> weight_kg (včelí váha, od verze 9)
);

CREATE TABLE IF NOT EXISTS sensor_readings (
    sensor_id     INTEGER NOT NULL REFERENCES sensors(id) ON DELETE CASCADE,
    ts            INTEGER NOT NULL,
    metric        TEXT NOT NULL,
    value         REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_sensor_readings ON sensor_readings(sensor_id, metric, ts);
CREATE INDEX IF NOT EXISTS ix_sensor_readings_ts ON sensor_readings(ts);

CREATE TABLE IF NOT EXISTS sensor_notes (     -- poznámky k čidlu (úl: vytáčení, krmení, nástavek …)
    id            INTEGER PRIMARY KEY,
    sensor_id     INTEGER NOT NULL REFERENCES sensors(id) ON DELETE CASCADE,
    ts            INTEGER NOT NULL,
    text          TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_sensor_notes ON sensor_notes(sensor_id, ts);

CREATE TABLE IF NOT EXISTS wifi_map_points (  -- mapa pokrytí Wi-Fi na pozemku (wifimap.py, od 1.7.0)
    id            INTEGER PRIMARY KEY,
    ts            INTEGER NOT NULL,
    x             REAL NOT NULL,              -- zlomek šířky obrázku pozemku (0–1)
    y             REAL NOT NULL,              -- zlomek výšky (0–1, shora)
    rssi          REAL NOT NULL,              -- síla signálu v dBm (Wi-Fi nebo LoRa podle layer)
    source        TEXT NOT NULL DEFAULT 'manual',   -- manual | meter:<jméno čidla>
    note          TEXT,
    layer         TEXT NOT NULL DEFAULT 'wifi'      -- vrstva mapy: wifi | lora (od 1.29.0)
);

CREATE TABLE IF NOT EXISTS system_load (      -- vytížení počítače každých 5 min (vytizeni.py, od 1.15.0), drží se 30 dní
    ts            INTEGER NOT NULL,
    mem_total_kb  INTEGER,
    mem_avail_kb  INTEGER,                    -- MemAvailable z /proc/meminfo
    swap_total_kb INTEGER,
    swap_used_kb  INTEGER,
    load1         REAL,                       -- zátěž za 1 minutu
    cpu_pct       REAL,                       -- vytížení procesoru od předchozího vzorku (0–100 %)
    temp_c        REAL,
    throttled     INTEGER                     -- 1 = procesor zpomalený (napětí/teplota), NULL = nejde zjistit
);
CREATE INDEX IF NOT EXISTS ix_system_load_ts ON system_load(ts);

CREATE TABLE IF NOT EXISTS garden_log (    -- deník zahrady a včelína (garden.py, od 1.39.0); jen přidávání
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    ts      INTEGER NOT NULL,             -- kdy se práce dělala (unix)
    kind    TEXT NOT NULL,                -- prohlidka_ulu | vysev | vysadba | sklizen | rez | jine
    subject TEXT NOT NULL DEFAULT '',     -- úl nebo plodina
    note    TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS power_outages (  -- výpadky proudu (health.py, od 1.26.0): od–do podle značky „žiju“ a startu systému
    id            INTEGER PRIMARY KEY,
    start_ts      INTEGER NOT NULL,
    end_ts        INTEGER NOT NULL,
    related       TEXT                       -- JSON seznam navazujících výpadků [{"druh", "text"}], NULL = žádné
);

CREATE TABLE IF NOT EXISTS daily_archive (    -- trvalý denní archiv (archiv.py, od verze 15); nikdy se nemaže
    day           TEXT NOT NULL,              -- RRRR-MM-DD (místní čas)
    source        TEXT NOT NULL,              -- sensor | lte | lte_traffic | power
    key           TEXT NOT NULL,              -- např. "3:weight_kg", "rsrp", "bytes"
    n             INTEGER NOT NULL,           -- z kolika měření
    min           REAL,
    median        REAL,
    max           REAL,
    avg           REAL,
    PRIMARY KEY (source, key, day)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS settings (
    key           TEXT PRIMARY KEY,
    value         TEXT
);
"""


def now() -> int:
    return int(time.time())


BASELINE_SECONDS = 600

# (verze, tabulka, sloupec, definice, SQL pro doplnění hodnot ve starých řádcích)
# PRAVIDLO (návrat na předchozí verzi po nepovedené aktualizaci musí fungovat se stejnou DB):
# jen PŘIDÁVAT sloupce a tabulky; nikdy nepřejmenovávat, nemazat ani neměnit význam hodnot;
# NOT NULL vždy s DEFAULT (starší verze do nového sloupce nezapisuje).
# POZOR: nový sloupec patří do SCHEMA i sem. Index nebo pohled na NOVÝ sloupec do SCHEMA nedávat
# (SCHEMA běží před migrací a na staré databázi by selhal) - patří do SQL pro doplnění tady.
MIGRATIONS = [
    # Zařízení, která v síti byla už před touto verzí, bereme jako známá (jinak by po
    # aktualizaci přišla upozornění na všechno). Uživatel je může projít na stránce Zařízení.
    (6, "devices", "known", "INTEGER NOT NULL DEFAULT 0", "UPDATE devices SET known=1"),
    (6, "devices", "unknown_alerted", "INTEGER", "UPDATE devices SET unknown_alerted=first_seen"),
    (7, "weather", "pressure_hpa", "REAL", None),      # tlak z vlastní stanice (Open-Meteo ho neukládá)
    (9, "sensors", "calibration", "TEXT", None),        # kalibrace surové hodnoty na kg (včelí váha)
    (10, "ecowitt_raw", "wind_dir", "REAL", None),      # směr větru z WS69 (°)
    (10, "ecowitt_raw", "uv", "REAL", None),            # UV index z WS69
    (10, "ecowitt_raw", "solar_wm2", "REAL", None),     # sluneční záření z WS69 (W/m2)
    # 11: jen nová tabulka system_load (v SCHEMA, CREATE TABLE IF NOT EXISTS) - starší verze ji ignoruje
    # 12: jen nová tabulka power_outages (v SCHEMA, CREATE TABLE IF NOT EXISTS) - starší verze ji ignoruje
    # 14: nová tabulka garden_log (v SCHEMA, CREATE TABLE IF NOT EXISTS) - starší verze ji ignoruje
    (14, "weather_forecast", "soil_temp_c", "REAL", None),     # teplota půdy z předpovědi (zahrada)
    (14, "weather_forecast", "soil_moisture", "REAL", None),   # vlhkost půdy z předpovědi
    # 15: nová tabulka daily_archive (v SCHEMA, CREATE TABLE IF NOT EXISTS) - starší verze ji ignoruje
    (15, "alerts", "feedback", "TEXT", None),                  # reakce na upozornění: useful | noise
    (13, "wifi_map_points", "layer", "TEXT NOT NULL DEFAULT 'wifi'", None),   # vrstva mapy (wifi | lora)
]


def migrate(conn, old_version: int) -> list[str]:
    """Doplní sloupce, které ve starší databázi chybějí. Bezpečné opakovat (kontroluje,
    jestli sloupec už existuje). Vrací seznam provedených změn."""
    done = []
    for version, table, column, definition, backfill in MIGRATIONS:
        cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        if column in cols:
            continue
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
        if backfill:
            conn.execute(backfill)
        done.append(f"{table}.{column}")
    return done


class Database:
    def __init__(self, path: Path | str):
        self.path = str(path)
        self._holder: sqlite3.Connection | None = None

    def hold(self) -> None:
        """Drží po dobu běhu jedno nečinné spojení. Bez něj je každá session() poslední spojení
        a SQLite při zavření přelije WAL do hlavního souboru (checkpoint) a WAL smaže - na SD kartě
        zbytečné zápisy po každé dávce. S ním přelévá jen po naplnění WAL (wal_autocheckpoint)."""
        if self._holder is None:
            conn = self.connect()
            # spojení musí do databáze aspoň jednou sáhnout; dočtený SELECT nedrží zámek
            conn.execute("SELECT 1 FROM settings LIMIT 1").fetchall()
            self._holder = conn

    def release(self) -> None:
        conn, self._holder = self._holder, None
        if conn is not None:
            conn.close()

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=30, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    @contextmanager
    def session(self):
        conn = self.connect()
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def init(self) -> None:
        """Vytvoří chybějící tabulky a převede starší databázi na aktuální schéma.
        ``CREATE TABLE IF NOT EXISTS`` do existující tabulky nový sloupec nepřidá - to dělají
        MIGRATIONS (posudek S4). Celý převod běží v jedné transakci: buď celý, nebo vůbec."""
        with self.session() as conn:
            had_tables = conn.execute(
                "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='devices'").fetchone()[0] > 0
            old = conn.execute("PRAGMA user_version").fetchone()[0]
            if not had_tables:
                # nová databáze: uvolněné místo vracet souborovému systému po kouscích (údržba);
                # u existující to jde jen přes VACUUM celé DB (zamkne ji na dlouho) - tam ne
                conn.execute("PRAGMA auto_vacuum=INCREMENTAL")
                conn.execute("VACUUM")      # prázdný soubor (WAL už zapsal hlavičku): okamžité
            conn.executescript(SCHEMA)
            conn.execute("BEGIN IMMEDIATE")
            if had_tables:
                migrate(conn, old)
                if old < 6:
                    # Návrat ze starší verze (ta sloupce nezná, zařízení zakládá s known=0) a zpět:
                    # co mezitím přibylo, už stará verze ohlásila - podruhé ne.
                    conn.execute("UPDATE devices SET unknown_alerted=first_seen "
                                 "WHERE known=0 AND unknown_alerted IS NULL")
            else:
                # Nová instalace: co se v síti objeví v prvních 10 minutách, je domácnost (ne vetřelec).
                conn.execute("INSERT OR REPLACE INTO settings(key, value) VALUES('devices_baseline_until', ?)",
                             (str(int(time.time()) + BASELINE_SECONDS),))
            if old > SCHEMA_VERSION:
                import logging
                logging.getLogger(__name__).warning(
                    "Databáze je z novější verze Hlídače (%s > %s) - značku verze nesnižuji", old, SCHEMA_VERSION)
            conn.execute(f"PRAGMA user_version={max(old, SCHEMA_VERSION)}")

    # --- nastavení (klíč/hodnota) ---
    def get_setting(self, key: str, default: str | None = None) -> str | None:
        with self.session() as conn:
            row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
            return row["value"] if row else default

    def set_setting(self, key: str, value: str) -> None:
        with self.session() as conn:
            conn.execute(
                "INSERT INTO settings(key, value) VALUES(?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value),
            )
