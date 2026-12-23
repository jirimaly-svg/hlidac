# Svařovaný rám pod úl (podložka s tenzometrem)

**Rozhodnuto 23. 12. 2026: podložka pod úl bude svařovaná z jeklu**, ne z překližky. Rám nahrazuje obě desky
z [ZAPOJENI.md](../../docs/ZAPOJENI.md#podložka-s-tenzometrem); tenzometr YZC-1B, HX711 a krabička zůstávají stejné.

## Jak je rám složený
- **Spodní rám** (cca 500 × 400 mm) stojí přes nožky M12 na dvou prknech nebo podkladu a nese tenzometr.
- **Horní rám** (cca 540 × 430 mm) nese úl: vodítka z pásoviny 15 × 4 drží úl na místě (šířka úlu Langstroth 413 mm
  s vůlí), vpředu zůstává volné česno.
- **Mezi rámy** je jediné pevné spojení: tenzometr (výška 40 mm). Dorazy M10 mimo rohy a nožky s mezerou
  zhruba 0,5 mm chrání tenzometr před přetížením a naklopením; rámy se nesmí dotýkat nikde jinde.
- **Uložení** podle fotky z 22. 12. 2026: dvě prkna, třmeny ze závitových tyčí M8 místo zemních kotev.
- Materiál: jekl 30 × 30 × 3, svary a2,5. Seznam dílů a nářezový plán jsou na listu VV-03.

## Soubory
| Soubor | Obsah |
|---|---|
| `VV-01 Spodní rám - svarek` (.svg, .dxf) | spodní rám |
| `VV-02 Horní rám - svarek` (.svg, .dxf) | horní rám |
| `VV-03 Díly a nářezový plán` (.svg, .dxf) | všechny díly, nářezový plán, třmeny |
| `Včelí váha - svařovací výkresy.pdf` | všechny tři listy k tisku (A3) |
| `kresli.py` | generátor výkresů; míry jsou nahoře v souboru |

Výkresy se znovu vygenerují příkazem `python3 kresli.py` (potřebuje `ezdxf`), výstup je ve složce `out/`.

## Před řezáním a objednáním ověřit
- **Míry prken** (100 × 50 mm, rozteč os 400 mm) jsou odhad z fotky; změř je a přepiš v `kresli.py` (řádky PLANK_*).
- **Rozměry tenzometru YZC-1B** (výška 40 mm, rozteč děr, závit M5/M6) změř na skutečném kuse.
- **Ochrana proti korozi:** po svaření očistit, základ a vrchní barva; tenzometr montovat až na hotový, suchý rám.
- Rám je návrh po bezpečnostní kontrole výkresů, na skutečném úlu zatím neověřený.
