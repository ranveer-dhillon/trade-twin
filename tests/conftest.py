"""No test may reach the network: a forgotten stub fails like an offline source instead."""
import httpx
import pytest


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def refuse(self, request):
        raise httpx.ConnectError(f"Tests are offline: {request.url.host}", request=request)
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", refuse)
