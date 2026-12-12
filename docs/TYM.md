# Tým: hlavní architekt a specialisté

Společné pro Hlídač a AI-Agent-Hub. Pravidla práce jsou v [CLAUDE.md](../CLAUDE.md#hlavní-architekt-a-tým),
definice agentů v `.claude/agents/`. Tenhle soubor drží přehled rolí a otevřené úkoly.

## Role

| Role | Kdo | Oblast | Smí měnit |
|---|---|---|---|
| **Hlavní architekt** | hlavní relace Claude | celek Hlídače i Hubu, `docs/ARCHITEKTURA.md`, plán fází, rozhodnutí | vše; jako jediný commituje a otevírá PR |
| `meteo` | Sonnet | Ecowitt WS69 + GW2000 + WH31, Open-Meteo, vliv počasí na LTE/TV, předpověď | `ecowitt.py`, `weather*.py`, `forecast.py`, stránka Počasí, testy počasí |
| `lora` | Sonnet | firmware včelí váhy (Heltec V4.3), rádio 868 MHz, spotřeba | `firmware/vceli-vaha/**`, workflow `firmware` |
| `zapojeni` | Opus | zapojení a montáž hardwaru, kusovníky, postupy | `docs/ZAPOJENI.md`, zapojení a díly ve `VCELI_VAHA.md` a README firmwaru |
| `dokumentace` | Sonnet | soulad dokumentace s kódem a rozhodnutími v obou repozitářích | jen `*.md` |
| `poradce` | Opus | rizikové změny (DNS, aktualizace, tajemství) | nic, jen radí |
| `mapovac`, `logy` | Haiku | hledání v kódu, čtení logů | nic |

Rozhoduje uživatel: velká změna směru, nákup dílů, sloučení PR („slouč“).

### Vztah k rolím AI-Agent-Hubu
Hub (lokální AI na herním PC) má vlastní role v `AGENTS.md` Hubu. Hub pracuje jako jeden z vykonavatelů
pod hlavním architektem: jeho koordinátor dostává úkoly od architekta, jeho dokumentarista se řídí
stejnými pravidly jako agent `dokumentace`. Meteostanice, čidla a včelí váha patří Hlídači – specialisté
`meteo`, `lora` a `zapojeni` pracují jen v repozitáři `hlidac`.

## Hotovo 12. 12. 2026 – sjednocení dokumentace
Deset agentů najednou, každý na vlastních souborech, podle jednoho listu platných rozhodnutí:
README, přechod na Raspberry Pi, firmware včelí váhy, architektura, texty stránek, popisy v kódu, počasí,
dokumenty Hubu a definice agentů. Platí: Hlídač na Raspberry Pi 3B+, herní PC jen nadstavba, včelí váha
na Heltec V4.3 s jedním článkem Li-ion 18650 (#102), meteostanice WS69 + GW2000 + WH31.

## Otevřené úkoly

Pořadí podle architekta. Každý úkol = jeden malý PR.

1. **`meteo` + architekt – ukládat směr větru, UV a světlo z WS69.** Dnes se zahazují (test
   `tests/test_pocasi_ws69.py` to drží jako `xfail`). Potřeba migrace, která jen přidá sloupce do
   `ecowitt_raw` (sdílený `db.py` → architekt), pak `parse()` a metriky čidel. Ověřit název pole baterie
   venkovní jednotky (`wh65batt`?) na skutečném výstupu GW2000.
2. **Hotovo 12. 12. 2026 –** [docs/ZAPOJENI.md](ZAPOJENI.md) (ověření na skutečných dílech viz jeho poslední oddíl).
   ~~**`zapojeni` – `docs/ZAPOJENI.md`, uzel včelí váhy.**~~ Tabulka vodičů YZC-1B → HX711 → Heltec podle
   `deska.h`, článek 18650 do konektoru baterie (typ a polarita konektoru ověřit, Li-ion se pod 0 °C
   nenabíjí), kontrola před zapnutím, montáž do krabice IP65, anténa, podložka Langstroth; montáž WS69 na plot.
3. **`lora` – po příchodu desek:** změřit proud ve spánku a odhadnout výdrž (zvlášť ověřit, že SCK HX711 na GPIO47 drží ve spánku log. 1 – GPIO47 není RTC pin; jinak HX711 berou ~1 mA a SCK přesunout na RTC pin); ověřit piny DT úlů 4–6
   (GPIO3 je strapping pin, GPIO33/34) na skutečné desce; projít test dosahu podle README firmwaru.
4. **`meteo`:** přejmenovat `tests/test_navod_ws90.py` (hlídá varování před WS90).
5. **`dokumentace` + architekt – drobnosti:** sjednotit v README „stránka Připojení“ na skutečný název v menu
   („Připojení → Signál a odezva“); výchozí komentář v `config.py` (`DEFAULT_TOML`) má jako příklad IP notebooku.
6. **Hub (rozhoduje uživatel):** chat s koordinátorem je v `PROJECT_SPEC.md` mezi MVP, v `ROADMAP.md` ne –
   doplnit do etapy 2, nebo přesunout mimo MVP.
