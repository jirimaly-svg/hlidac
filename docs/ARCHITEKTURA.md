# Architektura Hlídače

## Režimy sběru

| Režim | Co vidí | Stav |
|---|---|---|
| **A – DNS** | DNS dotazy všech zařízení, která používají Hlídač jako DNS | **fáze 1 (hotovo)** |
| **B – brána (gateway)** | každé spojení: cílová IP, port, objem dat; obcházení DNS | fáze 3 (Linux) |

Router Archer MR600 v5 neumí zrcadlení portů, syslog ani SSH. V DHCP ale umí nastavit vlastní
LAN DNS server, a na tom stojí režim A. Režim B: linuxový box zapojený za LAN port MR600
vytvoří vlastní síť (dvojitý NAT, bridge režim není potřeba).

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
| `weather.py` | volitelně 1× za hodinu stáhne počasí pro obec (Open-Meteo, tabulka `weather`, později i vlastní stanice Ecowitt) a vyhodnotí, jestli déšť, sníh, vítr nebo mráz zhoršují LTE (srovnání se stejnými hodinami dne za klidu) |
| `forecast.py` | archiv předpovědí (1–48 h předem), přesnost proti skutečnosti, oprava předpovědi podle vlastní stanice (průměrná chyba podle předstihu a části dne), výhled kvality LTE na 48 h |
| `ecowitt.py` | volitelný HTTP příjem z meteostanice Ecowitt (protokol Customized/Ecowitt), jen z LAN a jen od schválené stanice; hodinové souhrny do `weather` (`source='ecowitt'`), trend tlaku |
| `activity.py` | 1× za hodinu: známé zařízení je v noci (0–5 h) mnohem aktivnější než za 4 týdny, nebo pravidelně komunikující zařízení den mlčí (jen čte DNS dotazy, do DNS cesty nezasahuje) |
| `web/` | FastAPI, Jinja2 šablony, Chart.js přibalený lokálně |

## Datový model

`devices` (klíčem je MAC, dočasně `ip-<adresa>`, dokud MAC neznáme; potom se data sloučí) ·
`device_ips` · `domains` (eTLD+1, kategorie, zdroj kategorie) · `device_domains` (první a poslední výskyt
domény u zařízení, počet dotazů) · `dns_queries` (surová data, retence 30 dní) · `alerts` ·
`list_sources` / `list_entries` · `settings`.

## Upozornění v1

- **nové zařízení**: nové MAC v síti (od druhého skenu)
- **nová doména**: zařízení se poprvé ptá na novou eTLD+1; po dobu učení (3 dny od objevení zařízení)
  se neupozorňuje; reklama, sledování a telemetrie jen volitelně; malware vždy;
  nejvýš 20 upozornění na zařízení za hodinu

## Odchylky MVP od návrhu v1

- Přímo `sqlite3` místo SQLModel a Alembic: méně závislostí, verze schématu je v `PRAGMA user_version`.
- Discovery bez scapy a Npcap: odpadá instalace ovladače na Windows.
- Agregace (`stats_hourly`) a dlouhodobé trendy po uplynutí retence přijdou ve fázi 2.
- ASN a obohacování IP přijdou až s režimem B, protože MVP vidí jen domény.

## Další fáze

2. Trendy a agregace, anomálie (noční provoz, skoky), zařízení, která „mlčí“ (možné DoH), export CSV
3. Linux Mint box, Docker (`network_mode: host`), režim brány s conntrack, objemy dat, volitelné blokování
4. Ollama a DeepSeek: AI pracuje nad funkcemi z `queries.py` (vystavené přes API a OpenAPI pro Open WebUI),
   čísla počítá aplikace a model je jen shrnuje
5. Čidla mimo síť a vzdálený přístup (navazuje na fázi 3, běží na Linux Mint boxu):
   - **5a – společná vrstva čidel:** obecná tabulka měření (zařízení, veličina, hodnota, čas), příjem přes
     MQTT (Mosquitto na Linux boxu, jen z LAN), obecná upozornění: hodnota mimo rozsah, náhlá změna,
     čidlo nehlásí, slabá baterie. `ecowitt.py` zůstává beze změny (HTTP příjem už hotový).
   - **5b – vzdálený přístup:** Tailscale na Linux boxu a v telefonu; GUI poslouchá i na adrese Tailscale,
     jméno z MagicDNS v `allowed_hosts`. Nic se nevystavuje do internetu (LTE je za CGNAT).
     Upozornění dál přes Telegram, web slouží k prohlížení grafů.
   - **5c – udírna Borniak (Wi-Fi, aplikace Borcook):** nejdřív průzkum – Hlídač zaznamená, kam udírna
     komunikuje (DNS, režim B) a jaké porty má otevřené. Lokální rozhraní → napojení do vrstvy čidel;
     jen cloud → Hlídač hlídá jen dostupnost a kam posílá data, ovládání zůstává v Borcooku.
   - **5d – včelí váha:** 4–6 úlů cca 150 m od domu, bez elektřiny. Jedna krabička u úlů (ESP32 + LoRa
     868 MHz, HX711 a tenzometry pro každý úl, teplotní čidlo pro kompenzaci driftu), baterie LiFePO4
     s malým solárním panelem, měření 1× za 30–60 min v hlubokém spánku. U domu LoRa přijímač → MQTT.
     Začít 1–2 kontrolními úly, krabička rovnou na 6 vstupů. Upozornění: denní přírůstek (snůška),
     náhlý propad o kilogramy (roj), zimní úbytek zásob s odhadem, výpadek čidla nebo baterie.
   - **5e – vlastní stanice Ecowitt (GW2000):** po koupi jen nasměrovat bránu na `ecowitt.py`.
     Limity brány GW2000: venkovní stanice, srážkoměr a čidlo blesků po 1 kusu; 8 čidel teploty
     a vlhkosti (WN30/WN31), 8 teplotních sond WN34, 16 půdních čidel.
