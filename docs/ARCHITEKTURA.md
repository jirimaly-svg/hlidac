# Architektura Hlídače

## Režimy sběru

| Režim | Co vidí | Stav |
|---|---|---|
| **A – DNS** | DNS dotazy všech zařízení, která používají Hlídač jako DNS | **fáze 1 (hotovo)** |
| **B – brána (gateway)** | každé spojení: cílová IP, port, objem dat; obcházení DNS | fáze 3, nenaprogramováno; na Raspberry Pi 3B+ nepatří |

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
| `dns_sensor.py` | přeposílací DNS server; odpověď nemění, jen zaznamená dotaz. UDP dotaz, na který router do 1 s neodpoví, pošle znovu po 1 a 2 s (stejné bajty i ID, `RESEND_AFTER`) – jen uvnitř `dns.timeout`, takže klient nečeká déle než dřív; TCP se neopakuje; vypnout jde `[dns] opakovat = false` |
| `store.py` | zápis dotazů (v dávkách po 60 s; `db.hold()` drží po dobu běhu jedno spojení, ať se WAL nepřelévá po každé session – šetří SD kartu), správa zařízení, upozornění, retence |
| `discovery.py`, `netutil.py` | sken sítě bez Npcap a bez práv správce (systém sám provede ARP dotaz) |
| `categorize.py` | kategorie domén: ruční volba > nejspecifičtější shoda (pravidlo > seznam) > neznámé |
| `lists.py` | stahování a parsování seznamů (hosts / prosté domény / Adblock), jen na pokyn uživatele |
| `queries.py` | čtecí dotazy pro GUI, API a budoucí AI; od 1.35.0 `lte_heatmap` (mřížka den × hodina, bez „bez sítě“, nejhorší buňky od 5 měření) |
| `fwcheck.py` | volitelně 1× denně porovná firmware routeru s webem TP-Link a upozorní na novou verzi (nic neinstaluje) |
| `weather.py` | volitelně 1× za hodinu stáhne počasí pro obec (Open-Meteo, tabulka `weather`, s vlastní stanicí Ecowitt zůstává zálohou a zdrojem předpovědi) a vyhodnotí, jestli déšť, sníh, vítr nebo mráz zhoršují LTE (srovnání se stejnými hodinami dne za klidu); vysílač a počasí na trase k němu v `weather_path.py`, hlubší rozbor (zpoždění po dešti, námraza, sezóna, přepínání buněk) v `weather_deep.py` |
| `forecast.py` | archiv předpovědí (1–48 h předem), přesnost proti skutečnosti, oprava předpovědi podle vlastní stanice (průměrná chyba podle předstihu a části dne), výhled kvality LTE na 48 h |
| `astro.py` | východ a západ slunce, délka dne, fáze Měsíce a úplňky pro polohu z nastavení počasí; místní výpočet bez internetu (NOAA, Meeus) |
| `archiv.py` | trvalý denní archiv (`daily_archive`, od 1.43.0): z podrobných dat čidel, LTE, spotřeby dat a výpadků proudu zapíše za každý uplynulý den min / medián / max / průměr dřív, než je údržba smaže; nikdy se nemaže, odebrání čidla smaže jeho řádky |
| `dnes.py` | panel „Dnes doma“ na hlavní stránce (od 1.43.1): venku teď, noční minimum z předpovědi, plodiny k setí a okno na včely; jen čtení, každá část smí chybět |
| `frost.py` | varování před mrazem (od 1.43.0), jen s upozorněním na zahradu: z předpovědi večer před nocí (≤ 2 °C, jednou za noc) a ze stanice v noci (≤ 1 °C, projde nočním klidem); upozornění typu `frost` |
| `garden.py` | zahrada a včelín: víkendová okna pro úly a dny pro výsev podle nočních minim z předpovědi; výchozí kalendář plodin `data/garden.toml`, úpravy uživatele v `settings.garden_crops` (`garden.crops`); zimní připomínky; deník prací (`garden_log`) |
| `garden_notify.py` | denní upozornění na zahradu a včelín přes `notify.py` (zapíná se `garden_enabled`, nejvýš jednou denně) |
| `domain_digest.py` | denní souhrn nových domén (jedno upozornění na zařízení a den, z `device_domains.first_seen`); škodlivé domény hlásí hned `store.py`; nepřečtená upozornění starší 30 dní označí jako přečtená |
| `ecowitt.py` | volitelný HTTP příjem z meteostanice Ecowitt (protokol Customized/Ecowitt), jen z LAN a jen od schválené stanice; hodinové souhrny do `weather` (`source='ecowitt'`), trend tlaku |
| `sensors.py` | volitelný HTTP příjem z vlastních čidel (JSON, port 8092, jen z LAN, přijetí čidla a otisk tokenu), tabulky `sensors` a `sensor_readings`, upozornění (nehlásí, baterie, rozsah, náhlá změna, údržba), od 1.32.0 `export_csv` (CSV pro Excel, route `GET /cidla/{id}/export.csv`, za přihlášením), od 1.45.0 názvy veličin herního PC (čidlo `herni-pc`) a jejich grafy po jednotkách |
| `sensors_vaha.py` | včelí váha nad vrstvou čidel: přepočet surové hodnoty na kg, kalibrace (tára, známé závaží), poznámky u úlů, denní přehled vah (`sensors` jména re-exportuje) |
| `activity.py` | 1× za hodinu: známé zařízení je v noci (0–5 h) mnohem aktivnější než za 4 týdny, nebo pravidelně komunikující zařízení den mlčí; od 1.48.0 i `check_dns_quiet`: celá domácnost (kromě Raspberry a localhostu) se 6 h neptá na DNS, ačkoli týden předtím ano, jedno upozornění `dns_quiet` na epizodu (jen čte DNS dotazy, do DNS cesty nezasahuje) |
| `lte.py`, `cause.py`, `import_lte.py` | měření kvality LTE (ping, rychlost, signál z routeru); proč měření nedopadlo dobře (plná linka doma / slabý signál / síť operátora); import starého `lte_log.csv` |
| `mr600_ecc.py` | přihlášení k routeru TP-Link MR600 s novým firmwarem (nový firmware: klíč na křivce P-256, AES-GCM a podpis ECDH podle JavaScriptu routeru; verzi pozná podle délky klíče, starší P-224 obsluhuje knihovna); při chybě se použije třída z knihovny `tplinkrouterc6u` beze změny |
| `lte_bunka.py` | mobilní buňka LTE: pásmo, kanál, PCI a Cell ID z bloku `LTE_NET_STATUS`, záznam přepnutí buněk (tabulka `lte_cells`), možná přepnutí podle skoku RSRP; čistá logika bez přihlašování k routeru a bez hesel (`lte.py` jména re-exportuje) |
| `traffic.py`, `outbound.py` | spotřeba dat celkem a podle zařízení ze statistik routeru (nemožný skok počítadla nad 50 MB/s = chyba čtení, nepočítá se); neobvyklý tok dat ven (zařízení odesílá mnohem víc než dřív) |
| `wifi.py`, `routercheck.py`, `sms.py` | zařízení u routeru a historie připojení; jednou denně zjištění, jestli router vydává sílu signálu klientů Wi-Fi (`summarize_assoc`, jen názvy polí a čísla signálu, nastavení `wifi_signal_probe`; podklad pro mapu pokrytí); hlídání nastavení routeru (zabezpečení Wi-Fi, hosté, firmware, WPS, vzdálená správa); SMS ze SIM v routeru (schránka, přeposlání) |
| `notify.py`, `summary.py`, `home.py` | upozornění přes ntfy nebo Telegram; týdenní a denní souhrn (od 1.34.0 i včelí váhy: `summary.week["hives"]` přes `sensors_vaha.hives_day`; od 1.48.0 volba noční výhled `summary.night_outlook` z uložené předpovědi); hlavní stránka „je to v pořádku?“ (od 1.48.0 i chyba odesílání, stará záloha a předpověď, nečtený router) |
| `health.py`, `systemd.py` | Hlídač hlídá sám sebe: mezera v běhu, výpadek proudu (restart systému podle `boot_id` bez řádného ukončení; zápis až po seřízení hodin – RPi nemá RTC – `settings.power_pending`, konec = `btime` z `/proc/stat`; tabulka `power_outages`, `power_related` připisuje navazující výpadky, od 1.26.0), kontrola DNS dotazem, zaseknutí, healthchecks.io, watchdog systemd (sd_notify), paměť Hlídače (RSS) nad prahem, hodinová údržba (rozbor DNS, vzorek zápisů na SD kartu), od 1.33.0 `outage_spans()` (výpadky proudu za 7 dní pro šedé pruhy v grafech čidel; chyba čtení = prázdný seznam) |
| `ipv6.py` | je v domácí síti zapnuté IPv6 (router pak rozdává IPv6 DNS operátora a zařízení obcházejí Hlídač; na IPv6 Hlídač záměrně neposlouchá – MR600 neohlásí vlastní IPv6 DNS, prefix se mění)? Čte jen `/proc/net/if_inet6` (globální adresa na LAN rozhraní; Tailscale, Docker, veth se nepočítají) a `/proc/net/ipv6_route`; hodinová kontrola v `health.py` → upozornění `health` nejvýš 1× za 24 h, řádek na stránce Stav systému |
| `dns_rozbor.py` | „Proč je DNS pomalé“ na stránce Stav: rozbor odezvy DNS za 24 h (kódy odpovědí, timeouty, domény, přípony, klienti, typy dotazu, rozpad po hodinách, porovnání s přímým dotazem na router); počítá hodinová údržba, výsledek v settings `dns_rozbor` |
| `sysinfo.py` | stránka **Stav systému** (`/stav`): napájení (soubor firmwaru, na novějších jádrech čidlo `rpi_volt` v hwmon, nakonec `vcgencmd`) a teplota Raspberry Pi, místo na kartě, paměť, odezva DNS (medián a 95 % za 24 h z uloženého hodinového rozboru), paměť Hlídače (RSS, špička 24 h), swap, zápisy na SD kartu, záloha mimo kartu (stažená nebo zkopírovaná na flashku, `backup.offcard_last`); jen čte, chybějící údaj = „—“ |
| `vytizeni.py` | dlouhodobé vytížení počítače: každých 5 min (plánuje `health.py`, žádné vlákno navíc) jeden řádek do `system_load` – MemAvailable a swap z `/proc/meminfo`, procesor z rozdílu `/proc/stat`, zátěž, teplota, zpomalení (`sysinfo.throttled`); drží se 30 dní (`store.apply_retention`). Stránka Stav systému: medián a horších 5 % za 7 dní a slovní vyhodnocení podle pojmenovaných prahů (podklad pro zram / odlehčení / upgrade). Jen měří, žádné upozornění, mimo Linux `None` |
| `zaloha_pc.py` | stahování zálohy na herní PC (od 1.46.0): `GET /api/zaloha/posledni` s vlastním tokenem, jen šifrovaně, klíč vázaný na současné heslo, potvrzení uložení přes `If-None-Match` |
| `backup.py`, `sifra.py`, `update.py` | denní zálohy DB, stažení (šifrované heslem do Hlídače: scrypt + ChaCha20-Poly1305), šifrovaná kopie po záloze do adresáře `/media/hlidac-zaloha` (flashka; chybí-li, nezapíše se nic, ani na SD kartu; zmeškanou kopii dožene hodinová údržba), připomínka zálohy mimo kartu (po 7 dnech, upozornění `health` nejvýš 1× týdně), ověření poslední zálohy a obnova; aktualizace tlačítkem (větev `stabilni`, jen po zeleném CI) a návrat na předchozí verzi (Linux) |
| `overeni.py` | kontrola po aktualizaci (`python -m hlidac overit` a stránka `/overit`): web, DNS dotazem, integrita a verze DB, verze a commit, čerstvost zálohy, místo na disku, služba systemd; jen čte, řádky OK / POZOR / CHYBA, návratový kód 0/1 ([VYDANI.md](VYDANI.md)) |
| `wifimap.py` | mapa pokrytí Wi-Fi na pozemku (`/mapa-wifi`, cesty v `web/wifimap_routes.py`): obrázek pozemku v datovém adresáři (Pillow: otočení podle EXIF, zmenšení, JPEG bez metadat), body v tabulce `wifi_map_points` (poloha jako zlomek obrázku, dBm ručně nebo z čidla s metrikou `wifi_dbm` do 90 s), hodnocení pro 2,4 GHz a místa pro opakovač; od 1.29.0 dvě vrstvy (sloupec `layer`: `wifi` | `lora`, v URL `?vrstva=lora`), každá s vlastní stupnicí (`LEVELS`, `LORA_LEVELS` pro 868 MHz: výborný ≥ −90, dobrý ≥ −100, použitelný ≥ −110, slabý ≥ −118 dBm) a měřidlem (`wifi_dbm` / `lora_dbm`); místa pro opakovač jen u vrstvy Wi-Fi; Leaflet s `CRS.Simple`. Obrázek lze na pokyn uživatele jednou stáhnout z WMS Ortofoto ČÚZK (pevná adresa, EPSG:3857, jen území ČR, poloha v nastavení `wifimap_geo`). Od 1.30.0 jde bod zadat podle GPS: pole `coords` ve formuláři, `wifimap.gps_to_xy` obrací `ortho_bbox` z `wifimap_geo` (EPSG:3857) na zlomek obrázku; jen u snímku z ČÚZK, mimo snímek se bod odmítne; nahrání vlastního obrázku `wifimap_geo` maže (`forget_geo`) |
| `oscheck.py` | čekající aktualizace systému: `scripts/linux/os-check.sh` (root, `hlidac-os-check.timer` jednou denně v noci) udělá `apt-get update` a jen simulaci `apt-get -s dist-upgrade`, výsledek do `/var/lib/hlidac-update/os.json`; Hlídač ho jen čte (Stav systému, upozornění: bezpečnostní nejvýš 1× týdně, restart po novém jádru 1× na jádro). Nic neinstaluje ani nerestartuje (posudek 12. 12. 2026) |
| `wol.py` | Wake-on-LAN: magický paket (UDP 9) na všesměrovou adresu domácí sítě, tlačítko Probudit u zařízení; nic nepřijímá |
| `weby.py` | hlídání vlastních webů: každých 5 min GET (bez cookies, tělo nečte), výpadek po 2 neúspěších, upozornění `web_down`/`web_up`; když nejde ani ping na internet, kolo se přeskočí |
| `blocking.py` | volitelné blokování v DNS (výchozí vypnuto): jen stažené seznamy (přesná shoda, `Categorizer.list_match`) a ruční kategorie, nikdy rules.txt ani heuristika; vestavěné výjimky pro služby Hlídače, výjimky uživatele, pozastavení; rozhodnutí v paměti, chyba = přeposlat beze změny; dotaz se zapíše s `rcode='BLOCKED'` bez odezvy |
| `porovnani.py` | stránka **LTE, nebo Starlink?** (`/porovnani`): z měření za 30 dní (medián, večer, nejhorších 10 %, ztráty, výpadky přepočtené na měsíc, spotřeba) a orientačních údajů Starlinku (konstanty s datem ověření) skládá důvody pro/proti; nic nestahuje |
| `__init__.py`, `data/CHANGELOG.md` | číslo verze (`__version__`, jediný zdroj, `pyproject.toml` ho čte), štítek s datem a commitem sestavení, seznam změn pro stránku **Co je nového** (`/zmeny`). Číslo je jen informativní – o aktualizaci rozhoduje commit na `stabilni` |
| `oui.py` | výrobci síťových karet podle začátku MAC adresy |
| `webserver.py`, `zkusebni.py`, `demo.py` | web ve vlastním vlákně; přenosná zkušební verze bez instalace (`python -m hlidac.zkusebni`) s ukázkovými daty |
| `tv.py` | volitelné měření televizního signálu DVB-T2 přes USB tuner: samostatná služba `hlidac-tv` (`scripts/linux/tv-install.sh`, uživatel ve skupině `video`), `dvbv5-zap -m` po multiplexech, výsledek jako čidla `tv-k<kanál>` přes příjem 5a; vliv počasí `weather.tv_effect` |
| `web/` | FastAPI, Jinja2 šablony, Chart.js přibalený lokálně. `app.py` = sestavení aplikace, přihlášení a ochrana (Host, Origin, session); cesty po stránkách v `pages.py`, `settings_routes.py`, `connection_routes.py`, `api.py`; čtecí rozhraní pro Hub `hub_api.py` (`/api/hub/*`, od 1.31.0: výslovný výběr polí, bez SMS, MAC a textů chyb, souhrny v mezipaměti 60 s; od 1.47.0 nese snapshot i předpověď na tři dny po dnech a 72 hodin měření vlastní stanice, bez souřadnic; od 1.49.0 `weather/daily` = stanice po dnech) s tokenem `hubtoken.py` (otisk SHA-256 v `settings`, jen GET na `/api/hub/` z domácí sítě nebo Tailscale, volitelně jen z adresy Hubu, vlastní limiter pokusů, vydání a zrušení v Nastavení → Přístup pro Hub); stránka Blokování (`/blokovani`, šablona `blokovani.html`, oddíly dřív v Nastavení); stránka Router (`/router`, šablona `router.html`: přístup do routeru, nastavení měření a heslo k routeru, zabezpečení routeru a firmware, SMS, buňka LTE, síla Wi-Fi; oddíly dřív v Připojení a Nastavení; heslo k routeru se nesmí shodovat s heslem do Hlídače); stránka Zálohy (`/zalohy`, šablona `zalohy.html`: záloha, stažení, kopie na flashku, ověření, obnova; `backup.py`); stránka Aktualizace (`/aktualizace`, šablona `aktualizace.html`: aktualizace, Vrátit předchozí verzi, token GitHubu; při chybě šablony nouzová stránka s tlačítkem Vrátit předchozí verzi); oddíl Stav Hlídače je na `/stav#stav-hlidace`; Nastavení (`settings.html`) zůstalo Soukromí, Změna hesla, Databáze výrobců a rozcestník Přesunuto; stránka Upozornění do mobilu (`/mobil`, šablona `mobil.html`: kanál Telegram/ntfy, druhy upozornění, noční klid, souhrny, hlídání zvenku `#zvenku`, hlídání webů `#weby`; oddíly dřív v Nastavení, formuláře dál posílají na `/settings/notify…` a `/settings/weby`); `presun.py` = mapa přesunutých oddílů (stará stránka + kotva → nová stránka, adresy formulářů se nemění); `kontext.py` = sdílené drahé počty (např. zablokováno za 24 h) s mezipamětí 5 min; `rejstrik.py` = rejstřík „Kde co najdu“ a hledání funkcí |

## Datový model

Přesné schéma je v `hlidac/db.py` (verze schématu v `PRAGMA user_version`, migrace jen přidávají). Skupiny tabulek:

- **zařízení a DNS:** `devices` (klíčem je MAC, dočasně `ip-<adresa>`, dokud MAC neznáme), `device_ips`, `domains`,
  `device_domains`, `dns_queries` (surová data, retence 30 dní), agregace `stats_hourly`, `stats_domains_daily`,
- **upozornění a seznamy:** `alerts`, `list_sources`, `list_entries`,
- **router a LTE:** `lte_measurements`, `lte_cells`, `lte_traffic`, `router_clients`, `wifi_events`,
  `traffic_counters`, `device_traffic`, `sms`,
- **počasí:** `weather`, `weather_path`, `weather_forecast` (od schématu 14 sloupce `soil_temp_c`, `soil_moisture`), `weather_forecast_archive`, `ecowitt_raw`,
- **čidla:** `sensors`, `sensor_readings`, `sensor_notes`, mapa Wi-Fi `wifi_map_points` (od schématu 13 sloupec `layer`, výchozí `wifi`; `band` v plánu 5j je pásmo Wi-Fi, ne vrstva),
- **zahrada a včelín:** `garden_log` (deník prací, od schématu 14, jen přidávání),
- **vytížení počítače:** `system_load` (od schématu 11, drží se 30 dní),
- **nastavení:** `settings`.

## Upozornění

- **nové zařízení**: nové MAC v síti (od druhého skenu)
- **nová doména**: zařízení se poprvé ptá na novou eTLD+1; po dobu učení (3 dny od objevení zařízení)
  se neupozorňuje; reklama, sledování a telemetrie jen volitelně; malware vždy;
  nejvýš 20 upozornění na zařízení za hodinu
- **signál LTE horší než obvykle** (`lte_degraded`, `signal_horsi.py`): hodinový medián RSRP/SNR proti
  stejné hodině za 14 dní (min. 7 dní), 2 hodiny po sobě, nejvýš 1× za 24 h, ne při výpadku; s počasím a přepnutím buňky
- **záloha mimo kartu** (`health`, `backup.remind_offcard`): po 7 dnech bez stažení nebo kopie na flashku, nejvýš 1× týdně
- **IPv6 v domácí síti** (`health`, `ipv6.py`): router rozdává IPv6 DNS operátora, nejvýš 1× za 24 h
- **noční klid** (`notify.in_quiet`, výchozí vypnutý): do mobilu jen `QUIET_EXCEPT` (výpadek, nové zařízení,
  odesílání, SMS) a úroveň high; ostatní počty v `settings.notify_quiet_pending` a ráno jedna souhrnná zpráva

## Odchylky MVP od návrhu v1

- Přímo `sqlite3` místo SQLModel a Alembic: méně závislostí, verze schématu je v `PRAGMA user_version`.
- Discovery bez scapy a Npcap: žádný ovladač ani práva roota, stačí ping a ARP tabulka systému.
- Agregace (`stats_hourly`, `stats_domains_daily`) přibyly ve fázi 2; dlouhodobé grafy trendů po uplynutí retence zůstávají otevřené.
- ASN a obohacování IP přijdou až s režimem B, protože MVP vidí jen domény.

## Další fáze

Návrhy poradce k celému systému (27. 12. 2026) a jejich stav: [NAVRHY_PORADCE.md](NAVRHY_PORADCE.md).

2. Trendy a agregace (hotovo: `stats_hourly`, `stats_domains_daily`, souhrny `summary.py`), anomálie – noční provoz, zařízení, která „mlčí“ (možné DoH), neobvyklé odesílání (hotovo: `activity.py`, `outbound.py`), export CSV (čidla hotovo od 1.32.0, ostatní data nehotovo)
3. Linux box: **hotovo, běží na Raspberry Pi 3B+** (nativní služba systemd s návratem verzí: `install.sh`, `releases.sh`, `hlidac-guard.sh`). Režim brány (conntrack) je nenaprogramovaný a na Raspberry Pi nepatří; objemy dat a volitelné blokování hotové
4. (nehotovo, čeká na herní PC; Ollama poběží jen tam, ne na Raspberry Pi; **rozhodnuto 19. 12. 2026:** Hlídač běží dál na Raspberry Pi a Hub je nadstavba, která data jen čte a vyhodnocuje; strana Hlídače je hotová v 1.31.0: token jen pro čtení a `/api/hub/*`, posouzeno poradcem) Ollama a DeepSeek: AI pracuje nad funkcemi z `queries.py` (vystavené přes API a OpenAPI pro Open WebUI),
   čísla počítá aplikace a model je jen shrnuje
5. Čidla mimo síť a vzdálený přístup (navazuje na fázi 3; od 10. 12. 2026 Hlídač běží jako služba na Raspberry Pi 3B+, původně se počítalo s Linux Mint PC).
   Posouzeno poradcem (PR #57). Zásady: schéma jen přidávat, nové závislosti volitelné a importované líně,
   nic nového do povinných balíků `install.sh`, příjem čidel padá izolovaně (DNS běží dál), čidla jen číst,
   nikdy neovládat.
   - **Kde Hlídač běží (platí od 7. 12. 2026, nainstalováno 10. 12. 2026):** celý na vlastním Raspberry Pi 3B+
     (IP 192.168.1.101; 64bitový Raspberry Pi OS Lite, bez monitoru, SSH), stále zapnutém; Secondary DNS v routeru
     prázdné. Původní plán s herním PC (záložní DNS = router) je překonaný: herní PC Hlídač neprovozuje, později
     jen lokální AI (fáze 4) přes API a AI-Agent-Hub (později `hlidac/hub/`); Hlídač na něm nikdy nezávisí, Hub
     data jen čte (opačným směrem jde jen kopie záloh na PC). Postup instalace a obnovy: [PRECHOD_NA_RASPBERRY.md](PRECHOD_NA_RASPBERRY.md).
     CI kontroluje, že všechny balíky z `requirements.lock` mají sestavení pro aarch64 (workflow `aarch64`, job `raspberry`, jen při změně knihoven a jednou týdně).
     Šifrování hesel a tokenů v DB **zrušeno** (14. 12. 2026, dřív priorita P2 auditu): klíč by ležel na stejné
     kartě; šifrované jsou zálohy, které kartu opouštějí (`sifra.py`).
     Na 3B+ nepatří lokální AI a režim brány. Slabé místo je SD karta → týdenní stažení zálohy a náhradní karta;
     po dostavbě PC kopírování záloh na PC (od 1.43.8 přes NFS, neověřeno na hardwaru).
   - **5a – příjem čidel (hotovo):** `hlidac/sensors.py`, JSON `{sensor, token, values, battery_v, rssi}`, jen z LAN,
     schválení čidla a token jen v DB; upozornění mimo rozsah, náhlá změna, nehlásí, slabá baterie (viz tabulka modulů).
   - **5e – Ecowitt GW2000 (připojeno a posílá data od 21. 12. 2026):** venkovní WS69 na plotě (~1,5 m) + brána GW2000 + WH31.
     V Hlídači potvrzené (23. 12.): teplota, vlhkost, UV, záření a stav baterie venkovní jednotky; vlastní stránka brány
     ukazuje i vítr a směr. Srážky, teploměry WH31 a zobrazení větru v Hlídači (od 1.39.1) zatím potvrzené nejsou. Venkovní stanice jde přes `ecowitt.py`, přídavná čidla (WN31/WH31, WN34, půda) a baterie přes
     `ecowitt.extra_sensors` → `sensors.ingest_internal` do vrstvy 5a. Do čidel jdou od 1.39.1 i vítr, nárazy a intenzita
     srážek (`wind_kmh`, `gust_kmh`, `rain_rate_mm`), dále UV a záření; směr větru je jen v `ecowitt_raw` a na stránce
     Počasí. Od 1.40.0 stránka Počasí počítá rosný bod a VPD (`ecowitt.dew_point_c`, `vpd_kpa`; neukládá se). Limity brány: venkovní stanice,
     srážkoměr a čidlo blesků po 1 kusu; 8× WN30/WN31, 8× WN34, 16 půdních čidel.
   - **5c – udírna Borniak UWD-NW-70 WiFi (aplikace Borcook; jen průzkum, v kódu žádná integrace):** průzkum bez kódu – režim A ukáže domény
     v detailu zařízení, dostupnost hlídá `activity.py`, porty jednorázově ručně `nmap`. Lokální rozhraní →
     napojení přes 5a (jen čtení); jen cloud → ovládání zůstává v Borcooku. Výjimka z budoucího blokování pro
     udírnu a bránu Ecowitt.
   - **5d – včelí váha (firmware hotový; desky doma v testech, vážení neověřeno):** 4–6 úlů cca 150 m od domu, stavba vlastní.
     Uzel u úlů a přijímač doma jsou Heltec WiFi LoRa 32 V4.3 (od 12. 12. 2026, původně XIAO ESP32S3 + Wio-SX1262),
     napájení jeden Li-ion 18650, bez soláru. Přijímač posílá HTTP do 5a, zprávy LoRa jsou podepsané (HMAC).
     Přijímač přidává ke každému čidlu metriku `lora_dbm` (RSSI) a v Testu dosahu posílá čidlo `lora-test`
     (snr, lora_dbm, rssi), ze kterého Hlídač kreslí vrstvu LoRa v Mapě Wi-Fi (kvůli limitu 20 s na čidlo projde
     každá druhá zpráva z 10s intervalu; na hardwaru neověřeno).
     V GUI hotové: kalibrace raw → kg, režim údržby, poznámky. Přehled: [VCELI_VAHA.md](VCELI_VAHA.md),
     firmware: [firmware/vceli-vaha](../firmware/vceli-vaha/README.md). Začít 1–2 úly.
   - **5b – vzdálený přístup přes Tailscale (hotovo):** jméno z MagicDNS do `allowed_hosts`, pravidlo ufw pro `tailscale0`
     na port 8080, `tailscale up --accept-dns=false`; box není exit node, Hlídač není DNS tailnetu, bez
     `tailscale serve` (obešel by ochranu `/setup`) a bez Funnelu. Instaluje uživatel podle oficiálního návodu,
     ne `install.sh`; postup v [příručce](PRIRUCKA.md#přístup-z-mobilu-mimo-domov-tailscale-volitelné).
   - **Vzdálený dohled – rozhodnutí (7. 12. 2026):** samostatná webová stránka v cloudu (Vercel + Supabase,
     Hlídač by tam posílal souhrny) **zamítnuta**. Data o provozu sítě by ležela u cizí služby (proti zásadě
     „nic ven“), šlo by o druhou aplikaci s vlastním přihlášením a ukazovala by jen kopii. Zamítnut i
     Cloudflare Tunnel (vlastní doména není zdarma, Cloudflare vidí provoz, požadavky jdou jako z 127.0.0.1
     a obešly by ochranu `/setup`). Vzdálený dohled = **Tailscale (5b) na data + healthchecks.io na výpadek
     domu**. Obojí zapnout až na stále běžícím Raspberry Pi 3B+ (na herním PC by healthchecks hlásil každé
     vypnutí).
   - **5g – mobilní pohled (hotovo):** hlavní stránka a Čidla čitelné na telefonu, web app manifest a ikony ve `/static`
     (bez service workeru, bez dat v telefonu).
   - **5f – MQTT (volitelně, později):** jen pokud přibudou zařízení, která jinak neumí (Home Assistant,
     Zigbee2MQTT, Tasmota). Mosquitto samostatným volitelným skriptem, ne v `PKGS` v `install.sh`.
   - **5h – televizní signál (hotovo):** USB tuner DVB-T2 na Raspberry Pi, měří samostatná služba `hlidac-tv`
     (ne služba Hlídače, ta má `PrivateDevices=yes`), výsledky jako čidla přes 5a (token v `/var/lib/hlidac-tv/tv.json`),
     vliv počasí na stránce Počasí. Obraz se nedekóduje.
   - **5i – elektřina (návrh architekta 14. 12. 2026, nehotovo):** výpadky proudu a kvalita napětí. Při výpadku
     zhasne naráz Raspberry Pi, router (LTE), brána GW2000 i přijímač LoRa; venkovní WS69 a uzel u úlů běží
     na baterii dál, jen je nikdo neposlouchá.
     1. **Výpadek proudu z vlastní značky (zdarma, bez hardwaru):** Hlídač zapisuje „žiju“ každou minutu;
        po startu bez řádného vypnutí uloží výpadek od–do (přesnost ~1 min) a po obnovení pošle jedno
        upozornění. Řádný restart (aktualizace, `reboot`) se za výpadek nepočítá. Restart systému se pozná podle
        `boot_id`; zapíše se až po seřízení hodin z NTP (RPi nemá RTC). Pád jádra nebo tvrdý reset se počítá
        jako výpadek proudu. (hotovo v 1.26.0)
     2. **Jedna příčina, jedno upozornění:** výpadky LTE, meteostanice, čidel a webů v intervalu výpadku proudu
        se nehlásí zvlášť, přiřadí se k němu. Mezery v datech dostanou štítek „výpadek proudu“ – vyhodnocení
        LTE a počasí je nebere jako poruchu čidla ani špatný signál. Hotovo v 1.26.0: okno 15 min po zápisu
        výpadku (`health.power_related`, LTE, čidla, weby); co nefunguje i po okně, ohlásí se. Štítek mezer
        v grafech zatím ne.
     3. **Úlová váha – ukládání a doposlání (firmware, hotovo v kódu, na hardwaru neověřeno):** uzel čeká na
        potvrzení (ACK) od přijímače; nepotvrzená měření drží ve frontě v paměti RTC a pošle je znovu při
        dalším probuzení. Přijímač předá i stáří měření (`age_s`), aby se doposlaná data zařadila správně.
        Při výpadku proudu doma se data z úlů neztratí; ztratí se jen při odpojení baterie uzlu.
     4. **Doplnění meteodat:** díra v datech GW2000 se po výpadku doplní z historie Open-Meteo, označená
        jako „Open-Meteo“, ne vlastní měření.
     5. **Napětí v síti (volitelný hardware):** chytrá zásuvka Shelly s měřením (Plug M/S Gen3, ~350–700 Kč),
        čtená místně přes HTTP API (Gen2+ RPC, bez cloudu), na Wi-Fi routeru s rezervací DHCP; RPi zůstává
        na kabelu. Data jako čidlo přes 5a: napětí, pokles pod 207 V, přepětí nad 253 V (230 V ±10 %),
        souvislost s bouřkami. Zásuvka může být zapojená v přepěťové ochraně. Při úplném výpadku nic nezapíše
        – ten pozná bod 1. Zásuvky jen přes cloud (Tuya, Xiaomi) ne.
     6. **UPS – rozhodnout podle dat (za několik měsíců):** podle četnosti výpadků z bodu 1. Kandidát je malá
        DC UPS pro router (12 V) + RPi, GW2000 a přijímač LoRa (5 V USB), případně UPS deska pro RPi s hlášením
        výpadku (řádné vypnutí chrání SD kartu). Powerbanka jako UPS **zamítnuta**: při přepnutí krátce
        přeruší výstup, nedá RPi vědět o výpadku a trvalé nabíjení zatěžuje baterii.
     7. **Lednice a mrazák (do budoucna, volitelný hardware, přidáno 14. 12. 2026):** teplota přes Ecowitt.
        Ne WH31 dovnitř (kovová skříň tlumí 868 MHz, v mrazáku slábnou baterie, kondenzace), ale čidlo
        s kabelovou sondou: vysílač venku na boku, tenký kabel těsněním dveří. Kandidát **WN30** (3 m kabel,
        −40 až 60 °C; software ho bere jako WH31, sdílí 8 kanálů GW2000 – se 4× WH31 + 2 sondy = 6),
        alternativa WN34L. Data jako čidlo přes 5a. Upozornění: mrazák nad −12 °C, lednice nad 8 °C
        (prahy v nastavení); ke každému výpadku proudu z bodu 1 připsat, na kolik teplota vystoupala
        a za jak dlouho se vrátila (během výpadku je GW2000 bez proudu, průběh chybí – celou křivku dá až
        UPS z bodu 6); volitelně hlášení dlouho otevřených dveří podle rychlého nárůstu teploty.
     Pořadí: 1 a 2 do samohlídání hned; 3 do firmwaru váhy před ověřením na hardwaru; 4 s 5e; 5 po koupi zásuvky; 6 až podle dat; 7 po koupi sond.
   - **5j – venkovní AP na půdě (návrh 14. 12. 2026, čeká na hardware: TP-Link EAP110-Outdoor + kabel Cat6):**
     tlusté zdi → samostatný AP v režimu AP (ne opakovač) na půdě pod eternitem, 2,4 GHz, pevný kanál 1/6/11
     odlišný od MR600, stejné SSID a heslo; napájení pasivním PoE 24 V z adaptéru v balení u MR600, kabel Cat6
     uvnitř domu souběžně s TV koaxem. Eternit = azbestocement: nevrtat, neřezat, nešlapat, AP na krov nebo štít.
     Až bude AP zapojený (jeden PR):
     1. **Mapa Wi-Fi – zdroj a podmínky:** do `wifi_map_points` přidat sloupce `ap` (`mr600` | `puda`, výchozí
        `mr600`), `band` (`2.4` | `5`, výchozí `2.4`), `cond` (`sucho` | `mokro` | prázdné – mokrý eternit tlumí víc);
        značka bodu a vyhodnocení „kde opakovač“ zvlášť podle zdroje. Hlavní opora mapy zůstává ruční měření
        a `wifi_dbm` z čidel; `wifi_signal_probe` je jen doplněk (MR600 sílu signálu klientů spolehlivě nedává
        a klienty AP vůbec nevidí).
     2. **Rychlý zápis v terénu:** formulář si pamatuje poslední zdroj, pásmo a podmínky (stačí zadat dBm a
        poznámku); filtr podle zdroje a pásma; zvýraznění bodů pod hranicí podle stávající stupnice `LEVELS`
        (ne nový práh, aby mapa souhlasila s legendou).
     3. **Výpadky proudu:** AP označit jako infrastrukturu a jeho `device_silent` zařadit do `power_related`
        (při výpadku 230 V spadne PoE adaptér i AP).
     4. **Čtení signálu z AP:** jednorázová zkouška (jako `wifi_signal_probe` u routeru), co nabízí webové rozhraní
        samostatného EAP (seznam klientů s RSSI), případně SNMP; podle výsledku napojit do mapy. Omada Controller
        na RPi 3B+ ne (moc těžký).
     **PoE přepěťová ochrana (RJ45) – volitelná:** jen pokud propouští pasivní PoE 24 V a je připojená k PE; u kabelu
     vedeného jen uvnitř a antény pod střechou bez venkovního stožáru je přínos malý.
   - **Fáze nejsou lineární:** podfáze 5a–5j a režimy A/B se dělají podle potřeby a podle toho, jaký hardware
     přijde – čísla jsou označení, ne pořadí. Platné pořadí je v řádku níže a v [TYM.md](TYM.md).
   - **Pořadí:** 5a (hotovo) → 5e (běží od 21. 12., zbývá ověřit srážky, WH31 a vítr) → 5c (průzkum) → 5d (prototyp 1–2 úly, desky doma, čeká na tenzometry) → zbytek úlů; 5b kdykoli; 5g hotovo; 5h po zapojení tuneru; 5f volitelně; 5i body 1–3 hotové; 5j po zapojení AP.
