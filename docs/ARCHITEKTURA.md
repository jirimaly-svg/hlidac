# Architektura Hlídače

## Režimy sběru

| Režim | Co vidí | Stav |
|---|---|---|
| **A – DNS** | DNS dotazy všech zařízení, která používají Hlídač jako DNS | **fáze 1 (hotovo)** |
| **B – brána (gateway)** | každé spojení: cílová IP, port, objem dat; obcházení DNS | fáze 3 (Linux), zatím nenaprogramováno; na Raspberry Pi 3B+ nepatří |

Router Archer MR600 v5 neumí zrcadlení portů, syslog ani SSH. V DHCP ale umí nastavit vlastní
LAN DNS server, a na tom stojí režim A. Režim B: linuxový box zapojený za LAN port MR600
vytvoří vlastní síť (dvojitý NAT, bridge režim není potřeba).

**Platforma (rozhodnuto 12. 12. 2026, priorita P5):** Hlídač běží jen na Linuxu – Raspberry Pi 3B+ (hlavní)
a PC s Linux Mint. Podpora Windows je od verze 1.10.0 zrušená (odstraněné `Instalovat.bat`, `Vyzkouset.bat`,
`scripts/windows/`, ikona u hodin `tray.py` a knihovna `pystray`); kód nemá větve pro Windows.

## Komponenty (modulární monolit, jeden proces)

```
zařízení ──DNS──► dns_sensor (dnslib, UDP+TCP :53) ──přeposlání──► upstream (router)
                        │ QueryEvent
                        ▼
                  store.Recorder (fronta + zapisovací vlákno, dávky)
                        │  zařízení (IP→MAC z ARP), doména, kategorie, upozornění
                        ▼
                  SQLite (WAL)  ◄── discovery (UDP „poke“ + ARP tabulka, reverzní DNS na routeru)
                        │
                        ▼
                  queries.py (jen SELECT) ──► web/app.py (FastAPI: GUI + /api/…) ──► (fáze 4) AI nástroje
```

| Modul | Účel |
|---|---|
| `config.py` | `hlidac.toml` v datovém adresáři, výchozí hodnoty |
| `db.py` | schéma SQLite, připojení (WAL, každé vlákno má vlastní spojení) |
| `dns_sensor.py` | přeposílací DNS server; odpověď nemění, jen zaznamená dotaz |
| `store.py` | zápis dotazů, správa zařízení, upozornění, retence |
| `discovery.py`, `netutil.py` | sken sítě bez Npcap a bez práv správce (systém sám provede ARP dotaz) |
| `categorize.py` | kategorie domén: ruční volba > nejspecifičtější shoda (pravidlo > seznam) > neznámé |
| `lists.py` | stahování a parsování seznamů (hosts / prosté domény / Adblock), jen na pokyn uživatele |
| `queries.py` | čtecí dotazy pro GUI, API a budoucí AI |
| `fwcheck.py` | volitelně 1× denně porovná firmware routeru s webem TP-Link a upozorní na novou verzi (nic neinstaluje) |
| `weather.py` | volitelně 1× za hodinu stáhne počasí pro obec (Open-Meteo, tabulka `weather`, s vlastní stanicí Ecowitt zůstává zálohou a zdrojem předpovědi) a vyhodnotí, jestli déšť, sníh, vítr nebo mráz zhoršují LTE (srovnání se stejnými hodinami dne za klidu); vysílač a počasí na trase k němu v `weather_path.py`, hlubší rozbor (zpoždění po dešti, námraza, sezóna, přepínání buněk) v `weather_deep.py` |
| `forecast.py` | archiv předpovědí (1–48 h předem), přesnost proti skutečnosti, oprava předpovědi podle vlastní stanice (průměrná chyba podle předstihu a části dne), výhled kvality LTE na 48 h |
| `ecowitt.py` | volitelný HTTP příjem z meteostanice Ecowitt (protokol Customized/Ecowitt), jen z LAN a jen od schválené stanice; hodinové souhrny do `weather` (`source='ecowitt'`), trend tlaku |
| `sensors.py` | volitelný HTTP příjem z vlastních čidel (JSON, port 8092, jen z LAN, přijetí čidla a otisk tokenu), tabulky `sensors` a `sensor_readings`, upozornění (nehlásí, baterie, rozsah, náhlá změna, údržba) |
| `sensors_vaha.py` | včelí váha nad vrstvou čidel: přepočet surové hodnoty na kg, kalibrace (tára, známé závaží), poznámky u úlů, denní přehled vah (`sensors` jména re-exportuje) |
| `activity.py` | 1× za hodinu: známé zařízení je v noci (0–5 h) mnohem aktivnější než za 4 týdny, nebo pravidelně komunikující zařízení den mlčí (jen čte DNS dotazy, do DNS cesty nezasahuje) |
| `lte.py`, `cause.py`, `import_lte.py` | měření kvality LTE (ping, rychlost, signál z routeru); proč měření nedopadlo dobře (plná linka doma / slabý signál / síť operátora); import starého `lte_log.csv` |
| `lte_bunka.py` | mobilní buňka LTE: pásmo, kanál, PCI a Cell ID z bloku `LTE_NET_STATUS`, záznam přepnutí buněk (tabulka `lte_cells`), možná přepnutí podle skoku RSRP; čistá logika bez přihlašování k routeru a bez hesel (`lte.py` jména re-exportuje) |
| `traffic.py`, `outbound.py` | spotřeba dat celkem a podle zařízení ze statistik routeru (nemožný skok počítadla nad 50 MB/s = chyba čtení, nepočítá se); neobvyklý tok dat ven (zařízení odesílá mnohem víc než dřív) |
| `wifi.py`, `routercheck.py`, `sms.py` | zařízení u routeru a historie připojení; jednou denně zjištění, jestli router vydává sílu signálu klientů Wi-Fi (`summarize_assoc`, jen názvy polí a čísla signálu, nastavení `wifi_signal_probe`; podklad pro mapu pokrytí); hlídání nastavení routeru (zabezpečení Wi-Fi, hosté, firmware, WPS, vzdálená správa); SMS ze SIM v routeru (schránka, přeposlání) |
| `notify.py`, `summary.py`, `home.py` | upozornění přes ntfy nebo Telegram; týdenní a denní souhrn; hlavní stránka „je to v pořádku?“ |
| `health.py`, `systemd.py` | Hlídač hlídá sám sebe: mezera v běhu, kontrola DNS dotazem, zaseknutí, healthchecks.io, watchdog systemd (sd_notify) |
| `sysinfo.py` | stránka **Stav systému** (`/stav`): napájení (soubor firmwaru, na novějších jádrech čidlo `rpi_volt` v hwmon, nakonec `vcgencmd`) a teplota Raspberry Pi, místo na kartě, paměť, odezva DNS (medián a 95 % za 24 h, jen SQL, mezipaměť 5 min), stáří stažené zálohy; jen čte, chybějící údaj = „—“ |
| `backup.py`, `sifra.py`, `update.py` | denní zálohy DB, stažení (šifrované heslem do Hlídače: scrypt + ChaCha20-Poly1305) a obnova; aktualizace tlačítkem (větev `stabilni`, jen po zeleném CI) a návrat na předchozí verzi (Linux) |
| `wifimap.py` | mapa pokrytí Wi-Fi na pozemku (`/mapa-wifi`, cesty v `web/wifimap_routes.py`): obrázek pozemku v datovém adresáři (Pillow: otočení podle EXIF, zmenšení, JPEG bez metadat), body v tabulce `wifi_map_points` (poloha jako zlomek obrázku, dBm ručně nebo z čidla s metrikou `wifi_dbm` do 90 s), hodnocení pro 2,4 GHz a místa pro opakovač; Leaflet s `CRS.Simple`. Obrázek lze na pokyn uživatele jednou stáhnout z WMS Ortofoto ČÚZK (pevná adresa, EPSG:3857, jen území ČR, poloha v nastavení `wifimap_geo`) |
| `oscheck.py` | čekající aktualizace systému: `scripts/linux/os-check.sh` (root, `hlidac-os-check.timer` jednou denně v noci) udělá `apt-get update` a jen simulaci `apt-get -s dist-upgrade`, výsledek do `/var/lib/hlidac-update/os.json`; Hlídač ho jen čte (Stav systému, upozornění: bezpečnostní nejvýš 1× týdně, restart po novém jádru 1× na jádro). Nic neinstaluje ani nerestartuje (posudek 12. 12. 2026) |
| `wol.py` | Wake-on-LAN: magický paket (UDP 9) na všesměrovou adresu domácí sítě, tlačítko Probudit u zařízení; nic nepřijímá |
| `weby.py` | hlídání vlastních webů: každých 5 min GET (bez cookies, tělo nečte), výpadek po 2 neúspěších, upozornění `web_down`/`web_up`; když nejde ani ping na internet, kolo se přeskočí |
| `blocking.py` | volitelné blokování v DNS (výchozí vypnuto): jen stažené seznamy (přesná shoda, `Categorizer.list_match`) a ruční kategorie, nikdy rules.txt ani heuristika; vestavěné výjimky pro služby Hlídače, výjimky uživatele, pozastavení; rozhodnutí v paměti, chyba = přeposlat beze změny; dotaz se zapíše s `rcode='BLOCKED'` bez odezvy |
| `porovnani.py` | stránka **LTE, nebo Starlink?** (`/porovnani`): z měření za 30 dní (medián, večer, nejhorších 10 %, ztráty, výpadky přepočtené na měsíc, spotřeba) a orientačních údajů Starlinku (konstanty s datem ověření) skládá důvody pro/proti; nic nestahuje |
| `__init__.py`, `data/CHANGELOG.md` | číslo verze (`__version__`, jediný zdroj, `pyproject.toml` ho čte), štítek s datem a commitem sestavení, seznam změn pro stránku **Co je nového** (`/zmeny`). Číslo je jen informativní – o aktualizaci rozhoduje commit na `stabilni` |
| `oui.py` | výrobci síťových karet podle začátku MAC adresy |
| `webserver.py`, `zkusebni.py`, `demo.py` | web ve vlastním vlákně; přenosná zkušební verze bez instalace (`python -m hlidac.zkusebni`) s ukázkovými daty |
| `tv.py` | volitelné měření televizního signálu DVB-T2 přes USB tuner: samostatná služba `hlidac-tv` (`scripts/linux/tv-install.sh`, uživatel ve skupině `video`), `dvbv5-zap -m` po multiplexech, výsledek jako čidla `tv-k<kanál>` přes příjem 5a; vliv počasí `weather.tv_effect` |
| `web/` | FastAPI, Jinja2 šablony, Chart.js přibalený lokálně. `app.py` = sestavení aplikace, přihlášení a ochrana (Host, Origin, session); cesty po stránkách v `pages.py`, `settings_routes.py`, `connection_routes.py`, `api.py` |

## Datový model

`devices` (klíčem je MAC, dočasně `ip-<adresa>`, dokud MAC neznáme; potom se data sloučí) ·
`device_ips` · `domains` (eTLD+1, kategorie, zdroj kategorie) · `device_domains` (první a poslední výskyt
domény u zařízení, počet dotazů) · `dns_queries` (surová data, retence 30 dní) · `alerts` ·
`list_sources` / `list_entries` · `settings`.

## Upozornění

- **nové zařízení**: nové MAC v síti (od druhého skenu)
- **nová doména**: zařízení se poprvé ptá na novou eTLD+1; po dobu učení (3 dny od objevení zařízení)
  se neupozorňuje; reklama, sledování a telemetrie jen volitelně; malware vždy;
  nejvýš 20 upozornění na zařízení za hodinu

## Odchylky MVP od návrhu v1

- Přímo `sqlite3` místo SQLModel a Alembic: méně závislostí, verze schématu je v `PRAGMA user_version`.
- Discovery bez scapy a Npcap: žádný ovladač ani práva roota, stačí ping a ARP tabulka systému.
- Agregace (`stats_hourly`, `stats_domains_daily`) přibyly ve fázi 2; dlouhodobé grafy trendů po uplynutí retence zůstávají otevřené.
- ASN a obohacování IP přijdou až s režimem B, protože MVP vidí jen domény.

## Další fáze

2. Trendy a agregace (hotovo: `stats_hourly`, `stats_domains_daily`, souhrny `summary.py`), anomálie – noční provoz, zařízení, která „mlčí“ (možné DoH), neobvyklé odesílání (hotovo: `activity.py`, `outbound.py`), export CSV (nehotovo)
3. Linux box (nativní služba systemd s návratem verzí: `install.sh`, `releases.sh`, `hlidac-guard.sh` – hotovo, běží na Raspberry Pi 3B+, původně plánováno na Linux Mint PC; režim brány s conntrack zatím nenaprogramovaný), režim brány s conntrack, objemy dat, volitelné blokování
4. (nehotovo, čeká na herní PC; Ollama poběží jen tam, ne na Raspberry Pi) Ollama a DeepSeek: AI pracuje nad funkcemi z `queries.py` (vystavené přes API a OpenAPI pro Open WebUI),
   čísla počítá aplikace a model je jen shrnuje
5. Čidla mimo síť a vzdálený přístup (navazuje na fázi 3; od 10. 12. 2026 Hlídač běží jako služba na Raspberry Pi 3B+, původně se počítalo s Linux Mint PC).
   Posouzeno poradcem (PR #57). Zásady: schéma jen přidávat, nové závislosti volitelné a importované líně,
   nic nového do povinných balíků `install.sh`, příjem čidel padá izolovaně (DNS běží dál), čidla jen číst,
   nikdy neovládat.
   - **Riziko – Hlídač na herním PC:** Linux Mint PC je zároveň herní sestava. Když je vypnuté nebo se
     restartuje, domácnost nemá DNS. Původně rozhodnuto (5. 12. 2026, překonáno změnou ze 7. 12.): záložní DNS = router v DHCP MR600
     (část dotazů Hlídač neuvidí), později malý úsporný box jen pro Hlídač (mini PC / Raspberry Pi 5).
     **Změna (7. 12. 2026), platí: celý Hlídač na vlastním Raspberry Pi 3B+** (nainstalováno 10. 12. 2026, IP 192.168.1.101) (64bitový Raspberry Pi OS Lite, bez
     monitoru, SSH), stále zapnutém; Secondary DNS v routeru prázdné. Herní PC Hlídač neprovozuje, později jen
     lokální AI (fáze 4) přes API a AI-Agent-Hub (později `hlidac/hub/`); Hlídač na něm nikdy nezávisí, data tečou jen PC → RPi. Postup a nákupní seznam: [PRECHOD_NA_RASPBERRY.md](PRECHOD_NA_RASPBERRY.md).
     Hlídání: CI kontroluje, že všechny balíky z `requirements.lock` mají sestavení pro aarch64 (job `raspberry`).
     Na 3B+ nepatří: lokální AI, režim brány (fáze 3, conntrack). Slabé místo je SD karta → týdenní stažení
     zálohy, po dostavbě PC automatické kopírování záloh na PC.
   - **5a – obecný HTTP příjem čidel (hotovo)** (`hlidac/sensors.py`, odvozený od `ecowitt.py`: `_Server`, strop spojení,
     `is_lan`, schvalování neznámého zařízení, token pro každé zařízení jen v DB, strop frekvence a zápisů).
     JSON `{sensor, metrics, battery_v, rssi}`. Tabulky `sensors` a `sensor_readings` jen přidané
     (`SCHEMA_VERSION` +1), `weather` a `ecowitt_raw` beze změny. Upozornění s hysterezí a opakováním nejdřív
     po N hodinách: mimo rozsah, náhlá změna, nehlásí (zvlášť přijímač a vysílač), slabá baterie; nové typy
     v `notify.wanted()`, `SHORT_TITLES`, `DEFAULTS` a v nastavení. Retence: měření čidel trvale, souhrny
     v `_maintenance`.
   - **5e – Ecowitt GW2000 (hotovo v kódu: `ecowitt.extra_sensors` → `sensors.ingest_internal`; sestava WS69 na plotě ~1,5 m + GW2000 + WH31 objednaná, na hardwaru neověřeno; směr větru, UV a záření z WS69 se ukládají do `ecowitt_raw`, UV a záření i do vrstvy čidel, směr větru jen v surových datech):** venkovní stanice jde přes stávající `ecowitt.py`; navíc přídavná čidla
     (WN31/WH31 `temp1f`/`humidity1`, WN34 `tf_ch1`, půda `soilmoisture1`) a baterie do vrstvy 5a. Limity brány:
     venkovní stanice, srážkoměr a čidlo blesků po 1 kusu; 8× WN30/WN31, 8× WN34, 16 půdních čidel.
   - **5c – udírna Borniak UWD-NW-70 WiFi (aplikace Borcook; jen průzkum, v kódu žádná integrace):** průzkum bez kódu – režim A ukáže domény
     v detailu zařízení, dostupnost hlídá `activity.py`, porty jednorázově ručně `nmap`. Lokální rozhraní →
     napojení přes 5a (jen čtení); jen cloud → ovládání zůstává v Borcooku. Výjimka z budoucího blokování pro
     udírnu a bránu Ecowitt.
   - **5d – včelí váha:** 4–6 úlů cca 150 m od domu, přímá viditelnost, bez elektřiny; stavba vlastní.
     Návrh a nákupní seznam: [VCELI_VAHA.md](VCELI_VAHA.md). Uzel u úlů a přijímač doma: Heltec WiFi
     LoRa 32 V4.3 (LoRa 868 MHz, od 12. 12. 2026 místo XIAO ESP32S3 + Wio-SX1262), HX711 u každého úlu,
     napájení jeden Li-ion 18650 do konektoru baterie (výdrž se změří na prvním kuse; solár zatím ne). Přijímač → HTTP do 5a. Firmware hotový, na hardwaru zatím neověřený ([firmware/vceli-vaha](../firmware/vceli-vaha/README.md)) z GitHub Actions, nahrání z prohlížeče,
     zprávy LoRa podepsané (HMAC), tajemství jen přes konfigurační portál. V GUI: kalibrace raw → kg (hotovo), režim údržby,
     poznámky. Začít 1–2 úly s levnými tenzometry, případně jeden kontrolní úl s jednobodovým tenzometrem.
   - **5b – vzdálený přístup přes Tailscale (hotovo: návod v README, testy Host a /setup přes 100.x):** web už na Linuxu poslouchá na `0.0.0.0`.
     Stačí: jméno z MagicDNS do `allowed_hosts`, pravidlo ufw pro `tailscale0` na port 8080,
     `tailscale up --accept-dns=false`, box není exit node, Hlídač není DNS tailnetu, nepoužívat
     `tailscale serve` (obešel by ochranu `/setup`) ani Funnel. Instaluje uživatel podle oficiálního návodu,
     ne `install.sh`. README to přiznání obsahuje.
   - **Vzdálený dohled – rozhodnutí (7. 12. 2026):** samostatná webová stránka v cloudu (Vercel + Supabase,
     Hlídač by tam posílal souhrny) **zamítnuta**. Data o provozu sítě by ležela u cizí služby (proti zásadě
     „nic ven“), šlo by o druhou aplikaci s vlastním přihlášením a ukazovala by jen kopii. Zamítnut i
     Cloudflare Tunnel (vlastní doména není zdarma, Cloudflare vidí provoz, požadavky jdou jako z 127.0.0.1
     a obešly by ochranu `/setup`). Vzdálený dohled = **Tailscale (5b) na data + healthchecks.io na výpadek
     domu**. Obojí zapnout až na stále běžícím Raspberry Pi 3B+ (na herním PC by healthchecks hlásil každé
     vypnutí).
   - **5g – mobilní pohled (hotovo, 7. 12. 2026: manifest, ikony, na telefonu obsah před menu):** hlavní stránka a stránka Čidla (včelí váha, udírna, Ecowitt) dobře
     čitelné na telefonu; web app manifest a ikona, aby šel Hlídač přidat na plochu telefonu a otevíral se
     jako aplikace. Bez service workeru a bez ukládání dat v telefonu (vždy živá data přes Tailscale).
     Manifest a ikony leží v `/static`, které je v `PUBLIC_PATHS` (jen statické soubory, žádná data).
   - **5f – MQTT (volitelně, později):** jen pokud přibudou zařízení, která jinak neumí (Home Assistant,
     Zigbee2MQTT, Tasmota). Mosquitto samostatným volitelným skriptem, ne v `PKGS` v `install.sh`.
   - **5h – televizní signál (hotovo, 7. 12. 2026):** televizor Hisense sílu signálu nevydává, proto USB tuner
     DVB-T2 (Hauppauge WinTV-dualHD, Si2168) na Raspberry Pi přes anténní rozbočovač. Měří **samostatná služba**
     `hlidac-tv` (oneshot + časovač 15 min), ne služba Hlídače: ta má `PrivateDevices=yes` a do DNS služby se kvůli
     tuneru nesahá. Výsledky jdou jako čidla přes příjem 5a (token v `/var/lib/hlidac-tv/tv.json`, přijetí v GUI),
     takže upozornění (`lock 1`, `cn_db 15`, nehlásí) a grafy jsou společné s ostatními čidly; vliv počasí na stránce
     Počasí (C/N a výpadky naladění proti klidu, bez trasy k LTE vysílači). Obraz se nedekóduje.
   - **Pořadí:** 5a (hotovo) → 5e (kód hotový, čeká na hardware) → 5c (průzkum) → 5d (prototyp 1–2 úly, čeká na desky a tenzometry) → zbytek úlů; 5b kdykoli; 5g hotovo; 5h po zapojení tuneru; 5f volitelně.
