# Zahrada a včelín: plán modulu

Stav: **jádro implementováno** ve verzi 1.39.0 (větev `feature/zahrada-vcely`, zatím nepushnuto, bez PR).
Hotovo: `garden.py` (pravidla, deník), `garden_notify.py` (denní upozornění), tabulka `garden_log`, testy.
Zbývá: `bees.py` a agent `vcely` (zatím jen pravidla v `garden.py`), panel na stránce Počasí, přepínač v nastavení,
konfigurace plodin v `garden.toml` (zatím v kódu jako `CROPS`), ověření na skutečných datech.

## Cíl
Hlídač z předpovědi počasí navrhne, kdy jít k včelám a co zasít, a pošle o tom upozornění. Zároveň vede deník
včelaře a zahrádkáře (prohlídky úlů, výsevy, sklizně), aby se dalo zpětně vidět, co se u kterého počasí dělalo.

## Co je v první verzi (MVP)
1. **Předpověď:** použije se stávající `weather.py` (Open-Meteo, poloha obce) a archiv z `forecast.py`. Žádné nové spojení ven.
2. **Pravidla pro včely:** navrhuje jen víkendy (sobota, neděle). Podmínky: teplota nad orientačním prahem, slabý vítr,
   bez srážek v okně prohlídky. Prahy jsou v konfiguraci, ne napevno v kódu, a před použitím se doladí.
3. **Pravidla pro sázení:** kalendář plodin v konfiguraci (např. rajčata až po ledových svatých, podle nočních minim).
   Hlídač upozorní, až předpověď nočních teplot dovolí výsev nebo výsadbu.
4. **Upozornění:** jedno souhrnné denní upozornění přes stávající `notify.py`. Vyhodnocení běží v hodinové údržbě na Raspberry Pi
   (výpočet je zanedbatelný, Pi už počasí stahuje). PC není potřeba.
5. **Deník:** tabulka prohlídek úlů a výsevů/sklizní, s odkazem na počasí v daný den (z archivu). Migrace jen přidávají
   (pravidlo `MIGRATIONS` v `db.py`).
6. **Stránka:** panel na stránce Počasí (dnešní doporučení, příštích 7 dní, deník). Bez JavaScriptu nad rámec stávajících stránek.

## Co v MVP není
- Chov králíků a slepic (zatím jen poznámka do budoucna).
- Vazba na včelí váhu (vstup z `sensors_vaha.py` až ve druhé fázi, např. váha jako důkaz o nektaru).
- Jakákoli změna DNS cesty, aktualizací nebo tokenů. Poradce proto není povinný.

## Dotčené soubory (odhad)
- nový `hlidac/garden.py` (pravidla a výpočet doporučení, čistá funkce nad předpovědí)
- `hlidac/db.py` (nová tabulka deníku, jen přidání)
- `hlidac/maintenance` nebo místo, kde běží hodinová údržba počasí (volání vyhodnocení a upozornění)
- `hlidac/notify.py` (použití stávající funkce, bez změny)
- `hlidac/web/` (panel na stránce Počasí)
- `hlidac/data/garden.toml` nebo podobný config (kalendář plodin, prahy)
- `tests/test_garden.py` (pravidla na syntetických předpovědích; víkendový filtr, prahy, mezní případy)
- `hlidac/__init__.py` a `hlidac/data/CHANGELOG.md` (verze 1.39.0, česky)

## Rizika a ošetření
- **Falešné poplachy z předpovědi:** upozornění jsou doporučení, ne příkaz. Text bude říkat „předpověď“ a jistota se sníží na 48 h.
- **Zdraví včel:** pravidla jsou jen orientační pomůcka; konečné rozhodnutí je na včelaři. Prohlídky se neplánují za deště a chladu.
- **Paměť a výkon na Raspberry Pi 3B+:** výpočet je jednoduchý a běží jednou za hodinu; deník je malá tabulka.
- **Žádná změna dat:** migrace jen přidává, návrat na starou verzi s touž DB musí fungovat.

## Ověření
- `pytest -q` v GitHub Actions (testy pravidel a víkendového filtru, testy migrace, testy výpisu panelu).
- Ruční ověření na Raspberry Pi až po nasazení; do té doby se hardwarové chování nehlásí jako ověřené.

## Rozhodnutí uživatele (22. 12. 2026)
- **Počet úlů:** cca 3. Po zimě se uvidí, jestli přibudou.
- **Plodiny:** rajčata, papriky, okurky, cesnek, cibule, řepa, brambory, bylinky.
- **Zimní práce v zahradě:** řez jabloní a vinné révy. Do modulu přidat jako sezónní připomínky, ne jako výsev.
- Prahy pro včely (výchozí návrh 15 °C, vítr do 5 m/s, bez deště) a počet upozornění (výchozí návrh: jedno denní souhrnné) zatím nepotvrzeny. Do doby potvrzení se používají výchozí návrhy.

## Poznámky k repozitáři
- Agenti: větev obsahuje všech sedm původních agentů a tři nové (`zahrada`, `vcely`, `upozorneni`). Odkazy na ně v `CLAUDE.md`, `docs/TYM.md`
  a v `AI-Agent-Hub` je potřeba v samostatném PR sladit.
