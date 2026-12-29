"""No test may reach the network: a forgotten stub fails like an offline source instead. A .env that turns home
network mode on does not affect tests."""
import httpx
import pytest


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def refuse(self, request):
        raise httpx.ConnectError(f"Tests are offline: {request.url.host}", request=request)
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", refuse)
    monkeypatch.setenv("SWINGDESK_NETWORK", "0")
