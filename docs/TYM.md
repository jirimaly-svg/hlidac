# Tým: hlavní architekt a specialisté

Společné pro Hlídač a AI-Agent-Hub. Pravidla práce jsou v [CLAUDE.md](../CLAUDE.md#hlavní-architekt-a-tým),
definice agentů v `.claude/agents/`. Tenhle soubor drží přehled rolí a otevřené úkoly.

## Role

| Role | Kdo | Oblast | Smí měnit |
|---|---|---|---|
| **Hlavní architekt** | hlavní relace Claude | celek Hlídače i Hubu, `docs/ARCHITEKTURA.md`, plán fází, rozhodnutí | vše; jako jediný commituje a otevírá PR |
| `meteo` | Sonnet | Ecowitt WS69 + GW2000 + WH31, Open-Meteo, vliv počasí na LTE/TV, předpověď | `ecowitt.py`, `weather*.py`, `forecast.py`, stránka Počasí, testy počasí |
| `lora` | Sonnet | firmware včelí váhy (Heltec V4.3), rádio 868 MHz, spotřeba | `firmware/vceli-vaha/**`, workflow `firmware` |
| `zapojeni` | Opus | zapojení a montáž hardwaru, kusovníky, postupy | `docs/ZAPOJENI.md`, zapojení v README firmwaru, „Hlavní díly“ ve `VCELI_VAHA.md` |
| `dokumentace` | Sonnet | soulad dokumentace s kódem a rozhodnutími v obou repozitářích | jen `*.md` |
| `poradce` | Opus | rizikové změny (DNS, aktualizace, tajemství) | nic, jen radí |
| `zahrada` | Sonnet | pravidla pro výsevy a výsadby z předpovědi, kalendář plodin | `garden.py`, `data/garden.toml`, testy zahrady |
| `vcely` | Sonnet | pravidla pro prohlídky úlů (jen víkendy) a deník prohlídek | `bees.py` (až vznikne; pravidla jsou zatím v `garden.py`), testy včel |
| `upozorneni` | Sonnet | text a plán denního souhrnu pro zahradu a včelín | `garden_notify.py`, testy upozornění |
| `mapovac`, `logy` | Haiku | hledání v kódu, čtení logů | nic |

Rozhoduje uživatel: velká změna směru, nákup dílů, sloučení PR („slouč“).

### Vztah k rolím AI-Agent-Hubu
Hub (lokální AI na herním PC) má vlastní role v `AGENTS.md` Hubu. Hub pracuje jako jeden z vykonavatelů
pod hlavním architektem: jeho koordinátor dostává úkoly od architekta, jeho dokumentarista se řídí
stejnými pravidly jako agent `dokumentace`. Meteostanice, čidla a včelí váha patří Hlídači – specialisté
`meteo`, `lora` a `zapojeni` pracují jen v repozitáři `hlidac`.

## Otevřené úkoly

Pořadí podle architekta. Každý úkol = jeden malý PR.

1. **`lora` – měření na deskách (desky jsou doma):** změřit proud ve spánku a odhadnout výdrž (zvlášť ověřit, že SCK HX711 na GPIO47 drží ve spánku log. 1 – GPIO47 není RTC pin; jinak HX711 berou ~1 mA a SCK přesunout na RTC pin); ověřit piny DT úlů 4–6
   (GPIO3 je strapping pin, GPIO33/34) na skutečné desce; projít test dosahu podle README firmwaru.
2. **`meteo` – ověření meteostanice (posílá data od 21. 12. 2026):** baterie WS69 se v GUI ukazuje jako v pořádku;
   zbývá potvrdit název pole ze surového výstupu GW2000 (`wh65batt`?). Ověřit také srážky, teploměry WH31 a vítr v Hlídači.
3. **`meteo` – doplnění díry po výpadku z Open-Meteo (5i bod 4):** jde začít, GW2000 posílá data.
4. **architekt – po zapojení AP na půdě (5j):** mapa Wi-Fi se zdrojem, pásmem a podmínkami, rychlý zápis v terénu,
   AP v `power_related`, zkouška čtení signálu z AP.

5. **Hub – klient (strana Hubu):** strana Hlídače je hotová v 1.31.0 (token jen pro čtení a `/api/hub/*`, vydání v Nastavení →
   Přístup pro Hub). Další krok je na straně Hubu: klient, který se ptá nejvýš jednou za 5–15 minut (nejlépe `/api/hub/snapshot`)
   a data vyhodnocuje. Token patří mimo repozitář Hubu. Rozhodnuto 19. 12. 2026: Hlídač běží dál na Raspberry Pi, Hub je nadstavba.

Návrhy dalšího vývoje: připravuje architekt.
