# Hlídač

Lokální monitor domácí sítě. Zjistí, na jaké servery se ptají televize, telefony, notebooky
a další zařízení, a rozpozná reklamu, sledování (trackery) a telemetrii.

- **Žádný cloud, žádná telemetrie.** Data zůstávají v lokální SQLite databázi. (Výjimka jen když si sám
  zapneš volitelný vzdálený přístup přes Tailscale, viz níže.)
- Navenek aplikace komunikuje jen tak, že přeposílá DNS dotazy (výchozí cíl je router, takže
  se chování sítě nemění). Seznamy domén a databázi výrobců zařízení stahuje jen tehdy, když na to klikneš v Nastavení.
  Měření kvality připojení (pingy, test rychlosti) běží jen tehdy, když ho zapneš na stránce **Připojení → Signál a odezva**.
  Kontrola nového firmwaru routeru (1× denně stránka podpory TP-Link) běží jen tehdy, když ji zapneš
  v Nastavení → Zabezpečení routeru. Firmware Hlídač nikdy sám neinstaluje.
- Python · FastAPI · SQLite · MIT licence

> Stav (prosinec 2026): **fáze 1–2 hotové, fáze 5 rozpracovaná**. Inventář zařízení, DNS monitoring
> a kategorizace, upozornění do mobilu, kvalita LTE s rozborem příčin a výhledem podle počasí,
> spotřeba dat, hlídání routeru a SMS, zálohy, aktualizace tlačítkem s návratem, příjem čidel
> (včelí váha, meteostanice Ecowitt), mapa Wi-Fi, hlídání vlastních webů, blokování reklam, Wake-on-LAN
> a měření televizního signálu. Plán dalších fází je v [docs/ARCHITEKTURA.md](docs/ARCHITEKTURA.md).
>
> **Kde Hlídač běží:** na **Raspberry Pi 3B+** (64bitový Raspberry Pi OS Lite, bez monitoru, stále zapnuté;
> od 10. 12. 2026 přesunutý z Windows notebooku). Návod: [Instalace na Raspberry Pi a Linuxu](#instalace-na-raspberry-pi-a-linuxu)
> a [docs/PRECHOD_NA_RASPBERRY.md](docs/PRECHOD_NA_RASPBERRY.md). Návody pro Windows níže zůstávají (zkušební verze
> a instalace na notebooku), ale hlavní cesta to není. Herní PC je jen nadstavba (lokální AI, později záložní kopie) –
> Hlídač na něm nezávisí.
>
> **Doma nejde internet?** → [Nouzový postup](#nouzový-postup) (1 minuta).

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
3. **Pokazila to poslední aktualizace?** Nastavení → Aktualizace → *Vrátit předchozí verzi*,
   nebo v terminálu `sudo hlidac-vratit`. Přepne na předchozí nainstalovanou verzi, ověří DNS i web
   a když ani ta nefunguje, nechá tu dosavadní. Log: `/var/lib/hlidac-update/posledni.log`.
4. **Hlídač zase běží** → v routeru vrať Primary DNS na IP adresu Raspberry Pi (viz [Varianta B](#varianta-b-celá-síť-router-archer-mr600)).

Aby ses o výpadku dozvěděl, i když stojí celé Raspberry Pi, nastav si
[healthchecks.io](#hlídač-hlídá-sám-sebe): napíše do mobilu, když Hlídač 10 minut nehlásí, že žije.

## Zkušební verze na Windows (bez instalace)

> Windows není hlavní cesta (Hlídač běží na Raspberry Pi); zda podpora Windows zůstane, je otevřená otázka.

Na vyzkoušení a proklikání GUI, třeba na firemním notebooku bez práv správce.

1. **Code → Download ZIP**, ZIP rozbal (např. do Dokumentů) a ve složce dvakrát klikni na **`Vyzkouset.bat`**.
   Potřebuješ Python 3.11+ (instalace z [python.org](https://www.python.org/downloads/) „jen pro mě“
   práva správce nepotřebuje). Poprvé se stáhnou knihovny (pár minut, do ~30 MB).
2. Otevře se prohlížeč na <http://localhost:8088>, zvolíš si heslo (platí jen pro zkušební verzi).
   Ukončení: zavři okno konzole nebo stiskni Ctrl+C.

Co zkušební verze dělá a nedělá:

- **Nic neinstaluje:** Python knihovny jsou ve složce `.venv-zkusebni`, data v `zkusebni-data` vedle `.bat`.
  Konec zkoušení = smazat tyto dvě složky (nebo celou rozbalenou složku). S plnou instalací
  (`Instalovat.bat`, data v `%LOCALAPPDATA%\Hlidac`) se nepere – má jiný port i jiná data.
- **Nezasahuje do sítě:** DNS senzor poslouchá jen na `127.0.0.1:53530`, nemění se DNS, firewall
  ani autostart, nehledá zařízení v síti. Vyzkoušet DNS jde příkazem `nslookup -port=53530 seznam.cz 127.0.0.1`.
- **Měření LTE a upozornění do mobilu jsou vypnutá** a vypnou se při každém spuštění: router TP-Link pustí
  do administrace jen jedno přihlášení najednou, takže by se Hlídač a běžící `lte_monitor.py` navzájem
  odhlašovali a SMS by chodily dvakrát. `lte_monitor.py` klidně nech běžet.
- **Data z `lte_monitor.py`:** `lte_log.csv` se naimportuje sám, když leží vedle `Vyzkouset.bat`, když ho na
  `.bat` přetáhneš myší, nebo ho Hlídač najde ve složce běžícího `lte_monitor.py`. Jinak se na cestu
  zeptá. Soubor se jen čte a při dalším spuštění se doplní nová měření. Ručně:
  `python -m hlidac import-lte lte_log.csv`, případně nahrání na stránce *Připojení*.
- **Ukázková data:** při prvním spuštění se zeptá, jestli přidat zařízení a DNS dotazy označené **DEMO**
  (aby šly proklikat stránky Zařízení a Domény).

## Instalace na Windows 11

> Starší cesta, ze které se přešlo na Raspberry Pi (hlavní cesta je [Linux/Raspberry Pi](#instalace-na-raspberry-pi-a-linuxu)).

1. Pokud nemáš Python 3.11 nebo novější, nainstaluj ho z [python.org](https://www.python.org/downloads/)
   (zaškrtni *Add python.exe to PATH*).
2. Na stránce repozitáře klikni na **Code → Download ZIP** a ZIP rozbal do `C:\Hlidac`
   (vznikne `C:\Hlidac\hlidac-main`).
3. Ve složce `C:\Hlidac\hlidac-main` dvakrát klikni na **`Instalovat.bat`** a potvrď dotaz Windows
   (práva správce jsou potřeba jen kvůli pravidlu firewallu pro port 53).
4. Instalace vytvoří na ploše a v nabídce Start ikonu **Hlídač** a aplikaci rovnou spustí:
   vpravo dole vedle hodin se objeví ikona oka a otevře se prohlížeč s přehledem.
   Při prvním spuštění si nastavíš heslo.
5. V **Nastavení → Seznamy** klikni na *Aktualizovat všechny zapnuté*.

### Ovládání

- **Spuštění:** ikona *Hlídač* na ploše nebo v nabídce Start. Okno konzole se neotevírá.
- **Ikona vedle hodin** (případně schovaná pod šipkou ^): dvojklikem otevřeš přehled, pravým tlačítkem
  menu: stav, *Spouštět po přihlášení*, složka s daty, **Ukončit Hlídač**.
  Zelená tečka = DNS senzor běží, červená = problém.
- **Upozornění** (nové zařízení, nová doména) chodí jako notifikace Windows.
- **Aktualizace:** stáhni nový ZIP, rozbal ho přes starý (*Nahradit soubory*) a znovu spusť `Instalovat.bat`.
  Běžící Hlídač se sám ukončí a po instalaci znovu spustí. Data a heslo zůstávají.
- `start-hlidac.bat` spouští Hlídač s oknem konzole, což se hodí při hledání chyb.

Data (databáze, konfigurace, log, ikona) jsou v `%LOCALAPPDATA%\Hlidac`.

## Instalace na Raspberry Pi a Linuxu

**Hlavní cesta: Raspberry Pi 3B+ s 64bitovým Raspberry Pi OS Lite** (bez monitoru, přes SSH; postup krok za krokem
v [docs/PRECHOD_NA_RASPBERRY.md](docs/PRECHOD_NA_RASPBERRY.md)). Stejný skript funguje i na stále zapnutém PC s Linux Mint 22
(nebo Ubuntu 24.04), ale herní PC se vypíná, takže Hlídač na něm nedoporučujeme. Hlídač tu běží jako **služba na pozadí**:
spustí se sám po zapnutí počítače, nikdo nemusí být přihlášený a po případném pádu se sám restartuje.
Ikona vedle hodin tu není, vše se ovládá přes web.

1. Otevři **Terminál** (nabídka vlevo dole → Terminál, nebo Ctrl+Alt+T).
2. Repozitář je soukromý, takže první instalace jde ze ZIPu: na GitHubu (přihlášený) **Code → Download ZIP**,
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
5. V **Nastavení → Seznamy** klikni na *Aktualizovat všechny zapnuté*.
6. V routeru PC zarezervuj pevnou IP a pak nastav DNS podle [Varianty B](#varianta-b-celá-síť-router-archer-mr600)
   (Hlídačem je toto zařízení). Na PC s Linux Mint vypni usínání: *Nastavení systému → Řízení napájení* → uspávání *Nikdy* (Raspberry Pi neusíná).

### Jak zjistit, že běží

- **Web:** zelená tečka „DNS běží“ v horní liště.
- **Terminál:** `systemctl status hlidac`. Má tam být zeleně `active (running)`.
- **Log:** `journalctl -u hlidac -f` (živě, ukončíš Ctrl+C), případně `journalctl -u hlidac -n 100`.
- Ruční restart: `sudo systemctl restart hlidac`, zastavení: `sudo systemctl stop hlidac`
  (po zastavení nefunguje DNS v síti, pokud je router nastavený na Hlídač).

### Wake-on-LAN: zapnutí počítače na dálku

Na stránce zařízení (Zařízení → počítač) je tlačítko **Probudit (Wake-on-LAN)**. Typicky se jím z Raspberry Pi zapíná herní PC. Hlídač pošle do domácí sítě „magický
paket“ a uspaný nebo vypnutý počítač se zapne. Z mobilu mimo domov to jde přes Tailscale. Počítač musí:

- být připojený **kabelem** (přes Wi-Fi se probouzení většinou nedá) – v Hlídači pak vyberte zařízení s MAC
  adresou síťové karty, ne Wi-Fi,
- mít probouzení povolené v **BIOSu**. ASUS (např. TUF B650E-PLUS): při startu klávesa **Del** →
  *Advanced Mode* (F7) → **Advanced → APM Configuration**: *Power On By PCI-E* = **Enabled**,
  *ErP Ready* = **Disabled**. Uložit klávesou F10,
- mít probouzení povolené v **systému**. Linux Mint (jednou, v terminálu):
  `nmcli connection show` (název kabelového připojení), pak
  `sudo nmcli connection modify "Wired connection 1" 802-3-ethernet.wake-on-lan magic`.
  Windows: Správce zařízení → síťová karta → Upřesnit: *Wake on Magic Packet* = Zapnuto a v Řízení spotřeby
  zaškrtnout *Povolit zařízení probudit počítač*; vypnout *Rychlé spuštění*.

### Aktualizace a odinstalace

- **Aktualizace tlačítkem:** v **Nastavení → Aktualizace** vlož přístupový token GitHubu (jen pro čtení, návod je
  přímo tam). Hlídač pak jednou denně zkontroluje novou verzi, pošle upozornění a tlačítkem *Aktualizovat teď*
  ji stáhne a nainstaluje (dělá to systémová služba `hlidac-update` s právy správce; Hlídač sám je nemá).
  Log poslední aktualizace: `/var/lib/hlidac-update/posledni.log`.
- **Aktualizace ručně:** nový ZIP a znovu `sudo bash scripts/linux/install.sh`. Data, heslo i nastavení zůstávají.
  Starou rozbalenou složku z verzí před 1.0.0 smaž přes `sudo rm -rf hlidac-main` (zůstaly v ní soubory roota).
- **Verze:** číslo verze (např. `1.0.1`) je nahoře u stavu DNS a v Nastavení → Aktualizace; klik na něj otevře
  stránku **Co je nového** (seznam změn je v `hlidac/data/CHANGELOG.md`). U *Vrátit předchozí verzi* je vidět,
  na jakou verzi se vrátíš. Číslo je jen pro přehled – aktualizace se řídí ověřenou větví `stabilni`.
- **Odinstalace:** nejdřív **vrať DNS v routeru**: http://tplinkmodem.net → Advanced → Network →
  LAN Settings → Primary DNS zpět na `0.0.0.0`, ulož a zařízení znovu připoj k Wi-Fi.
  Pak v terminálu spusť `sudo bash /opt/hlidac/uninstall.sh`. Data v `/var/lib/hlidac` zůstanou,
  takže nová instalace naváže tam, kde jsi skončil. Úplné smazání včetně dat:
  `sudo bash /opt/hlidac/uninstall.sh --purge`. Odinstalace smaže i pravidla firewallu ufw s komentářem
  „Hlidac …“. Výjimka: po návratu na verzi starší než prosinec 2026 zůstanou pravidla pro porty 8091 a 8092
  (jen z místní sítě) – najdeš je v `sudo ufw status numbered` a smažeš `sudo ufw delete <číslo>`.

### Přenos z Windows na Raspberry Pi (proběhl 10. 12. 2026)

Celý postup přechodu na Raspberry Pi 3B+ krok za krokem, včetně nákupního seznamu, meteostanice a včelí váhy:
[docs/PRECHOD_NA_RASPBERRY.md](docs/PRECHOD_NA_RASPBERRY.md). Po obnově zálohy na jiném počítači se záznam
„Tento počítač (Hlídač)“ sám přesune na nový počítač a notebook zůstane jako „Předchozí počítač s Hlídačem“.

0. **Nejjednodušší – celá databáze:** na notebooku v **Nastavení → Zálohy databáze** klikni na *Zálohovat teď*
   a zálohu *Stáhni* (šifruje se heslem do Hlídače). Na Linuxu ji tamtéž nahraj tlačítkem *Obnovit ze zálohy*
   s heslem zálohy = heslem z notebooku. Přenese se všechno
   (zařízení, historie, měření, nastavení, heslo k routeru i Telegram) a Hlídač se sám restartuje.
   Přihlásíš se pak heslem z notebooku. Body 1–3 tím odpadají, zbývá bod 4.
1. **Historie měření LTE:** zkopíruj `lte_log.csv` z notebooku (např. na flashku) a na stránce
   **Připojení** ho naimportuj tlačítkem *Import*. Nebo v terminálu:
   `sudo hlidac-import /media/$USER/FLASHKA/lte_log.csv` (cestu doplníš tak, že soubor přetáhneš do okna terminálu).
   Opakovaný import nevadí, duplicity se přeskočí.
2. **Router:** na stránce **Připojení → Signál a odezva** zadej znovu heslo k routeru a měření zapni.
3. **Upozornění do mobilu:** v **Nastavení → Upozornění do mobilu** vyber Telegram a zadej token bota
   a chat ID. Hlídač uložený token nezobrazuje, proto ho vezmi u @BotFather (`/mybots` → bot → *API Token*).
   Chat ID je vidět v nastavení Hlídače na notebooku, případně pošli botovi zprávu a klikni na *Najít chat ID*.
   U ntfy se v aplikaci přihlas k novému tématu.
4. **Na notebooku vypni `lte_monitor.py`** (a také Hlídač nebo aspoň měření připojení v něm),
   jinak by SMS z routeru a upozornění chodily do mobilu dvakrát a router by měl dvojnásobek přihlášení.

### Co instalace na systému změní

| Co | Kde |
|---|---|
| Program (vlastní Python venv) | `/opt/hlidac` |
| Data: databáze, `hlidac.toml`, log | `/var/lib/hlidac` (jen pro uživatele `hlidac`, obsahuje i heslo k routeru) |
| Služba | `/etc/systemd/system/hlidac.service`, běží pod systémovým uživatelem `hlidac`, ne pod rootem |
| Záložní DNS tohoto PC = router | `/etc/systemd/resolved.conf.d/hlidac.conf` |
| Firewall (jen když je nainstalovaný `ufw`) | povoleno 53/udp, 53/tcp, 8080/tcp, 8091/tcp (meteostanice) a 8092/tcp (čidla) jen z místní sítě |
| Příkaz pro import a zástupce | `/usr/local/bin/hlidac-import`, `/usr/share/applications/hlidac.desktop` |

**Port 53 a systemd-resolved:** Mint má vlastní DNS mezipaměť (systemd-resolved), která drží adresu
`127.0.0.53:53`. Hlídač proto neposlouchá na všech adresách, ale jen na IP adrese zařízení v místní síti
(`listen = "auto"` v `hlidac.toml`). Systémové DNS se tak nemění a internet samotného PC funguje dál.
Když PC dostane jinou IP, Hlídač se do 30 s přesune na novou (DNS v routeru je pak ale potřeba opravit,
proto rezervace IP). Port 53 smí služba otevřít díky oprávnění `CAP_NET_BIND_SERVICE` bez práv roota.
Když Hlídač neběží, PC samo použije router (záložní DNS). Vrácení: odinstalace soubor odstraní, ručně
`sudo rm /etc/systemd/resolved.conf.d/hlidac.conf && sudo systemctl restart systemd-resolved`.

## Jak do Hlídače poslat provoz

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

1. Zařízení s Hlídačem (Raspberry Pi, `192.168.1.101`) zarezervuj pevnou IP: http://tplinkmodem.net → Advanced → Network → LAN Settings
   (rezervace adres, *Address Reservation*; přesný název se může podle firmwaru lišit).
2. Ve stejné sekci v DHCP serveru nastav **Primary DNS** = IP počítače s Hlídačem.
   **Secondary DNS:** když Hlídač běží na počítači, který se vypíná (třeba herní PC), nastav sem IP routeru
   (`192.168.1.1`) – při vypnutém PC pak internet funguje dál. Cena: zařízení se občas zeptají i záložního DNS
   a ty dotazy Hlídač neuvidí. Na stále zapnutém boxu nech Secondary prázdné, monitoring pak nemá mezery.
3. Zařízení si nový DNS vezmou po obnovení DHCP: odpoj je a znovu připoj k Wi-Fi, nebo je restartuj.

⚠️ **Bez záložního DNS: dokud počítač s Hlídačem neběží, nefunguje internet v celé síti.** Vypni uspávání
(Nastavení → Napájení → Při napájení ze sítě přejít do režimu spánku: *Nikdy*).
**Jak to vrátit:** v routeru nastav Primary DNS zpět na `0.0.0.0` (původní hodnota = DNS dělá router sám).
Tahle varianta dává smysl hlavně na stále zapnutém zařízení, tedy na Raspberry Pi (viz [Instalace na Raspberry Pi a Linuxu](#instalace-na-raspberry-pi-a-linuxu)).

## Upozornění

- **Nové zařízení v síti**: hlásí se od druhého skenu sítě (při prvním skenu je nové všechno).
- **Nová doména**: zařízení se poprvé ptá na novou registrovatelnou doménu (`*.samsungacr.com` = jedna doména).
  Během prvních 3 dnů od objevení zařízení se jeho domény jen „učí“ a neupozorňuje se na ně.
  Domény ze seznamů reklamy, sledování a telemetrie se ve výchozím stavu nehlásí (bylo by jich moc),
  ve statistikách ale jsou. Škodlivé domény (malware) se hlásí vždy.
- **Neobvyklé odesílání dat** (zařízení pošle ven mnohem víc než dřív, neznámé zařízení hned): upozornění
  říká i to, na které domény (a jakého druhu) se zařízení v té hodině ptalo nejvíc, v mobilu i na stránce
  Upozornění a v detailu zařízení. Když z té hodiny žádné dotazy nejsou, zařízení asi nepoužívá Hlídač
  jako DNS, a upozornění to řekne. Stručný režim domény neposílá.
- Upozornění se zobrazují v GUI. Tlačítkem *Zapnout notifikace* povolíš i systémové notifikace
  prohlížeče (fungují na `http://localhost`).

Nastavení je v `hlidac.toml` v datovém adresáři:

```toml
[alerts]
learning_days = 3
notify_ads_tracking = false

[web]
host = "127.0.0.1"   # pro přístup z telefonu zadej IP Hlídače (instalace na Linuxu to nastaví sama)
port = 8080

[dns]
upstream = ["192.168.1.1"]
```

## Kvalita připojení (LTE)

Stránka **Připojení** měří každou minutu kvalitu internetu:

- **signál z routeru TP-Link** (RSRP, RSRQ, SNR) přes knihovnu `tplinkrouterc6u`; potřebuje heslo
  do administrace routeru (uloží se jen do lokální databáze),
- **buňku operátora** (pásmo, kanál, PCI nebo Cell ID – co router vydá) a každé přepnutí na jinou buňku;
  když router tyhle údaje nevydává, stránka ukáže, která pole vydává, a zkusí to znovu za den,
- **odezvu, ztrátu paketů a kolísání (jitter)** na 1.1.1.1,
- **odezvu routeru**: když je vysoká, je problém ve Wi-Fi k počítači, ne v LTE,
- **rychlost DNS** přes router a jednou za čas **rychlost stahování** (nastavitelné, výchozí 10 MB á 3 h ≈ 80 MB/den, 2,4 GB/měsíc).

Výsledek: grafy v čase, profil podle hodiny dne (kdy je buňka přetížená), seznam výpadků a verdikty
OK / ZHORŠENÉ / POMALÉ / VÝPADEK (ZHORŠENÉ i při kolísání odezvy nad 50 ms, které vadí hovorům a hrám). Když neodpovídá ani router, měření se označí *BEZ SÍTĚ*
a nepočítá se jako výpadek LTE.

Když router odmítne heslo, Hlídač čtení routeru **pozastaví** a vytvoří upozornění – router TP-Link
po 5 neúspěšných přihlášeních zablokuje přihlášení i ručně. Čtení se obnoví po uložení nastavení.

Měření je ve výchozím stavu **vypnuté**, zapíná se na stránce **Připojení → Signál a odezva**. Tam jde také naimportovat
`lte_log.csv` ze samostatného skriptu `lte_monitor.py` (stará i nová verze, duplicity se přeskočí).

### Počasí a LTE

Na stránce **Připojení → Signál a odezva** jde zapnout **stahování počasí** pro zadanou obec (Open-Meteo, zdarma, bez registrace;
ven jde jen poloha obce zaokrouhlená asi na kilometr). Hlídač si pak každou hodinu stáhne srážky, sníh,
vítr a teplotu – napoprvé i zpětně za 3 měsíce – a ukáže, jestli se za deště, sněžení, silného větru
nebo mrazu zhoršuje signál a přibývá problémových měření. Podíl problémů se srovnává s klidným počasím
**ve stejných hodinách dne**, aby se večerní přetížení buňky nepřičetlo počasí. Závěr se ukáže až od
30 měření ve 3 různých dnech. Ve výchozím stavu je stahování vypnuté.

Když je zapojená **vlastní meteostanice Ecowitt** (viz níže), mají její data při vyhodnocení přednost před
Open-Meteo, protože měří přímo u domu. Open-Meteo zůstává zálohou (když stanice nehlásí) a zdrojem předpovědi.

Stránka **Počasí** (v menu pod Připojením) ukazuje aktuální stav, předpověď na 3 dny a historii počasí
po hodinách s grafem SNR a problémových měření LTE pod ní. Volitelně (zaškrtávátko u nastavení obce)
pošle upozornění do mobilu, když se v příštích 6 hodinách blíží bouřka, silný déšť (od 4 mm/h),
vítr (nárazy od 60 km/h) nebo sněžení – stejný druh nejvýš jednou za 12 hodin. Pokud vyhodnocení
ukázalo, že takové počasí u tebe LTE zhoršuje, upozornění to připíše.

Na stránce Počasí je i **mapa srážek**: podklad OpenStreetMap a radar RainViewer (zdarma pro osobní
použití) za zhruba poslední 2 hodiny s animací. Mapu stahuje až prohlížeč po kliknutí na *Zobrazit mapu*
(jde si to zapamatovat), Hlídač sám nic nestahuje. Jedno zobrazení s animací je zhruba 1–2 MB dat.
Knihovna Leaflet je přibalená (`web/static/leaflet.*`), nic se nenačítá z cizích CDN.

Pod mapou jde zadat **polohu vysílače LTE**, buď kliknutím do mapy (*Vybrat v mapě*), nebo souřadnicemi
(najdeš je třeba na cellmapper.net podle buňky, kterou Hlídač ukazuje). Mapa pak ukáže spojnici dům–vysílač
a Hlídač při každém stažení počasí zjistí srážky i ve 3 bodech na trase (jeden požadavek na Open-Meteo).
Vyhodnocení dostane řádek **Déšť jen na trase**: doma sucho, mezi tebou a vysílačem prší. Hodiny, kdy na trase
prší, se zároveň nepočítají do „klidného počasí“, takže srovnání je přesnější.

Měření z prvních minut po výpadku internetu nebo po (re)startu Hlídače (třeba po restartu Raspberry Pi)
se do vlivu počasí nepočítají, dokud nepřijde první měření v pořádku (nejvýš 15 min) – router po výpadku
chvíli hledá síť a měření by vypadala špatně bez ohledu na počasí.

### Učení z předpovědi a výhled internetu

- **Archiv předpovědí:** při každém stažení počasí si Hlídač uloží, co předpověď hlásila na hodiny za 1, 3, 6,
  12, 24 a 48 h (drží se 2 roky).
- **Přesnost předpovědi** (stránka Počasí): průměrná chyba teploty a nárazů větru a trefa srážek podle předstihu.
  Bez vlastní stanice se srovnává se zpětnými údaji Open-Meteo (to ukazuje jen, jak se předpověď mění s blížícím
  se časem), s vlastní stanicí se skutečností u domu.
- **Oprava předpovědi:** po 2 týdnech dat z vlastní stanice Hlídač spočítá, jak se předpověď u tebe plete
  (zvlášť podle předstihu a části dne – noc, dopoledne, odpoledne, večer), a ukáže k předpovědi i hodnoty
  „u tebe“. Obyčejná statistika, přepočítává se každou hodinu, takže se postupně zpřesňuje.
  Stanice stojí u plotu ve výšce asi 1,5 m, takže se předpověď učí na poměry **u tvého domu**
  (vítr tam bývá slabší než ve standardních 10 m), ne na oficiální měření.
- **Výhled internetu na 48 h:** obvyklé vytížení buňky v jednotlivých hodinách + počasí z předpovědi, o kterém
  vyhodnocení zjistilo, že u tebe LTE zhoršuje. Ukáže i nejlepší čas na velké stahování v příštích 24 h.

### Vlastní meteostanice Ecowitt

Počítá se se sestavou: venkovní jednotka **WS69** (7v1: teplota, vlhkost, vítr, nárazy, směr větru, srážky,
UV a světlo), brána **GW2000** (kabelem do LAN, bez displeje) a teploměry **WH31** (kanály 1–8,
teplota a vlhkost – u nás asi na čtyřech místech). Data jdou **jen po domácí síti přímo do Hlídače, žádný
cloud Ecowittu**. Hlídač přijímá jen z místní sítě a jen od stanice, kterou schválíš.

**Čeho si všimnout.** WS69 je na plotě ve výšce asi 1,5 m, ne ve standardních 10 m (vítr) a 2 m na
volném prostranství (teplota). Vítr bude slabší a nárazový, teplotu ovlivní plot, zeď a slunce. Hodnoty
platí pro místo u domu, ne jako oficiální meteorologické měření. Přesto mají při vyhodnocení LTE přednost
před Open-Meteo. Ze stanice se ukládá teplota, vlhkost, tlak, vítr, nárazy, směr větru, srážky, UV index
a sluneční záření. Na skutečném hardwaru zatím nic z toho není ověřeno.

**První zapojení krok za krokem** (adresa Raspberry Pi je `192.168.1.101`):

1. V Hlídači otevři stránku **Počasí** (`http://192.168.1.101:8080`), sjeď na panel **Vlastní meteostanice
   Ecowitt**, zaškrtni **přijímat data ze stanice**, nech port **8091** a dej **Uložit**. Když se objeví
   červená chyba „Port … nejde otevřít“, zadej jiný port (1024–65535) a ulož znovu.
2. Zapoj bránu GW2000 do napájení a kabelem do routeru. Bránu nastavíš v telefonu: nainstaluj aplikaci
   **WS View Plus** (nebo **Ecowitt**), přidej bránu podle návodu v aplikaci a počkej, až se objeví hodnoty
   z venkovní jednotky WS69 a teploměrů WH31.
3. V aplikaci otevři bránu → **Weather Services** (Služby počasí) → **Customized**. Vyplň:
   - **Enable** – zapnuto,
   - **Protocol Type Same As** – **Ecowitt**,
   - **Server IP / Hostname** – `192.168.1.101`,
   - **Path** – `/data/report/` (včetně lomítek),
   - **Port** – `8091` (stejný jako v Hlídači),
   - **Upload Interval** – `60` sekund,

   a ulož (Save). Názvy položek se v různých verzích aplikace mohou jmenovat trochu jinak.
4. V routeru doporučujeme bráně **rezervovat pevnou IP** – Hlídač přijímá jen ze schválené adresy, a když se
   adresa změní, ukáže znovu tlačítko Přijmout.
5. Do minuty obnov stránku Počasí. Nahoře v panelu se ukáže „**Ozvala se stanice** GW2000… z adresy …“
   s tlačítkem **Přijmout**. Zkontroluj, že adresa patří bráně, a klikni na **Přijmout**. Dokud
   to neuděláš, nic se neukládá.
6. Po dalším odeslání (do minuty) se objeví zelený puntík „**Stanice posílá data**“ a čtyři dlaždice
   (teplota, vlhkost, tlak, nárazy a srážky). Na stránce **Čidla** přibudou čidla „Ecowitt venku“, „Ecowitt brána
   (uvnitř)“ a „Ecowitt teplota 1…“ pro každý teploměr WH31 (podle kanálu), s baterií a grafem.
   Hodinová data pro vyhodnocení LTE a opravu předpovědi vznikají po prvních celých hodinách.

**Jak poznat chybu**
- *Nic se neobjeví ani po několika minutách:* zkontroluj, že je příjem zapnutý, a nastavení v aplikaci
  (IP, cesta `/data/report/`, port). Po SSH: `sudo ufw status` musí ukazovat port 8091 povolený z `192.168.1.0/24`
  a `journalctl -u hlidac -n 50` nesmí hlásit chybu příjmu.
- *Chyba „Port … nejde otevřít“:* port už používá jiný program – zvol jiný v Hlídači i v aplikaci
  a povol ho: `sudo ufw allow from 192.168.1.0/24 to any port <port> proto tcp`.
- *„Stanice se odmlčela“ (červený puntík):* déle než 15 minut nepřišla data – zkontroluj baterii a dosah WS69,
  napájení a kabel brány. Při dlouhém výpadku se při vyhodnocení použije Open-Meteo.
- *„Schválená stanice se ozvala z nové adresy“:* změnila se IP brány. Pokud jsi nic nepřepojoval, nepřijímej.
- *Teploměr WH31 chybí:* zkontroluj kanál (1–8) a baterii; čidlo bez signálu se na stránce Čidla ukáže jako „nehlásí“.

Přídavná čidla brány (teplota a vlhkost WH31/WN31, sondy WN34, půda WH51, únik vody WH55, prach WH41/43,
CO₂ WH45, blesky WH57) a stav baterií se po přijetí stanice sama objeví na stránce **Čidla** – s grafem a
upozorněními (slabá baterie, čidlo nehlásí, únik vody hned, další hranice si nastavíš). Do historie se ukládají
po 5 minutách, poslední hodnota je vždy čerstvá.

Na Raspberry Pi instalace povolí výchozí port 8091 ve firewallu ufw (jen z místní sítě). Když port změníš, povol nový:
`sudo ufw allow from 192.168.1.0/24 to any port <port> proto tcp`.

Z tlaku Hlídač ukazuje trend za 3 hodiny (rychlý pokles = blíží se zhoršení) a po 2 týdnech dat ze stanice
počítá opravu předpovědi.

Panel **Hlubší rozbor** (za poslední rok, počítá se jednou denně v noci, tlačítkem i hned) zkoumá:
- **zpoždění po dešti** – je signál slabší ještě 1, 2, 3, 4–6 nebo 7–24 hodin po dešti (mokré stromy, voda na anténě)?
- **námrazu** – kolem nuly při vysoké vlhkosti proti suchému mrazu,
- **sezónu** – vliv deště s listím (květen–říjen) a bez listí, plus přehled po měsících,
- **přepínání buněk** – přepíná router častěji za bouřky, větru nebo deště (jen když router vydává údaje o buňce)?

Každá část ukazuje „zatím málo dat“, dokud nemá aspoň 30 měření ve 3 dnech; sezóna potřebuje data z obou období.

## Vlastní čidla

Stránka **Čidla** přijímá měření z vlastních zařízení v domácí síti (včelí váha, udírna, teploměr …).
Zapni příjem (výchozí port 8092). Zařízení posílá HTTP POST s JSON na `http://<adresa Hlídače>:8092/cidla`:

```json
{"sensor": "ul-1", "token": "náhodný-řetězec-aspoň-16-znaků",
 "values": {"weight_kg": 41.25, "temp_c": 8.5}, "battery_v": 3.28, "rssi": -97}
```

Nové čidlo se ukáže s tlačítkem **Přijmout** – dokud ho nepřijmeš, nic se neukládá. Hlídač si uloží jen otisk
tokenu; data s jiným tokenem ignoruje. Příjem bere data jen z místní sítě, od jednoho čidla nejvýš jednou za 20 s.
U každého čidla nastavíš upozornění: nehlásí déle než N minut, slabá baterie, hodnota mimo rozsah a náhlá změna
(u včelí váhy propad o kilogramy = možný roj). Tlačítko **Údržba 1/3/6 h** ztlumí upozornění na hodnoty, třeba
při prohlídce úlů nebo vytáčení medu. Měření se drží 400 dní. Hlídač čidla jen čte, nic neovládá.
Včelí váha (uzel u úlů + přijímač doma, LoRa): [docs/VCELI_VAHA.md](docs/VCELI_VAHA.md).
Zapojení a montáž hardwaru (včelí váha, meteostanice) jsou v [docs/ZAPOJENI.md](docs/ZAPOJENI.md).

Na Linuxu instalace povolí výchozí port 8092 ve firewallu ufw (jen z místní sítě). Když port změníš, povol nový: `sudo ufw allow from 192.168.1.0/24 to any port <port> proto tcp`.

### Televizní signál (DVB-T2)

Volitelný doplněk pro Linux: USB tuner DVB-T2 (ověřený Hauppauge WinTV-dualHD) zapojený přes anténní rozbočovač
na stejnou anténu jako televize. `sudo bash scripts/linux/tv-install.sh` doinstaluje `dvb-tools`, založí
samostatnou službu `hlidac-tv` (měření každých 15 minut, služba Hlídače a DNS se nemění) a najde multiplexy.
Každý multiplex pak přichází jako čidlo `tv-k<kanál>` (naladěno, síla signálu, odstup C/N, neopravitelné chyby)
– stačí ho na stránce **Čidla** přijmout a nastavit upozornění, např. `lock 1` a `cn_db 15`. Na stránce
**Počasí** se ukáže, jestli signál zhoršuje sníh, námraza, déšť nebo vítr. Postup: [docs/PRECHOD_NA_RASPBERRY.md](docs/PRECHOD_NA_RASPBERRY.md#d-televizní-signál-až-budete-mít-tuner).

## Zálohy databáze

Hlídač jednou denně uloží zálohu databáze do složky `zalohy` v datovém adresáři
(`%LOCALAPPDATA%\Hlidac\zalohy`, na Linuxu `/var/lib/hlidac/zalohy`) a drží posledních 7.
V **Nastavení → Zálohy databáze** jde zálohovat hned, zálohu stáhnout a obnovit (i na jiném počítači).
Před obnovou se současný stav uloží jako záloha „před obnovou“, takže jde vrátit.
Záloha obsahuje i heslo k routeru a token Telegramu – nešifrovaná (`.db.gz`) patří jen na tvůj disk nebo flashku.
Od verze 1.9.0 je **stažená záloha zašifrovaná heslem do Hlídače** zadaným při stažení (`.db.gz.sifr`,
scrypt + ChaCha20-Poly1305). Při obnově šifrované zálohy se vyplní i „heslo zálohy“ = heslo do Hlídače
platné v době stažení (prázdné = stejné jako současné); po obnově se přihlásíš znovu. Zálohy stažené dřív
(`.db.gz`) šifrované nejsou – smaž je. Starší verze Hlídače (třeba na záložní SD kartě) šifrovanou zálohu
neobnoví: nejdřív ji aktualizuj, nebo zálohu stáhni se zaškrtnutým „bez šifrování“.

```toml
[backup]
enabled = true
keep = 7
```

## Přístup z mobilu mimo domov (Tailscale, volitelné)

Hlídač se do internetu nevystavuje (a na LTE za CGNAT to ani nejde). Když ho chceš otevřít z mobilu
mimo domov, použij **Tailscale**: soukromá šifrovaná síť (WireGuard) mezi Raspberry Pi s Hlídačem a telefonem.
**Upozornění:** Tailscale je cizí služba. Data Hlídače přes ni neputují (spojení je přímé a šifrované
mezi tvými zařízeními), ale přihlášení a propojení zařízení zajišťují servery Tailscale – je to tedy
výjimka z „žádný cloud“. Zdarma pro osobní použití. Upozornění do mobilu (Telegram, ntfy) fungují i bez něj.

1. Na Raspberry Pi (přes SSH) nainstaluj Tailscale podle oficiálního návodu (tailscale.com → Download →
   Linux). Instalace Hlídače ho neinstaluje sama.
2. Připoj ho příkazem **`sudo tailscale up --accept-dns=false --ssh=false`** a přihlas se.
   `--accept-dns=false` je důležité: Tailscale pak nesahá do DNS Raspberry Pi, na kterém běží DNS celé
   domácnosti. `--ssh=false`: přes Tailscale se nedá přihlásit do systému, jen otevřít web.
3. **Omez přístup (ACL):** výchozí nastavení Tailscale pouští každé tvoje zařízení na všechny porty
   ostatních. V administraci Tailscale (Access controls) nahraď pravidla tímto – zařízení pak smějí
   na sebe navzájem jen na web Hlídače:
   ```
   { "acls": [ { "action": "accept", "src": ["autogroup:member"], "dst": ["autogroup:self:8080"] } ] }
   ```
   Raspberry Pi přihlas svým účtem, bez tagu (`autogroup:self` zařízení s tagem nezahrnuje a web by
   přes Tailscale nešel). Herní PC do Tailscale nepřipojuj; když ho tam někdy budeš potřebovat, i pro
   něj platí jen port 8080.
4. Do telefonu nainstaluj aplikaci Tailscale a přihlas se stejným účtem.
5. V mobilu otevři **`http://<IP Tailscale>:8080`** – IP adresu Raspberry Pi (100.x.y.z) ukáže
   `tailscale ip -4` nebo aplikace. Přihlásíš se heslem do Hlídače jako doma.
6. Je-li zapnutý firewall ufw a stránka se neotevře, povol web i přes Tailscale:
   `sudo ufw allow in on tailscale0 to any port 8080 proto tcp comment 'Tailscale Hlidac web'`
   (odinstalace Hlídače tohle pravidlo nemaže: `sudo ufw status numbered` a `sudo ufw delete <číslo>`).

Chceš-li místo IP jméno (MagicDNS, např. `pi.tailnet-1234.ts.net`), přidej ho do
`/var/lib/hlidac/hlidac.toml`: `[web]` → `allowed_hosts = ["pi.tailnet-1234.ts.net"]` a restartuj
Hlídač (`sudo systemctl restart hlidac`). Jiná jména Hlídač odmítne (ochrana proti DNS rebindingu).

**Nedělej:**
- Raspberry Pi jako **exit node** a ani ho exit node nenech používat (`--advertise-exit-node`, „Use exit
  node“) – změnilo by to cestu internetu počítače, na kterém běží DNS domácnosti.
- Hlídač jako **DNS celé Tailscale sítě** (administrace Tailscale → DNS) – telefon by pak mimo domov
  závisel na domácím LTE.
- **`tailscale serve`** ani **Funnel**: `serve` by posílal požadavky jako z tohoto počítače (127.0.0.1)
  a obešel ochranu, podle které jde první heslo nastavit jen přímo na něm; Funnel vystaví Hlídač do internetu.

**Doma po Wi-Fi jde web bez šifrování** (HTTP): heslo do Hlídače se po domácí síti posílá nešifrovaně.
Stažená záloha je sice zašifrovaná, ale heslem, které jde po síti s ní – kdo odposlechne Wi-Fi, má obojí.
Zálohu proto stahuj z počítače na kabelu, nebo přes Tailscale (šifrované), ne z cizí Wi-Fi.

První heslo do Hlídače jde nastavit jen na počítači, kde Hlídač běží – z mobilu přes Tailscale ne.

## Upozornění do mobilu

V **Nastavení → Upozornění do mobilu** se vybere kanál:

- **ntfy** – aplikace ntfy (Android/iOS, zdarma, bez účtu). Hlídač vytvoří náhodné téma
  (`https://ntfy.sh/hlidac-…`), v aplikaci se k němu přihlásíš tlačítkem „+“.
- **Telegram** – vlastní bot od @BotFather; po první zprávě botovi najde Hlídač chat ID sám.

Posílá se: nové zařízení v síti, škodlivá doména, výpadek internetu delší než N minut (ohlásí se po obnovení
spojení) a denní spotřeba dat nad hranicí; ostatní nové domény volitelně. Starší upozornění se po zapnutí
neposílají, víc upozornění najednou přijde jako jedna zpráva, nejvýš 20 zpráv za hodinu. Stručný režim
neposílá jména zařízení ani domény. Bez nastaveného kanálu Hlídač nic neodesílá.

### Denní souhrn (volitelný)

V **Nastavení → Upozornění do mobilu** jde zapnout **denní souhrn** (výchozí je vypnutý) a zvolit hodinu
(výchozí 20:00 místního času). Jednou denně přijde krátká zpráva za dnešek: kolik dat šlo přes LTE (a kolik
se odeslalo, když Hlídač ověřil směr provozu), tři zařízení s nejvíc daty a jejich hlavní domény („kdo co
stahuje“), nová zařízení (a kolik je neschválených), výpadky internetu a počet nepřečtených důležitých
upozornění. Stejně jako týdenní souhrn přijde nejvýš jednou za den, po restartu se neopakuje a za dny,
kdy Hlídač neběžel, se nic zpětně neposílá. Když souhrn zapneš po nastavené hodině, první přijde zítra.
Stručný režim vynechá jména zařízení a domény.

K tomu volba **méně důležitá upozornění jen v denním souhrnu**: upozornění úrovně „informace“ (například
zařízení přestalo komunikovat, nová doména) se pak neposílají jednotlivě, ale jen vypsaná v denním souhrnu.
Důležitá upozornění (a SMS z routeru) chodí dál hned. Volba platí jen se zapnutým denním souhrnem.

### Hlídač hlídá sám sebe

- **Mezera v běhu:** po spuštění Hlídač pozná, jak dlouho neběžel (víc než 10 minut), a pošle upozornění
  „Hlídač neběžel 3 h“ s časem a pravděpodobnou příčinou (ukončen / pád nebo výpadek proudu).
- **DNS senzor neběží** déle než 5 minut: upozornění vždy (zařízení v síti pak nemusí mít internet).
- **Zvenku (volitelně):** když stojí celé zařízení, nemůže Hlídač poslat nic. V **Nastavení → Upozornění do mobilu**
  jde vložit Ping URL bezplatné služby [healthchecks.io](https://healthchecks.io) (kontrola: Period 5 min, Grace 10 min,
  v Integrations připojit Telegram nebo ntfy). Hlídač ji volá každých 5 minut jen tehdy, když je v pořádku;
  když volání přestanou chodit, služba napíše sama. Posílá se jen prázdný požadavek, žádná data.

## SMS z routeru

Router (Archer MR600) SMS sám přeposílat neumí. Hlídač je při měření připojení čte ze SIM karty
v routeru, ukládá kopii (Připojení → SMS z routeru) a každou novou přepošle do mobilu (Telegram/ntfy)
celou, s textem; ve stručném režimu jen „nová SMS“. Při prvním načtení přijde jen souhrn starších zpráv.
Zprávy v routeru zůstávají beze změny.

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
bash -n scripts/linux/*.sh && shellcheck -S warning scripts/linux/*.sh   # skripty pro Linux (hlídá i CI)
```

## Řešení problémů

| Problém | Řešení |
|---|---|
| „DNS senzor neběží – nelze otevřít port 53“ | Port drží jiný program (např. sdílení připojení k internetu ve Windows, Hyper-V/WSL DNS proxy, AdGuard). Zjistíš to příkazem `netstat -ano \| findstr :53`. |
| Linux: „DNS senzor neběží“ | `journalctl -u hlidac -n 50` ukáže důvod. Port 53 drží jiný program (`sudo ss -lunp 'sport = :53'`; systemd-resolved na `127.0.0.53` nevadí), nebo je v `/var/lib/hlidac/hlidac.toml` `listen = "0.0.0.0"` místo `"auto"`. Po úpravě `sudo systemctl restart hlidac`. |
| Linux: web nejde otevřít z telefonu | Je zapnutý `ufw` s jinou sítí? `sudo ufw status`. Nebo se změnila IP zařízení: `ip -4 addr`. |
| Zařízení nemají internet | Ověř, že Hlídač běží (zelená tečka „DNS běží“) a firewall povoluje port 53 (instalace jako správce, síť je *Soukromá*). Nouzově vrať DNS na zařízení na automatické, v routeru Primary DNS na `0.0.0.0`. |
| Zařízení se v dotazech neobjevuje | Používá šifrované DNS (DoH) nebo pevně nastavený DNS (např. 8.8.8.8). Vypni na něm *Soukromé / zabezpečené DNS*. |
| „Heslo se při prvním spuštění nastavuje na počítači, kde Hlídač běží“ | Otevři Hlídač na tom počítači přes `http://localhost:8080` (zkušební verze `:8088`). |
| „Příliš mnoho chybných pokusů“ | Po 5 špatných heslech se přihlášení na 15 minut zablokuje. Počkej, nebo se přihlas z počítače, kde Hlídač běží. |
| Po změně hesla mě to odhlásilo na mobilu | Tak to má být: změna hesla i odhlášení zneplatní staré přihlášení. Přihlas se znovu. |
| Nejde se přihlásit do správy routeru | Router pustí jen jedno přihlášení najednou a Hlídač se k němu přihlašuje při každém měření. Na stránce **Signál a odezva** klikni na *Pustit mě do routeru (5 min)*, pak se přihlas. Z routeru se po práci odhlas. |
| Telegram hlásí „odmítl chat ID“ | V poli chat ID musí být jen číslo. Prohlížeč (hlavně Edge) tam umí doplnit uložené jméno – přepiš ho a heslo do Hlídače piš ručně. Chat ID zjistíš tlačítkem *Najít chat ID* nebo v Telegramu u `@userinfobot`. Na „Uložit heslo?“ v prohlížeči dej *Teď ne*. |
| Výrobce „Soukromá (náhodná) MAC“ | Telefon používá pro Wi-Fi náhodnou adresu. Zařízení pojmenuj ručně, adresa je pro jednu síť stálá. |

## Licence

MIT. Přibalené: [Chart.js](https://www.chartjs.org/) (MIT). Databáze výrobců (IEEE OUI) a seznam veřejných
přípon pocházejí z knihoven `netaddr` a `tldextract`.
