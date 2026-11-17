import socket
from unittest.mock import AsyncMock

import httpcore
import pytest
from httpcore._backends.auto import AutoBackend

from app.security.transport import ValidatedNetworkBackend, WebhookTransport


def addresses(*ips):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 443)) for ip in ips]


@pytest.mark.asyncio
async def test_socket_connects_to_validated_ip_without_second_hostname_lookup(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *args, **kwargs: addresses("8.8.8.8"))
    connect = AsyncMock(return_value="stream")
    monkeypatch.setattr(AutoBackend, "connect_tcp", connect)
    assert await ValidatedNetworkBackend().connect_tcp("receiver.example", 443) == "stream"
    assert connect.call_args.args[:2] == ("8.8.8.8", 443)


@pytest.mark.asyncio
async def test_rebinding_to_private_ip_is_blocked_before_socket_connect(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *args, **kwargs: addresses("8.8.8.8", "127.0.0.1"))
    connect = AsyncMock()
    monkeypatch.setattr(AutoBackend, "connect_tcp", connect)
    with pytest.raises(httpcore.ConnectError, match="SSRF blocked"):
        await ValidatedNetworkBackend().connect_tcp("receiver.example", 443)
    connect.assert_not_called()


@pytest.mark.asyncio
async def test_transport_installs_validating_backend():
    async with WebhookTransport() as transport:
        assert isinstance(transport._pool._network_backend, ValidatedNetworkBackend)
