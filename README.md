# Hlídač

Lokální monitor domácí sítě. Zjistí, na jaké servery se ptají televize, telefony, počítače
a další zařízení, a rozpozná reklamu, sledování (trackery) a telemetrii.

- **Žádný cloud, žádná telemetrie.** Data zůstávají v lokální SQLite databázi. (Výjimka jen když si sám
  zapneš volitelný vzdálený přístup přes Tailscale, viz [příručka](docs/PRIRUCKA.md#přístup-z-mobilu-mimo-domov-tailscale-volitelné).)
- Navenek aplikace komunikuje jen tak, že přeposílá DNS dotazy (výchozí cíl je router, takže
  se chování sítě nemění). Seznamy domén (stránka Blokování) a databázi výrobců zařízení (Nastavení → Databáze výrobců) stahuje jen tehdy, když na to klikneš.
  Měření kvality připojení (pingy, test rychlosti) a kontrola firmwaru routeru běží jen tehdy, když je zapneš.
  Firmware Hlídač nikdy sám neinstaluje.
- Python · FastAPI · SQLite · MIT licence

> Stav (prosinec 2026): **fáze 1–2 hotové, fáze 5 rozpracovaná**. Plán dalších fází je v [docs/ARCHITEKTURA.md](docs/ARCHITEKTURA.md).
>
> **Kde Hlídač běží:** jen na **Linuxu** – hlavně na **Raspberry Pi 3B+** (64bitový Raspberry Pi OS Lite, bez monitoru,
> stále zapnuté; od 10. 12. 2026 přesunutý ze starého notebooku), stejně tak na PC s Linux Mint. Windows se nepodporuje.
> Herní PC (Linux Mint) je jen nadstavba (lokální AI, později záložní kopie) – Hlídač na něm nezávisí.
> Návod: [Instalace na Raspberry Pi a Linuxu](#instalace-na-raspberry-pi-a-linuxu) a [docs/PRECHOD_NA_RASPBERRY.md](docs/PRECHOD_NA_RASPBERRY.md).
>
> **Doma nejde internet?** → [Nouzový postup](#nouzový-postup) (1 minuta).

## Co Hlídač umí

Podrobnosti ke každé funkci jsou v [uživatelské příručce](docs/PRIRUCKA.md).

- **DNS a zařízení** – inventář zařízení v síti, jejich DNS dotazy a kategorie (reklama, sledování, telemetrie, malware); viz [Jak to funguje](#jak-to-funguje).
- **Upozornění** – nové zařízení, nová nebo škodlivá doména, neobvyklé odesílání dat, signál LTE horší než obvykle, IPv6 v síti, noční klid: [Upozornění](docs/PRIRUCKA.md#upozornění) a [do mobilu](docs/PRIRUCKA.md#upozornění-do-mobilu) (Telegram, ntfy, [denní souhrn](docs/PRIRUCKA.md#denní-souhrn-volitelný), [SMS z routeru](docs/PRIRUCKA.md#sms-z-routeru)).
- **LTE a počasí** – signál, odezva, výpadky, [mapa, kdy je LTE horší](docs/PRIRUCKA.md#mapa-kdy-je-lte-horší) (den × hodina) a vliv počasí na připojení, výhled na 48 h: [Kvalita připojení (LTE)](docs/PRIRUCKA.md#kvalita-připojení-lte), [Počasí a LTE](docs/PRIRUCKA.md#počasí-a-lte).
- **Meteostanice** – vlastní Ecowitt (WS69, GW2000, WH31) přímo po domácí síti: [Vlastní meteostanice Ecowitt](docs/PRIRUCKA.md#vlastní-meteostanice-ecowitt).
- **Čidla a včelí váha** – příjem měření z vlastních zařízení, upozornění na roj a slabou baterii, stažení hodnot do Excelu (CSV), změny váhy úlů v [týdenním souhrnu](docs/PRIRUCKA.md#týdenní-souhrn), výpadky proudu jako šedé pruhy v grafech: [Vlastní čidla](docs/PRIRUCKA.md#vlastní-čidla), [docs/VCELI_VAHA.md](docs/VCELI_VAHA.md).
- **Zahrada a včelín** – víkendová okna pro prohlídku úlů, kdy sít a sázet (podle předpovědi a teploty půdy), připomínky řezu a česneku, deník prací a volitelné upozornění; prahy jsou zatím neověřený návrh: [Zahrada a včelín](docs/PRIRUCKA.md#zahrada-a-včelín).
- **TV signál** – měření DVB-T2 přes USB tuner: [Televizní signál (DVB-T2)](docs/PRIRUCKA.md#televizní-signál-dvb-t2).
- **Wi-Fi mapa** – síla Wi-Fi na pozemku a druhá vrstva pro dosah LoRa 868 MHz (včelí váha), přepínač nahoře na stránce Mapa Wi-Fi v menu. Bod jde zadat i podle GPS souřadnic, ale jen když je podkladem snímek z ČÚZK (u vlastního obrázku ne).
- **Hlídání webů** – dostupnost vlastních webů (Správa SSZ, StockWatcher), oddíl Hlídání webů na stránce [Upozornění do mobilu](docs/PRIRUCKA.md#hlídání-webů) (menu Ochrana).
- **Blokování reklam a sledování** – volitelné, na stránce Blokování (menu Ochrana); při chybě se dotaz vždy přepošle beze změny.
- **Wake-on-LAN** – zapnutí herního PC na dálku: [Wake-on-LAN](docs/PRIRUCKA.md#wake-on-lan-zapnutí-počítače-na-dálku).
- **Stav systému** – teplota, napájení, karta, paměť, dlouhodobé vytížení, odezva DNS a rozbor „Proč je DNS pomalé“, IPv6 v síti a stáří zálohy mimo kartu: [Stav systému](docs/PRIRUCKA.md#stav-systému).
- **Zálohy** – denní záloha databáze, stažení šifrované zálohy, šifrovaná kopie na flashku, připomínka zálohy mimo SD kartu, ověření a obnova: [Zálohy databáze](docs/PRIRUCKA.md#zálohy-databáze).
- **Aktualizace** – tlačítkem s návratem na předchozí verzi a kontrolou po aktualizaci: [Aktualizace a odinstalace](docs/PRIRUCKA.md#aktualizace-a-odinstalace), [docs/VYDANI.md](docs/VYDANI.md).
- **Vzdálený přístup** – z mobilu mimo domov přes Tailscale: [Přístup z mobilu mimo domov](docs/PRIRUCKA.md#přístup-z-mobilu-mimo-domov-tailscale-volitelné).
- **Přístup pro Hub** – token jen pro čtení a `/api/hub/*` pro lokální AI na herním PC (nadstavba, Hlídač na ní nezávisí): [Přístup pro Hub](docs/PRIRUCKA.md#přístup-pro-hub).

## Jak to funguje

Zařízení v síti se před každým spojením ptají DNS serveru („jaká je IP adresa `samsungacr.com`?“).
Hlídač funguje jako DNS server: dotaz si zapíše a beze změny ho přepošle routeru.
Z dotazů pozná, které zařízení (podle MAC adresy) s jakými službami komunikuje.

Co samotný DNS monitoring **nevidí**: spojení na IP adresy bez DNS dotazu (objem dat podle zařízení ukazují stránky Připojení a detail zařízení ze statistik routeru).
To přinese režim brány (gateway) na Linuxu ve fázi 3. Zařízení, která používají šifrované DNS
(DoH, např. Chrome nebo Firefox se „zabezpečeným DNS“), se Hlídače neptají. Přehled je u nich neúplný.

## Nouzový postup

Hlídač je DNS server celé domácnosti. Když neběží (nebo je vypnuté Raspberry Pi), zařízení
nepřeloží adresy a „nejde internet“, přestože LTE funguje. Postup od nejrychlejšího:

1. **Internet hned zpátky (bez Hlídače):** v prohlížeči http://tplinkmodem.net → Advanced → Network →
   LAN Settings → **Primary DNS `0.0.0.0`** → Save. Zařízení odpoj a znovu připoj k Wi-Fi
   (nebo počkej pár minut). Hlídač tím z cesty zmizí, nic se nesmaže.
2. **Běží Hlídač?** Na Raspberry Pi (přes SSH, `ssh pi@192.168.1.101`): `systemctl status hlidac` (zelené *active (running)*).
   Pokud ne: `sudo systemctl restart hlidac` a důvod ukáže `journalctl -u hlidac -n 50`.
3. **Pokazila to poslední aktualizace?** Systém → Aktualizace → *Vrátit předchozí verzi*,
   nebo v terminálu `sudo hlidac-vratit`. Přepne na předchozí nainstalovanou verzi, ověří DNS i web
   a když ani ta nefunguje, nechá tu dosavadní. Log: `/var/lib/hlidac-update/posledni.log`.
4. **Hlídač zase běží** → v routeru vrať Primary DNS na IP adresu Raspberry Pi (viz [Varianta B](#varianta-b-celá-síť-router-archer-mr600)).

Aby ses o výpadku dozvěděl, i když stojí celé Raspberry Pi, nastav si
[healthchecks.io](#hlídač-hlídá-sám-sebe): napíše do mobilu, když Hlídač 10 minut nehlásí, že žije.

## Instalace na Raspberry Pi a Linuxu

**Hlavní cesta: Raspberry Pi 3B+ s 64bitovým Raspberry Pi OS Lite** (bez monitoru, přes SSH; postup krok za krokem
v [docs/PRECHOD_NA_RASPBERRY.md](docs/PRECHOD_NA_RASPBERRY.md)). Stejný skript funguje i na stále zapnutém PC s Linux Mint 22
(nebo Ubuntu 24.04), ale herní PC se vypíná, takže Hlídač na něm nedoporučujeme. Hlídač tu běží jako **služba na pozadí**:
spustí se sám po zapnutí počítače, nikdo nemusí být přihlášený a po případném pádu se sám restartuje.
Vše se ovládá přes web.

1. Otevři **Terminál** (nabídka vlevo dole → Terminál, nebo Ctrl+Alt+T).
2. První instalace jde ze ZIPu (repozitář je veřejný, přihlášení není potřeba): na GitHubu **Code → Download ZIP**,
   ZIP rozbal, ve složce `hlidac-main` klikni pravým tlačítkem → *Otevřít v terminálu* a spusť:

   ```bash
   sudo bash scripts/linux/install.sh
   ```

   Zeptá se na tvoje heslo k počítači (při psaní se nic nezobrazuje, to je v pořádku).
3. Skript doinstaluje, co chybí (Python venv, `ping`, `ip`), vytvoří službu `hlidac` a na konci vypíše
   **IP adresu zařízení** a **adresu webu**, na Raspberry Pi `http://192.168.1.101:8080`.
4. **Na tomto zařízení** otevři `http://localhost:8080` (na PC i ikonu *Hlídač* v nabídce aplikací) a nastav si heslo.
   Raspberry Pi nemá monitor, proto se používá SSH tunel: [krok 5 v docs/PRECHOD_NA_RASPBERRY.md](docs/PRECHOD_NA_RASPBERRY.md#5-první-heslo-do-hlídače-přes-tunel).
   Při prvním spuštění to z jiného zařízení nejde, aby heslo nemohl nastavit nikdo jiný v síti.
   Potom se přihlásíš odkudkoli z domácí sítě.
5. Na stránce **Blokování → Seznamy** klikni na *Aktualizovat všechny zapnuté*.
6. V routeru zarezervuj zařízení pevnou IP a pak nastav DNS podle [Varianty B](#varianta-b-celá-síť-router-archer-mr600)
   (Hlídačem je toto zařízení). Na PC s Linux Mint vypni usínání: *Nastavení systému → Řízení napájení* → uspávání *Nikdy* (Raspberry Pi neusíná).

Další (jak zjistit, že běží, aktualizace a odinstalace, co instalace změní, přenos na jiný počítač): [příručka](docs/PRIRUCKA.md#instalace-a-provoz).

## Jak do Hlídače poslat provoz

Hlídač zařízení uvidí, jen když se na něj ptají DNS dotazy. Pro zkoušku nastav DNS na jednom zařízení (varianta A),
pro celou domácnost v routeru (varianta B).

### Varianta A: test na jednom zařízení (doporučený začátek)

Router zůstane beze změny. Na testovaném zařízení ručně nastav DNS server na IP adresu Hlídače
(Raspberry Pi: `192.168.1.101`, jinak ji instalační skript vypíše):

- **Android (Samsung):** Wi-Fi → ozubené kolečko u sítě → Zobrazit více → Nastavení IP: *Statické*.
  IP zvol mimo rozsah DHCP routeru (u MR600 je výchozí .100–.199, tedy např. `192.168.1.50`; Raspberry Pi s Hlídačem má `.101` v rozsahu, ale drží ji rezervace v routeru, takže je to v pořádku),
  brána `192.168.1.1`, prefix `24`, DNS 1 = IP Hlídače. Zároveň vypni *Soukromé DNS*
  (Nastavení → Připojení → Další nastavení připojení → Soukromé DNS → Vypnuto).
- **iPhone:** Nastavení → Wi-Fi → (i) → Konfigurovat DNS → *Ručně* → přidej IP Hlídače a ostatní smaž.
- **Televize:** Nastavení sítě → ruční (statické) nastavení IP → DNS = IP Hlídače.

Když Hlídač přestane běžet, internet přestane fungovat jen tomuto zařízení. Stačí vrátit DNS na automatické.

### Varianta B: celá síť (router Archer MR600)

1. Raspberry Pi s Hlídačem (`192.168.1.101`) zarezervuj pevnou IP: http://tplinkmodem.net → Advanced → Network → LAN Settings
   (rezervace adres, *Address Reservation*; přesný název se může podle firmwaru lišit).
2. Ve stejné sekci v DHCP serveru nastav **Primary DNS** = IP Raspberry Pi s Hlídačem (`192.168.1.101`).
   **Secondary DNS** nech prázdné: Raspberry Pi je stále zapnuté a monitoring pak nemá mezery. (Záložní DNS by
   znamenal, že se zařízení občas zeptají i jinam a ty dotazy Hlídač neuvidí.)
3. Zařízení si nový DNS vezmou po obnovení DHCP: odpoj je a znovu připoj k Wi-Fi, nebo je restartuj.
4. **Vypnout IPv6 pro domácí síť.** MR600 rozdává v síti i IPv6 a jako IPv6 DNS ohlašuje DNS operátora (Vodafone);
   vlastní IPv6 DNS v LAN nastavit neumí. Windows dává IPv6 DNS přednost, takže by se ptal Vodafonu a Hlídače obcházel (Hlídač to pozná
   a ukáže na stránce **Stav systému**, pošle i upozornění). Postup: http://tplinkmodem.net → Advanced → Network →
   Internet → profily APN: vytvoř **nový profil se stejným APN** jako stávající, **PDP Type `IPv4`**, ulož ho
   a nastav jako výchozí. Názvy se podle firmwaru mohou lišit. LTE se na chvíli odpojí.
   **Ověření na Windows:** `ipconfig /all` – u *DNS Servers* je jen `192.168.1.101`; `nslookup seznam.cz` uvádí
   server `192.168.1.101`. Když po změně nejde internet, nastav zpátky jako výchozí původní profil.
   Hlídač zatím na IPv6 neposlouchá záměrně: MR600 neumí v LAN ohlásit vlastní IPv6 DNS a globální adresa
   Raspberry Pi se mění, takže by to nepomohlo. Firemní notebook (VPN, Zscaler) může mít vlastní DNS i po vypnutí
   IPv6 – to je v pořádku a do jeho nastavení se nezasahuje.

⚠️ **Bez záložního DNS: dokud Hlídač neběží, nefunguje internet v celé síti** (postup při výpadku: [Nouzový postup](#nouzový-postup)).
**Jak to vrátit:** v routeru nastav Primary DNS zpět na `0.0.0.0` (původní hodnota = DNS dělá router sám).
Tahle varianta dává smysl jen na stále zapnutém zařízení, tedy na Raspberry Pi (viz [Instalace na Raspberry Pi a Linuxu](#instalace-na-raspberry-pi-a-linuxu)).

## Hlídač hlídá sám sebe

- **Mezera v běhu:** po spuštění Hlídač pozná, že neběžel déle než 10 minut, a pošle upozornění s časem a pravděpodobnou příčinou.
- **DNS senzor neběží** déle než 5 minut: upozornění vždy.
- **Paměť a DNS:** Hlídač upozorní, když sám zabírá víc než 300 MB paměti; na stránce Stav systému je rozbor, proč je DNS pomalé (LTE, interní jména, nebo Hlídač) – viz [příručka](docs/PRIRUCKA.md#proč-je-dns-pomalé).
- **Zvenku (volitelně):** když stojí celé Raspberry Pi, nemůže Hlídač poslat nic. Na stránce **Upozornění do mobilu** (menu Ochrana, oddíl Hlídání Hlídače zvenku)
  jde vložit Ping URL bezplatné služby [healthchecks.io](https://healthchecks.io) (kontrola: Period 5 min, Grace 10 min,
  v Integrations připojit Telegram nebo ntfy). Hlídač ji volá každých 5 minut jen tehdy, když je v pořádku;
  když volání přestanou chodit, služba napíše sama. Posílá se jen prázdný požadavek, žádná data.

## Kde co najdeš

| Dokument | Co v něm je |
|---|---|
| stránka **Kde co najdu** (`/kde`, menu Systém) | rejstřík všeho, co Hlídač umí, s odkazy na stránky a oddíly; stejné funkce najde i hledání nahoře (např. „heslo k routeru“, „Telegram“, „Výpadky“, „Spotřeba dat“) |
| [docs/PRIRUCKA.md](docs/PRIRUCKA.md) | uživatelská příručka: upozornění, LTE a počasí, meteostanice, zahrada a včelín, čidla, TV, zálohy, aktualizace, Tailscale, API, vývoj |
| [docs/VYDANI.md](docs/VYDANI.md) | vydání ověřené verze, aktualizace a kontrola po ní (`overit`), návrat při chybě |
| [docs/PRECHOD_NA_RASPBERRY.md](docs/PRECHOD_NA_RASPBERRY.md) | reinstalace Raspberry Pi od nuly, náhradní karta, obnova ze zálohy |
| [docs/ARCHITEKTURA.md](docs/ARCHITEKTURA.md) | architektura, tabulka modulů, plán fází |
| [docs/ZAHRADA_VCELY.md](docs/ZAHRADA_VCELY.md) | zahrada a včelín: pravidla, prahy plodin, rozhodnutí |
| [docs/VCELI_VAHA.md](docs/VCELI_VAHA.md) | včelí váha: co dělá, schéma, rozhodnutí |
| [docs/ZAPOJENI.md](docs/ZAPOJENI.md) | zapojení, kusovník a montáž hardwaru (včelí váha, meteostanice) |
| [firmware/vceli-vaha/README.md](firmware/vceli-vaha/README.md) | firmware včelí váhy: nahrání, nastavení, rádio, piny |
| [hardware/vceli-vaha-dps](hardware/vceli-vaha-dps/README.md) | včelí váha: návrh nosné desky (DPS) uzlu – schéma, kusovník, piny (neověřeno na hardwaru) |
| [hardware/vceli-vaha-lora](hardware/vceli-vaha-lora/README.md) | včelí váha: schémata rádiového spoje, umístění a uchycení uzlu a přijímače |
| [hardware/vceli-vaha-ram](hardware/vceli-vaha-ram/) | včelí váha: svařovací výkresy rámu podložky (PDF, SVG, DXF) |
| [docs/TYM.md](docs/TYM.md) | hlavní architekt, specialisté a otevřené úkoly |
| [docs/CI_NA_NOTEBOOKU.md](docs/CI_NA_NOTEBOOKU.md) | záložní varianta testů na vlastním počítači (nepoužívá se) |
| [hlidac/data/CHANGELOG.md](hlidac/data/CHANGELOG.md) | co je nového v jednotlivých verzích |

## Řešení problémů

| Problém | Řešení |
|---|---|
| „DNS senzor neběží“ | `journalctl -u hlidac -n 50` ukáže důvod. Port 53 drží jiný program (`sudo ss -lunp 'sport = :53'`; systemd-resolved na `127.0.0.53` nevadí), nebo je v `/var/lib/hlidac/hlidac.toml` `listen = "0.0.0.0"` místo `"auto"`. Po úpravě `sudo systemctl restart hlidac`. |
| Web nejde otevřít z telefonu | Je zapnutý `ufw` s jinou sítí? `sudo ufw status`. Nebo se změnila IP zařízení: `ip -4 addr`. |
| Zařízení nemají internet | Ověř, že Hlídač běží (zelená tečka „DNS běží“) a firewall (`ufw`) povoluje port 53 z místní sítě. Nouzově vrať DNS na zařízení na automatické, v routeru Primary DNS na `0.0.0.0`. |
| Zařízení se v dotazech neobjevuje | Používá šifrované DNS (DoH) nebo pevně nastavený DNS (např. 8.8.8.8). Vypni na něm *Soukromé / zabezpečené DNS*. |
| „Heslo se při prvním spuštění nastavuje na počítači, kde Hlídač běží“ | Otevři Hlídač na tom počítači přes `http://localhost:8080` (zkušební verze `:8088`). |
| „Příliš mnoho chybných pokusů“ | Po 5 špatných heslech se přihlášení z té adresy na 15 minut zablokuje; při mnoha chybách z různých adres se pokusy jen zpomalí. Počkej, nebo se přihlas z počítače, kde Hlídač běží. |
| Po změně hesla mě to odhlásilo na mobilu | Tak to má být: změna hesla i odhlášení zneplatní staré přihlášení. Přihlas se znovu. |
| Nejde se přihlásit do správy routeru | Router pustí jen jedno přihlášení najednou a Hlídač se k němu přihlašuje při každém měření. Na stránce **Router** klikni na *Pustit mě do routeru (5 min)*, pak se přihlas. Z routeru se po práci odhlas. |
| Telegram hlásí „odmítl chat ID“ | V poli chat ID musí být jen číslo. Prohlížeč (hlavně Edge) tam umí doplnit uložené jméno – přepiš ho a heslo do Hlídače piš ručně. Chat ID zjistíš tlačítkem *Najít chat ID* nebo v Telegramu u `@userinfobot`. Na „Uložit heslo?“ v prohlížeči dej *Teď ne*. |
| Výrobce „Soukromá (náhodná) MAC“ | Telefon používá pro Wi-Fi náhodnou adresu. Zařízení pojmenuj ručně, adresa je pro jednu síť stálá. |

## Licence

MIT. Přibalené: [Chart.js](https://www.chartjs.org/) (MIT). Databáze výrobců (IEEE OUI) a seznam veřejných
přípon pocházejí z knihoven `netaddr` a `tldextract`.
