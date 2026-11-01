# SPDX-License-Identifier: AGPL-3.0-only

"""OAuth Client ID Metadata Documents (CIMD, draft-ietf-oauth-client-id-metadata-document; P10.02, S-11).

A client whose ``client_id`` is an https URL publishes its metadata at that URL. MIA fetches it only through
the restricted fetcher (``mia.connectors.base.fetch``: https on 443, public addresses only and pinned, no
redirect, no credential, 5 KB, 5 seconds) and accepts it only when:

- the URL is a valid CIMD ``client_id``: https, a path other than ``/``, no ``.``/``..`` segment, no query, no
  fragment, no user info, at most ``CLIENT_ID_MAX`` characters;
- the document is a JSON object whose ``client_id`` equals the URL exactly;
- it has 1..``MAX_REDIRECT_URIS`` ``redirect_uris``, each allowed (https, or http on loopback; no fragment);
- it carries no ``client_secret``/``client_secret_expires_at`` and its ``token_endpoint_auth_method`` is
  ``none`` or absent (a public client; PKCE is what binds it);
- ``client_name`` (optional, untrusted text, S-10) is at most ``NAME_MAX`` characters of printable text.

Results are cached in memory (accepted ``CACHE_TTL``, refused ``NEGATIVE_TTL``, at most ``CACHE_MAX``
entries) and at most ``CONCURRENT_FETCHES`` documents are fetched at once, so an anonymous caller cannot turn
the server into a fetch amplifier.
"""

import asyncio
import logging
import time
from collections import OrderedDict
from collections.abc import Callable
from typing import Final
from urllib.parse import urlsplit

from mia.connectors.base.fetch import FetchRefused, RestrictedFetcher
from mia.oauth.clients import OAuthClient, redirect_uri_allowed

__all__ = ["CimdResolver", "MetadataRefused", "client_from_document", "is_metadata_client_id"]

log = logging.getLogger(__name__)

CLIENT_ID_MAX: Final = 512
NAME_MAX: Final = 100
MAX_REDIRECT_URIS: Final = 10
REDIRECT_URI_MAX: Final = 2048
CACHE_TTL: Final = 600.0
NEGATIVE_TTL: Final = 60.0
CACHE_MAX: Final = 256
CONCURRENT_FETCHES: Final = 4
METADATA_DOCUMENT: Final = "metadata_document"
_FORBIDDEN_FIELDS: Final = ("client_secret", "client_secret_expires_at")


class MetadataRefused(ValueError):  # noqa: N818 - an outcome
    """The client ID or its document is not acceptable."""


def is_metadata_client_id(client_id: str) -> bool:
    """A client ID in URL form is a CIMD client (validated by ``check_client_id``)."""
    return client_id[:6].lower() == "https:"


def check_client_id(client_id: str) -> None:
    if len(client_id) > CLIENT_ID_MAX:
        raise MetadataRefused("the client ID URL is too long")
    try:
        parts = urlsplit(client_id)
    except ValueError as exc:
        raise MetadataRefused(f"malformed client ID URL: {exc}") from exc
    if parts.scheme != "https" or not parts.hostname:
        raise MetadataRefused("the client ID URL must be https with a host")
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise MetadataRefused("user info in the client ID URL")
    if parts.query or "?" in client_id or parts.fragment or "#" in client_id:
        raise MetadataRefused("the client ID URL must not have a query or fragment")
    segments = parts.path.split("/")
    if parts.path in ("", "/") or any(seg in (".", "..") for seg in segments):
        raise MetadataRefused("the client ID URL needs a path without dot segments")
    if any(c.isspace() or not c.isprintable() for c in client_id):
        raise MetadataRefused("the client ID URL has whitespace or control characters")


def _name(document: dict[str, object], client_id: str) -> str:
    name = document.get("client_name")
    if name is None:
        return urlsplit(client_id).hostname or client_id
    if not isinstance(name, str) or not name.strip():
        raise MetadataRefused("client_name must be a non-empty string")
    if len(name) > NAME_MAX or any(not c.isprintable() for c in name):
        raise MetadataRefused(f"client_name must be at most {NAME_MAX} printable characters")
    return name.strip()


def client_from_document(client_id: str, document: dict[str, object]) -> OAuthClient:
    """The client a fetched document describes, or ``MetadataRefused``."""
    if document.get("client_id") != client_id:
        raise MetadataRefused("the document's client_id differs from its URL")
    present = [f for f in _FORBIDDEN_FIELDS if f in document]
    if present:
        raise MetadataRefused(f"a metadata document must not carry {', '.join(present)}")
    method = document.get("token_endpoint_auth_method", "none")
    if method != "none":
        raise MetadataRefused(f"token_endpoint_auth_method {method!r} is not supported (only none)")
    uris = document.get("redirect_uris")
    if not isinstance(uris, list) or not 1 <= len(uris) <= MAX_REDIRECT_URIS:
        raise MetadataRefused(f"redirect_uris must be a list of 1 to {MAX_REDIRECT_URIS} URIs")
    for uri in uris:
        if not isinstance(uri, str) or len(uri) > REDIRECT_URI_MAX or not redirect_uri_allowed(uri):
            raise MetadataRefused("a redirect URI is not https (or http on a loopback host)")
    return OAuthClient(
        client_id=client_id,
        name=_name(document, client_id),
        redirect_uris=tuple(dict.fromkeys(uris)),
        secret_hash=None,
        kind=METADATA_DOCUMENT,
    )


class CimdResolver:
    """Resolves CIMD client IDs through the restricted fetcher, with a bounded cache."""

    def __init__(
        self,
        fetcher: RestrictedFetcher | None = None,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._fetcher = fetcher or RestrictedFetcher()
        self._clock = clock
        self._cache: OrderedDict[str, tuple[float, OAuthClient | None]] = OrderedDict()
        self._slots = asyncio.Semaphore(CONCURRENT_FETCHES)

    def _cached(self, client_id: str) -> tuple[bool, OAuthClient | None]:
        entry = self._cache.get(client_id)
        if entry is None:
            return False, None
        if entry[0] <= self._clock():
            del self._cache[client_id]
            return False, None
        self._cache.move_to_end(client_id)
        return True, entry[1]

    def _store(self, client_id: str, client: OAuthClient | None) -> None:
        ttl = CACHE_TTL if client is not None else NEGATIVE_TTL
        self._cache[client_id] = (self._clock() + ttl, client)
        self._cache.move_to_end(client_id)
        while len(self._cache) > CACHE_MAX:
            self._cache.popitem(last=False)

    async def __call__(self, client_id: str) -> OAuthClient | None:
        try:
            check_client_id(client_id)
        except MetadataRefused:
            return None
        hit, client = self._cached(client_id)
        if hit:
            return client
        async with self._slots:
            hit, client = self._cached(client_id)  # another request may have fetched it meanwhile
            if hit:
                return client
            try:
                client = client_from_document(client_id, await self._fetcher.get_json(client_id))
            except (FetchRefused, MetadataRefused) as exc:
                log.info("client metadata document refused: %s", exc)
                client = None
            self._store(client_id, client)
        return client
