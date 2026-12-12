# Hlídač na Raspberry Pi 3B+ – přechod z notebooku, návod pro reinstalaci a nákupní seznam

**Hotovo (10. 12. 2026):** Hlídač je nainstalovaný na Raspberry Pi 3B+ (RPi; 64bitový Raspberry Pi OS Lite,
bez monitoru, přístup přes SSH, stále zapnuté, IP 192.168.1.101, uživatel `pi`, hostname `Pi`). Data z notebooku
se obnovila ze zálohy a měření na notebooku je vypnuté. Aktualizace tlačítkem funguje. **Celý Hlídač běží na RPi.**

Tenhle dokument je teď hlavně **návod pro případnou reinstalaci** (nová SD karta, výměna RPi) a podklad pro
doplnění meteostanice, televizního tuneru a včelí váhy. Kroky v části B jsou zapsané jako provedený postup; v
reinstalaci je projdete stejně.

**Herní PC** (Linux Mint) je jen nadstavba: lokální AI (fáze 4), AI-Agent-Hub, později kopie záloh. Hlídač na
něm nezávisí, data tečou jen z PC na RPi. Rozhodnutí z 7. 12. 2026 („celý Hlídač na RPi“) platí.

Hlídač je webová aplikace, otevírá se v prohlížeči z PC nebo mobilu na adrese `http://<IP RPi>:8080`
(tedy `http://192.168.1.101:8080`). Upozornění chodí do Telegramu.

> **Stav k 10. 12. 2026:** kroky 1–7 a Telegram hotové (Raspberry Pi 192.168.1.101, verze 1.0.x,
> aktualizace tlačítkem funguje). Zbývá krok 8 (zkouška DNS – `nslookup seznam.cz 192.168.1.101` z notebooku
> prošla), krok 9 (přepnutí routeru), krok 10 (healthchecks.io) a vypnutí Hlídače na notebooku.
> **12. 12. 2026:** DNS přepnuté na Raspberry Pi (Primary DNS 192.168.1.101). Uživatel na Raspberry Pi je `pi`,
> jméno počítače `Pi` – připojení `ssh pi@192.168.1.101` (`hlidac.local` nefunguje). Zbývá krok 10 a krok 11.

Internet se dá kdykoli vrátit do stavu bez Hlídače: v routeru **Primary DNS `0.0.0.0`**
([Nouzový postup](../README.md#nouzový-postup)).

---

## A. Co koupit (nákupní seznam, upravený podle stavu k 12. 12. 2026)

Ceny jsou orientační (prosinec 2026). Raspberry Pi, zdroj a SD karta jsou už pořízené; seznam slouží i při výměně dílů.
Co je u meteostanice a včelí váhy objednané, říká tabulka u příslušné části.

### Raspberry Pi 3B+ (zdroj a SD kartu už máte)

| Položka | Ks | Cena | Poznámka |
|---|---|---|---|
| microSD karta s vysokou odolností, 32–64 GB (Samsung PRO Endurance, Kingston High Endurance, SanDisk High Endurance) | 1 | ~400–700 Kč | **Doporučeno.** Hlídač zapisuje nepřetržitě a běžná karta se časem opotřebí. Pokud máte běžnou kartu, na začátek stačí i ona, zálohy viz krok 12. |
| Síťový kabel k routeru | 1 | doma bývá | Kabel, ne Wi-Fi. |
| Krabička pro Raspberry Pi 3B+ | 1 | ~100–200 Kč | Jen pokud ho máte bez krabičky. |
| SSD disk | — | **nekupovat** | Na 3B+ se nevyplatí. Disk přes USB (např. Kingston A400 240 GB, 600–1 700 Kč, plus adaptér) bere proud z USB portů Raspberry Pi, které dohromady dají jen asi 1,2 A, a to vede k chybám na disku. Karta s vysokou odolností a denní zálohy stačí. |

Zdroj: oficiální 5 V / 2,5 A. Se slabším se Raspberry Pi samo restartuje.

### Meteostanice Ecowitt (bez displeje)

Objednáno ze satelitnishop.cz; zatím ne všechno dorazilo. Platí **WS69 + GW2000 + WH31**.

| Položka | Ks | Poznámka |
|---|---|---|
| Venkovní jednotka **Ecowitt WS69** | 1 | Na plotě ve výšce asi 1,5 m (ne výš), volně, mimo střechu a stromy. Pásmo 868 MHz (RF). |
| Brána **Ecowitt GW2000** (síťový kabel do routeru, bez displeje) | 1 | Hlídači stačí jakákoli brána, která umí *Customized* s protokolem Ecowitt. |
| Teploměr a vlhkoměr **Ecowitt WH31** (prodává se i jako WN31) | asi 4 | Teplota asi na čtyřech místech (dílna, sklep, sklad medu, venku pod stříškou…). Brána jich přijme až 8. Do vody, půdy nebo úlu místo něj **WN34** se sondou. |
| Baterie AA lithium (Energizer Ultimate Lithium L91) | podle jednotek | Do WH31 (vydrží i mráz) a jako záloha do venkovní jednotky podle jejího návodu. |

*Původní návrh (neplatí):* venkovní jednotka WS90 (7 v 1), brána GW1200 nebo GARNI GTway Plus. Kdyby někdo
přesto zvažoval WS90: **verzi „powered by Shelly“ nekupovat** – vysílá přes Bluetooth/Zigbee a s bránou
Ecowitt nefunguje; potřebná je standardní verze 868 MHz (RF).

### Televizní signál

| Položka | Ks | Cena | Poznámka |
|---|---|---|---|
| USB tuner **Hauppauge WinTV-dualHD** (DVB-T2) | 1 | ~70 € (oficiální obchod) | Ověřený pod Linuxem a na RPi. Anténa pro tuner je na půdě. Pozor na přemrštěné ceny u některých prodejců. |
| Anténní rozbočovač 1→2 (F konektory) + krátký koaxiální kabel s redukcí na tuner (IEC) | 1 | ~100–200 Kč | Jeden výstup do televize, druhý do tuneru. |

### Včelí váha – prototyp

Vše k váze (návrh, zapojení, podložka): [VCELI_VAHA.md](VCELI_VAHA.md). Váhu staví uživatel sám (pájí).

| Položka | Ks | Stav | Poznámka |
|---|---|---|---|
| **Heltec WiFi LoRa 32 V4.3** (868 MHz) | 2 | objednáno 12. 12. 2026 | Jeden k úlům (uzel), jeden domů (přijímač). Nahradil XIAO ESP32S3 + Wio-SX1262. |
| Tenzometr **YZC-1B 200 kg** | 2 | ~24,76 € (~620 Kč) | LaskaKit (kód LA131068G), AliExpress. Jeden na úl. |
| Převodník **HX711** (modul) | 3 | ~40–80 Kč | LaskaKit, GME, AliExpress. Jeden na úl, jeden do zásoby. |
| Článek Li-ion 18650, 3 000+ mAh, s ochranou | 1 (+1 do zásoby) | ~200 Kč | Napájení uzlu do konektoru baterie na desce. |
| Držák 1× 18650 + kabel SH1.25-2P + vypínač | 1 | ~100 Kč | LaskaKit, GME, AliExpress |
| Krabička IP65 ~120×80×50 mm + 2–3 průchodky PG7 | 1 | objednáno 12. 12. 2026 | GME, Hadex |
| Kabel 4žilový stíněný, k úlům | pár metrů | ~20 Kč/m | GME, Hadex |
| Šrouby a distanční podložky k tenzometru (M5/M6 podle kusu) | 2 sady | drobné | železářství |
| Voděodolná překližka 18 mm, 2 desky ~55 × 45 cm na každý úl (Langstroth) | 2 sady | doma / dřevo | podložka pod úl |

*Původní návrh (neplatí jako hlavní cesta):* Seeed XIAO ESP32S3 & Wio-SX1262 Kit s napájením 3× AA lithium.
Firmware ho dál umí.

Přijímač doma nepotřebuje vlastní nabíječku: napájí se USB kabelem z RPi.

**Orientačně:** RPi 0–700 Kč (jen karta), televizní tuner zhruba 2 000 Kč. Ceny meteostanice a váhy viz objednávky;
u váhy závisí na počtu úlů a na rozhodnutí o napájení.

---

## B. Přechod Hlídače z notebooku na Raspberry Pi (proveden 10. 12. 2026, návod pro reinstalaci)

Takto přechod proběhl a takto se postupuje i při reinstalaci na novou kartu. Počítejte zhruba se 2 hodinami,
většinu času se jen čeká. Všechno se dělá z Windows PowerShellu (SSH). Při přechodu běžel Hlídač na notebooku,
dokud se v kroku 9 nepřepnul router; při samotné reinstalaci na RPi tento předpoklad odpadá (viz „Když karta odejde“ v části F).

V příkladech je `uzivatel` jméno z kroku 1 (u hotové instalace `pi`) a `hlidac.local` hostname z kroku 1
(u hotové instalace `Pi`); kdyby jméno nefungovalo, použijte IP RPi (192.168.1.101).

### 1. Připravit SD kartu (na notebooku)

- [ ] Stáhněte a nainstalujte **Raspberry Pi Imager** z https://www.raspberrypi.com/software/.
- [ ] Vložte SD kartu do notebooku (případně přes čtečku) a v Imageru zvolte:
  - **Zařízení:** Raspberry Pi 3
  - **Operační systém:** Raspberry Pi OS (other) → **Raspberry Pi OS Lite (64-bit)**.
    Musí být 64bitový, na 32bitovém se Hlídač nenainstaluje.
  - **Úložiště:** vaše SD karta
- [ ] Na dotaz „Použít vlastní nastavení?“ zvolte **Upravit nastavení**:
  - jméno počítače (hostname): `Pi` (v příkladech níže `hlidac.local` nahraďte svým jménem, tedy `Pi.local`)
  - uživatelské jméno (`pi`) a heslo: vlastní (heslo si zapište, budete ho potřebovat při přihlášení přes SSH)
  - Wi-Fi **nenastavovat** (Raspberry Pi bude na kabelu)
  - místní nastavení: časové pásmo **Europe/Prague**, klávesnice `cz`. Na časovém pásmu závisí noční
    rozbor počasí i čas denního souhrnu.
  - záložka Služby: **Povolit SSH**, přihlášení heslem
- [ ] Uložte, potvrďte a nechte kartu zapsat.
- **Kontrola, že se nastavení použilo:** když Raspberry Pi v routeru (nebo na stránce Zařízení v Hlídači) vidíte
  jako `raspberrypi` (místo zadaného jména) a `ssh` hlásí *Connection refused*, Imager vlastní nastavení nezapsal (SSH je vypnuté).
  Kartu nahrajte znovu a na dotaz „Použít vlastní nastavení?“ opravdu zvolte **Upravit nastavení → Uložit → Ano**.
  Jméno v routeru se může chvíli držet staré – rozhoduje, jestli `ssh` pustí k zadání hesla.
- Místo SD karty jde použít i **USB flashku** (8 GB a víc): v Imageru ji zvolte jako úložiště, z Raspberry Pi
  vyndejte SD kartu a flashku zapojte do USB. Raspberry Pi 3B+ z ní nastartuje samo (první start trvá 3–5 minut).
  Hodí se, když nemáte čtečku karet. Když se Raspberry Pi ani po 5 minutách neozve, zkuste jinou flashku.
- Instalace v kroku 4 32bitový systém hned na začátku odmítne. Kdyby se to stalo, nahrajte znovu **64-bit**.

### 2. Zapojit Raspberry Pi

- [ ] SD kartu do Raspberry Pi, síťový kabel do routeru, nakonec zdroj. Za 2–3 minuty je připravené.
- [ ] V routeru (http://tplinkmodem.net → Advanced → Network → LAN Settings → **Address Reservation**)
      najděte zařízení (podle hostname) a zarezervujte mu jeho IP adresu. Adresu si zapište, dál se jí říká
      **IP Raspberry Pi**.

### 3. Připojit se z notebooku (SSH)

- [ ] Na notebooku otevřete **PowerShell** (Start → napište „PowerShell“) a zadejte:
  ```
  ssh uzivatel@hlidac.local
  ```
  (`uzivatel` = jméno z kroku 1; když `hlidac.local` nefunguje, napište místo něj IP Raspberry Pi).
  Na otázku o otisku napište `yes`, pak heslo (při psaní se nic nezobrazuje).
- [ ] Jste v terminálu Raspberry Pi. Aktualizujte systém a restartujte:
  ```
  sudo apt update && sudo apt full-upgrade -y && sudo reboot
  ```
  Spojení se ukončí. Po minutě se připojte znovu stejným příkazem `ssh`.

### 4. Nainstalovat Hlídač

- [ ] Ve Stažených souborech nejdřív smažte staré `hlidac-main*.zip` – jinak se nový uloží pod jiným jménem
      a omylem pošlete starý.
- [ ] Na notebooku na GitHubu (přihlášený) **Code → Download ZIP**. Soubor `hlidac-main.zip` (kolem 650 KB) se
      uloží do Stažených souborů.
- [ ] V **novém** okně PowerShellu na notebooku ho pošlete do Raspberry Pi:
  ```
  scp $HOME\Downloads\hlidac-main.zip uzivatel@hlidac.local:
  ```
- [ ] V okně se SSH (na Raspberry Pi) ho rozbalte a spusťte instalaci:
  ```
  python3 -m zipfile -e hlidac-main.zip .
  cd hlidac-main
  sudo bash scripts/linux/install.sh
  ```
  Na Raspberry Pi 3B+ trvá instalace 10–15 minut. Na konci vypíše adresu webu.
- [ ] Kontrola: `systemctl status hlidac` má ukazovat zeleně `active (running)` (ukončíte klávesou `q`).

### 5. První heslo do Hlídače (přes tunel)

První heslo jde z bezpečnostních důvodů nastavit jen přímo na počítači, kde Hlídač běží. Monitor
nahradí SSH tunel:

- [ ] V novém okně PowerShellu na notebooku:
  ```
  ssh -L 8081:localhost:8080 uzivatel@hlidac.local
  ```
  Okno nechte otevřené. Port 8081 je proto, že 8080 na notebooku používá jeho vlastní Hlídač.
- [ ] Otevřete **anonymní okno** prohlížeče (Ctrl+Shift+N). Hlídač na notebooku i na Raspberry Pi
      by si jinak na adrese `localhost` přepisovaly přihlášení. Zadejte `http://localhost:8081`.
- [ ] Nastavte **dočasné heslo** (aspoň 8 znaků). Obnova zálohy v dalším kroku ho nahradí heslem z notebooku.

### 6. Přenést data z notebooku

- [ ] V **běžném okně** prohlížeče na Hlídači notebooku (`http://localhost:8080`): **Nastavení → Zálohy
      databáze → Zálohovat teď**, pak u nejnovější zálohy zadejte heslo do Hlídače a **Stáhnout**.
      Stažený soubor `.db.gz.sifr` je zašifrovaný tímto heslem (obsahuje heslo k routeru a tokeny).
      Chrání ho jen síla hesla do Hlídače; nešifrovanou zálohu (.db.gz) nikomu neposílejte.
- [ ] V **anonymním okně** (Hlídač na Raspberry Pi přes tunel): **Nastavení → Zálohy databáze →
      Obnova ze zálohy**, vyberte stažený soubor `.db.gz.sifr`, zadejte dočasné heslo, do pole *heslo zálohy*
      **heslo z notebooku** a **Obnovit ze zálohy**.
      Hlídač se sám restartuje (na Raspberry Pi asi minutu).
- [ ] Na notebooku hned vypněte **měření připojení** (stránka Připojení → Signál a odezva). Jinak se k routeru přihlašují
      oba a SMS i upozornění chodí dvakrát.
- [ ] Tunel už není potřeba (okno PowerShellu zavřete). Od teď otevírejte Hlídač normálně
      na `http://<IP Raspberry Pi>:8080` a přihlašujte se **heslem z notebooku**. Adresu si uložte
      do záložek na notebooku i v mobilu.

> **Prohlížeč a hesla:** Edge (i jiné) do formulářů Hlídače rád doplňuje uložené heslo a jméno – do políčka
> *Heslo do Hlídače* i do *chat ID*. Heslo pište ručně a na „Uložit heslo?“ dávejte **Teď ne**. Po obnově
> zálohy platí **heslo z notebooku**, ne dočasné.

### 7. Zkontrolovat

- [ ] **Zařízení:** „Tento počítač (Hlídač)“ je Raspberry Pi, notebook je „Předchozí počítač s Hlídačem“
      s celou svou historií.
- [ ] **Připojení:** měření je zapnuté a do pár minut přibude nové měření (heslo k routeru se přeneslo).
- [ ] **Počasí:** obec je nastavená a do hodiny přibudou nová data.
- [ ] **Nastavení → Seznamy:** klikněte na *Aktualizovat všechny zapnuté*.
- [ ] **Nastavení → Aktualizace:** token GitHubu je uložený, *Zkontrolovat teď* nehlásí chybu.
      Další verze už půjdou tlačítkem *Aktualizovat teď*, bez ZIPu.
      Když token chybí (na notebooku nebyl): https://github.com/settings/personal-access-tokens/new → název
      `Hlídač Raspberry`, Expiration co nejdelší, *Only select repositories* → `hlidac`, *Add permissions* →
      **Contents: Read-only** → *Generate token*, zkopírovat a vložit do Hlídače (nikam jinam ho neposílejte).
- [ ] **Nastavení → Upozornění do mobilu:** kanál **Telegram**, token bota (zapomenutý najdete u @BotFather:
      `/mybots` → bot → *API Token*), dole ručně heslo do Hlídače a **Najít chat ID** (Telegram se tím zapne).
      Když chat nenajde, napište botovi `ahoj`, nebo zjistěte chat ID u `@userinfobot` a vepište ho (jen číslice)
      a dejte **Uložit**. Pak *Poslat zkušební upozornění* – zpráva musí přijít.

- [ ] **Zkouška restartu** (ověří, že Hlídač naběhne i po výpadku proudu – před přepnutím routeru nejdůležitější):
  ```
  sudo reboot
  ```
  Po minutě se znovu připojte přes `ssh` a zkontrolujte:
  ```
  systemctl status hlidac
  systemctl show -p RuntimeWatchdogUSec
  cat /etc/resolv.conf
  ```
  Služba má být `active (running)`, hlídací pes `RuntimeWatchdogUSec=15s` a v `resolv.conf` adresa routeru
  (Raspberry Pi se samo ptá routeru, aby mělo internet i když Hlídač stojí).

### 8. Zkouška na telefonu

- [ ] Na telefonu nastavte DNS ručně na IP Raspberry Pi
      ([Varianta A](../README.md#varianta-a-test-na-jednom-zařízení-doporučený-začátek)).
- [ ] Otevřete pár stránek a v Hlídači zkontrolujte, že u telefonu přibývají dotazy.
- [ ] Na telefonu vraťte DNS na automatické.

### 9. Přepnout celou síť

- [ ] Když vás router nepustí do správy, v Hlídači na stránce **Signál a odezva** klikněte na
      *Pustit mě do routeru (5 min)* – router pustí jen jedno přihlášení a Hlídač se k němu jinak přihlašuje
      každou minutu.
- [ ] V routeru: LAN Settings → DHCP → **Primary DNS = IP Raspberry Pi**, Secondary DNS nechte prázdné
      (Raspberry Pi běží pořád, Hlídač tak uvidí všechny dotazy) → Save.
- [ ] Zařízení odpojte a znovu připojte k Wi-Fi (nebo restartujte), ať si nový DNS vezmou.
- [ ] Na notebooku ukončete Hlídač a vypněte jeho spouštění po přihlášení (při přechodu 10. 12. 2026 přes ikonu
      u hodin; od verze 1.10.0 Hlídač na Windows nepodporuje). Vypněte také `lte_monitor.py`, pokud ještě běží.
- [ ] Do 10 minut se na hlavní stránce objeví zařízení z celé sítě a zelená tečka „DNS běží“.

### 10. Hlídání zvenku a přístup z mobilu mimo domov

- [ ] **healthchecks.io – povinné** (Nastavení → Upozornění do mobilu → Hlídání Hlídače zvenku): napíše vám
      e-mailem nebo do mobilu, když Raspberry Pi přestane hlásit. Na healthchecks.io nastavte **Period 5 minut,
      Grace 10–15 minut**. Volbu **Hlídač neběžel** nechte zapnutou. Upozornění přijde i při výpadku LTE
      celého domu – to je v pořádku.
- [ ] Volitelně **Tailscale** pro přístup z mobilu mimo domov: postup v
      [README](../README.md#přístup-z-mobilu-mimo-domov-tailscale-volitelné). Příkazy se zadávají přes SSH.

### 11. SSH jen klíčem (bezpečnost)

Heslo k SSH se dá uhodnout nebo odchytit, klíč ne. Postup je bezpečný, když dodržíte pořadí: heslo se
vypne až poté, co klíč prokazatelně funguje.

- [ ] Na notebooku v PowerShellu vytvořte klíč (Enter na všechny otázky, nebo zadejte heslo ke klíči):
  ```
  ssh-keygen -t ed25519
  ```
- [ ] Nahrajte ho na Raspberry Pi (naposledy se zeptá na heslo k Raspberry Pi):
  ```
  type $env:USERPROFILE\.ssh\id_ed25519.pub | ssh pi@192.168.1.101 "mkdir -p ~/.ssh && chmod 700 ~/.ssh && cat >> ~/.ssh/authorized_keys && chmod 600 ~/.ssh/authorized_keys"
  ```
- [ ] Zkouška: `ssh pi@192.168.1.101` musí pustit **bez hesla k Raspberry Pi** (nanejvýš s heslem ke klíči).
  Když se ptá na heslo k Raspberry Pi, dál nepokračujte a pošlete výpis.
- [ ] V tomto přihlášení vypněte přihlašování heslem:
  ```
  echo 'PasswordAuthentication no' | sudo tee /etc/ssh/sshd_config.d/01-jen-klic.conf
  sudo sshd -t && sudo sshd -T | grep -i passwordauthentication
  ```
  Musí vypsat `passwordauthentication no` (soubor `01-…` má přednost před `50-cloud-init.conf`, kam Imager
  zapisuje přihlášení heslem). Teprve pak `sudo systemctl reload ssh`.
- [ ] **Okno nezavírejte.** Otevřete druhý PowerShell a zkuste `ssh pi@192.168.1.101` znovu – musí pustit.
  Pak ověřte, že heslo už neprojde: `ssh -o PubkeyAuthentication=no pi@192.168.1.101` musí skončit
  *Permission denied (publickey)*. Když obojí sedí, hotovo. Když ne, v prvním okně vraťte zpět: `sudo rm /etc/ssh/sshd_config.d/01-jen-klic.conf && sudo systemctl reload ssh`.
- Klíč je jen v notebooku (`C:\Users\<jméno>\.ssh\id_ed25519`). Když notebook přijde, k Raspberry Pi se
  přes SSH nedostanete – Hlídač a DNS běží dál, oprava = záložní karta (oddíl G).

---

## C. Meteostanice Ecowitt (WS69 + GW2000 + WH31; až ji budete mít doma)

1. **Bránu GW2000** zapojte do napájení a kabelem do routeru. V aplikaci
   **Ecowitt** v mobilu ji přidejte podle návodu v krabici. V routeru jí zarezervujte IP adresu.
2. **WS69** upevněte na plot ve výšce asi 1,5 m (ne výš), volně, mimo střechu a stromy, natočenou podle návodu
   (šipka na sever). Baterie vložte podle návodu k jednotce. Brána ji najde sama do pár minut.
3. **WH31** (asi 4×): na každém přepínejte jiný kanál (1–4), vložte baterii a rozmístěte. Brána je najde sama.
4. V Hlídači: **Počasí → Vlastní meteostanice Ecowitt → zapnout příjem** (port 8091).
5. V aplikaci Ecowitt (nebo WS View Plus) u brány: **Weather Services → Customized**: Enable,
   protokol **Ecowitt**, Server IP = **IP RPi**, Path `/data/report/`, Port `8091`, Interval `60`.
6. Do minuty se v Hlídači ukáže stanice s tlačítkem **Přijmout**. Po přijetí se WH31 a baterie objeví
   na stránce **Čidla**, kde je pojmenujete podle místa a nastavíte případné hranice.

Hlídač pak bere srážky a vítr přímo od domu místo z Open-Meteo (ta zůstává jako záloha a předpověď), ukazuje trend tlaku a po 2 týdnech
začne opravovat předpověď podle vaší stanice. Všechno se počítá na Raspberry Pi.

---

## D. Televizní signál (až budete mít tuner)

Televizor sílu signálu nikomu nepředává, proto ji měří USB tuner v RPi na stejné anténě (anténa je na půdě). Měření běží jako služba `hlidac-tv`. Hlídač pak
upozorní, když signál slábne nebo multiplex vypadne, a na stránce **Počasí** ukáže, jestli vadí sníh,
námraza nebo déšť.

1. Anténní kabel ze zdi zapojte do **rozbočovače**, z něj jeden kabel do televize a druhý do **tuneru**.
   Tuner zapojte do USB Raspberry Pi. Televize se musí dál naladit stejně jako dřív.
2. Přes SSH (krok 3) v Raspberry Pi:
   ```
   cd hlidac-main
   sudo bash scripts/linux/tv-install.sh
   ```
   Skript doinstaluje program pro tuner, založí měření každých 15 minut a asi za 2 minuty najde
   multiplexy, které u vás jdou chytit (vypíše třeba „K21 … naladěno“).
3. V Hlídači zapněte **Čidla → Příjem dat z čidel** (pokud ještě není) a u čidel `tv-k21`, `tv-k…`
   klikněte **Přijmout**. Pojmenujte je třeba podle multiplexu (MUX 21 – ČT).
4. U každého nastavte upozornění, např. `lock 1` (multiplex se nenaladil) a `cn_db 15` (odstup signálu
   od šumu pod 15 dB = obraz brzy začne kostičkovat). Přesnou hranici upravíte po týdnu podle naměřených hodnot.

5. **Pošlete hlavnímu architektovi jeden surový výpis tuneru**, ať ověří, že Hlídač hodnoty čte správně (každý tuner je
   vypisuje trochu jinak):
   ```
   sudo -u hlidac-tv /opt/hlidac/venv/bin/python -I -m hlidac.tv vypis --kanaly 21
   ```
   (místo 21 jeden z nalezených kanálů).
6. **Napájení:** tuner bere z USB stovky mA a na Raspberry Pi 3B+ je na stejné sběrnici i síťová karta.
   Se slabým zdrojem může vypadnout síť a s ní DNS celé domácnosti. Používejte oficiální zdroj 5 V / 2,5 A;
   když skript na konci hlásí podpětí, zapojte tuner přes napájený USB hub.

Televizní čidla přijímá Hlídač jen z Raspberry Pi samotného (cizí zařízení v síti je nepodvrhne).
Znovu najít multiplexy (po přeladění vysílačů): `sudo bash scripts/linux/tv-install.sh --scan`.
Odebrat: `sudo bash scripts/linux/tv-install.sh --remove`.

---

## E. Včelí váha (až dorazí díly)

Podrobnosti k nahrání firmwaru a zapojení: [firmware/vceli-vaha](../firmware/vceli-vaha/README.md),
návrh a podložka: [VCELI_VAHA.md](VCELI_VAHA.md). Deska uzlu i přijímače je **Heltec WiFi LoRa 32 V4.3** (2 kusy objednané 12. 12. 2026);
XIAO ESP32S3 + Wio-SX1262 byl původní návrh. Tenzometry zatím nejsou objednané, celý postup je tedy plán.

1. **Firmware:** na GitHubu Actions → **firmware** → poslední zelený běh → Artifacts →
   `vceli-vaha-firmware`. Na notebooku v Chrome nebo Edge otevřete https://espressif.github.io/esptool-js/
   a nahrajte do jedné desky `vceli-vaha-heltec-prijimac.bin`, do druhé `vceli-vaha-heltec-uzel.bin` (každý soubor od adresy 0x0; soubory bez `heltec` v názvu jsou pro původní desky XIAO).
   **Antény nasaďte dřív, než desky zapnete.**
2. **Hlídač:** **Čidla → Příjem dat z čidel** zapnout (port 8092).
3. **Přijímač:** zapojte ho USB kabelem do Raspberry Pi. Vytvoří Wi-Fi `VceliVaha-prijimac`
   (heslo `vcelivaha`). Připojte se z mobilu, otevřete http://192.168.4.1 a zadejte domácí Wi-Fi,
   adresu Hlídače `<IP Raspberry Pi>:8092` a **klíč** (náhodný řetězec aspoň 16 znaků, nikam ho nepište).
   V Hlídači na stránce Čidla přijměte čidlo `vaha-prijimac`.
4. **Uzel:** zapojte podle firmwaru (tenzometr YZC-1B → HX711 u úlu → kabel k uzlu, napájení: jeden článek Li-ion 18650 do konektoru baterie na desce, viz část A; 3× AA do pinu 5V patří jen k původnímu XIAO).
   Při prvním zapnutí vytvoří Wi-Fi `VceliVaha-uzel`: zadejte **stejný klíč** a počet úlů.
5. **Dosah:** prvních 10 minut posílá uzel zprávu každých 30 s. Postavte ho u úlů a v Hlídači sledujte,
   že přicházejí data od `ul-1`, `ul-2` a jaký je signál (`rssi`).
6. **Kalibrace** (Čidla → u úlu → Kalibrace váhy): na prázdné podložce **Tára**, pak položte známé závaží
   (třeba 10 kg), počkejte na další měření a zadejte jeho hmotnost.
7. **Upozornění na roj:** u úlu nastavte náhlou změnu, např. `weight_kg - - 1.5`. Při prohlídce nebo
   vytáčení zapněte režim údržby, ať nechodí planá upozornění.

---

## F. Zálohy

Hlídač si každý den sám udělá zálohu, jenže na stejné SD kartě. Když karta odejde, zálohy s ní.

- [ ] **Jednou týdně** si zálohu stáhněte do notebooku: Nastavení → Zálohy databáze → u nejnovější zálohy
      heslo → **Stáhnout**. Soubor je zašifrovaný tímto heslem – zapamatujte si ho, bez něj zálohu neobnovíte.
      Šifrovanou zálohu (.sifr) můžete mít i mimo domov – chrání ji jen síla hesla do Hlídače. Nešifrovanou
      (.db.gz) nikomu neposílejte a neukládejte do cloudu. Starší stažené zálohy `.db.gz` (před verzí 1.9.0) šifrované nejsou –
      smažte je. Stahujte z notebooku na kabelu nebo přes Tailscale (na Wi-Fi jde heslo po síti nešifrovaně).
- Až bude herní PC sestavené, doplní se automatické kopírování záloh na něj, kdykoli bude zapnuté (zatím neexistuje).

**Když karta odejde:** nová karta, kroky 1–5 a v kroku 6 obnovíte poslední staženou zálohu.

---

## Aktualizace

- **Tlačítkem (běžně):** Nastavení → Aktualizace → *Zkontrolovat teď* → *Aktualizovat teď*. Nová verze se
  nejdřív zkusí naprázdno, pak se přepne (DNS vypadne na pár sekund); když nefunguje, Hlídač se vrátí sám.
  Číslo verze a co je nového: klik na číslo verze nahoře. Novou verzi Hlídač ohlásí sám (jednou denně).
- **Ručně ZIPem (když tlačítko nejde):** krok 4, jen na Raspberry Pi místo `rm` použijte
  `sudo rm -rf hlidac-main` (rozbalená složka z verzí před 1.0.0 obsahuje soubory roota).

## G. Když Raspberry Pi selže

Hlídač je jediný DNS server domácnosti. Co se postará samo a co připravit předem:

- **Samo:** zaseknutý Hlídač restartuje systemd (do 2–7 minut), zamrzlé Raspberry Pi restartuje hardwarový
  hlídací pes (do 15 s, pak asi 2 minuty start). Při nedostatku paměti ustoupí aktualizace, ne DNS.
- [ ] **Vytištěný nouzový postup u routeru:** adresa `http://tplinkmodem.net` → Advanced → Network → LAN Settings
      → Primary DNS `0.0.0.0` → Save, zařízení znovu připojit. **Heslo k routeru na papír nepište.**
- [ ] **Záložní SD karta v šuplíku:** podle kroků 1–5 nahrajte druhou kartu se systémem a nainstalovaným Hlídačem
      (dočasné heslo z kroku 5). Když karta odejde: vyměnit kartu, zapnout a v kroku 6 obnovit poslední staženou
      zálohu. Stejné Raspberry Pi má stejnou MAC adresu i rezervovanou IP, v routeru se nic nemění.
      **Pozor na verzi:** Hlídač na záložní kartě starší než 1.9.0 šifrovanou zálohu (`.db.gz.sifr`) neobnoví –
      nejdřív ho na kartě aktualizujte tlačítkem, nebo zálohu stáhněte se zaškrtnutým „bez šifrování“
      (a po obnově ji smažte).


### Klon karty před aktualizací systému

Hlídač jednou denně v noci zjistí, kolik aktualizací systému čeká (stránka **Stav systému → Aktualizace
systému**, bezpečnostní a restart po novém jádru i do mobilu). Sám nic neinstaluje ani nerestartuje.
Aktualizace systému nemá návrat zpět – jediná pojistka je kopie celé karty. Před větší aktualizací
(hlavně když se mění jádro, firmware nebo bootloader) proto:

- [ ] **Kopie karty (spolehlivá cesta, asi 30–40 minut bez internetu doma):**
  1. V routeru dočasně Primary DNS `0.0.0.0` (nouzový postup výše), aby doma šel internet.
  2. `sudo poweroff`, kartu z Raspberry Pi do čtečky v notebooku.
  3. Win32 Disk Imager → *Read* → uložit obraz `hlidac-RRRR-MM-DD.img` na notebook.
  4. Záložní kartu do čtečky → *Write* stejného obrazu. Původní kartu zpět do Raspberry Pi a zapnout.
  5. V routeru Primary DNS zpět na IP Raspberry Pi.
- [ ] **Aktualizace přes SSH:** `sudo apt update && sudo apt full-upgrade`, když se aktualizovalo jádro,
      `sudo reboot` (asi 2 minuty bez internetu doma – nedělejte to na dálku).
- **Když po aktualizaci nenaběhne:** vyměňte kartu za záložní – je na ní systém i Hlídač přesně ze dne
  kopie. Data od té doby doplníte obnovou poslední stažené zálohy (krok 6).
- Kopie za běhu bez vypínání (`rpi-clone` do karty ve čtečce v USB Raspberry Pi) jde taky, ale na
  Raspberry Pi OS 13 ji nejdřív ověřte – do té doby platí postup výše.
- **Další hlavní verzi Raspberry Pi OS** neinstalujte na místě (Raspberry Pi to nepodporuje a rozbilo by to
  prostředí Pythonu Hlídače): čistá instalace na záložní kartu podle kroků 1–5, obnova zálohy, výměna karet.

---

## Když se to nepovede

- **Nejde internet:** v routeru Primary DNS `0.0.0.0` a zařízení znovu připojit
  ([Nouzový postup](../README.md#nouzový-postup)).
- **Zpět na notebook** (jen historie přechodu 10. 12. 2026; od verze 1.10.0 Hlídač na Windows nepodporuje, záloha
  je záložní SD karta – oddíl G): tehdy šlo na notebooku spustit Hlídač, zapnout měření připojení a v routeru
  nastavit Primary DNS na IP notebooku. Na Raspberry Pi: `sudo systemctl stop hlidac`.
- **Raspberry Pi se samo restartuje:** `vcgencmd get_throttled` – jiná hodnota než `throttled=0x0` znamená slabý
  zdroj (podpětí). Použijte oficiální 5 V / 2,5 A. Hlídač napájení ukazuje na stránce **Stav systému**
  (na Raspberry Pi OS 13 z čidla `rpi_volt`, od verze 1.0.1).
- **Něco nefunguje a nevíte proč:** pošlete výpis z Raspberry Pi: `journalctl -u hlidac -n 200`.
