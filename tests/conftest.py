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
