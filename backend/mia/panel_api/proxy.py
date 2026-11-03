# SPDX-License-Identifier: AGPL-3.0-only

"""Trusted reverse proxies (P2.15, S-06, S-09): which peers may set the client address and scheme.

Remote access goes over HTTPS at a reverse proxy (S-09), so every request reaches MIA from the proxy (or the
Docker gateway in front of it). Without this setting the login rate limit would put every visitor in the
proxy's bucket. ``$MIA_TRUSTED_PROXIES`` lists the proxy addresses (comma-separated IPs or CIDR networks);
only a request whose direct peer is listed has its ``X-Forwarded-For`` and ``X-Forwarded-Proto`` honoured.
Empty (the default) trusts no one: forwarded headers are ignored. ``*`` is refused: it would let any client
pick its own address and escape the rate limit. The image starts uvicorn with ``--no-proxy-headers`` so this
is the only switch.
"""

import ipaddress
import os

from fastapi import FastAPI
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

__all__ = ["TRUSTED_PROXIES_ENV", "parse_trusted_proxies", "trust_proxies", "trusted_proxies"]

TRUSTED_PROXIES_ENV = "MIA_TRUSTED_PROXIES"


def parse_trusted_proxies(value: str) -> list[str]:
    """The normalized proxy entries of ``value``; a malformed entry or ``*`` stops startup.

    A CIDR with host bits set (``172.17.0.1/16``, the gateway written with its prefix) becomes its network
    (``172.17.0.0/16``, P2.17): uvicorn parses networks strictly and would keep it as a literal that
    matches nothing.
    """
    entries = [item.strip() for item in value.split(",") if item.strip()]
    normalized: list[str] = []
    for entry in entries:
        try:
            if "/" in entry:
                normalized.append(str(ipaddress.ip_network(entry, strict=False)))
            else:
                normalized.append(str(ipaddress.ip_address(entry)))
        except ValueError:
            raise ValueError(
                f"{TRUSTED_PROXIES_ENV}: {entry!r} is not an IP address or CIDR network"
            ) from None
    return normalized


def trusted_proxies() -> list[str]:
    """The trusted proxies from ``$MIA_TRUSTED_PROXIES``; empty when unset."""
    return parse_trusted_proxies(os.environ.get(TRUSTED_PROXIES_ENV, ""))


def trust_proxies(app: FastAPI, proxies: list[str]) -> None:
    """Honour forwarded headers from ``proxies`` only; nothing is installed for an empty list."""
    if proxies:
        app.add_middleware(ProxyHeadersMiddleware, trusted_hosts=proxies)
