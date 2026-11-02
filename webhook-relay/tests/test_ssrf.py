"""
Milestone 3 — SSRF protection tests.

Verifies that:
- Non-HTTPS URLs are rejected
- Loopback addresses (localhost, 127.0.0.1, ::1) are rejected
- Private networks (10.x, 172.16-31.x, 192.168.x) are rejected
- Link-local and cloud metadata IPs (169.254.169.254) are rejected
- Hostnames resolving to private/loopback IPs via DNS are rejected
- Valid public HTTPS URLs pass validation
"""

import socket
import pytest

from app.security.ssrf import SSRFError, validate_url_ssrf


def test_ssrf_rejects_non_https():
    with pytest.raises(SSRFError, match="Only HTTPS"):
        validate_url_ssrf("http://example.com/webhook")

    with pytest.raises(SSRFError, match="Only HTTPS"):
        validate_url_ssrf("ftp://example.com/webhook")

    with pytest.raises(SSRFError, match="Only HTTPS"):
        validate_url_ssrf("file:///etc/passwd")


def test_ssrf_rejects_localhost_hostname():
    with pytest.raises(SSRFError, match="Disallowed hostname"):
        validate_url_ssrf("https://localhost/webhook")

    with pytest.raises(SSRFError, match="Disallowed hostname"):
        validate_url_ssrf("https://metadata.google.internal/computeMetadata")


def test_ssrf_rejects_raw_loopback_ips():
    with pytest.raises(SSRFError, match="disallowed IP"):
        validate_url_ssrf("https://127.0.0.1/webhook")

    with pytest.raises(SSRFError, match="disallowed IP"):
        validate_url_ssrf("https://127.0.1.1/webhook")


def test_ssrf_rejects_raw_private_ips():
    # 10.0.0.0/8
    with pytest.raises(SSRFError, match="disallowed IP"):
        validate_url_ssrf("https://10.0.0.1/webhook")

    # 172.16.0.0/12
    with pytest.raises(SSRFError, match="disallowed IP"):
        validate_url_ssrf("https://172.16.0.5/webhook")

    # 192.168.0.0/16
    with pytest.raises(SSRFError, match="disallowed IP"):
        validate_url_ssrf("https://192.168.1.100/webhook")


def test_ssrf_rejects_cloud_metadata_ip():
    with pytest.raises(SSRFError, match="disallowed IP"):
        validate_url_ssrf("https://169.254.169.254/latest/meta-data")


def test_ssrf_rejects_hostname_resolving_to_private_ip(monkeypatch):
    """Even if the hostname looks innocent, DNS resolution must be checked."""
    def fake_getaddrinfo(host, port, *args, **kwargs):
        # Pretend attacker-controlled.com resolves to 127.0.0.1
        return [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))
        ]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)

    with pytest.raises(SSRFError, match="disallowed IP"):
        validate_url_ssrf("https://innocent-looking-domain.com/webhook")


def test_ssrf_rejects_unresolvable_hostname(monkeypatch):
    def fake_getaddrinfo_fail(host, port, *args, **kwargs):
        raise socket.gaierror(-2, "Name or service not known")

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo_fail)

    with pytest.raises(SSRFError, match="Cannot resolve hostname"):
        validate_url_ssrf("https://this-domain-does-not-exist-xyz1234567.com/webhook")


def test_ssrf_allows_public_https_endpoint(monkeypatch):
    """A valid HTTPS URL resolving to a public IP address passes validation."""
    def fake_getaddrinfo_public(host, port, *args, **kwargs):
        # 93.184.216.34 is example.com's public IP
        return [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo_public)

    # Should not raise
    validate_url_ssrf("https://api.example.com/webhooks")
