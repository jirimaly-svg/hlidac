# Zahrada a včelín

Stav: **verze 1.41.0**. Postup podle posudku poradce, potvrzený uživatelem 22. 12. 2026.
Návod pro uživatele: [příručka](PRIRUCKA.md#zahrada-a-včelín).

## Co modul dělá
- **Včely:** jen víkend, duben–září, hodiny 9–18. Okno = aspoň 2 hodiny po sobě s teplotou od 15 °C, větrem do 18 km/h
  (5 m/s), nárazy do 36 km/h, bez srážek, bez bouřky (kód 95/96/99) a s pravděpodobností srážek do 30 %.
  Okno dál než 48 h je jen orientační.
- **Plodiny:** jen v sezóně plodiny. Den D se doporučí, když teplota půdy je nad prahem a všechny úplné noci od D do konce
  předpovědi (aspoň dvě) jsou nad prahem. Noc dne D = místní hodiny 0–6 dne D+1 (noc PO výsadbě); úplná noc má aspoň 5 hodin.
  Předpověď má 3 dny, doporučení tedy vychází jen na dnes nebo zítra.
- **Teplota půdy:** čidlo `soil_temp_c` (schválené, poslední měření nejvýš 3 h staré, aspoň 6 měření za 24 h, průměr za 24 h)
  má přednost. Jinak průměr předpovědi Open-Meteo v 6 cm za příštích 48 h (aspoň 36 hodin). Jinak se výsev nedoporučí.
- **Připomínky:** řez jabloní (1.–3. měsíc), řez révy (2.–3.), výsadba česneku (9.–11.).
- **Deník:** tabulka `garden_log`, jen přidávání; formulář a posledních 20 záznamů na stránce Počasí.
- **Upozornění:** `garden_enabled` (přepínač v panelu, výchozí vypnuto). Nejvýš jednou denně od 8 h, mimo noční klid,
  jen s nastaveným kanálem. Jen novinky (stav v `settings.garden_state`): změněné okno pro včely, přechod plodiny na „lze“
  (nejvýš jednou za 7 dní), připomínka jednou za sezónu a rok. Bez čerstvé předpovědi (zapnuté počasí, staženo do 6 h)
  jen připomínky.

## Prahy plodin (návrh poradce, potvrdil uživatel)

Výchozí kalendář je v `hlidac/data/garden.toml` (součást programu, aktualizace ho přepíše). Sezónu a prahy si upravíš
na stránce **Počasí → Zahrada a včelín → Upravit prahy plodin**; uloží se jen rozdíl proti výchozím (klíč
`garden_crops` v nastavení, je v záloze databáze), tlačítko **Výchozí** ho zruší. Prahy pro včely se zatím měnit nedají.

Výchozí hodnoty:

| Plodina | Úkon | Od–do | Půda od | Noc od |
|---|---|---|---|---|
| cibule (sazečka) | výsadba | 15. 3.–30. 4. | 5 °C | −2 °C |
| bylinky otužilé | výsev | 1. 4.–31. 5. | 5 °C | 0 °C |
| brambory | sázení | 10. 4.–31. 5. | 8 °C | 2 °C |
| řepa | výsev | 15. 4.–15. 6. | 8 °C | 3 °C |
| rajčata | výsadba ven | 16. 5.–15. 6. | 12 °C | 10 °C |
| papriky | výsadba ven | 16. 5.–15. 6. | 13 °C | 10 °C |
| bazalka | výsadba | 16. 5.–30. 6. | 12 °C | 10 °C |
| okurky | výsev nebo výsadba ven | 16. 5.–30. 6. | 15 °C | 12 °C |

Česnek jen jako podzimní připomínka. Vlhkost půdy se zatím jen zobrazuje.

## Data a databáze
- Předpověď stahuje navíc `soil_temperature_6cm` a `soil_moisture_3_to_9cm` (na konec n-tice; archiv předpovědí beze změny).
- `weather_forecast` má nové sloupce `soil_temp_c`, `soil_moisture` (MIGRATIONS 14), nová tabulka `garden_log`.
  Návrat na 1.38.0 se stejnou DB funguje.

## Rozhodnutí uživatele (22. 12. 2026)
- Úly: cca 3, po zimě se uvidí.
- Plodiny: rajčata, papriky, okurky, cesnek, cibule, řepa, brambory, bylinky. Zimní práce: řez jabloní a vinné révy.
- Teplota půdy z dalšího čidla, do té doby z předpovědi. Název veličiny čidla `soil_temp_c` (stejně ve firmwaru čidla).

## Na další verzi
Úprava a mazání záznamů deníku, vazba deníku na počasí dne, úprava prahů pro včely, oprava předpovědi půdy podle čidla,
vazba na včelí váhu, `bees.py`.

## Ověření
`pytest -q` (tests/test_garden.py). Na skutečném včelíně, zahradě a čidle zatím neověřeno.
