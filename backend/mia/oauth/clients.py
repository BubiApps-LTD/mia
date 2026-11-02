# SPDX-License-Identifier: AGPL-3.0-only

"""OAuth clients as the authorization server sees them (P10.01, P10.02).

The server asks a ``ClientLookup`` for a ``client_id``. The app installs ``mia.oauth.registry.client_lookup``:
an https ``client_id`` is a Client ID Metadata Document (``mia.oauth.cimd``, fetched through the restricted
fetcher), any other one a client registered in the panel or, opt-in, through DCR (``oauth_clients``). Without
a lookup no client is known, so no authorization can start (fail closed).
"""

import hashlib
import hmac
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from urllib.parse import urlsplit

__all__ = ["ClientLookup", "OAuthClient", "hash_secret", "no_clients", "redirect_uri_allowed"]


def hash_secret(secret: str) -> str:
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


def redirect_uri_allowed(uri: str) -> bool:
    """https, or http only on a loopback host (OAuth 2.1 §2.3.1 native clients); never a fragment."""
    try:
        parts = urlsplit(uri)
    except ValueError:
        return False
    if parts.fragment or not parts.hostname or parts.username is not None or parts.password is not None:
        return False
    if parts.scheme == "https":
        return True
    return parts.scheme == "http" and parts.hostname in {"127.0.0.1", "localhost", "::1"}


@dataclass(frozen=True)
class OAuthClient:
    """A known client: its redirect URIs (exact match) and, for a confidential client, its secret's hash."""

    client_id: str
    name: str
    redirect_uris: tuple[str, ...]
    secret_hash: str | None = None  # None = public client: PKCE only, token endpoint auth method "none"
    kind: str = "registered"  # registered (panel) / dynamic (RFC 7591) / metadata_document (CIMD)

    @property
    def public(self) -> bool:
        return self.secret_hash is None

    def secret_matches(self, secret: str | None) -> bool:
        if self.secret_hash is None or secret is None:
            return False
        return hmac.compare_digest(self.secret_hash, hash_secret(secret))


ClientLookup = Callable[[str], Awaitable[OAuthClient | None]]


async def no_clients(client_id: str) -> OAuthClient | None:
    """The default lookup before client registration exists: no client is known."""
    return None
