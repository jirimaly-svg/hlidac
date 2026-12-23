# Hlídač: pravidla pro Claude

Lokální monitor domácí sítě pro jednoho uživatele (Python, FastAPI, SQLite). Popis v `README.md`,
architektura a plán fází v `docs/ARCHITEKTURA.md`.

## Pravidla
- Vývoj jen ve větvi `main` (a větvích z ní). Větev `rust` je archiv – nečíst, neměnit, nehledat v ní.
- PR se slučuje **až když uživatel napíše „slouč“**. Ne dřív, ani když testy projdou.
- Uživatel nemá lokální vývojové prostředí: změny jdou přes PR, ověřují je testy v GitHub Actions (`.github/workflows/tests.yml`, `pytest -q`).
- Repozitář je od 13. 12. 2026 **veřejný** (rozhodl uživatel, aby testy na GitHub Actions byly zdarma). Tím spíš: tokeny, hesla a klíče (GitHub token pro aktualizace, Telegram, heslo k routeru, heslo do GUI) nikdy do gitu, do logů ani do odpovědí.
- Hlídač běží jako DNS server celé domácnosti – chyba v DNS cestě (`dns_sensor.py`, přeposílání, blokování) = nefunkční internet doma. Chování musí při chybě vždy padat do „přeposlat beze změny“.
- **Verze:** PR, který mění chování (ne jen dokumentaci nebo testy), zvedne `__version__` v `hlidac/__init__.py`
  (MINOR = nová funkce, PATCH = oprava) a doplní sekci do `hlidac/data/CHANGELOG.md` – česky, pro uživatele.
  Číslo je jen informativní: aktualizace se řídí commitem na větvi `stabilni`, ne číslem verze.
- **Databáze:** migrace jen přidávají (pravidlo u `MIGRATIONS` v `db.py`) – návrat na předchozí verzi musí
  fungovat se stejnou DB. Nevratná změna dat ani ruční krok uživatele při aktualizaci nejsou povolené.
- **Šetřit kredity (rozhodl uživatel 22. 12. 2026):** drobné opravy nesloučovat každou zvlášť. Sbírat je do jedné
  větve a jednoho PR a sloučit najednou, až je jich víc nebo když uživatel napíše „slouč“. Samostatný PR jen
  pro opravu, která doma něco rozbíjí (internet, DNS, ztráta dat). Agenty a poradce volat jen tam, kde to
  pravidla výslovně vyžadují, nebo když o to uživatel požádá.
- Systém tvoří jen Hlídač (Raspberry Pi) a herní PC s Hubem, který data čte, vyhodnocuje a navrhuje změny.
  Home Assistant ne. Rozhoduje uživatel.
- Před dokončením úlohy: `pytest -q` (v cloudové relaci spustit, když to jde) a nový test ke každé opravě nebo funkci v `tests/`.

## Hlavní architekt a tým
Platí pro Hlídač i AI-Agent-Hub (Hub se do Hlídače sloučí, jeho pravidla na tenhle tým odkazují).

**Hlavní architekt = hlavní relace.** Drží celek obou projektů: `docs/ARCHITEKTURA.md`, plán fází,
technická rozhodnutí v rámci zadání. Rozdělí úlohu, přidělí ji specialistovi, zkontroluje jeho výsledek
(diff, testy), sjednotí ho s ostatním a **jako jediný commituje a otevírá PR**. Velkou změnu směru
rozhoduje uživatel. Přehled týmu a otevřených úkolů: [docs/TYM.md](docs/TYM.md).

Specialisté (mění jen soubory své oblasti, nic necommitují):
- **`meteo` (Sonnet)** – zprovoznění meteostanice Ecowitt (WS69, GW2000, WH31), počasí, vliv na LTE/TV, předpověď.
- **`lora` (Sonnet)** – LoRa spoj a firmware včelí váhy (Heltec V4.3), rádio, spotřeba, předání do příjmu čidel.
- **`zapojeni` (Opus)** – návrh zapojení a montáže hardwaru, schémata, kusovníky, montážní postupy.
- **`dokumentace` (Sonnet)** – kontrola a sjednocení dokumentace Hlídače i Hubu podle kódu a rozhodnutí.
- **`zahrada` (Sonnet)** – pravidla pro výsevy a výsadby podle nočních minim z předpovědi (`garden.py`, kalendář plodin).
- **`vcely` (Sonnet)** – pravidla pro prohlídky úlů jen o víkendu a deník prohlídek (`bees.py`, až vznikne).
- **`upozorneni` (Sonnet)** – text a plán denního souhrnu pro zahradu a včelín (`garden_notify.py`).

Pravidla týmu:
- Jedna oblast = jeden specialista. Sdílené soubory (`sensors.py`, `db.py`, `config.py`, `notify.py`,
  `docs/ARCHITEKTURA.md`) mění jen architekt; specialista navrhne změnu.
- Dva specialisté nikdy neupravují tentýž soubor současně. Paralelně jen v oddělených oblastech.
- Každá změna chování nebo hardwaru končí předáním agentovi `dokumentace` před otevřením PR.
- Specialista nic neprohlašuje za ověřené na hardwaru bez výstupu od uživatele.

## Pomocní agenti
- **`mapovac` (Haiku)** hledá, kde je co. Jen čte.
- **`logy` (Haiku)** čte logy GitHub Actions a výstupy samotného Hlídače (LTE měření, chyby služby, výstup aktualizace). Jen čte.
- **`poradce` (Opus)** posuzuje rizikové změny. Jen čte a radí.

### Mapovač
- Jen jeden, nikdy paralelně – repozitář je malý. Když hlavní relace zvládne najít místo dvěma–třemi hledáními sama, mapovač nevolat.
- Místa, která se budou měnit, si hlavní relace vždy přečte sama.

### Logy
- Kdykoli selžou testy v PR nebo uživatel pošle log / výstup z běžícího Hlídače. Dlouhé logy nečíst v hlavní relaci.

### Poradce
Povinně u změn, které mohou uživatele odříznout od internetu nebo od Hlídače:
- aktualizace jedním klikem (`update.py`, `scripts/linux/update.sh`, instalační skripty),
- DNS cesta a blokování reklam/trackerů (`dns_sensor.py`, `categorize.py`, `lists.py`),
- práce s tokeny a hesly (GitHub token, Telegram, přihlášení k routeru, heslo do GUI, `sms.py`, `routercheck.py`, `lte.py`).

Podle uvážení: návrh fáze 2 (trendy, lokální AI), metodika vyhodnocení LTE signálu, bug, který hlavní relace nevyřeší na dva pokusy. Na běžné úpravy měření, stránek a textů nevolat.

Zadání pro poradce obsahuje: cíl (1–3 věty), dotčené soubory, navržené řešení nebo co už bylo zkoušeno, konkrétní otázku. Hlavní relace doporučení zváží a rozhoduje sama; velkou změnu směru rozhoduje uživatel.
