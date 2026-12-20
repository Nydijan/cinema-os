import pytest


@pytest.fixture(autouse=True)
def ingress_peer(monkeypatch):
    """Die App nimmt nur Anfragen vom Ingress-Proxy an; der TestClient meldet sich als 'testclient'."""
    monkeypatch.setenv("CINEMA_ALLOWED_PEERS", "testclient")
