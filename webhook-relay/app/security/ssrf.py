"""
SSRF (Server-Side Request Forgery) protection and URL validation.

Rules:
1. HTTPS only: HTTP, FTP, file://, etc. are rejected.
2. Hostname must be resolvable via DNS.
3. Every resolved IP address is verified against disallowed ranges:
   - Loopback (127.0.0.0/8, ::1, localhost)
   - Private networks (10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16, fc00::/7)
   - Link-local (169.254.0.0/16, fe80::/10 — AWS/GCP/Azure instance metadata)
   - Cloud metadata IP (169.254.169.254, metadata.google.internal)
   - Multicast, reserved, unspecified (0.0.0.0, ::)
   - IPv4-mapped / 6to4 / Teredo / NAT64 IPv6 addresses that embed a private IPv4

The worker also validates and pins resolved IPs at socket creation using
app.security.transport, preventing a second DNS lookup from rebinding the request.
"""

import ipaddress
import socket
from urllib.parse import urlsplit

DISALLOWED_HOSTNAMES = {
    "localhost",
    "metadata.google.internal",
    "instance-data",
}

# NAT64 well-known prefix (RFC 6052). The ipaddress module reports these as "global" whatever
# IPv4 address they embed, so 64:ff9b::7f00:1 (= 127.0.0.1) would slip past is_global.
_NAT64_PREFIX = ipaddress.ip_network("64:ff9b::/96")


class SSRFError(ValueError):
    """Raised when a webhook URL violates SSRF safety constraints."""
    pass


def is_ip_disallowed(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Check if an IP address belongs to any private, loopback, or metadata range."""
    # Unwrap IPv6 forms that embed an IPv4 address (::ffff:a.b.c.d, 6to4, Teredo)
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            return is_ip_disallowed(ip.ipv4_mapped)
        if ip.sixtofour is not None and is_ip_disallowed(ip.sixtofour):
            return True
        if ip.teredo is not None and any(is_ip_disallowed(x) for x in ip.teredo):
            return True
        if ip in _NAT64_PREFIX and is_ip_disallowed(ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)):
            return True

    # Multicast is flagged "global" by the ipaddress module, so check it explicitly.
    if ip.is_multicast or ip.is_unspecified or ip.is_loopback or ip.is_link_local:
        return True

    # Anything that is not a globally routable address is refused. This also covers
    # ranges the older is_private chain missed (e.g. CGNAT 100.64.0.0/10).
    return not ip.is_global


def validate_url_ssrf(
    url: str,
    allow_http_for_dev: bool = False,
    allow_local_receiver: bool = False,
) -> None:
    """
    Validate that a URL is safe from SSRF attacks.

    Raises:
        SSRFError: if scheme is not https, hostname is missing, hostname cannot be
                   resolved, or resolves to any loopback/private/metadata IP.
    """
    if not url or not isinstance(url, str):
        raise SSRFError("URL must be a non-empty string")

    try:
        parsed = urlsplit(url)
        hostname = parsed.hostname
        # Accessing .port validates malformed and out-of-range ports.
        parsed.port
    except ValueError as exc:
        raise SSRFError("URL contains an invalid host or port") from exc
    if parsed.username is not None or parsed.password is not None:
        raise SSRFError("URL must not contain credentials")

    # 1. Scheme check
    scheme = parsed.scheme.lower()
    permit_http = allow_http_for_dev or allow_local_receiver
    if not permit_http and scheme != "https":
        raise SSRFError("Only HTTPS endpoints are permitted")
    if permit_http and scheme not in ("https", "http"):
        raise SSRFError("Only HTTP or HTTPS endpoints are permitted")

    # 2. Hostname check
    if not hostname:
        raise SSRFError("URL must contain a valid host")

    hostname_lower = hostname.lower()
    disallowed = set(DISALLOWED_HOSTNAMES)
    if allow_local_receiver:
        disallowed.discard("localhost")

    if hostname_lower in disallowed:
        raise SSRFError(f"Disallowed hostname: {hostname}")

    # 3. Direct IP check or DNS resolution
    direct_ip = None
    try:
        direct_ip = ipaddress.ip_address(hostname_lower)
    except ValueError:
        pass  # Not a raw IP literal, proceed to DNS resolution

    if direct_ip is not None:
        if str(direct_ip) == "169.254.169.254":
            raise SSRFError(f"URL points to disallowed IP address: {direct_ip}")
        if not allow_local_receiver and is_ip_disallowed(direct_ip):
            raise SSRFError(f"URL points to disallowed IP address: {direct_ip}")
        return

    try:
        # Resolve all addresses (IPv4 and IPv6)
        addr_info = socket.getaddrinfo(hostname, None)
    except socket.gaierror as exc:
        raise SSRFError(f"Cannot resolve hostname '{hostname}': {exc}") from exc

    if not addr_info:
        raise SSRFError(f"No IP addresses resolved for hostname '{hostname}'")

    for entry in addr_info:
        sockaddr = entry[4]
        ip_str = sockaddr[0]
        try:
            ip = ipaddress.ip_address(ip_str)
        except ValueError:
            raise SSRFError(f"Invalid resolved IP address: {ip_str}")

        if str(ip) == "169.254.169.254":
            raise SSRFError(f"URL resolves to disallowed IP address: {ip_str}")
        if not allow_local_receiver and is_ip_disallowed(ip):
            raise SSRFError(f"URL resolves to disallowed IP address: {ip_str}")
