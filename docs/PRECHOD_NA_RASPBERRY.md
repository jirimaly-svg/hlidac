# Raspberry Pi: instalace od nuly, náhradní karta, obnova, když selže

Hlídač běží celý na **Raspberry Pi 3B+** (RPi; 64bitový Raspberry Pi OS Lite, bez monitoru, přístup přes SSH,
stále zapnuté; IP 192.168.1.101, uživatel `pi`, hostname `Pi`). Tenhle dokument je návod, jak ho
**nainstalovat od nuly** (nová SD karta, výměna RPi), **obnovit data ze stažené zálohy**, připravit **náhradní
kartu** a co dělat, když RPi selže. Herní PC (Linux Mint) je jen nadstavba pro lokální AI a Hub, Hlídač na něm
nezávisí. Hlídač se otevírá v prohlížeči na `http://<IP RPi>:8080`, upozornění chodí do Telegramu.

Internet se dá kdykoli vrátit do stavu bez Hlídače: v routeru **Primary DNS `0.0.0.0`**
([Nouzový postup](../README.md#nouzový-postup)).

---

## A. Co je potřeba

- Raspberry Pi 3B+, oficiální zdroj 5 V / 2,5 A (se slabším se RPi samo restartuje), síťový kabel do routeru
  (kabel, ne Wi-Fi), případně krabička.
- microSD karta 32–64 GB, nejlépe s vysokou odolností (High Endurance): Hlídač zapisuje nepřetržitě a běžná
  karta se časem opotřebí. Na začátek stačí i běžná, zálohy viz část F.
- **SSD přes USB nekupovat:** na 3B+ bere proud z USB portů RPi (dohromady jen asi 1,2 A), což vede k chybám disku.
- Počítač s Windows PowerShellem (SSH klient) a čtečka SD karet (nebo USB flashka, viz krok 1).

---

## B. Instalace od nuly a obnova ze zálohy

Počítejte zhruba se 2 hodinami, většinu času se jen čeká. Všechno se dělá z Windows PowerShellu (SSH).
Stejný postup platí pro první instalaci, výměnu karty i výměnu RPi. Když RPi stojí a doma nejde internet, nejdřív
v routeru dejte Primary DNS `0.0.0.0` (viz výše) a vraťte ho až v kroku 9.

V příkladech je `uzivatel` jméno z kroku 1 (u stávající instalace `pi`) a `hlidac.local` hostname z kroku 1
(u stávající instalace `Pi`); kdyby jméno nefungovalo, použijte IP RPi (192.168.1.101).

### 1. Připravit SD kartu

- [ ] Stáhněte a nainstalujte **Raspberry Pi Imager** z https://www.raspberrypi.com/software/.
- [ ] Vložte SD kartu do počítače (případně přes čtečku) a v Imageru zvolte:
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

### 3. Připojit se přes SSH

- [ ] Na počítači otevřete **PowerShell** (Start → napište „PowerShell“) a zadejte:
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
- [ ] Na počítači na GitHubu (přihlášený) **Code → Download ZIP**. Soubor `hlidac-main.zip` (kolem 650 KB) se
      uloží do Stažených souborů.
- [ ] V **novém** okně PowerShellu ho pošlete do Raspberry Pi:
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

- [ ] V novém okně PowerShellu:
  ```
  ssh -L 8081:localhost:8080 uzivatel@hlidac.local
  ```
  Okno nechte otevřené.
- [ ] Otevřete **anonymní okno** prohlížeče (Ctrl+Shift+N), ať si prohlížeč nepřepisuje přihlášení k jiným
      Hlídačům na adrese `localhost`. Zadejte `http://localhost:8081`.
- [ ] Nastavte heslo do Hlídače (aspoň 8 znaků). Při obnově ze zálohy v dalším kroku ho nahradí heslo ze zálohy.

### 6. Obnovit data ze stažené zálohy

Přeskočte, pokud instalujete Hlídač úplně poprvé a nemáte co obnovovat.

- [ ] V anonymním okně (Hlídač přes tunel): **Systém → Zálohy → Obnova ze zálohy**, vyberte
      staženou zálohu `.db.gz.sifr`, zadejte aktuální heslo do Hlídače, do pole *heslo zálohy* heslo, které
      platilo při stažení zálohy, a **Obnovit ze zálohy**. Hlídač se sám restartuje (na RPi asi minutu).
      Záloha je zašifrovaná heslem do Hlídače (obsahuje heslo k routeru a tokeny); nešifrovanou zálohu
      (.db.gz) nikomu neposílejte. Jak zálohu stáhnout: [Zálohy databáze v příručce](PRIRUCKA.md#zálohy-databáze).
- [ ] Tunel už není potřeba (okno PowerShellu zavřete). Od teď otevírejte Hlídač normálně na
      `http://<IP RPi>:8080` a přihlašujte se **heslem ze zálohy**. Adresu si uložte do záložek.
- [ ] Pozor na dvojí měření: kdyby ještě někde běžela jiná kopie Hlídače s měřením připojení (stránka **Router → Nastavení měření**), vypněte ji, jinak se k routeru přihlašují obě a SMS i upozornění chodí dvakrát.

> **Prohlížeč a hesla:** Edge (i jiné) do formulářů Hlídače rád doplňuje uložené heslo a jméno – do políčka
> *Heslo do Hlídače* i do *chat ID*. Heslo pište ručně a na „Uložit heslo?“ dávejte **Teď ne**.

### 7. Zkontrolovat

- [ ] **Zařízení:** „Tento počítač (Hlídač)“ je Raspberry Pi (po obnově ze zálohy je dřívější počítač
      s Hlídačem vidět jako „Předchozí počítač s Hlídačem“ s celou svou historií).
- [ ] **Připojení** (Internet a router): měření je zapnuté a do pár minut přibude nové měření (po obnově ze zálohy je heslo k routeru zpět).
- [ ] **Počasí:** obec je nastavená a do hodiny přibudou nová data.
- [ ] **Blokování → Seznamy:** klikněte na *Aktualizovat všechny zapnuté*.
- [ ] **Systém → Aktualizace:** token GitHubu je uložený, *Zkontrolovat teď* nehlásí chybu.
      Další verze už půjdou tlačítkem *Aktualizovat teď*, bez ZIPu.
      Když token chybí: https://github.com/settings/personal-access-tokens/new → název
      `Hlídač Raspberry`, Expiration co nejdelší, *Only select repositories* → `hlidac`, *Add permissions* →
      **Contents: Read-only** → *Generate token*, zkopírovat a vložit do Hlídače (nikam jinam ho neposílejte).
- [ ] **Upozornění do mobilu** (menu Ochrana): kanál **Telegram**, token bota (zapomenutý najdete u @BotFather:
      `/mybots` → bot → *API Token*), dole ručně heslo do Hlídače a **Najít chat ID** (Telegram se tím zapne).
      Když chat nenajde, napište botovi `ahoj`, nebo zjistěte chat ID u `@userinfobot` a vepište ho (jen číslice)
      a dejte **Uložit**. Pak *Poslat zkušební upozornění* – zpráva musí přijít.

- [ ] **Kontrola po instalaci:** Systém → Aktualizace → *Zkontrolovat po aktualizaci* (nebo `python -m hlidac overit`) – výklad řádků OK / POZOR / CHYBA je ve [VYDANI.md](VYDANI.md#kontrola-po-aktualizaci).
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

- [ ] Když vás router nepustí do správy, v Hlídači na stránce **Router** klikněte na
      *Pustit mě do routeru (5 min)* – router pustí jen jedno přihlášení a Hlídač se k němu jinak přihlašuje
      každou minutu.
- [ ] V routeru: LAN Settings → DHCP → **Primary DNS = IP Raspberry Pi**, Secondary DNS nechte prázdné
      (Raspberry Pi běží pořád, Hlídač tak uvidí všechny dotazy) → Save.
- [ ] Zařízení odpojte a znovu připojte k Wi-Fi (nebo restartujte), ať si nový DNS vezmou.
- [ ] Do 10 minut se na hlavní stránce objeví zařízení z celé sítě a zelená tečka „DNS běží“.

### 10. Hlídání zvenku a přístup z mobilu mimo domov

- [ ] **healthchecks.io – povinné** (Upozornění do mobilu → Hlídání Hlídače zvenku): napíše vám
      e-mailem nebo do mobilu, když Raspberry Pi přestane hlásit. Na healthchecks.io nastavte **Period 5 minut,
      Grace 10–15 minut**. Volbu **Hlídač neběžel** nechte zapnutou. Upozornění přijde i při výpadku LTE
      celého domu – to je v pořádku.
- [ ] Volitelně **Tailscale** pro přístup z mobilu mimo domov: postup v
      [příručce](PRIRUCKA.md#přístup-z-mobilu-mimo-domov-tailscale-volitelné). Příkazy se zadávají přes SSH.

### 11. SSH jen klíčem (bezpečnost)

Heslo k SSH se dá uhodnout nebo odchytit, klíč ne. Postup je bezpečný, když dodržíte pořadí: heslo se
vypne až poté, co klíč prokazatelně funguje.

- [ ] V PowerShellu na svém počítači vytvořte klíč (Enter na všechny otázky, nebo zadejte heslo ke klíči):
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
- Klíč je jen v počítači, kde jste ho vytvořili (`C:\Users\<jméno>\.ssh\id_ed25519`). Když o ten počítač přijdete,
  k RPi se přes SSH nedostanete – Hlídač a DNS běží dál, oprava = náhradní karta (oddíl G). Proto si klíč
  uložte i na druhý počítač nebo nahrajte i klíč z něj.


---

## C. Meteostanice Ecowitt (WS69 + GW2000 + WH31; až ji budete mít doma)

Nastavení brány GW2000 (síť, aplikace Ecowitt, položka *Customized* s protokolem Ecowitt, server = IP RPi,
port 8091) a první zapojení čidel: [Vlastní meteostanice Ecowitt v příručce](PRIRUCKA.md#vlastní-meteostanice-ecowitt).
Montáž WS69 na plot (výška asi 1,5 m) a rozmístění WH31: [ZAPOJENI.md](ZAPOJENI.md).

**Co nekupovat:** u venkovní jednotky (kdyby někdo přesto zvažoval WS90) **verzi „powered by Shelly“ nekupovat** – vysílá
přes Bluetooth/Zigbee a s bránou Ecowitt nefunguje; potřebná je standardní verze 868 MHz (RF). Platí
**WS69 + GW2000 + WH31**, WS90 je zrušený původní návrh.

---

## D. Televizní signál (až budete mít tuner)

Tuner Hauppauge WinTV-dualHD (DVB-T2) zapojte do USB RPi, anténa (přes rozbočovač 1→2) je na půdě. Na RPi:

```
cd hlidac-main
sudo bash scripts/linux/tv-install.sh
```

Skript doinstaluje program pro tuner, založí službu `hlidac-tv` (měření každých 15 minut) a najde multiplexy,
které u vás jdou chytit. Znovu najít: `--scan`, odebrat: `--remove`. Přijetí čidel `tv-k…`, upozornění
(`lock 1`, `cn_db 15`) a napájení tuneru (oficiální zdroj, při podpětí napájený USB hub):
[Televizní signál v příručce](PRIRUCKA.md#televizní-signál-dvb-t2). Kdyby hodnoty vypadaly divně, pošli Claudovi
výpis tuneru: `sudo -u hlidac-tv /opt/hlidac/venv/bin/python -I -m hlidac.tv vypis --kanaly 21`
(místo 21 nalezený kanál).

---

## E. Včelí váha (až dorazí díly)

Firmware (stažení z GitHub Actions, nahrání z prohlížeče, nastavení přijímače a uzlu, rádio, piny):
[firmware/vceli-vaha](../firmware/vceli-vaha/README.md). Zapojení, kusovník a montáž:
[ZAPOJENI.md](ZAPOJENI.md). Přehled a rozhodnutí: [VCELI_VAHA.md](VCELI_VAHA.md).

Na straně RPi stačí: v Hlídači **Čidla → Příjem dat z čidel** zapnout (port 8092), přijímač zapojit USB kabelem
do RPi (napájí se z něj) a po prvním hlášení v Čidlech přijmout čidlo `vaha-prijimac`. Klíč k podpisu zpráv
vymyslete náhodný (aspoň 16 znaků) a nikam ho nepište.

---

## F. Zálohy

Hlídač si každý den sám udělá zálohu, jenže na stejné SD kartě. Když karta odejde, zálohy s ní.

- [ ] **Jednou týdně** si zálohu stáhněte do počítače (Systém → Zálohy → Stáhnout) a zapamatujte si
      heslo do Hlídače, bez něj zálohu neobnovíte. Podrobně a bezpečnostní pravidla:
      [Zálohy databáze](PRIRUCKA.md#zálohy-databáze). Aktualizace Hlídače tlačítkem i ručně ZIPem:
      [Aktualizace a odinstalace](PRIRUCKA.md#aktualizace-a-odinstalace).
- [ ] Nebo (i navíc) nastavte **kopii na flashku** – postup níže. Ukládá se jen šifrovaná kopie, chybějící flashka
      nic nerozbije. Stránka Stav systému ukazuje, kdy byla záloha naposledy mimo kartu, a po 7 dnech bez ní přijde upozornění.
- [ ] Občas klikněte na **Ověřit poslední zálohu** – zkontroluje, že záloha jde otevřít.
- Celé Raspberry Pi se obnoví **čistou instalací (oddíl B) a obnovou zálohy** – systém není potřeba zálohovat
  jako obraz karty. Obnovu si jednou za čas vyzkoušejte na náhradní kartě, ať víte, že záloha i heslo fungují.

### Flashka pro kopie záloh

> **Neověřeno na hardwaru.** Hlavně není vyzkoušené, jestli je flashka připojená až po startu služby Hlídače
> pro službu zapisovatelná. Po nastavení se podívejte na stránku Stav systému – řádek „Kopie do …“ musí ukázat čas, ne chybu.

Instalace Hlídače připraví prázdný adresář `/media/hlidac-zaloha` a dovolí službě zapisovat jen tam.
Flashku tam připojte natrvalo přes `/etc/fstab` (v SSH na Raspberry Pi):

1. Zasuňte flashku a zjistěte její UUID a souborový systém: `lsblk -f` (řádek flashky, např. `sda1`, sloupce
   `FSTYPE` a `UUID`).
2. `sudo nano /etc/fstab` a na konec přidejte **jeden** řádek (UUID a typ podle `lsblk`):
   - flashka FAT/exFAT (běžná z obchodu):
     `UUID=1234-ABCD  /media/hlidac-zaloha  exfat  nofail,x-systemd.device-timeout=10s,uid=hlidac,gid=hlidac,umask=077  0  0`
     (u FAT32 místo `exfat` napište `vfat`)
   - flashka ext4: `UUID=…  /media/hlidac-zaloha  ext4  nofail,x-systemd.device-timeout=10s  0  2`
     a po připojení jednou `sudo chown hlidac:hlidac /media/hlidac-zaloha && sudo chmod 700 /media/hlidac-zaloha`
3. `sudo systemctl daemon-reload && sudo mount /media/hlidac-zaloha`, pak `sudo systemctl restart hlidac`.
4. V Hlídači: Systém → Zálohy → „Kopírovat zálohy také do adresáře“ = `/media/hlidac-zaloha`,
   heslo do Hlídače → Uložit → Zálohovat teď. Na stránce Stav systému zkontrolujte řádek „Kopie do …“.

> **Pozor: `nofail` je povinné.** Bez něj Raspberry Pi při vytažené nebo vadné flashce **nenaběhne**
> (zůstane v nouzovém režimu) a doma **nepůjde internet**, protože Hlídač je DNS celé sítě.
> Po úpravě fstab vždy restartujte jednou s flashkou a jednou bez ní, dokud jste u Raspberry Pi.

Bez připojené flashky Hlídač do adresáře nic nezapíše (adresář je pak na SD kartě a to Hlídač pozná) a Stav systému ukáže chybu.

### Kopie záloh na PC s Linuxem

> **Neověřeno na hardwaru.** PC ještě Hlídač nezkoušel; po nastavení zkontrolujte na stránce Stav systému řádek
> „Kopie do …“, jednou se zapnutým a jednou s vypnutým PC.

Místo flashky jde do stejného adresáře připojit složku z PC (NFS). Používá se buď flashka, nebo PC, ne obojí.
PC potřebuje v routeru rezervovanou IP.

1. Na PC: `sudo apt install nfs-kernel-server`, pak
   `sudo mkdir -p /srv/hlidac-zaloha && sudo chown 1000:1000 /srv/hlidac-zaloha && sudo chmod 700 /srv/hlidac-zaloha`.
2. Na PC do `/etc/exports` přidat řádek (IP Raspberry Pi) a spustit `sudo exportfs -ra`:
   `/srv/hlidac-zaloha 192.168.1.101(rw,sync,no_subtree_check,all_squash,anonuid=1000,anongid=1000)`
3. Na Raspberry Pi: `sudo apt install nfs-common` a do `/etc/fstab` jeden řádek (IP počítače):
   `IP_PC:/srv/hlidac-zaloha  /media/hlidac-zaloha  nfs  nofail,_netdev,x-systemd.automount,soft,timeo=100,retrans=2  0  0`
4. `sudo systemctl daemon-reload && sudo systemctl restart remote-fs.target hlidac`, pak v Hlídači nastavit kopii
   stejně jako u flashky (bod 4 výše).

`nofail` je i tady povinné. Vypnuté PC nevadí: Stav systému ukáže chybu kopie a Hlídač ji dožene do hodiny po tom,
co bude PC dostupné.

---

## G. Když Raspberry Pi selže

Hlídač je jediný DNS server domácnosti. Co se postará samo a co připravit předem:

- **Samo:** zaseknutý Hlídač restartuje systemd (do 2–7 minut), zamrzlé Raspberry Pi restartuje hardwarový
  hlídací pes (do 15 s, pak asi 2 minuty start). Při nedostatku paměti ustoupí aktualizace, ne DNS.
- [ ] **Vytištěný nouzový postup u routeru:** adresa `http://tplinkmodem.net` → Advanced → Network → LAN Settings
      → Primary DNS `0.0.0.0` → Save, zařízení znovu připojit. **Heslo k routeru na papír nepište.**
- [ ] **Náhradní SD karta v šuplíku** (viz následující oddíl).

### Náhradní SD karta

*Návrh postupu (zatím nevyzkoušený, bez nových skriptů). Máte náhradní SD kartu a USB čtečku.*

1. **Příprava:** na náhradní kartu nahrajte systém a Hlídač podle kroků 1–4 (stejné jméno, uživatel a 64bitový
   systém) a heslo do Hlídače nastavte v kroku 5. Kartu popište datem a verzí Hlídače a uložte.
2. **Udržování:** po větší změně (nová verze systému, nové jádro) kartu připravte znovu, nebo ji dočasně vložte,
   aktualizujte tlačítkem (**Systém → Aktualizace**) a zase uložte. Data se neudržují – ta se po výměně
   obnoví ze zálohy.
3. **Výměna, když karta odejde:** `sudo poweroff` (nebo vypnout zdroj), vyměnit kartu, zapnout. Stejné RPi má
   stejnou MAC adresu i rezervovanou IP, v routeru se nic nemění. Pak krok 6: obnovit poslední staženou zálohu.
4. **Pozor na verzi:** Hlídač na kartě starší než 1.9.0 šifrovanou zálohu (`.db.gz.sifr`) neobnoví – nejdřív
   ho na kartě aktualizujte tlačítkem, nebo zálohu stáhněte se zaškrtnutým „bez šifrování“ (a po obnově ji smažte).
5. **Přesná kopie karty (volitelně, před větší aktualizací systému):** v routeru dočasně Primary DNS `0.0.0.0`,
   na RPi `sudo poweroff`, kartu do čtečky v počítači, Win32 Disk Imager → *Read* do souboru `hlidac-RRRR-MM-DD.img`,
   pak náhradní karta ve čtečce → *Write*. Původní kartu vrátit do RPi, v routeru vrátit Primary DNS na IP RPi.
   Výhoda: na kartě je systém i Hlídač přesně ze dne kopie. Kopii za běhu (`rpi-clone`) na Raspberry Pi OS 13
   nejdřív ověřte, do té doby platí tento postup.

Aktualizace systému (`sudo apt update && sudo apt full-upgrade`, po novém jádru `sudo reboot`, asi 2 minuty bez
internetu doma – nedělejte to na dálku) nemá návrat zpět; jedinou pojistkou je kopie karty podle bodu 5. Hlídač jednou
denně v noci zjistí, kolik aktualizací systému čeká (stránka **Stav systému → Aktualizace systému**), sám nic
neinstaluje. **Další hlavní verzi Raspberry Pi OS** neinstalujte na místě (rozbilo by to prostředí Pythonu
Hlídače): čistá instalace na náhradní kartu podle kroků 1–5, obnova zálohy, výměna karet.

---

## Když se to nepovede

- **Nejde internet:** v routeru Primary DNS `0.0.0.0` a zařízení znovu připojit
  ([Nouzový postup](../README.md#nouzový-postup)).
- **Raspberry Pi se samo restartuje:** `vcgencmd get_throttled` – jiná hodnota než `throttled=0x0` znamená slabý
  zdroj (podpětí). Použijte oficiální 5 V / 2,5 A. Hlídač napájení ukazuje na stránce **Stav systému**
  (na Raspberry Pi OS 13 z čidla `rpi_volt`, od verze 1.0.1).
- **Něco nefunguje a nevíte proč:** pošli Claudovi výpis z RPi: `journalctl -u hlidac -n 200`.
