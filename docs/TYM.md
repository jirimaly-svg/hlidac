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

## Otevřené úkoly (12. 12. 2026)

Pořadí podle architekta. Každý úkol = jeden malý PR.

1. **`dokumentace` – sjednocení po přechodu na Heltec a Raspberry Pi.**
   - `docs/VCELI_VAHA.md` (hlavní díly, nákupní seznam) a `docs/ARCHITEKTURA.md` (5d) uvádějí desku XIAO
     a 3× AA; platí Heltec V4.3 (XIAO jen jako původní návrh).
   - `VCELI_VAHA.md` píše o nahrání přes „ESP Web Tools“, README firmwaru o esptool-js – sjednotit podle
     skutečnosti.
   - Fáze 5 v `ARCHITEKTURA.md` začíná „Hlídač běží jako služba na Linux Mint PC“ – platí Raspberry Pi 3B+.
   - Projít dokumenty Hubu, ať odkazují na tento tým a neříkají nic v rozporu s Hlídačem.
2. **`zapojeni` – `docs/ZAPOJENI.md`, uzel včelí váhy na Heltec V4.3.** Tabulka vodičů YZC-1B → HX711 →
   Heltec podle `deska.h`, kontrola před zapnutím, montáž do krabice IP65, anténa, podložka Langstroth.
   **Otevřená otázka pro uživatele:** napájení – konektor BAT na Heltecu je pro jeden Li-ion článek,
   původní plán počítal s 3× AA lithium. Zapojení napájení dokončit až po rozhodnutí.
3. **`lora` – příprava na příchod desek.** Zkontrolovat Heltec variantu proti dokumentaci Heltecu V4.3
   (měření baterie, spánek, zesilovač), doplnit do README firmwaru postup testu dosahu krok za krokem
   pro dva Heltecy. Ověření na hardwaru až s uživatelem.
4. **`meteo` – zprovoznění Ecowittu.** Ověřit, že se pole WS69 a WH31 z GW2000 správně mapují
   (`ecowitt.py`, `extra_sensors`), a napsat do README návod k prvnímu zapojení GW2000 (aplikace, IP Raspberry
   Pi, port 8091, schválení stanice). Montáž na plot předat `zapojeni`.
