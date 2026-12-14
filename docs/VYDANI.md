# Vydání a aktualizace na ověřenou verzi

Krátký postup, jak se na Raspberry Pi dostane nová verze Hlídače a jak po aktualizaci poznáš,
že všechno běží. Nic z toho nepotřebuje vývojové prostředí – stačí prohlížeč a případně SSH.

## Jak vzniká ověřená verze

1. Změny se připravují jako PR na GitHubu. Do větve `main` se sloučí, až když napíšeš „slouč“.
2. Po sloučení proběhnou v GitHub Actions všechny kontroly (testy, instalace na Ubuntu, firmware).
3. Když jsou všechny zelené, CI samo posune větev **`stabilni`** na tenhle commit.
   Aktualizace v Hlídači sleduje jen `stabilni` – commit, kterému něco v CI selhalo, nikdy nedostaneš.

Víc PR se proto slučuje do jedné verze a nasadí se najednou: jedna aktualizace, jedna kontrola.
Číslo verze a seznam změn najdeš v Hlídači pod odkazem **co je nového**.

## Před aktualizací

- **Stáhni zálohu mimo kartu:** Nastavení → Zálohy databáze → *Zálohovat teď*, pak u nejnovější zálohy
  zadej heslo do Hlídače a *Stáhnout*. Soubor ulož do počítače nebo na flashku (ne na Raspberry Pi).
  Od verze 1.9.0 je stažená záloha šifrovaná heslem do Hlídače – to si zapamatuj. Ve starší verzi se
  stáhne nešifrovaná `.db.gz` s heslem k routeru a tokeny – patří jen na tvůj disk.
  Podrobnosti: [příručka – Zálohy databáze](PRIRUCKA.md#zálohy-databáze).
  Pokud už máš nastavenou kopii na flashku, stačí zkontrolovat, že Stav systému ukazuje čerstvou „Kopii do …“.
- Aktualizace sama uloží na kartu ještě zálohu „před aktualizací“; stažená kopie tě chrání, kdyby selhala karta.
- **Raspberry Pi s verzí 1.7.3 (nebo jinou starší než 1.16.0):** jde se rovnou na nejnovější verzi, mezilehlé
  verze (1.8.0 až 1.15.0) se nenainstalují postupně. Databáze se doplní sama, žádný ruční krok nehrozí; vrácením
  na starší verzi o data nepřijdeš. Aktualizace při tom sama připraví i prázdný adresář `/media/hlidac-zaloha`
  pro kopie záloh – flashku do něj připojíš až potom ([Přechod na Raspberry Pi, oddíl F](PRECHOD_NA_RASPBERRY.md#f-zálohy)).

## Aktualizace

Nastavení → Aktualizace → **Aktualizovat teď**. DNS v síti na chvíli vypadne, stránka se po pár desítkách
sekund obnoví sama. Postup a token GitHubu: [příručka – Aktualizace a odinstalace](PRIRUCKA.md#aktualizace-a-odinstalace).

## Kontrola po aktualizaci

**Z prohlížeče:** Nastavení → Aktualizace → **Zkontrolovat po aktualizaci** (stránka `/overit`).

**Z terminálu** (z počítače v domácí síti):

```
ssh pi@192.168.1.101
sudo -u hlidac /opt/hlidac/venv/bin/python -I -m hlidac overit --home /var/lib/hlidac
```

Kontrola jen čte – nic nerestartuje ani nemění. Prověří webové rozhraní, odpověď DNS (dotaz na Hlídač
a přes něj na router, s časem odpovědi), integritu databáze a její verzi, verzi a commit Hlídače, čerstvost
poslední zálohy, volné místo na kartě a službu `hlidac` v systemd. Každý řádek je:

- **OK** – v pořádku,
- **POZOR** – Hlídač běží, ale něco chce pozornost (stará záloha, pomalé DNS, výpadek LTE …),
- **CHYBA** – něco podstatného nefunguje. Příkaz pak skončí s kódem 1 (jinak 0).

Kontrola databáze může na Raspberry Pi trvat i desítky sekund.

## Když je výsledek CHYBA

1. Počkej minutu a spusť kontrolu znovu (služba může ještě startovat).
2. Pořád CHYBA → **vrať předchozí verzi**: Nastavení → Aktualizace → *Vrátit předchozí verzi*,
   nebo v terminálu `sudo hlidac-vratit`. Co přesně dělá a kde je log: [README – Nouzový postup](../README.md#nouzový-postup), bod 3.
   Data zůstanou; řádek „Verze databáze … z novější verze“ je po návratu v pořádku (POZOR, ne CHYBA).
3. Nejde doma internet vůbec → [README – Nouzový postup](../README.md#nouzový-postup), bod 1 (DNS v routeru zpět na `0.0.0.0`).
4. Výstup kontroly a log aktualizace (`/var/lib/hlidac-update/posledni.log`) pošli Claudovi.

## Ručně proklikat

- [ ] Internet doma funguje: na mobilu přes Wi-Fi otevři pár webů.
- [ ] **Stav systému** (`/stav`): nahoře „Vše v pořádku“, nebo jen známé body.
- [ ] **Signál a odezva** (`/connection`): přibývají nová měření LTE (pokud máš měření zapnuté).
- [ ] V horní liště zelená tečka „DNS běží“ a u verze nové číslo.
