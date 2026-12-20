"""Anti-SSRF URL validation helpers for upstream CCTV requests."""
from __future__ import annotations

import ipaddress
import socket
from urllib.parse import SplitResult, urlsplit


class SsrfBlockedError(ValueError):
    """Raised when an upstream CCTV URL violates SSRF safety rules."""


def _assert_public_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address, host: str) -> None:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if (
        not ip.is_global
        or ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_reserved
        or ip.is_multicast
        or ip.is_unspecified
    ):
        raise SsrfBlockedError(f"Blocked non-public IP for upstream host {host!r}: {ip}")


def validate_upstream_url(url: str, *, resolve_dns: bool = False) -> SplitResult:
    """Validate that an upstream CCTV URL uses http/https and targets only public hosts."""
    if not url or not isinstance(url, str):
        raise SsrfBlockedError("Empty upstream URL")
    parts = urlsplit(url.strip())
    if parts.scheme.lower() not in ("http", "https"):
        raise SsrfBlockedError(f"Disallowed URL scheme: {parts.scheme!r}")
    if parts.username is not None or parts.password is not None:
        raise SsrfBlockedError("Credentials in upstream URL are not allowed")
    hostname = (parts.hostname or "").strip().lower().rstrip(".")
    if not hostname:
        raise SsrfBlockedError("Missing hostname in upstream URL")

    if (
        hostname == "localhost"
        or hostname.endswith(".localhost")
        or hostname.endswith(".local")
        or hostname.endswith(".internal")
    ):
        raise SsrfBlockedError(f"Blocked internal hostname: {hostname!r}")

    try:
        literal_ip = ipaddress.ip_address(hostname)
    except ValueError:
        literal_ip = None

    if literal_ip is not None:
        _assert_public_ip(literal_ip, hostname)
        return parts

    if resolve_dns:
        port = parts.port or (443 if parts.scheme.lower() == "https" else 80)
        try:
            infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
        except OSError as exc:
            raise SsrfBlockedError(f"DNS lookup failed for {hostname!r}: {exc}") from exc
        if not infos:
            raise SsrfBlockedError(f"DNS returned no addresses for {hostname!r}")
        for info in infos:
            ip_str = info[4][0]
            try:
                resolved_ip = ipaddress.ip_address(ip_str)
            except ValueError as exc:
                raise SsrfBlockedError(f"Invalid resolved IP {ip_str!r} for {hostname!r}") from exc
            _assert_public_ip(resolved_ip, hostname)

    return parts
