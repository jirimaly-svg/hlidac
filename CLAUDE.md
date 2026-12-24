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
  Tabulka `daily_archive` (denní archiv, `archiv.py`) se nikdy nemaže a archiv se musí zapsat dřív, než údržba
  smaže podrobná data.
- **Šetřit kredity (rozhodl uživatel 22. 12. 2026):** drobné opravy nesloučovat každou zvlášť. Sbírat je do jedné
  větve a jednoho PR a sloučit najednou, až je jich víc nebo když uživatel napíše „slouč“. Samostatný PR jen
  pro opravu, která doma něco rozbíjí (internet, DNS, ztráta dat). Agenty a poradce volat jen tam, kde to
  pravidla výslovně vyžadují (poradce: seznam níže; `dokumentace`: větší změna chování nebo hardwaru), nebo když
  o to uživatel požádá.
- Systém tvoří jen Hlídač (Raspberry Pi) a herní PC s Hubem, který data čte, vyhodnocuje a navrhuje změny.
  Hlídač nesmí na PC ani na Hubu záviset. Rozhoduje uživatel. Další rozhodnutí o směru (např. žádný Home Assistant)
  jsou v `docs/ARCHITEKTURA.md`.
- Upozornění na zahradu a mráz (`garden_notify.py`, `frost.py`) jedou jen když je zapnutá volba `garden_enabled`.
- **Ochrana repozitáře:** na `main` i `stabilni` platí ruleset (žádné mazání, žádný force push, na `main` jen přes PR).
  Proměnná `VLASTNI_RUNNER` musí zůstat nenastavená (repozitář je veřejný, vlastní runner by pouštěl cizí kód).

## Postup změny
1. Větev z aktuálního `main`, drobné opravy sbírat do jedné (viz Šetřit kredity).
2. Změna + nový test v `tests/` ke každé opravě nebo funkci; verze a CHANGELOG, když se mění chování.
3. `pytest -q` v cloudové relaci, když to jde (celá sada trvá asi 10 minut). Šest testů v `tests/test_aktualizace.py`
   v cloudu padá kvůli prostředí a v GitHub CI prochází; ostatní musí projít.
4. PR otevřít (v cloudové relaci nefunguje `gh pr create`, GraphQL je zakázané: `gh api repos/jirimaly-svg/hlidac/pulls -f title=… -f head=… -f base=main -F body=@soubor`).
5. Počkat na zelené CI, nic nesloučit, dokud uživatel nenapíše „slouč“. Slučuje se squashem.
6. Větve po sloučení maže uživatel tlačítkem u PR nebo ručním workflowem „Úklid větví“; hromadné mazání přes API proxy blokuje a nesmí se obcházet.

## Hlídací testy
Kdo přidá stránku, modul, workflow nebo dotaz na hlavní stránku, musí upravit i tyto testy (jinak CI selže):
- `tests/test_rozdeleni_webu.py` – počet cest webu,
- `tests/test_menu_uklid.py` – menu a strop dotazů do databáze na stránku,
- `tests/test_bezpecnost.py` a `tests/test_ci_notebook.py` – každý workflow má `permissions:` a přepínač `VLASTNI_RUNNER`;
  právo zápisu smí mít jen `stabilni.yml` (a ruční výjimky vyjmenované v testu),
- `tests/test_dokumentace.py` – nový modul musí být v tabulce modulů v `docs/ARCHITEKTURA.md`.

## Hlavní architekt a tým
Platí pro Hlídač i AI-Agent-Hub (Hub se do Hlídače sloučí, jeho pravidla na tenhle tým odkazují).

**Hlavní architekt = hlavní relace.** Drží celek obou projektů: `docs/ARCHITEKTURA.md`, plán fází,
technická rozhodnutí v rámci zadání. Rozdělí úlohu, přidělí ji specialistovi, zkontroluje jeho výsledek
(diff, testy), sjednotí ho s ostatním a **jako jediný commituje a otevírá PR**. Velkou změnu směru
rozhoduje uživatel. Přehled týmu a otevřených úkolů: [docs/TYM.md](docs/TYM.md).

Specialisté (`meteo`, `lora`, `zapojeni`, `dokumentace`, `zahrada`, `vcely`, `upozorneni`) jsou popsaní jen
v `docs/TYM.md` (oblast, model, soubory, otevřené úkoly) a v `.claude/agents/`; seznam se tady nekopíruje,
aby se s nimi nerozcházel.

Pravidla týmu:
- Specialista mění jen soubory své oblasti a nic necommituje. Jedna oblast = jeden specialista. Sdílené soubory (`sensors.py`, `db.py`, `config.py`, `notify.py`,
  `docs/ARCHITEKTURA.md`) mění jen architekt; specialista navrhne změnu.
- Dva specialisté nikdy neupravují tentýž soubor současně. Paralelně jen v oddělených oblastech.
- Agent `dokumentace` je povinný u větší změny chování a u změny hardwaru před otevřením PR. U drobností
  (texty, vzhled, malé opravy) stačí CHANGELOG a řádek v `docs/ARCHITEKTURA.md`.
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
Povinně u změn, které mohou uživatele odříznout od internetu nebo od Hlídače, nebo ohrozit trvalá data:
- aktualizace jedním klikem (`update.py`, `scripts/linux/update.sh`, instalační skripty),
- DNS cesta a blokování reklam/trackerů (`dns_sensor.py`, `categorize.py`, `lists.py`),
- práce s tokeny a hesly (GitHub token, Telegram, přihlášení k routeru, heslo do GUI, `sms.py`, `routercheck.py`, `lte.py`),
- nová tabulka nebo zásah do údržby a mazání dat (`db.py`, `store.py`, `archiv.py`).

Podle uvážení: návrh fáze 2 (trendy, lokální AI), metodika vyhodnocení LTE signálu, bug, který hlavní relace nevyřeší na dva pokusy. Na běžné úpravy měření, stránek a textů nevolat.

Zadání pro poradce obsahuje: cíl (1–3 věty), dotčené soubory, navržené řešení nebo co už bylo zkoušeno, konkrétní otázku. Hlavní relace doporučení zváží a rozhoduje sama; velkou změnu směru rozhoduje uživatel.
