"""Rejstřík „Kde co najdu“: funkce Hlídače, jejich stránka a oddíl (kotva).

Obsahuje jen názvy a cesty – žádné hodnoty ani tajemství. Používá ho stránka ``/kde``
a hledání v hlavičce (``/domains?q=``), které nahoře ukáže i odpovídající funkce.
Staré popisy umístění („Nastavení → Zálohy“) jsou aliasy, aby je šlo dál najít.
"""
from __future__ import annotations

import unicodedata
from dataclasses import dataclass


@dataclass(frozen=True)
class Polozka:
    nazev: str
    url: str                    # cesta stránky (GET)
    kotva: str = ""             # id oddílu na stránce; prázdné = začátek stránky
    skupina: str = ""
    popis: str = ""
    aliasy: tuple[str, ...] = ()

    @property
    def odkaz(self) -> str:
        return self.url + (f"#{self.kotva}" if self.kotva else "")


SKUPINY = ("Síť a zařízení", "Blokování", "Internet a router", "Upozornění a hlídání",
           "Počasí a čidla", "Systém", "Aktualizace a zálohy")


def _p(skupina, nazev, url, kotva="", popis="", aliasy=()):
    return Polozka(nazev=nazev, url=url, kotva=kotva, skupina=skupina, popis=popis, aliasy=tuple(aliasy))


S, B, R, U, P, Y, A = SKUPINY

POLOZKY: tuple[Polozka, ...] = (
    # Síť a zařízení
    _p(S, "Zařízení v síti", "/devices", popis="seznam zařízení, neznámá zařízení, pojmenování",
       aliasy=("neznámé zařízení", "kdo je v síti")),
    _p(S, "Wake-on-LAN (probuzení počítače)", "/devices",
       popis="otevři zařízení a klikni na Probudit", aliasy=("probudit", "zapnout počítač", "wol")),
    _p(S, "Provoz sítě", "/sit", popis="dotazy, domény a zařízení za zvolené období"),
    _p(S, "Domény", "/domains", popis="všechny domény, ruční kategorie", aliasy=("kategorie domény",)),
    _p(S, "Telemetrie a sledování", "/domains?category=privacy", popis="reklama, sledování a telemetrie výrobců",
       aliasy=("telemetrie", "sledování")),
    _p(S, "Mapa Wi-Fi", "/mapa-wifi", popis="měření síly Wi-Fi na pozemku", aliasy=("pokrytí wifi", "signál wifi")),
    _p(S, "Sken sítě", "/stav", "stav-hlidace", "Stav systému nahoře (Stav Hlídače), tlačítko Skenovat teď",
       aliasy=("skenovat síť", "Nastavení → Stav → Sken sítě")),
    # Blokování
    _p(B, "Blokování reklam a sledování", "/blokovani", "blokovani", "zapnutí, kategorie, pozastavení",
       aliasy=("reklamy", "adblock", "pozastavit blokování", "Nastavení → Blokování", "Ochrana → Blokování")),
    _p(B, "Zablokované dotazy za 24 h", "/blokovani", "blokovani", "kolik dotazů Hlídač zablokoval",
       aliasy=("počet zablokovaných", "blokováno")),
    _p(B, "Nejčastěji blokované domény", "/blokovani", "blokovani", "seznam s tlačítkem Nikdy neblokovat",
       aliasy=("top blokované",)),
    _p(B, "Výjimky blokování (Nikdy neblokovat)", "/blokovani", "blokovani",
       "domény, které se nikdy neblokují", aliasy=("výjimka", "povolit doménu", "něco nefunguje")),
    _p(B, "Seznamy reklamních a sledovacích domén", "/blokovani", "lists", "stažení a zapnutí seznamů",
       aliasy=("seznamy domén", "blocklist", "Nastavení → Seznamy")),
    # Internet a router
    _p(R, "Pustit mě do routeru", "/router", "do-routeru",
       "Hlídač se na 5 minut přestane přihlašovat do routeru",
       aliasy=("správa routeru", "router nepustí", "číst router hned")),
    _p(R, "Router", "/router", popis="správa routeru, přihlášení Hlídače k routeru, SMS, zabezpečení",
       aliasy=("stránka router", "Internet a router → Router")),
    _p(R, "Heslo k routeru", "/router", "nastaveni", "pro čtení signálu a SMS",
       aliasy=("nastavení měření", "adresa routeru", "přihlášení k routeru", "Připojení → Nastavení měření")),
    _p(R, "Interval měření a test rychlosti", "/router", "nastaveni", "jak často měřit, jak velký test rychlosti",
       aliasy=("speedtest", "zapnout měření", "změřit teď")),
    _p(R, "Zabezpečení routeru (WPS, firmware)", "/router", "router",
       "kontrola nastavení routeru a nového firmwaru",
       aliasy=("wps", "firmware", "zabezpečení routeru", "vzdálená správa", "Nastavení → Zabezpečení routeru")),
    _p(R, "Buňka LTE", "/router", "bunka", "na které buňce operátora router je a kdy se přepnul",
       aliasy=("buňka", "přepnutí buňky", "vysílač", "pci", "cell id")),
    _p(R, "Síla Wi-Fi u zařízení", "/router", "wifi-signal", "co router vydává o síle Wi-Fi jednotlivých zařízení",
       aliasy=("wifi zařízení", "síla wifi")),
    _p(R, "Připojení", "/connection", popis="kvalita LTE: signál, odezva, ztráta paketů, výpadky, spotřeba dat",
       aliasy=("připojení k internetu", "Internet a router → Signál a odezva")),
    _p(R, "Signál a odezva LTE", "/connection", "signal", aliasy=("signál", "lte", "ping", "rsrp")),
    _p(R, "Proč to drhlo", "/connection", "priciny", "příčiny problémových měření a kdo zrovna stahoval",
       aliasy=("příčina", "pomalý internet večer", "přetížená buňka")),
    _p(R, "Import z lte_monitor.py", "/connection", "import", "nahrání lte_log.csv; vysvětlení hodnot RSRP, SNR",
       aliasy=("lte_log.csv", "import měření", "jak číst hodnoty")),
    _p(R, "Výpadky internetu", "/connection", "vypadky", aliasy=("výpadek", "nejde internet")),
    _p(R, "Spotřeba dat", "/connection", "data", "kolik dat spotřebovala domácnost a zařízení",
       aliasy=("data", "datový limit", "fup")),
    _p(R, "SMS z routeru", "/router", "sms", "kopie SMS ze SIM v routeru", aliasy=("sms", "Připojení → SMS")),
    _p(R, "LTE, nebo Starlink?", "/porovnani", aliasy=("starlink", "porovnání")),
    # Upozornění a hlídání
    _p(U, "Upozornění do mobilu", "/mobil", "notify", "kanál, druhy upozornění, noční klid",
       aliasy=("notifikace", "mobil", "Nastavení → Upozornění", "Nastavení → Upozornění do mobilu",
               "Ochrana → Upozornění do mobilu")),
    _p(U, "Telegram", "/mobil", "notify", "token bota a chat ID", aliasy=("telegram bot",)),
    _p(U, "ntfy", "/mobil", "notify", "téma ntfy", aliasy=("ntfy téma",)),
    _p(U, "Noční klid", "/mobil", "notify", "v noci posílat jen důležitá upozornění",
       aliasy=("klid", "v noci", "nerušit")),
    _p(U, "Denní souhrn do mobilu", "/mobil", "notify", "jednou denně zpráva s daty, zařízeními a výpadky",
       aliasy=("denní souhrn", "týdenní souhrn do mobilu")),
    _p(U, "Hlídání Hlídače zvenku", "/mobil", "zvenku", "hlídací služba (healthchecks)",
       aliasy=("healthchecks", "ping zvenku", "Nastavení → Upozornění do mobilu → Hlídání Hlídače zvenku")),
    _p(U, "Hlídání webů", "/mobil", "weby", "jestli jsou tvoje weby dostupné",
       aliasy=("weby", "web nejde", "Nastavení → Hlídání webů")),
    _p(U, "Historie upozornění", "/alerts", aliasy=("upozornění",)),
    _p(U, "Týdenní souhrny", "/souhrny", aliasy=("souhrn",)),
    _p(U, "Trendy", "/trendy", aliasy=("dlouhodobě",)),
    # Počasí a čidla
    _p(P, "Počasí", "/pocasi", aliasy=("předpověď", "meteostanice")),
    _p(P, "Předpověď počasí", "/pocasi", "predpoved", aliasy=("předpověď na dny",)),
    _p(P, "Zahrada a včelín", "/pocasi", "zahrada", "kdy k úlům, kdy sázet, deník prací",
       aliasy=("včely", "úly", "výsev", "sázení", "deník")),
    _p(P, "Mapa srážek", "/pocasi", "mapa", aliasy=("radar", "srážky", "déšť")),
    _p(P, "Počasí a LTE v čase", "/pocasi", "historie", "počasí a kvalita LTE po hodinách",
       aliasy=("historie počasí",)),
    _p(P, "Výhled internetu", "/pocasi", "vyhled", "jak bude internet fungovat příštích 48 h podle předpovědi",
       aliasy=("výhled",)),
    _p(P, "Přesnost předpovědi", "/pocasi", "presnost", aliasy=("přesnost",)),
    _p(P, "Vlastní meteostanice Ecowitt", "/pocasi", "stanice", "příjem dat z vlastní stanice",
       aliasy=("ecowitt", "gw2000", "ws69")),
    _p(P, "Vliv počasí na LTE", "/pocasi", "pocasi", "zhoršuje déšť, sníh, vítr nebo mráz internet; nastavení počasí",
       aliasy=("počasí a lte", "obec pro počasí", "zapnout počasí")),
    _p(P, "Počasí a televizní signál", "/pocasi", "televize", "jen když se měří tuner DVB-T2",
       aliasy=("televize", "dvb-t2", "tv signál")),
    _p(P, "Hlubší rozbor počasí", "/pocasi", "rozbor", "za poslední rok", aliasy=("rozbor",)),
    _p(P, "Čidla", "/cidla", "prijem", aliasy=("teploměr", "senzory", "váha")),
    # Systém
    _p(Y, "Stav systému", "/stav", popis="napájení, teplota, místo, paměť"),
    _p(Y, "Stav Hlídače", "/stav", "stav-hlidace", "verze, DNS senzor a port, kam přeposílá, zpracované dotazy",
       aliasy=("verze hlídače", "dns port", "přeposílá na", "zpracováno dotazů", "doba učení", "Nastavení → Stav")),
    _p(Y, "Velikost databáze", "/stav", "databaze", "velikost, počet dotazů a domén, kolik dní uchovává",
       aliasy=("databáze", "místo na kartě", "retence")),
    _p(Y, "Vytížení Raspberry Pi", "/stav", "vytizeni", aliasy=("procesor", "paměť", "teplota", "swap")),
    _p(Y, "Zápisy na SD kartu", "/stav", "pocitac", aliasy=("sd karta", "opotřebení karty")),
    _p(Y, "Proč je DNS pomalé", "/stav", "dns", "odezva DNS a rozbor pomalých dotazů",
       aliasy=("pomalé dns", "odezva dns", "pomalý internet")),
    _p(Y, "IPv6 v domácí síti", "/stav", "ipv6", aliasy=("ipv6", "obcházení hlídače")),
    _p(Y, "Aktualizace systému (Raspberry Pi OS)", "/stav", "os", aliasy=("apt", "balíky", "jádro")),
    _p(Y, "Změna hesla do Hlídače", "/settings", "heslo", aliasy=("heslo do hlídače", "změnit heslo")),
    _p(Y, "Soukromí", "/settings", popis="co Hlídač posílá ven", aliasy=("telemetrie hlídače",)),
    _p(Y, "Databáze výrobců zařízení", "/settings", "oui", aliasy=("výrobci", "oui", "mac adresa")),
    _p(Y, "Co je nového", "/zmeny", aliasy=("změny", "changelog", "verze")),
    # Aktualizace a zálohy
    _p(A, "Aktualizace Hlídače", "/aktualizace", "update", "kontrola a instalace nové verze",
       aliasy=("aktualizovat", "nová verze", "Nastavení → Aktualizace", "Systém → Aktualizace")),
    _p(A, "Token GitHubu", "/aktualizace", "update", "pro kontrolu a stažení nové verze",
       aliasy=("github", "token", "Nastavení → Aktualizace → token")),
    _p(A, "Vrátit předchozí verzi", "/aktualizace", "update",
       aliasy=("návrat", "rollback", "stará verze", "hlidac-vratit")),
    _p(A, "Kontrola po aktualizaci", "/overit", popis="jestli po aktualizaci všechno běží",
       aliasy=("ověřit", "overit")),
    _p(A, "Zálohy", "/zalohy", "backup", "seznam záloh, Zálohovat teď",
       aliasy=("záloha", "Nastavení → Zálohy", "Systém → Zálohy", "zálohovat")),
    _p(A, "Stažení zálohy", "/zalohy", "backup", aliasy=("stáhnout zálohu", "šifrovaná záloha")),
    _p(A, "Ověření zálohy", "/zalohy", "backup", "zkontroluje nejnovější zálohu, nic neobnovuje",
       aliasy=("ověřit zálohu", "kontrola zálohy")),
    _p(A, "Kopie záloh na flashku", "/zalohy", "kopie", aliasy=("flashka", "usb", "kopie mimo kartu",
                                                               "kopírovat zálohy do adresáře")),
    _p(A, "Obnova ze zálohy", "/zalohy", "obnova", aliasy=("obnovit", "přenos na jiný počítač", "heslo zálohy")),
    _p(A, "Stav záloh", "/stav", "zalohy", "kdy byla poslední záloha a kopie mimo kartu"),
)


def _norm(text: str) -> str:
    """Malá písmena bez diakritiky (hledání „zaloha“ najde „Zálohy“)."""
    t = unicodedata.normalize("NFKD", text.lower())
    return "".join(ch for ch in t if not unicodedata.combining(ch))


def hledej(dotaz: str, limit: int = 8) -> list[Polozka]:
    """Položky, které obsahují všechna slova dotazu (v názvu, aliasu nebo popisu).
    Nejdřív shoda v názvu, pak v aliasu, pak v popisu."""
    slova = _norm(dotaz or "").replace("→", " ").split()
    if not slova or sum(len(s) for s in slova) < 2:
        return []
    vysledek = []
    for i, p in enumerate(POLOZKY):
        nazev = _norm(p.nazev)
        aliasy = _norm(" | ".join(p.aliasy))
        vse = " | ".join((nazev, aliasy, _norm(p.popis)))
        if not all(s in vse for s in slova):
            continue
        poradi = 0 if all(s in nazev for s in slova) else 1 if all(s in nazev + aliasy for s in slova) else 2
        vysledek.append((poradi, i, p))
    vysledek.sort(key=lambda x: (x[0], x[1]))
    return [p for _, _, p in vysledek[:limit]]


def podle_skupin(polozky=POLOZKY) -> list[tuple[str, list[Polozka]]]:
    return [(s, [p for p in polozky if p.skupina == s]) for s in SKUPINY]
