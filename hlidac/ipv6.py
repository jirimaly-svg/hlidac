"""Je v domácí síti zapnuté IPv6? (obcházení Hlídače přes DNS routeru)

Hlídač poslouchá jako DNS jen na IPv4. Router Archer MR600 rozdává v LAN IPv6 (SLAAC/RA, DHCPv6) a jako
IPv6 DNS ohlašuje server operátora (Vodafone, např. 2a00:11b4:2110::a); Windows dá IPv6 DNS přednost a dotazy
jdou mimo Hlídač. Globální adresa Raspberry Pi má krátkou platnost (dynamický prefix), takže poslouchat na IPv6
by nepomohlo. V LAN vlastní IPv6 DNS
nastavit nejde, spolehlivé řešení je vypnout IPv6 pro LAN (profil APN s PDP Type IPv4, README → Varianta B).

Poznáme to podle toho, že tento počítač dostal na LAN rozhraní globální IPv6 adresu: tu by bez ohlášení
routeru (RA) neměl. Jen čte soubory jádra (žádné spouštění programů); chyba = „nevím“, nikdy výjimka.
"""
from __future__ import annotations

from pathlib import Path

IF_INET6 = Path("/proc/net/if_inet6")
IPV6_ROUTE = Path("/proc/net/ipv6_route")

SCOPE_GLOBAL = 0x00
# rozhraní s vlastní IPv6, která neznamená IPv6 v domácí síti (Tailscale má adresy fd7a:…, kontejnery, VPN)
IGNORED_PREFIXES = ("lo", "docker", "br-", "veth", "tailscale", "tun", "tap", "wg", "virbr", "zt")
ALERT_EVERY = 24 * 3600
ALERT_TITLE = ("V síti je zapnuté IPv6 – router rozdává IPv6 DNS operátora (Vodafone) a zařízení se můžou ptát jeho "
               "místo Hlídače (obcházení). "
               "Vypni IPv6 pro domácí síť v routeru (nový profil APN s typem IPv4), postup: README → Varianta B.")


POSTUP_ANCHOR = "varianta-b-celá-síť-router-archer-mr600"


def postup_url() -> str:
    """Odkaz na postup v README na GitHubu (repozitář je soukromý – otevře se po přihlášení)."""
    from .update import REPO
    return f"https://github.com/{REPO}#{POSTUP_ANCHOR}"


def _fmt(hexaddr: str) -> str:
    return ":".join(hexaddr[i:i + 4].lstrip("0") or "0" for i in range(0, 32, 4))


def _ignored(iface: str) -> bool:
    return iface.startswith(IGNORED_PREFIXES)


def parse_if_inet6(text: str) -> list[tuple[str, str]]:
    """[(rozhraní, adresa)] globálních IPv6 adres na LAN rozhraních. Řádek: adresa index prefix scope flags jméno."""
    out = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 6 or len(parts[0]) != 32:
            continue
        addr, scope, iface = parts[0].lower(), parts[3], parts[5]
        try:
            if int(scope, 16) != SCOPE_GLOBAL:
                continue
        except ValueError:
            continue
        if _ignored(iface) or addr.startswith("fe80") or addr == "0" * 31 + "1":
            continue
        out.append((iface, _fmt(addr)))
    return out


def default_route_via_router(text: str) -> bool:
    """Výchozí IPv6 trasa (::/0) přes link-local adresu routeru (fe80::…) na LAN rozhraní."""
    for line in text.splitlines():
        p = line.split()
        if len(p) < 10:
            continue
        if p[0] == "0" * 32 and p[1] == "00" and p[4].lower().startswith("fe80") and not _ignored(p[9]):
            return True
    return False


def stav(path: Path | None = None, route_path: Path | None = None) -> dict:
    """{"ipv6_v_siti", "adresy", "rozhrani", "vychozi_trasa", "chyba"}. Bez souboru (IPv6 vypnuté v jádře) = False.
    Cesty se berou až při volání (testy je přesměrují v conftest, aby výsledek nezávisel na síti stroje)."""
    path = IF_INET6 if path is None else path
    route_path = IPV6_ROUTE if route_path is None else route_path
    res = {"ipv6_v_siti": False, "adresy": [], "rozhrani": [], "vychozi_trasa": False, "chyba": None}
    try:
        text = Path(path).read_text(encoding="ascii", errors="replace")
    except FileNotFoundError:
        return res
    except OSError as exc:
        res["chyba"] = f"{type(exc).__name__}: {exc}"
        return res
    found = parse_if_inet6(text)
    res["adresy"] = [a for _, a in found]
    res["rozhrani"] = sorted({i for i, _ in found})
    res["ipv6_v_siti"] = bool(found)
    try:
        res["vychozi_trasa"] = default_route_via_router(Path(route_path).read_text(encoding="ascii",
                                                                                    errors="replace"))
    except OSError:
        pass
    return res


def check(db, t: float, state: dict | None = None) -> bool:
    """Hodinová kontrola: IPv6 v síti → upozornění typu health nejvýš 1× za 24 h. Vrací True, když se poslalo.
    Návrat na „vypnuto“ zprávu neposílá, jen vynuluje čas (příští zapnutí se ohlásí hned)."""
    st = stav() if state is None else state
    if st.get("chyba"):
        return False
    if not st.get("ipv6_v_siti"):
        if db.get_setting("ipv6_alert_ts") not in (None, "", "0"):
            db.set_setting("ipv6_alert_ts", "0")
        return False
    last = int(db.get_setting("ipv6_alert_ts") or 0)
    if last and t - last < ALERT_EVERY:
        return False
    from .store import add_alert
    db.set_setting("ipv6_alert_ts", str(int(t)))
    with db.session() as conn:
        add_alert(conn, "health", "warn", ALERT_TITLE,
                  detail={"rozhraní": ", ".join(st.get("rozhrani") or []) or "?",
                          "adresy": ", ".join((st.get("adresy") or [])[:3]) or "?",
                          "ověření (Windows)": "ipconfig /all – v DNS Servers jen 192.168.1.101"},
                  ts=int(t))
    return True
