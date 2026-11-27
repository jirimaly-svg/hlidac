# Hlídač v Rustu (rozpracováno)

Tahle větev (`rust`) obsahuje rozpracovaný přepis Hlídače do Rustu.
Funkční Python verze je beze změny ve větvi `main`. Rozhodnutí, kterou verzi
používat, padne až po zprovoznění linuxového počítače.

## Stav

| Část | Stav |
|---|---|
| Konfigurace `hlidac.toml` (stejný formát) | hotovo |
| SQLite: stejné schéma, otevře i existující `hlidac.db` z Python verze | hotovo |
| Kategorizace domén (pravidla, seznamy, heuristika), eTLD+1 jen z ICANN části PSL | hotovo + testy |
| Seznamy domén: parsování, uložení, stahování, překategorizace | hotovo + testy |
| Zápis DNS dotazů (dávky), zařízení, slučování IP→MAC, upozornění, retence | hotovo + testy |
| DNS senzor (UDP + TCP, přeposílání, SERVFAIL při výpadku upstreamu) | hotovo, bez e2e testu |
| Sken sítě (ARP), výrobce podle MAC (IEEE OUI), reverzní DNS na routeru | hotovo |
| Čtecí dotazy pro GUI/API (`queries.rs`) | hotovo |
| Webové GUI a JSON API (axum + minijinja, stejné šablony z `web/`) | **chybí** |
| Přihlášení kompatibilní s pbkdf2 hashem z Python verze | **chybí** |
| `main.rs` (spuštění služeb, údržba), e2e test | **chybí** |
| systemd služba, instalační skript, sestavení binárky v GitHub Actions | **chybí** |
| Ikona v oznamovací oblasti | neplánováno (na Linuxu poběží jako služba) |

## Proč Rust (a proč možná ne)

Přínos: jeden soubor bez instalace Pythonu, jednoduchá oprávnění pro port 53,
větší spolehlivost při běhu 24/7. Výkon ani paměť v domácí síti rozdíl nedělají.
Alternativa se stejnou jednoduchostí instalace: Python verze v Dockeru (fáze 3).
