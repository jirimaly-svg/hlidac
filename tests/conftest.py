import pytest


@pytest.fixture(autouse=True)
def _allowed_test_host(monkeypatch):
    """TestClient posílá Host: testserver – v testech ho povolíme jako jméno Hlídače
    (skutečná kontrola Host proti DNS rebindingu je v tests/test_zpevneni.py)."""
    monkeypatch.setenv("HLIDAC_WEB_ALLOWED_HOSTS", "testserver")


@pytest.fixture(autouse=True)
def _not_systemd_service(monkeypatch):
    """Runner GitHub Actions běží pod systemd a má INVOCATION_ID - testy nesmí myslet, že jsou
    služba Hlídače (obnova zálohy by ukončila celý pytest). Test služby si ho nastaví sám."""
    monkeypatch.delenv("INVOCATION_ID", raising=False)


@pytest.fixture(autouse=True)
def _no_ipv6_from_host(monkeypatch, tmp_path):
    """Kontrola IPv6 v síti čte /proc/net/if_inet6 – runner GitHub Actions může mít globální IPv6
    a přidal by do testů upozornění navíc. Testy IPv6 si cestu k souboru předávají samy."""
    from hlidac import ipv6
    monkeypatch.setattr(ipv6, "IF_INET6", tmp_path / "chybi_if_inet6")
    monkeypatch.setattr(ipv6, "IPV6_ROUTE", tmp_path / "chybi_ipv6_route")


@pytest.fixture(autouse=True)
def _rychly_zapis_davek(monkeypatch):
    """Produkce sbírá DNS události 15 s (méně zápisů na SD); testy čekají na zápis kratší dobu."""
    from hlidac.store import Recorder
    monkeypatch.setattr(Recorder, "FLUSH_SECONDS", 0.1)
