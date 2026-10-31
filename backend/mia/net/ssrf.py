# SPDX-License-Identifier: AGPL-3.0-only

"""SSRF policy for outbound URLs (S-11), enforced by ssrf:test.

- Only ``https`` URLs with a host name; no user info in the URL; numeric host forms other than a
  canonical IP literal (``2130706433``, ``0x7f.1``, ``0177.0.0.1``, ``127.1``) are rejected.
- The host is resolved once by the caller's resolver; every resolved address must be public. Loopback,
  private, link-local (cloud metadata), shared, reserved, multicast and unspecified addresses are
  blocked, including IPv4 addresses embedded in IPv6 (mapped, 6to4, Teredo, NAT64).
- The caller connects only to the returned, already validated addresses (DNS rebinding: no second
  lookup between check and connect).
- Each redirect hop is checked like a new URL; credentials are forwarded only when scheme, host and
  port stay the same.
"""

import ipaddress
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

Resolver = Callable[[str], Sequence[str]]
"""Return every address the host resolves to (e.g. built on ``socket.getaddrinfo``)."""

IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address

_NUMERIC_HOST = re.compile(r"^(0x[0-9a-f]*|[0-9]+)(\.(0x[0-9a-f]*|[0-9]+))*\.?$")
_NAT64 = ipaddress.ip_network("64:ff9b::/96")
_BLOCKED_HOSTS = frozenset({"localhost", "localhost.localdomain", "metadata.google.internal"})


class SsrfRejectedError(ValueError):
    """The URL or one of its resolved addresses is not allowed."""


@dataclass(frozen=True)
class CheckedUrl:
    url: str
    host: str
    port: int
    addresses: tuple[str, ...]  # connect only to these


@dataclass(frozen=True)
class CheckedRedirect:
    target: CheckedUrl
    forward_credentials: bool


def _embedded_ipv4(ip: ipaddress.IPv6Address) -> ipaddress.IPv4Address | None:
    if ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    if ip.sixtofour is not None:
        return ip.sixtofour
    if ip.teredo is not None:
        return ip.teredo[1]
    if ip in _NAT64:
        return ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
    return None


def blocked_reason(address: str) -> str | None:
    """Why ``address`` may not be connected to, or ``None`` when it is a public unicast address."""
    try:
        ip: IPAddress = ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError:
        return f"not an IP address: {address!r}"
    if isinstance(ip, ipaddress.IPv6Address):
        inner = _embedded_ipv4(ip)
        if inner is not None:
            reason = blocked_reason(str(inner))
            return f"embedded {inner}: {reason}" if reason else None
    for flag in ("is_unspecified", "is_loopback", "is_link_local", "is_multicast", "is_reserved"):
        if getattr(ip, flag):
            return f"{ip} {flag.removeprefix('is_').replace('_', '-')}"
    if not ip.is_global:
        return f"{ip} not global (private or special-purpose)"
    return None


def check_url(url: str, resolve: Resolver) -> CheckedUrl:
    """Validate ``url`` and return it with the addresses the caller may connect to."""
    try:
        parts = urlsplit(url)
        port = parts.port or 443
    except ValueError as exc:
        raise SsrfRejectedError(f"malformed URL: {exc}") from exc
    if parts.scheme.lower() != "https":
        raise SsrfRejectedError(f"scheme {parts.scheme or '(none)'!r} is not https")
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise SsrfRejectedError("user info in URL")
    host = (parts.hostname or "").lower()
    if not host:
        raise SsrfRejectedError("no host")
    if any(c in host for c in "\\%") or not host.isascii():
        raise SsrfRejectedError(f"host {host!r} has escaped or non-ASCII characters")
    try:
        literal: IPAddress | None = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is None and _NUMERIC_HOST.match(host):
        raise SsrfRejectedError(f"non-canonical numeric host {host!r}")
    if host.rstrip(".") in _BLOCKED_HOSTS or host.rstrip(".").endswith(".localhost"):
        raise SsrfRejectedError(f"host {host!r} is local")
    addresses = (str(literal),) if literal is not None else tuple(resolve(host))
    if not addresses:
        raise SsrfRejectedError(f"host {host!r} does not resolve")
    for address in addresses:
        reason = blocked_reason(address)
        if reason:
            raise SsrfRejectedError(f"host {host!r} resolves to a blocked address: {reason}")
    return CheckedUrl(url=url, host=host.rstrip("."), port=port, addresses=addresses)


def check_redirect(origin: CheckedUrl, location: str, resolve: Resolver) -> CheckedRedirect:
    """Validate one redirect hop from ``origin`` to ``location`` (absolute or relative)."""
    target = check_url(urljoin(origin.url, location), resolve)
    same_origin = (target.host, target.port) == (origin.host, origin.port)
    return CheckedRedirect(target=target, forward_credentials=same_origin)
