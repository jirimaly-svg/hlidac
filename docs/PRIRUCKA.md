# Hlídač: uživatelská příručka

Podrobný popis všeho, co Hlídač umí a jak se nastavuje. Rychlý úvod, instalace, nouzový postup a řešení
problémů jsou v [README](../README.md). Reinstalace Raspberry Pi od nuly, náhradní karta a obnova, když Raspberry Pi
selže: [PRECHOD_NA_RASPBERRY.md](PRECHOD_NA_RASPBERRY.md). Hlídač běží jen na Linuxu (hlavně Raspberry Pi 3B+);
Windows se nepodporuje.

**Nevíš, kde co v Hlídači je?** Menu vlevo má jen stránky; oddíly stránky (např. Výpadky a Spotřeba dat na stránce
Připojení, SMS na stránce Router) jsou v řádku „Na stránce“ pod nadpisem. Rejstřík všeho je stránka **Kde co najdu**
(`/kde`, menu Systém), stejné funkce najde i hledání nahoře.

## Obsah

- [Instalace a provoz](#instalace-a-provoz): [Jak zjistit, že běží](#jak-zjistit-že-běží),
  [Wake-on-LAN](#wake-on-lan-zapnutí-počítače-na-dálku),
  [Aktualizace a odinstalace](#aktualizace-a-odinstalace), [Přenos na jiný počítač](#přenos-na-jiný-počítač),
  [Co instalace na systému změní](#co-instalace-na-systému-změní)
- [Upozornění](#upozornění)
- [Kvalita připojení (LTE)](#kvalita-připojení-lte): [Mapa Kdy je LTE horší](#mapa-kdy-je-lte-horší), [Stránka Router](#stránka-router), [Počasí a LTE](#počasí-a-lte),
  [Učení z předpovědi a výhled internetu](#učení-z-předpovědi-a-výhled-internetu),
  [Vlastní meteostanice Ecowitt](#vlastní-meteostanice-ecowitt)
- [Zahrada a včelín](#zahrada-a-včelín)
- [Vlastní čidla](#vlastní-čidla): [Televizní signál (DVB-T2)](#televizní-signál-dvb-t2)
- [Stav systému](#stav-systému): [Proč je DNS pomalé](#proč-je-dns-pomalé)
- [Blokování reklam a sledování](#blokování-reklam-a-sledování)
- [Zálohy databáze](#zálohy-databáze)
- [Přístup z mobilu mimo domov (Tailscale, volitelné)](#přístup-z-mobilu-mimo-domov-tailscale-volitelné)
- [Upozornění do mobilu](#upozornění-do-mobilu): [Denní souhrn (volitelný)](#denní-souhrn-volitelný), [Týdenní souhrn](#týdenní-souhrn)
- [SMS z routeru](#sms-z-routeru)
- [API](#api): [Přístup pro Hub](#přístup-pro-hub)
- [Vývoj](#vývoj)

Sekce, které zůstaly v README: [Nouzový postup](../README.md#nouzový-postup),
[Instalace na Raspberry Pi a Linuxu](../README.md#instalace-na-raspberry-pi-a-linuxu),
[Jak do Hlídače poslat provoz](../README.md#jak-do-hlídače-poslat-provoz),
[Hlídač hlídá sám sebe](../README.md#hlídač-hlídá-sám-sebe), [Řešení problémů](../README.md#řešení-problémů).

## Instalace a provoz

### Jak zjistit, že běží

- **Web:** zelená tečka „DNS běží“ v horní liště.
- **Terminál:** `systemctl status hlidac`. Má tam být zeleně `active (running)`.
- **Log:** `journalctl -u hlidac -f` (živě, ukončíš Ctrl+C), případně `journalctl -u hlidac -n 100`.
- Ruční restart: `sudo systemctl restart hlidac`, zastavení: `sudo systemctl stop hlidac`
  (po zastavení nefunguje DNS v síti, pokud je router nastavený na Hlídač).
- Teplota, napájení, paměť, zálohy a vytížení Raspberry Pi: stránka **Stav systému**, viz [Stav systému](#stav-systému).

### Wake-on-LAN: zapnutí počítače na dálku

Na stránce zařízení (Zařízení → počítač) je tlačítko **Probudit (Wake-on-LAN)**. Typicky se jím z Raspberry Pi zapíná herní PC. Hlídač pošle do domácí sítě „magický
paket“ a uspaný nebo vypnutý počítač se zapne. Z mobilu mimo domov to jde přes Tailscale. Počítač musí:

- být připojený **kabelem** (přes Wi-Fi se probouzení většinou nedá) – v Hlídači pak vyber zařízení s MAC
  adresou síťové karty, ne Wi-Fi,
- mít probouzení povolené v **BIOSu**. ASUS (např. TUF B650E-PLUS): při startu klávesa **Del** →
  *Advanced Mode* (F7) → **Advanced → APM Configuration**: *Power On By PCI-E* = **Enabled**,
  *ErP Ready* = **Disabled**. Uložit klávesou F10,
- mít probouzení povolené v **systému**. Linux Mint (jednou, v terminálu):
  `nmcli connection show` (název kabelového připojení), pak
  `sudo nmcli connection modify "Wired connection 1" 802-3-ethernet.wake-on-lan magic`.

### Aktualizace a odinstalace

- **Aktualizace tlačítkem:** na stránce **Aktualizace** (v menu skupina Systém; do verze 1.23.0
  v Nastavení) vlož přístupový token GitHubu (jen pro čtení, návod je
  přímo tam). Hlídač pak jednou denně zkontroluje novou verzi, pošle upozornění a tlačítkem *Aktualizovat teď*
  ji stáhne a nainstaluje (dělá to systémová služba `hlidac-update` s právy správce; Hlídač sám je nemá).
  Log poslední aktualizace: `/var/lib/hlidac-update/posledni.log`.
  Před aktualizací stáhni zálohu mimo kartu a po ní spusť **Zkontrolovat po aktualizaci** (nebo `python -m hlidac overit`):
  postup v [VYDANI.md](VYDANI.md).
- **Aktualizace ručně:** nový ZIP a znovu `sudo bash scripts/linux/install.sh`. Data, heslo i nastavení zůstávají.
  Starou rozbalenou složku z verzí před 1.0.0 smaž přes `sudo rm -rf hlidac-main` (zůstaly v ní soubory roota).
- **Verze:** číslo verze (např. `1.0.1`) je nahoře u stavu DNS, na stránce Stav systému a na stránce Aktualizace; klik na něj otevře
  stránku **Co je nového** (seznam změn je v `hlidac/data/CHANGELOG.md`). U *Vrátit předchozí verzi* je vidět,
  na jakou verzi se vrátíš. Číslo je jen pro přehled – aktualizace se řídí ověřenou větví `stabilni`.
- **Odinstalace:** nejdřív **vrať DNS v routeru**: http://tplinkmodem.net → Advanced → Network →
  LAN Settings → Primary DNS zpět na `0.0.0.0`, ulož a zařízení znovu připoj k Wi-Fi.
  Pak v terminálu spusť `sudo bash /opt/hlidac/uninstall.sh`. Data v `/var/lib/hlidac` zůstanou,
  takže nová instalace naváže tam, kde jsi skončil. Úplné smazání včetně dat:
  `sudo bash /opt/hlidac/uninstall.sh --purge`. Odinstalace smaže i pravidla firewallu ufw s komentářem
  „Hlidac …“. Výjimka: po návratu na verzi starší než prosinec 2026 zůstanou pravidla pro porty 8091 a 8092
  (jen z místní sítě) – najdeš je v `sudo ufw status numbered` a smažeš `sudo ufw delete <číslo>`.

### Přenos na jiný počítač

Obecný postup pro přenos Hlídače na jiný linuxový počítač (např. při výměně Raspberry Pi nebo při přesunu na PC
s Linux Mint); „původní počítač“ níže = ten, ze kterého přenášíš. Reinstalace od nuly, náhradní karta a obnova,
když Raspberry Pi selže: [PRECHOD_NA_RASPBERRY.md](PRECHOD_NA_RASPBERRY.md). Po obnově zálohy na jiném počítači se záznam
„Tento počítač (Hlídač)“ sám přesune na nový počítač a původní zůstane jako „Předchozí počítač s Hlídačem“.
(Historie: 10. 12. 2026 se Hlídač takto přesunul ze starého notebooku na Raspberry Pi 3B+.)

0. **Nejjednodušší – celá databáze:** na původním počítači na stránce **Zálohy** (v menu skupina Systém) klikni na *Zálohovat teď*
   a zálohu *Stáhni* (šifruje se heslem do Hlídače). Na Linuxu ji tamtéž nahraj tlačítkem *Obnovit ze zálohy*
   s heslem zálohy = heslem z původního počítače. Přenese se všechno
   (zařízení, historie, měření, nastavení, heslo k routeru i Telegram) a Hlídač se sám restartuje.
   Přihlásíš se pak heslem z původního počítače. Body 1–3 tím odpadají, zbývá bod 4.
1. **Historie měření LTE:** zkopíruj `lte_log.csv` z původního počítače (např. na flashku) a na stránce
   **Připojení** (oddíl Import) ho naimportuj tlačítkem *Import*. Nebo v terminálu:
   `sudo hlidac-import /media/$USER/FLASHKA/lte_log.csv` (cestu doplníš tak, že soubor přetáhneš do okna terminálu).
   Opakovaný import nevadí, duplicity se přeskočí.
2. **Router:** na stránce **Router → Nastavení měření** zadej znovu heslo k routeru a měření zapni.
3. **Upozornění do mobilu:** na stránce **Upozornění do mobilu** (menu Ochrana) vyber Telegram a zadej token bota
   a chat ID. Hlídač uložený token nezobrazuje, proto ho vezmi u @BotFather (`/mybots` → bot → *API Token*).
   Chat ID je vidět na stránce Upozornění do mobilu na původním počítači, případně pošli botovi zprávu a klikni na *Najít chat ID*.
   U ntfy se v aplikaci přihlas k novému tématu.
4. **Na původním počítači vypni `lte_monitor.py`** (a také Hlídač nebo aspoň měření připojení v něm),
   jinak by SMS z routeru a upozornění chodily do mobilu dvakrát a router by měl dvojnásobek přihlášení.

### Co instalace na systému změní

| Co | Kde |
|---|---|
| Program (vlastní Python venv) | `/opt/hlidac` |
| Data: databáze, `hlidac.toml`, log | `/var/lib/hlidac` (jen pro uživatele `hlidac`, obsahuje i heslo k routeru) |
| Služba | `/etc/systemd/system/hlidac.service`, běží pod systémovým uživatelem `hlidac`, ne pod rootem |
| Záložní DNS tohoto zařízení = router | `/etc/systemd/resolved.conf.d/hlidac.conf` |
| Firewall (jen když je nainstalovaný `ufw`) | povoleno 53/udp, 53/tcp, 8080/tcp, 8091/tcp (meteostanice) a 8092/tcp (čidla) jen z místní sítě |
| Příkaz pro import a zástupce | `/usr/local/bin/hlidac-import`, `/usr/share/applications/hlidac.desktop` |

**Port 53 a systemd-resolved:** Linux Mint (a Ubuntu) má vlastní DNS mezipaměť (systemd-resolved), která drží adresu
`127.0.0.53:53`. Hlídač proto neposlouchá na všech adresách, ale jen na IP adrese zařízení v místní síti
(`listen = "auto"` v `hlidac.toml`). Systémové DNS se tak nemění a internet samotného zařízení funguje dál.
Když zařízení dostane jinou IP, Hlídač se do 30 s přesune na novou (DNS v routeru je pak ale potřeba opravit,
proto rezervace IP). Port 53 smí služba otevřít díky oprávnění `CAP_NET_BIND_SERVICE` bez práv roota.
Když Hlídač neběží, zařízení samo použije router (záložní DNS). Vrácení: odinstalace soubor odstraní, ručně
`sudo rm /etc/systemd/resolved.conf.d/hlidac.conf && sudo systemctl restart systemd-resolved`.

## Upozornění

- **Nové zařízení v síti**: hlásí se od druhého skenu sítě (při prvním skenu je nové všechno).
- **Nové domény za den** (od 1.37.0): jednou denně jedno upozornění na zařízení se seznamem registrovatelných
  domén, na které se zařízení ptalo poprvé (`*.samsungacr.com` = jedna doména). Dřív se hlásila každá
  doména zvlášť a tvořila skoro 90 % všech upozornění. Během prvních 3 dnů od objevení zařízení se jeho
  domény jen „učí“. Domény ze seznamů reklamy, sledování a telemetrie se ve výchozím stavu nehlásí,
  ve statistikách ale jsou. **Škodlivé domény (malware) se hlásí hned a samostatně.**
- Nepřečtená upozornění starší 30 dní se sama označí jako přečtená, aby číslo v menu ukazovalo jen aktuální.
- **Neobvyklé odesílání dat** (zařízení pošle ven mnohem víc než dřív, neznámé zařízení hned): upozornění
  říká i to, na které domény (a jakého druhu) se zařízení v té hodině ptalo nejvíc, v mobilu i na stránce
  Upozornění a v detailu zařízení. Když z té hodiny žádné dotazy nejsou, zařízení asi nepoužívá Hlídač
  jako DNS, a upozornění to řekne. Stručný režim domény neposílá.
- **IPv6 v domácí síti** (upozornění „Stav Hlídače“, nejvýš jednou za 24 h, a řádek na stránce Stav systému):
  router rozdává IPv6 a jako IPv6 DNS ohlašuje DNS operátora (Vodafone), takže zařízení (hlavně Windows) se můžou
  ptát jeho místo Hlídače. Firemní notebook s VPN (Zscaler) může mít vlastní DNS i po vypnutí IPv6 – to je v pořádku. Řešení: vypnout IPv6 pro domácí síť v routeru, [README → Varianta B, krok 4](../README.md#varianta-b-celá-síť-router-archer-mr600).
  Hlídač to pozná podle globální IPv6 adresy na svém síťovém rozhraní (Tailscale a kontejnery se nepočítají).
- **Signál LTE horší než obvykle**: jednou za hodinu se medián RSRP a SNR za poslední hodinu porovná
  s obvyklou hodnotou stejné hodiny dne za posledních 14 dní. Když je dvě hodiny po sobě horší o víc než
  6 dB RSRP nebo 4 dB SNR (hranice jdou změnit na stránce Upozornění do mobilu), přijde upozornění s možnou příčinou: počasí teď
  (jen se zapnutým počasím) a přepnutí buňky za posledních 24 h. Nejvýš jednou za 24 h; bez aspoň 7 dní
  měření a v hodině s výpadkem internetu se nehlásí nic.
- **Noční klid** (stránka Upozornění do mobilu, výchozí vypnutý; při zapnutí 22:00–7:00): v klidu chodí
  do mobilu jen výpadek internetu, nové zařízení, neobvyklé odesílání dat, SMS z routeru (ověřovací kódy)
  a vážná upozornění (škodlivá doména, nefunkční DNS, část Hlídače neběží, podpětí). Ostatní zůstanou
  v Hlídači a po skončení klidu přijde jedna zpráva „Během noci: …“ s počty podle druhu – i když se Hlídač
  v noci restartoval.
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

Stránka **Připojení** (`/connection`, v menu skupina Internet a router; do verze 1.25.0 se jmenovala Signál a odezva) ukazuje
kvalitu internetu a spotřebu dat; Hlídač ji měří
každou minutu:

- **signál z routeru TP-Link** (RSRP, RSRQ, SNR) přes knihovnu `tplinkrouterc6u`; potřebuje heslo
  do administrace routeru (uloží se jen do lokální databáze),
- **buňku operátora** (pásmo, kanál, PCI nebo Cell ID – co router vydá) a každé přepnutí na jinou buňku;
  když router tyhle údaje nevydává, stránka ukáže, která pole vydává, a zkusí to znovu za den,
- **odezvu, ztrátu paketů a kolísání (jitter)** na 1.1.1.1,
- **odezvu routeru**: když je vysoká, je problém ve Wi-Fi k počítači, ne v LTE,
- **rychlost DNS** přes router a jednou za čas **rychlost stahování** (nastavitelné, výchozí 10 MB á 3 h ≈ 80 MB/den, 2,4 GB/měsíc).

Výsledek: grafy v čase, profil podle hodiny dne (kdy je buňka přetížená), [mapa Kdy je LTE horší](#mapa-kdy-je-lte-horší), seznam výpadků (oddíl Výpadky) a verdikty
OK / ZHORŠENÉ / POMALÉ / VÝPADEK (ZHORŠENÉ i při kolísání odezvy nad 50 ms, které vadí hovorům a hrám). Když neodpovídá ani router, měření se označí *BEZ SÍTĚ*
a nepočítá se jako výpadek LTE.

Když router odmítne heslo, Hlídač čtení routeru **pozastaví** a vytvoří upozornění – router TP-Link
po 5 neúspěšných přihlášeních zablokuje přihlášení i ručně. Čtení se obnoví po uložení nastavení
(Přehled má u upozornění tlačítko *Zadat nové heslo*, které vede rovnou do nastavení měření).

Měření je ve výchozím stavu **vypnuté**, zapíná se v **Nastavení měření** na stránce **Router**. Na stránce
Připojení (oddíl Import) jde naimportovat `lte_log.csv` ze samostatného skriptu `lte_monitor.py` (stará i nová verze,
duplicity se přeskočí).

### Mapa Kdy je LTE horší

Od verze 1.35.0 je na stránce **Připojení** (panel *Kdy je LTE horší*) barevná mřížka: řádky jsou dny v týdnu
(Po–Ne), sloupce hodiny dne (místní čas), počítá se z měření za posledních 30 dní. Barva políčka ukazuje, jaký podíl
měření v té hodině **nebyl v pořádku** (verdikt jiný než OK): zelená žádný, žlutá do 10 %, oranžová do 30 %,
červená víc (od 10 % je v políčku číslo v procentech). Šedé políčko = v té hodině se neměřilo. Když najedeš myší
na políčko, uvidíš počet měření a průměrnou odezvu. Měření označená *BEZ SÍTĚ* se nepočítají.

Pod mřížkou jsou až tři nejhorší hodiny (jen ty, které mají aspoň 5 měření, aby je neurčila náhoda). Když se zhoršení
opakuje ve stejnou hodinu týden co týden, jde nejspíš o přetíženou buňku operátora, ne o chybu u vás. Mřížka se plní
postupně: pár dní po zapnutí měření bude většina políček šedá. Je to jen čtení dat, nic se nenastavuje.

### Stránka Router

Od verze 1.22.0 je všechno, co se týká routeru a přihlášení k němu, na stránce **Router** (v menu skupina
Internet a router, hned pod Připojením). Dřív to bylo na stránce Připojení a v Nastavení – staré odkazy
a záložky (např. Připojení#nastaveni, Nastavení#router) se samy přesměrují. Na stránce je:

- **Pustit mě do routeru (5 min)** – router TP-Link pustí do správy jen jedno přihlášení najednou a Hlídač se
  přihlašuje při každém měření. Tlačítkem se Hlídač na 5 minut k routeru nepřihlásí; *Číst router hned*
  přestávku ukončí. Tlačítko je vidět, když je měření zapnuté s uloženým heslem.
- **Nastavení měření**: zapnutí měření, adresa routeru, **heslo k routeru**, interval a test rychlosti.
  Uložené heslo se nikdy nezobrazuje (pole ukazuje jen „uloženo“); prázdné pole heslo nemění. Když změníš
  adresu routeru, uložené heslo se smaže a je potřeba ho zadat znovu (aby nešlo poslat na cizí adresu).
- **Zabezpečení routeru** (šifrování Wi-Fi, síť pro hosty, WPS, vzdálená správa) a **kontrola nového firmwaru**.
- **SMS z routeru**, **buňka LTE** (na které buňce router je a kdy se přepnul) a **síla Wi-Fi u zařízení**.

Hlavička stránky ukazuje router, jestli je přihlášení nastavené, kdy Hlídač naposledy přečetl signál z routeru
a kolik bodů zabezpečení je v pořádku. Načtení stránky router nečte, ukazuje jen uložená data.

### Počasí a LTE

Na stránce **Připojení** (oddíl Počasí a LTE; stejný formulář je i na stránce Počasí) jde zapnout **stahování počasí** pro zadanou obec (Open-Meteo, zdarma, bez registrace;
ven jde jen poloha obce zaokrouhlená asi na kilometr). Hlídač si pak každou hodinu stáhne srážky, sníh,
vítr a teplotu – napoprvé i zpětně za 3 měsíce – a ukáže, jestli se za deště, sněžení, silného větru
nebo mrazu zhoršuje signál a přibývá problémových měření. Podíl problémů se srovnává s klidným počasím
**ve stejných hodinách dne**, aby se večerní přetížení buňky nepřičetlo počasí. Závěr se ukáže až od
30 měření ve 3 různých dnech. Ve výchozím stavu je stahování vypnuté.

Když je zapojená **vlastní meteostanice Ecowitt** (viz níže), mají její data při vyhodnocení přednost před
Open-Meteo, protože měří přímo u domu. Open-Meteo zůstává zálohou (když stanice nehlásí) a zdrojem předpovědi.

Stránka **Počasí** (v menu skupina Domov) ukazuje aktuální stav, předpověď na 3 dny a historii počasí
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
a sluneční záření.

**Co je ověřené:** stanice posílá data od 21. 12. 2026; v Hlídači se u čidla „Ecowitt venku“ ukázaly teplota, vlhkost,
UV, záření a baterie v pořádku. Srážky, teploměry WH31 a zobrazení větru (od verze 1.39.1) zatím potvrzené nejsou.

Na stránce **Čidla** má venkovní jednotka od verze 1.39.1 i vítr, nárazy a intenzitu srážek; směr větru je na stránce
**Počasí**, kde je od verze 1.40.0 také rosný bod a VPD (jen výpočet, neukládá se).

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

Z tlaku Hlídač ukazuje trend za 3 hodiny (rychlý pokles = blíží se zhoršení) a po 2 týdnech dat ze stanice
počítá opravu předpovědi.

Panel **Hlubší rozbor** (za poslední rok, počítá se jednou denně v noci, tlačítkem i hned) zkoumá:
- **zpoždění po dešti** – je signál slabší ještě 1, 2, 3, 4–6 nebo 7–24 hodin po dešti (mokré stromy, voda na anténě)?
- **námrazu** – kolem nuly při vysoké vlhkosti proti suchému mrazu,
- **sezónu** – vliv deště s listím (květen–říjen) a bez listí, plus přehled po měsících,
- **přepínání buněk** – přepíná router častěji za bouřky, větru nebo deště (jen když router vydává údaje o buňce)?

Každá část ukazuje „zatím málo dat“, dokud nemá aspoň 30 měření ve 3 dnech; sezóna potřebuje data z obou období.

## Zahrada a včelín

Od verze 1.39.0 je na stránce **Počasí** (menu Domov) panel **Zahrada a včelín**. Potřebuje zapnuté
[stahování počasí](#počasí-a-lte) se zadanou obcí. Ukazuje:

- **Včely:** víkendová okna pro prohlídku úlů (duben–září, mezi 9. a 18. hodinou, aspoň 2 hodiny po sobě,
  od 15 °C, vítr do 5 m/s, nárazy do 36 km/h, bez deště a bouřky, pravděpodobnost srážek nejvýš 30 %).
  Okno vzdálené víc než 48 hodin je označené jako orientační.
- **Plodiny:** cibule, otužilé bylinky (petržel, kopr, pažitka), brambory, řepa, rajčata, papriky, bazalka a okurky.
  Tabulka ukazuje jen ty, které mají právě sezónu, a u každé „možná od …“ nebo důvod, proč zatím ne
  (studená půda, studené noci, neznámá teplota půdy, málo dat v předpovědi). Rozhodují noci *po* výsadbě; předpověď je
  na 3 dny, takže doporučení vychází jen na dnes nebo zítra.
- **Teplota půdy** a vlhkost půdy (ta je z předpovědi a zatím jen pro přehled).
- **Připomínky:** řez jabloní (leden–březen), řez vinné révy (únor–březen), výsadba česneku (září–listopad).

Když předpověď chybí, je vypnutá nebo starší než 6 hodin, zůstanou jen připomínky.

**Prahy jsou výchozí návrh** (potvrzený uživatelem), na skutečném včelíně ani zahradě ověřené nejsou. Sezónu a prahy
plodin si upravíš v panelu pod **Upravit prahy plodin** (zůstanou i po aktualizaci a jsou v záloze); tlačítko **Výchozí**
vrátí původní hodnoty. Prahy pro včely se zatím měnit nedají. Výchozí tabulka: [ZAHRADA_VCELY.md](ZAHRADA_VCELY.md#prahy-plodin-návrh-poradce-potvrdil-uživatel).
Předpověď platí pro 2 m nad zemí, přízemní mrazík může přijít i při kladné teplotě. Doporučení je jen pomůcka.

**Odkud se bere teplota půdy**

1. Z vlastního čidla, které posílá veličinu `soil_temp_c` (viz [Vlastní čidla](#vlastní-čidla)). Čidlo musí být přijaté,
   mít za posledních 24 hodin aspoň 6 měření a poslední nejvýš 3 hodiny staré; počítá se průměr za 24 hodin.
2. Jinak z předpovědi Open-Meteo v hloubce 6 cm (průměr na příštích 48 hodin).
3. Když není ani jedno, výsev ani výsadbu Hlídač nedoporučí.

Půdní čidlo Ecowitt WH51 měří jen vlhkost a sondy WN34 Hlídač ukládá jako obyčejnou teplotu, takže teplotu půdy
pro tento panel nedodají.

**Upozornění do mobilu** (výchozí vypnuté): v panelu zaškrtni *posílat upozornění* a dej **Uložit**. Musí být nastavený
kanál na stránce [Upozornění do mobilu](#upozornění-do-mobilu). Zpráva „Zahrada a včelín“ přijde nejvýš jednou denně,
od 8 hodin a mimo noční klid, a jen s novinkami: nové nebo změněné okno pro včely, plodina, kterou nově lze vysadit,
a připomínka jednou za rok.

**Deník:** pod panelem vyber druh (prohlídka úlu, výsev, výsadba, sklizeň, řez, jiné), doplň úl nebo plodinu a poznámku
a dej **Přidat**. Stránka ukazuje posledních 20 záznamů. Záznamy zatím nejde upravit ani smazat. Deník je v databázi
Hlídače, takže je součástí [záloh](#zálohy-databáze).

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
Hodnoty jednoho čidla si stáhneš do Excelu: pod grafem je odkaz na CSV za 24 hodin, týden, 30 dní nebo rok
(česky, desetinná čárka, jeden řádek na čas, sloupec na každou veličinu). Stažení chce přihlášení do Hlídače.
V grafu každého čidla jsou výpadky proudu z posledních 7 dní vidět jako šedé pruhy s popiskem *výpadek proudu*:
mezera v datech v té době znamená, že Hlídač doma neběžel kvůli proudu, ne že je čidlo rozbité. Když se záznam
výpadků nepodaří přečíst, graf se nakreslí bez pruhů.
Včelí váha (uzel u úlů + přijímač doma, LoRa): [VCELI_VAHA.md](VCELI_VAHA.md).
Zapojení a montáž hardwaru (včelí váha, meteostanice) jsou v [ZAPOJENI.md](ZAPOJENI.md).

Firewall: instalace povolí výchozí port 8092 jen z místní sítě (viz [Co instalace na systému změní](#co-instalace-na-systému-změní)). Když port změníš, povol nový: `sudo ufw allow from 192.168.1.0/24 to any port <port> proto tcp`.

### Televizní signál (DVB-T2)

Volitelný doplněk pro Linux: USB tuner DVB-T2 (ověřený Hauppauge WinTV-dualHD) zapojený přes anténní rozbočovač
na stejnou anténu jako televize. `sudo bash scripts/linux/tv-install.sh` doinstaluje `dvb-tools`, založí
samostatnou službu `hlidac-tv` (měření každých 15 minut, služba Hlídače a DNS se nemění) a najde multiplexy.
Každý multiplex pak přichází jako čidlo `tv-k<kanál>` (naladěno, síla signálu, odstup C/N, neopravitelné chyby)
– stačí ho na stránce **Čidla** přijmout a nastavit upozornění, např. `lock 1` a `cn_db 15`. Na stránce
**Počasí** se ukáže, jestli signál zhoršuje sníh, námraza, déšť nebo vítr. Postup: [PRECHOD_NA_RASPBERRY.md](PRECHOD_NA_RASPBERRY.md#d-televizní-signál-až-budete-mít-tuner).

## Stav systému

Stránka **Stav systému** (`/stav`, v menu) má nahoře oddíl **Stav Hlídače** (verze, DNS senzor a port, kam
přeposílá, zpracované dotazy, sken sítě s tlačítkem *Skenovat teď*, databáze, doba učení; do verze 1.23.0
v Nastavení). Dál ukazuje počítač s Hlídačem: napájení, teplotu, místo na kartě,
paměť systému i samotného Hlídače (teď a špička za 24 h), swap, aktualizace systému, zálohy a na Raspberry Pi
kolik MB se za 24 h zapsalo na SD kartu (opotřebení karty; na PC se sekce neukáže). Když Hlídač zabírá
víc než 300 MB paměti, přijde upozornění „Stav Hlídače“ (nejvýš jednou za 6 hodin); práh jde změnit
v nastavení `health_rss_mb`. Další části:

- **Vytížení Raspberry Pi (7 dní):** Hlídač každých 5 minut zapíše volnou paměť, swap, procesor, zátěž,
  teplotu a zpomalování procesoru (drží se 30 dní). Stránka ukáže medián a horších 5 % měření a slovně
  vyhodnotí, jestli paměť a procesor stačí. Hlášku „Paměti je málo – zvážit zram“ berte jako podklad
  k rozhodnutí: Hlídač sám nic neinstaluje ani nemění a kvůli vytížení neposílá žádné upozornění.
  Souhrn se ukáže po první hodině měření.
- **IPv6 v domácí síti:** řádek upozorní, když router rozdává IPv6 DNS operátora a zařízení tak obcházejí
  Hlídače (podrobně v [Upozornění](#upozornění)).
- **Záloha mimo kartu:** kdy byla záloha naposledy stažená nebo zkopírovaná na flashku, a řádek „Kopie do …“
  (podrobně v [Zálohy databáze](#zálohy-databáze)).

### Proč je DNS pomalé

Odezva DNS = doba od přeposlání dotazu routeru po jeho odpověď – zahrnuje cestu přes LTE a Hlídač nemá
vlastní paměť odpovědí. Dotaz, na který router neodpoví do 3 s, se počítá celou dobou čekání, takže pár
takových dotazů stačí, aby „95 % dotazů“ ukazovalo přes sekundu. Rozbor za 24 hodin (přepočítává se jednou
za hodinu) proto ukazuje zvlášť odpovědi, neexistující jména, chyby a dotazy bez odpovědi, podíl chyb,
nejpomalejší domény, přípony (interní jména jako `.loc` nebo `.local`, která router posílá do internetu)
a zařízení s nejvíc dotazy a rozpad podle typu dotazu (A, AAAA, HTTPS): když většina výpadků připadá na jeden
typ, rozbor jako „odhad“ napíše, že router ho nejspíš nevyřizuje spolehlivě a nejde o pomalé LTE obecně. Typický dotaz (medián) porovná s přímým
dotazem na router bez Hlídače (z měření LTE); práce Hlídače v měřené době není. Vyhodnocení: „změřeno“ je přímo
z čísel, „odhad“ je výklad, který je potřeba ověřit.

Od verze 1.17.0 Hlídač dotaz, na který router do 1 s neodpoví, pošle routeru znovu (po 1 a 2 s). Ztracený
paket tak nečeká celé 3 s; celkově se nečeká déle než dřív. Rozbor ukazuje, kolikrát se to od startu stalo
a kolikrát pak odpověď přišla dřív než za 3 s. Vypnout jde v `hlidac.toml`: v sekci `[dns]` řádek `opakovat = false` a restart.

Tabulka **Po hodinách** ukazuje totéž pro jednotlivé hodiny, takže je vidět, jestli pomalé DNS přichází jen
v určitou dobu (zahlcené LTE), nebo trvá pořád.

## Blokování reklam a sledování

Volitelné, ve výchozím stavu vypnuté. Zablokovaná doména dostane od Hlídače adresu 0.0.0.0; při jakékoli chybě
se dotaz přepošle beze změny. Funguje jen pro zařízení, která se ptají Hlídače – proto mít v routeru vypnuté
IPv6 pro domácí síť (README → Varianta B).

Všechno je na stránce **Blokování** (v menu skupina Ochrana; do verze 1.20.0 bylo v Nastavení – staré odkazy
se přesměrují samy).

1. **Blokování → Seznamy reklamních a sledovacích domén → Aktualizovat všechny zapnuté** (stahuje se jen na
   kliknutí; jednou za měsíc zopakovat).
2. **Blokování → Blokování reklam a sledování:** zaškrtnout Reklama, Sledování a Škodlivé → Uložit. Telemetrii
   až po týdnu bez potíží – umí rozbít aplikace v televizi nebo v mobilu.
3. Kolik se zablokovalo, ukazuje hlavička stránky Blokování (a stejné číslo Přehled a Stav systému). Rozbalovací
   seznam **Nejčastěji blokované domény za 24 h** ukáže domény s počtem dotazů a zařízení; tlačítkem **Nikdy
   neblokovat** se doména přidá do výjimek.
4. Které domény jsou reklamní a sledovací, ukazuje stránka **Domény**, záložka **Telemetrie a sledování**.

Když něco přestane fungovat: **Pozastavit na 30 min** – pokud to pak jde, byla příčinou blokovaná doména; najdi
ji v seznamu nejčastěji blokovaných a pusť ji.

## Zálohy databáze

Hlídač jednou denně uloží zálohu databáze do složky `zalohy` v datovém adresáři
(`/var/lib/hlidac/zalohy`) a drží posledních 7.
Na stránce **Zálohy** (`/zalohy`, v menu skupina Systém; do verze 1.23.0 v Nastavení – staré odkazy
a záložky se samy přesměrují) jde zálohovat hned, zálohu stáhnout a obnovit (i na jiném počítači).
Před obnovou se současný stav uloží jako záloha „před obnovou“, takže jde vrátit.
Záloha obsahuje i heslo k routeru a token Telegramu – nešifrovaná (`.db.gz`) patří jen na tvůj disk nebo flashku.
Od verze 1.9.0 je **stažená záloha zašifrovaná heslem do Hlídače** zadaným při stažení (`.db.gz.sifr`,
scrypt + ChaCha20-Poly1305). Při obnově šifrované zálohy se vyplní i „heslo zálohy“ = heslo do Hlídače
platné v době vzniku zálohy (prázdné = stejné jako současné); po obnově se přihlásíš znovu. Zálohy stažené dřív
(`.db.gz`) šifrované nejsou – smaž je. Starší verze Hlídače (třeba na záložní SD kartě) šifrovanou zálohu
neobnoví: nejdřív ji aktualizuj, nebo zálohu stáhni se zaškrtnutým „bez šifrování“.

**Záloha mimo kartu.** Zálohy ve `zalohy` leží na stejné SD kartě jako databáze. Stránka **Stav systému** proto ukazuje,
jedním řádkem, kdy byla záloha naposledy mimo kartu (podrobnosti na stránce Zálohy), a když je to víc než 7 dní (nebo nikdy), pošle Hlídač upozornění
„Stav Hlídače“ – nejvýš jednou za týden. Mimo kartu se záloha dostane třemi způsoby:

- **stažením** (Zálohy → Stáhnout),
- **stahováním na PC**: Zálohy → Záloha na PC → Zapnout a vydat token, pak na PC skript
  `deploy/instalace-zaloh.sh` z repozitáře AI-Agent-Hub. PC si po zapnutí a jednou denně stáhne šifrovanou
  zálohu a drží jich 8; jako záloha mimo kartu se počítá až po potvrzeném uložení,
- **kopií na flashku**: v poli „Kopírovat zálohy také do adresáře“ zadej `/media/hlidac-zaloha` a heslo do Hlídače.
  Po každé denní záloze se tam uloží jen šifrovaná kopie `.db.gz.sifr` (nikdy nešifrovaná databáze) a drží se
  posledních 7. Šifruje se heslem do Hlídače platným v době vzniku kopie – při obnově ho vyplň jako „heslo zálohy“.
  Po změně hesla jdou starší kopie otevřít jen starým heslem. Kopii z flashky obnoví jen Hlídač 1.14.0 a novější.
  Služba Hlídače smí kromě svých dat zapisovat jen do `/media/hlidac-zaloha`; jak tam flashku připojit, popisuje
  [Přechod na Raspberry Pi, oddíl F](PRECHOD_NA_RASPBERRY.md#f-zálohy). Když flashka není připojená, nezapíše se
  nic – ani na SD kartu (Hlídač pozná, že adresář leží na stejné kartě jako databáze) – a Stav systému ukáže chybu.
  Po novém nastavení hesla (reset) je potřeba kopii nastavit znovu s heslem.

**Ověřit poslední zálohu** (tlačítko na stránce Zálohy) rozbalí nejnovější zálohu do dočasného souboru,
zkontroluje, že je to neporušená databáze Hlídače, a soubor smaže. Nic neobnovuje.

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

Na stránce **Upozornění do mobilu** (v menu ve skupině Ochrana; do verze 1.22.0 v Nastavení) se vybere kanál:

- **ntfy** – aplikace ntfy (Android/iOS, zdarma, bez účtu). Hlídač vytvoří náhodné téma
  (`https://ntfy.sh/hlidac-…`), v aplikaci se k němu přihlásíš tlačítkem „+“.
- **Telegram** – vlastní bot od @BotFather; po první zprávě botovi najde Hlídač chat ID sám.

Posílá se: nové zařízení v síti, škodlivá doména, výpadek internetu delší než N minut (ohlásí se po obnovení
spojení) a denní spotřeba dat nad hranicí; ostatní nové domény volitelně. Starší upozornění se po zapnutí
neposílají, víc upozornění najednou přijde jako jedna zpráva, nejvýš 20 zpráv za hodinu. Stručný režim
neposílá jména zařízení ani domény. Bez nastaveného kanálu Hlídač nic neodesílá.

Upozornění na zahradu a včelín se zapíná zvlášť na stránce Počasí, viz [Zahrada a včelín](#zahrada-a-včelín).

### Denní souhrn (volitelný)

Na stránce **Upozornění do mobilu** jde zapnout **denní souhrn** (výchozí je vypnutý) a zvolit hodinu
(výchozí 20:00 místního času). Jednou denně přijde krátká zpráva za dnešek: kolik dat šlo přes LTE (a kolik
se odeslalo, když Hlídač ověřil směr provozu), tři zařízení s nejvíc daty a jejich hlavní domény („kdo co
stahuje“), nová zařízení (a kolik je neschválených), výpadky internetu a počet nepřečtených důležitých
upozornění. Stejně jako [týdenní souhrn](#týdenní-souhrn) přijde nejvýš jednou za den, po restartu se neopakuje a za dny,
kdy Hlídač neběžel, se nic zpětně neposílá. Když souhrn zapneš po nastavené hodině, první přijde zítra.
Stručný režim vynechá jména zařízení a domény.

K tomu volba **méně důležitá upozornění jen v denním souhrnu**: upozornění úrovně „informace“ (například
zařízení přestalo komunikovat, nová doména) se pak neposílají jednotlivě, ale jen vypsaná v denním souhrnu.
Důležitá upozornění (a SMS z routeru) chodí dál hned. Volba platí jen se zapnutým denním souhrnem.

### Týdenní souhrn

Na stránce **Upozornění do mobilu** jde zapnout **týdenní souhrn**. Přijde v pondělí po 8:00 (když Hlídač
v pondělí neběžel, později v týdnu) a shrnuje minulý týden: výpadky internetu, data z LTE, kdo nejvíc stahoval,
telemetrii výrobců, nová zařízení a upozornění. Starší týdny najdeš na stránce **Týdenní souhrny** (`/souhrny`).

Když Hlídač přijímá váhu z včelí váhy, přibyde řádek **Úly za týden**: u každého úlu poslední váha a změna
za 7 dní (např. „Úl 1 41,5 kg (+1,2 kg)“) a poznámky z té doby (krmení, vytáčení). Stručný režim ukáže jen
změny bez jmen úlů. Stejný blok je na stránce Týdenní souhrny. Bez čidel s váhou se řádek nezobrazuje.
Denní souhrn má podobný řádek za 24 hodin.

### Hlídání Hlídače zvenku

Když stojí celé Raspberry Pi, Hlídač nemůže poslat nic. Proto je na stránce **Upozornění do mobilu** oddíl
**Hlídání Hlídače zvenku**: vlož Ping URL bezplatné služby [healthchecks.io](https://healthchecks.io)
(kontrola: Period 5 minut, Grace 10 minut, v Integrations připojit Telegram nebo ntfy). Hlídač ji volá každých
5 minut, jen když je v pořádku; když volání přestanou chodit, služba napíše sama. Posílá se jen prázdný
požadavek, žádná data. Změna adresy chce heslo do Hlídače.

### Hlídání webů

Oddíl **Hlídání webů** na stejné stránce (do verze 1.22.0 v Nastavení): Hlídač každých 5 minut otevře zadané
adresy (jako návštěvník, bez přihlášení a bez dat). Když web dvakrát po sobě neodpoví, přijde upozornění do mobilu,
po obnovení zpráva s délkou výpadku. Když doma nejde internet, nehlásí nic.

## SMS z routeru

Router (Archer MR600) SMS sám přeposílat neumí. Hlídač je při měření připojení čte ze SIM karty
v routeru, ukládá kopii (stránka **Router**, oddíl SMS) a každou novou přepošle do mobilu (Telegram/ntfy)
celou, s textem; ve stručném režimu jen „nová SMS“. Při prvním načtení přijde jen souhrn starších zpráv.
Zprávy v routeru zůstávají beze změny.

## API

Všechna data jsou dostupná i jako JSON (po přihlášení), popis rozhraní je na http://localhost:8080/openapi.json.
Na API se ve fázi 4 napojí lokální AI (Ollama + DeepSeek), např. `/api/devices/{id}/activity`
pro otázku „Co dnes dělala moje televize?“.

### Přístup pro Hub

Hub (lokální AI na herním PC, nadstavba nad Raspberry Pi) smí Hlídač jen **číst** a jen cesty pod `/api/hub/`
(např. `/api/hub/snapshot`). Dostane souhrny a čidla, ne obsah SMS, MAC adresy, poznámky ani nastavení.
Hlídač běží a měří dál sám; na Hubu nezávisí.

- **Vydání a zrušení:** **Nastavení → Přístup pro Hub** (`/settings#hub`). Vydání i zrušení chce heslo do Hlídače.
  Nový token starý okamžitě zneplatní.
- **Token se ukáže jen jednou.** Hlídač si pamatuje jen jeho otisk, takže ho nejde zobrazit znovu, jen vydat nový.
  Ulož ho mimo repozitář Hubu (soubor mimo git nebo proměnná prostředí).
- **Jak ho poslat:** v hlavičce `Authorization: Bearer <token>`. Do adresy (`?token=`) nepatří.
- **Odkud:** jen z domácí sítě nebo přes Tailscale. Volitelně se dá token omezit jen na adresu herního PC
  (pole „Adresa herního PC“ v tomtéž oddílu).
- **Jak často:** Hub se má ptát nejvýš jednou za 5–15 minut. Špatný token se po opakovaných pokusech dočasně zablokuje.

## Vývoj

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
pytest
HLIDAC_DNS_PORT=5353 HLIDAC_WEB_PORT=8080 python -m hlidac --home ./instance
bash -n scripts/linux/*.sh && shellcheck -S warning scripts/linux/*.sh   # skripty pro Linux (hlídá i CI)
```

Zkušební verze bez instalace (jen na vyzkoušení GUI): `python -m hlidac.zkusebni` – web na <http://localhost:8088>,
DNS jen na `127.0.0.1:53530`, data ve složce `zkusebni-data`, měření LTE a upozornění do mobilu vypnutá.
