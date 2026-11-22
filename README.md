# Hlídač

Lokální monitor domácí sítě. Zjistí, na jaké servery se ptají televize, telefony, notebooky
a další zařízení, a rozpozná reklamu, sledování (trackery) a telemetrii.

- **Žádný cloud, žádná telemetrie.** Data zůstávají v lokální SQLite databázi.
- Navenek aplikace komunikuje jen tak, že přeposílá DNS dotazy (výchozí cíl je router, takže
  se chování sítě nemění). Seznamy domén stahuje jen tehdy, když na to klikneš v Nastavení.
- Python · FastAPI · SQLite · MIT licence

> Stav: **MVP (fáze 1)**: inventář zařízení, DNS monitoring, kategorizace, dashboard
> a upozornění na nová zařízení a nové domény. Plán dalších fází je v [docs/ARCHITEKTURA.md](docs/ARCHITEKTURA.md).

## Jak to funguje

Zařízení v síti se před každým spojením ptají DNS serveru („jaká je IP adresa `samsungacr.com`?“).
Hlídač funguje jako DNS server: dotaz si zapíše a beze změny ho přepošle routeru.
Z dotazů pozná, které zařízení (podle MAC adresy) s jakými službami komunikuje.

Co MVP **nevidí**: objem přenesených dat a spojení na IP adresy bez DNS dotazu.
To přinese režim brány (gateway) na Linuxu ve fázi 3. Zařízení, která používají šifrované DNS
(DoH, např. Chrome nebo Firefox se „zabezpečeným DNS“), se Hlídače neptají. Přehled je u nich neúplný.

## Instalace na Windows 11

1. Na stránce repozitáře klikni na **Code → Download ZIP** a ZIP rozbal do `C:\Hlidac`.
   Vznikne složka `C:\Hlidac\hlidac-main`, se kterou se dál pracuje.
2. Pokud nemáš Python 3.11 nebo novější, nainstaluj ho z [python.org](https://www.python.org/downloads/)
   (zaškrtni *Add python.exe to PATH*), nebo příkazem `winget install Python.Python.3.12`.
3. Otevři PowerShell, přejdi do složky projektu a spusť instalaci (o práva správce si řekne sám):
   ```powershell
   cd C:\Hlidac\hlidac-main
   powershell -ExecutionPolicy Bypass -File scripts\windows\install.ps1
   ```
   Skript nainstaluje závislosti, povolí ve firewallu port 53 jen pro místní síť
   a vytvoří spouštěč `start-hlidac.bat`.
   S parametrem `-Autostart` se Hlídač spustí automaticky po každém přihlášení.
4. Spusť `start-hlidac.bat` a otevři http://localhost:8080. Při prvním spuštění nastavíš heslo.
5. V **Nastavení → Seznamy** klikni na *Aktualizovat všechny zapnuté*. Přibalená pravidla
   (Smart TV, Google, Apple, Microsoft…) fungují i bez toho.

Data (databáze, konfigurace, log) jsou v `%LOCALAPPDATA%\Hlidac`.

## Jak do Hlídače poslat provoz

### Varianta A: test na jednom zařízení (doporučený začátek)

Router zůstane beze změny. Na testovaném zařízení ručně nastav DNS server na IP adresu notebooku
(instalační skript ji vypíše):

- **Android (Samsung):** Wi-Fi → ozubené kolečko u sítě → Zobrazit více → Nastavení IP: *Statické*.
  IP zvol mimo rozsah DHCP routeru (u MR600 je výchozí .100–.199, tedy např. `192.168.1.50`),
  brána `192.168.1.1`, prefix `24`, DNS 1 = IP notebooku. Zároveň vypni *Soukromé DNS*
  (Nastavení → Připojení → Další nastavení připojení → Soukromé DNS → Vypnuto).
- **iPhone:** Nastavení → Wi-Fi → (i) → Konfigurovat DNS → *Ručně* → přidej IP notebooku a ostatní smaž.
- **Televize:** Nastavení sítě → ruční (statické) nastavení IP → DNS = IP notebooku.

Když notebook vypneš nebo usne, internet přestane fungovat jen tomuto zařízení. Stačí vrátit DNS na automatické.

### Varianta B: celá síť (router Archer MR600)

1. Notebooku zarezervuj pevnou IP: http://tplinkmodem.net → Advanced → Network → LAN Settings
   (rezervace adres, *Address Reservation*; přesný název se může podle firmwaru lišit).
2. Ve stejné sekci v DHCP serveru nastav **Primary DNS** = IP notebooku. Secondary DNS nech prázdné,
   jinak by ho zařízení občas použila a monitoring by měl mezery.
3. Zařízení si nový DNS vezmou po obnovení DHCP: odpoj je a znovu připoj k Wi-Fi, nebo je restartuj.

⚠️ **Dokud notebook neběží, nefunguje internet v celé síti.** Vypni uspávání
(Nastavení → Napájení → Při napájení ze sítě přejít do režimu spánku: *Nikdy*).
**Jak to vrátit:** v routeru nastav Primary DNS zpět na `0.0.0.0` (původní hodnota = DNS dělá router sám).
Tahle varianta dává smysl hlavně na stále zapnutém počítači (plánovaný linuxový box).

## Upozornění

- **Nové zařízení v síti**: hlásí se od druhého skenu sítě (při prvním skenu je nové všechno).
- **Nová doména**: zařízení se poprvé ptá na novou registrovatelnou doménu (`*.samsungacr.com` = jedna doména).
  Během prvních 3 dnů od objevení zařízení se jeho domény jen „učí“ a neupozorňuje se na ně.
  Domény ze seznamů reklamy, sledování a telemetrie se ve výchozím stavu nehlásí (bylo by jich moc),
  ve statistikách ale jsou. Škodlivé domény (malware) se hlásí vždy.
- Upozornění se zobrazují v GUI. Tlačítkem *Zapnout notifikace* povolíš i systémové notifikace
  prohlížeče (fungují na `http://localhost`).

Nastavení je v `hlidac.toml` v datovém adresáři:

```toml
[alerts]
learning_days = 3
notify_ads_tracking = false

[web]
host = "127.0.0.1"   # pro přístup z telefonu zadej IP notebooku
port = 8080

[dns]
upstream = ["192.168.1.1"]
```

## API

Všechna data jsou dostupná i jako JSON (po přihlášení), dokumentace je na http://localhost:8080/api/docs.
Na API se ve fázi 4 napojí lokální AI (Ollama + DeepSeek), např. `/api/devices/{id}/activity`
pro otázku „Co dnes dělala moje televize?“.

## Vývoj

```bash
python -m venv .venv && . .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
pytest
HLIDAC_DNS_PORT=5353 HLIDAC_WEB_PORT=8080 python -m hlidac --home ./instance
```

## Řešení problémů

| Problém | Řešení |
|---|---|
| „DNS senzor neběží – nelze otevřít port 53“ | Port drží jiný program (např. sdílení připojení k internetu ve Windows, Hyper-V/WSL DNS proxy, AdGuard). Zjistíš to příkazem `netstat -ano \| findstr :53`. |
| Zařízení nemají internet | Ověř, že Hlídač běží (zelená tečka „DNS běží“) a firewall povoluje port 53 (instalace jako správce, síť je *Soukromá*). Nouzově vrať DNS na zařízení na automatické, v routeru Primary DNS na `0.0.0.0`. |
| Zařízení se v dotazech neobjevuje | Používá šifrované DNS (DoH) nebo pevně nastavený DNS (např. 8.8.8.8). Vypni na něm *Soukromé / zabezpečené DNS*. |
| Výrobce „Soukromá (náhodná) MAC“ | Telefon používá pro Wi-Fi náhodnou adresu. Zařízení pojmenuj ručně, adresa je pro jednu síť stálá. |

## Licence

MIT. Přibalené: [Chart.js](https://www.chartjs.org/) (MIT). Databáze výrobců (IEEE OUI) a seznam veřejných
přípon pocházejí z knihoven `netaddr` a `tldextract`.
