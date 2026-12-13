"""Přesouvání oddílů mezi stránkami: kam vede stará adresa a kam se vrací formulář po odeslání.

Adresy formulářů (POST) se nikdy nemění – mění se jen GET stránka, na které oddíl leží.
``PRESUNUTO`` mapuje (stará stránka, kotva) -> nová stránka; kotva (id oddílu) zůstává stejná,
aby staré záložky a odkazy fungovaly. Zatím se nic nepřesouvá: slovník je prázdný a všechna
přesměrování vedou tam, kam vedla dosud.
"""
from __future__ import annotations

from urllib.parse import quote

from fastapi.responses import RedirectResponse

PRESUNUTO: dict[tuple[str, str], str] = {}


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
