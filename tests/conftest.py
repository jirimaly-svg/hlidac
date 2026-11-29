import pytest


@pytest.fixture(autouse=True)
def _allowed_test_host(monkeypatch):
    """TestClient posílá Host: testserver – v testech ho povolíme jako jméno Hlídače
    (skutečná kontrola Host proti DNS rebindingu je v tests/test_zpevneni.py)."""
    monkeypatch.setenv("HLIDAC_WEB_ALLOWED_HOSTS", "testserver")
