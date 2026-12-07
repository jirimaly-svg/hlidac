# Přechod Hlídače z notebooku na Linux Mint PC

Postup krok za krokem pro den, kdy bude nové PC složené a bude na něm Linux Mint. Počítej zhruba s 1–2 hodinami.
Podrobnosti k jednotlivým krokům jsou v [README](../README.md), tady je jen pořadí a co zkontrolovat.

Výchozí stav: Hlídač běží na notebooku s Windows. Cíl: Hlídač běží jako služba na Mint PC a je DNS
celé sítě. **Secondary DNS v routeru = router**, protože PC je zároveň herní a občas se vypíná.

Internet se dá kdykoli vrátit do stavu bez Hlídače: v routeru **Primary DNS `0.0.0.0`**
([Nouzový postup](../README.md#nouzový-postup)).

## 0. Teď, než dorazí díly

- [ ] Hlídač na notebooku nech běžet. Všechno, co nasbírá, se přenese.
- [ ] Ověř, že znáš heslo do Hlídače na notebooku. Po přenosu se přihlásíš právě jím.
- [ ] Měj po ruce heslo k routeru (http://tplinkmodem.net). Přenese se sice v záloze, ale router k němu budeš potřebovat.

## 1. Příprava PC

- [ ] Nainstaluj Linux Mint 22.x a v *Správci aktualizací* nainstaluj všechny aktualizace.
- [ ] Pokud to jde, připoj PC k routeru **kabelem**. DNS celé sítě po Wi-Fi funguje, ale kabel je spolehlivější.
- [ ] *Nastavení systému → Řízení napájení* → uspávání při napájení ze sítě **Nikdy**. Vypínat PC můžeš,
      jen nesmí usnout, když běží.
- [ ] V routeru PC **zarezervuj pevnou IP** (Advanced → Network → LAN Settings → Address Reservation).
      Pak PC odpoj a znovu připoj k síti, aby tu adresu dostalo.
- [ ] Nech PC aspoň **10 minut zapnuté v síti, zatímco ještě běží Hlídač na notebooku**. Notebook tak PC
      uvidí a po přenosu Hlídač pozná, že běží na jiném počítači (záznam „Tento počítač“ se přesune na PC
      a notebook zůstane jako „Předchozí počítač s Hlídačem“ se svou historií).

## 2. Instalace Hlídače na PC

- [ ] Podle [README – Instalace na Linuxu](../README.md#instalace-na-linuxu-mint), kroky 2–4:
      ZIP z GitHubu → `sudo bash scripts/linux/install.sh`.
- [ ] Opiš si z konce výpisu **IP adresu PC** a adresu webu.
- [ ] Na PC otevři `http://localhost:8080` a nastav heslo. Je jen dočasné, obnova zálohy ho nahradí
      heslem z notebooku.

## 3. Přenos dat z notebooku

- [ ] Na notebooku: **Nastavení → Zálohy databáze → Zálohovat teď**, pak u nejnovější zálohy zadej heslo
      do Hlídače a **Stáhnout**. Soubor `.db.gz` přenes na PC flashkou. Obsahuje heslo k routeru a tokeny,
      proto ho neposílej e-mailem ani přes cloud.
- [ ] Na PC: **Nastavení → Zálohy databáze → Obnova ze zálohy**: vyber soubor, zadej dočasné heslo z kroku 2
      a **Obnovit ze zálohy**. Hlídač se sám restartuje. Pak se přihlas **heslem z notebooku**.
- [ ] Na notebooku hned vypni **měření připojení** (stránka Připojení). Jinak se k routeru přihlašují
      oba počítače a SMS a upozornění chodí dvakrát. Hlídač na notebooku zatím nech běžet, dokud
      v kroku 5 nepřepneš DNS v routeru.
- [ ] Na PC zkontroluj:
  - [ ] **Zařízení**: „Tento počítač (Hlídač)“ je nové PC, notebook je „Předchozí počítač s Hlídačem“.
  - [ ] **Připojení**: měření je zapnuté a do pár minut přibude nové měření (heslo k routeru se přeneslo).
  - [ ] **Nastavení → Seznamy**: klikni na *Aktualizovat všechny zapnuté*.
  - [ ] **Nastavení → Aktualizace**: token GitHubu je uložený (přenesl se). *Zkontrolovat teď* nesmí hlásit chybu.
  - [ ] **Nastavení → Upozornění do mobilu**: *Poslat zkušební upozornění*. Zpráva musí přijít.
  - [ ] Tamtéž zvaž vypnutí volby **Hlídač neběžel (pád, vypnuté PC)**. Na herním PC by přišla po každém vypnutí.

## 4. Zkouška na jednom zařízení

- [ ] Na telefonu nastav DNS ručně na IP adresu PC ([Varianta A](../README.md#varianta-a-test-na-jednom-zařízení-doporučený-začátek)).
- [ ] Na telefonu otevři pár stránek a v Hlídači na PC zkontroluj, že u telefonu přibývají dotazy.
- [ ] Na telefonu vrať DNS na automatické.

## 5. Přepnutí celé sítě

- [ ] V routeru: LAN Settings → DHCP → **Primary DNS = IP adresa PC**, **Secondary DNS = `192.168.1.1`** → Save.
- [ ] Zařízení odpoj a znovu připoj k Wi-Fi (nebo je restartuj), ať si nový DNS vezmou.
- [ ] Na notebooku v ikoně Hlídače u hodin vypni **Spouštět po přihlášení** a dej **Ukončit Hlídač**.
      Vypni také `lte_monitor.py`, pokud ještě běží.
- [ ] Do 10 minut se na hlavní stránce Hlídače na PC objeví zařízení z celé sítě a zelená tečka „DNS běží“.

## 6. První týden

- [ ] Hlídač nech jen sbírat data. Denně mrkni na hlavní stránku a do Telegramu.
- [ ] Zapisuj si **zbytečná upozornění** (co přišlo a proč to nebylo potřeba). Po týdnu je podle nich vyladíme.
- [ ] Když něco nejde, pošli výpis `journalctl -u hlidac -n 200`.
- Očekávané, ne chyba: **když je PC vypnuté**, Hlídač nic nevidí a měření LTE má mezeru. Internet díky
  Secondary DNS jede dál. Kontrolu přes healthchecks.io zatím nezapínej, hlásila by každé vypnutí PC.
  Má smysl až na malém stále zapnutém boxu.

## Když se to nepovede

- **Nejde internet:** v routeru Primary DNS `0.0.0.0` a zařízení znovu připojit ([Nouzový postup](../README.md#nouzový-postup)).
- **Zpět na notebook:** na notebooku spusť Hlídač (data až do zálohy tam jsou) a v routeru nastav Primary DNS
  na IP notebooku. Na PC `sudo systemctl stop hlidac`.
