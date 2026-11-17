"""Validate DNS at socket creation, then connect to the approved numeric IP.

HTTP Core retains the original hostname for TLS SNI and certificate verification.
The small transport adapter uses HTTPX's pool attribute; both libraries are pinned
in requirements.txt so upgrades must run the transport regression tests.
"""
import asyncio
import ipaddress
import socket
import ssl

import httpcore
import httpx
from httpcore._backends.auto import AutoBackend

from app.security.ssrf import DISALLOWED_HOSTNAMES, is_ip_disallowed


class ValidatedNetworkBackend(AutoBackend):
    def __init__(self, allow_local_receiver: bool = False):
        self.allow_local_receiver = allow_local_receiver

    async def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        if host.rstrip(".").lower() in DISALLOWED_HOSTNAMES and not (
            self.allow_local_receiver and host.rstrip(".").lower() == "localhost"
        ):
            raise httpcore.ConnectError("SSRF blocked: disallowed hostname")
        try:
            addresses = await asyncio.wait_for(
                asyncio.to_thread(socket.getaddrinfo, host, port, type=socket.SOCK_STREAM),
                timeout=timeout,
            )
        except asyncio.TimeoutError as exc:
            raise httpcore.ConnectTimeout("DNS resolution timed out") from exc
        except OSError as exc:
            raise httpcore.ConnectError("DNS resolution failed") from exc
        ips = list(dict.fromkeys(entry[4][0] for entry in addresses))
        if not ips:
            raise httpcore.ConnectError("No destination addresses")
        for value in ips:
            ip = ipaddress.ip_address(value)
            if str(ip) == "169.254.169.254" or (
                not self.allow_local_receiver and is_ip_disallowed(ip)
            ):
                raise httpcore.ConnectError("SSRF blocked: disallowed destination address")
        for index, ip in enumerate(ips):
            try:
                return await super().connect_tcp(
                    ip, port, timeout=timeout, local_address=local_address,
                    socket_options=socket_options,
                )
            except (httpcore.ConnectError, httpcore.ConnectTimeout):
                if index == len(ips) - 1:
                    raise


class WebhookTransport(httpx.AsyncHTTPTransport):
    def __init__(self, allow_local_receiver: bool = False):
        super().__init__(trust_env=False)
        self._pool = httpcore.AsyncConnectionPool(
            ssl_context=ssl.create_default_context(),
            network_backend=ValidatedNetworkBackend(allow_local_receiver),
        )
