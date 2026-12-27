# Návrhy poradce k celému systému (27. 12. 2026)

Posudek schématu Raspberry Pi (Hlídač) + herní PC (Hub). Poradce vycházel jen z popisu, repozitář neprocházel;
sloupec „Stav“ doplnil architekt. Jsou to návrhy, ne rozhodnutí o implementaci.

| # | Návrh | Stav |
|---|---|---|
| 1 | Zálohy databáze, nastavení i receptů mimo oba stroje a vyzkoušená obnova | částečně: denní záloha, stažení, kopie na flashku nebo PC (1.43.8, neověřeno); recepty a obnova nanečisto chybí |
| 2 | Cesta změn: návrh AI → Git → testy → schválení uživatelem → nasazení s návratem (samotné „jen čtení“ nestačí) | nasazení a návrat hotové (přes GitHub); napojení Hubu chybí |
| 3 | Výpadek Raspberry Pi (DNS domácnosti): nouzové přepnutí na routeru, záložní karta, UPS i pro router | postup v [PRECHOD_NA_RASPBERRY.md](PRECHOD_NA_RASPBERRY.md), oddíl G (zčásti nevyzkoušený); UPS chybí |
| 4 | AI úlohy při vypnutém PC: Raspberry Pi PC v daný čas probudí, po úloze uspí, zmeškané dožene | Wake-on-LAN hotové; plánování úloh chybí |
| 5 | Hraní vs. AI na jedné grafice: fronta úloh, při hře odložit, model po práci uvolnit | chybí (Hub) |
| 6 | Bezpečnost agentů: bez hesel a SSH na Raspberry Pi, Ollama nevystavená do sítě; texty z webu a názvy zařízení brát jako data | zásada pro Hub |
| 7 | Upozornit na stará data a neproběhlou úlohu | čidla „nehlásí“ hotové; hlídání úloh na PC chybí |
| 8 | Ovládání z telefonu na jednom místě; příchozí zprávy jednoho Telegram bota smí číst jen jeden program | Hlídač zprávy jen posílá; Hub musí mít vlastního bota, nebo jen posílat |
| 9 | Data pro PC přes rozhraní nebo noční kopii, ne čtením živé databáze; pravidlo pro délku historie | rozhraní `/api/hub/*` a retence hotové |
| 10 | Porovnávat předpověď se skutečností ze stanice; mráz musí fungovat i bez internetu | porovnání v `forecast.py` (potřebuje týden dat stanice); mráz bez internetu neověřen |
| 11 | Nákupní seznam: odečíst zásoby doma, porce, ruční úprava před odesláním | chybí (Kuchařka) |

**Doporučené pořadí:** zálohy → nouzový režim sítě → předávání dat a plánované úlohy → Kuchařka a počasí →
vývojový tým agentů (nejsložitější; od lokálního modelu čekat slabší výsledky než od cloudové AI).

**Nápad uživatele:** lokální Git na PC (např. Forgejo). Doporučení architekta: GitHub ponechat (cloudové relace,
aktualizace Hlídače, dostupnost při vypnutém PC) a lokální Git držet jako kopii.
