"""Přesouvání oddílů mezi stránkami: kam vede stará adresa a kam se vrací formulář po odeslání.

Adresy formulářů (POST) se nikdy nemění – mění se jen GET stránka, na které oddíl leží.
``PRESUNUTO`` mapuje (stará stránka, kotva) -> nová stránka; kotva (id oddílu) zůstává stejná,
aby staré záložky a odkazy fungovaly. Stará stránka má viditelný odkaz na novou a malý skript,
který starou kotvu (``/settings#blokovani``) pošle na novou stránku (``z_stranky``).
"""
from __future__ import annotations

from urllib.parse import quote

from fastapi.responses import RedirectResponse

PRESUNUTO: dict[tuple[str, str], str] = {
    ("/settings", "blokovani"): "/blokovani",      # 1.21.0: Blokování reklam a sledování
    ("/settings", "lists"): "/blokovani",          # 1.21.0: Seznamy reklamních a sledovacích domén
    ("/connection", "do-routeru"): "/router",      # 1.22.0: Pustit mě do routeru / Číst router hned
    ("/connection", "nastaveni"): "/router",       # 1.22.0: Nastavení měření (přihlášení k routeru) – vcelku
    ("/connection", "sms"): "/router",             # 1.22.0: SMS z routeru
    ("/connection", "wifi-signal"): "/router",     # 1.22.0: Síla Wi-Fi u zařízení
    ("/settings", "router"): "/router",            # 1.22.0: Zabezpečení routeru a nový firmware
    ("/settings", "notify"): "/mobil",             # 1.23.0: Upozornění do mobilu vč. hlídání zvenku – vcelku
    ("/settings", "weby"): "/mobil",               # 1.23.0: Hlídání webů
    ("/settings", "backup"): "/zalohy",            # 1.24.0: Zálohy databáze (seznam, stažení, ověření) – vcelku
    ("/settings", "kopie"): "/zalohy",             # 1.24.0: Kopírovat zálohy také do adresáře (flashka)
    ("/settings", "obnova"): "/zalohy",            # 1.24.0: Obnova ze zálohy / přenos na jiný počítač
    ("/settings", "update"): "/aktualizace",       # 1.24.0: Aktualizace Hlídače vč. návratu na předchozí verzi
    ("/settings", "stav-hlidace"): "/stav",        # 1.24.0: Stav Hlídače (verze, DNS, sken sítě, databáze)
}


def z_stranky(puvodni: str) -> dict[str, str]:
    """Kotvy, které se ze stránky ``puvodni`` přestěhovaly: {kotva: nová stránka}. Pro skript
    na staré stránce, který starou záložku (#kotva) pošle na novou adresu."""
    return {kotva: nova for (stara, kotva), nova in PRESUNUTO.items() if stara == puvodni}


def stranka(puvodni: str, kotva: str = "") -> str:
    """Stránka, na které oddíl ``kotva`` (původně na ``puvodni``) leží teď."""
    return PRESUNUTO.get((puvodni, kotva), puvodni)


def zpet(puvodni: str, kotva: str = "", msg: str | None = None, at: str | None = None) -> RedirectResponse:
    """Přesměrování po odeslání formuláře zpět na oddíl, i když se mezitím přesunul jinam.
    ``msg`` je hláška pro uživatele – nikdy do ní nepatří zadané hodnoty (hesla, tokeny)."""
    url = stranka(puvodni, kotva)
    params = []
    if msg is not None:
        params.append("msg=" + quote(msg))
    if at:
        params.append("at=" + quote(at))
    if params:
        url += "?" + "&".join(params)
    if kotva:
        url += "#" + kotva
    return RedirectResponse(url, status_code=303)
