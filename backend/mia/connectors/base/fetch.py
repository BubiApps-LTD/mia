# SPDX-License-Identifier: AGPL-3.0-only

"""The restricted fetcher: one small JSON document from a URL an outside party chose (S-11).

Used for OAuth Client ID Metadata Documents (``mia.oauth.cimd``, P10.02): the authorization server learns a
client's ``client_id`` URL from an unauthenticated request, so the fetch is an SSRF surface. It is separate
from the connector client (no ``egress_domains``: the host is the client's own) and narrower:

- ``GET`` only, ``https`` on port 443 only, no user info, no fragment;
- every resolved address must be public (``mia.net.ssrf``); the transport connects only to the checked
  addresses (no second lookup, DNS rebinding);
- no redirect is followed and no credential, cookie or extra header is ever sent;
- a short timeout, a body cap (``MAX_DOCUMENT_BYTES``) read as a stream, a JSON object of a JSON media type,
  status 200 only.

Every refusal is ``FetchRefused`` with a reason; nothing else escapes.
"""

import json
from collections.abc import Mapping
from typing import Final
from urllib.parse import urlsplit

from mia.connectors.base.http import HttpxTransport, Request, ResponseTooLarge, Transport, TransportFailure
from mia.net.ssrf import SsrfRejectedError

__all__ = ["FETCH_TIMEOUT_SECONDS", "MAX_DOCUMENT_BYTES", "FetchRefused", "RestrictedFetcher"]

MAX_DOCUMENT_BYTES: Final = 5 * 1024
FETCH_TIMEOUT_SECONDS: Final = 5.0
_ACCEPT: Final = "application/json"


class FetchRefused(Exception):  # noqa: N818 - an outcome, like EgressRefused
    """The URL, a resolved address or the answer is not acceptable; ``str(exc)`` says why."""


def _media_type(headers: Mapping[str, str]) -> str:
    lowered = {k.lower(): v for k, v in headers.items()}
    return lowered.get("content-type", "").split(";", 1)[0].strip().lower()


def check_fetch_url(url: str) -> None:
    """The static rules, before any name lookup: https, port 443, a host, no user info or fragment."""
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError as exc:
        raise FetchRefused(f"malformed URL: {exc}") from exc
    if parts.scheme != "https":
        raise FetchRefused(f"scheme {parts.scheme or '(none)'!r} is not https")
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise FetchRefused("user info in URL")
    if port not in (None, 443):
        raise FetchRefused(f"port {port} is not allowed")
    if not parts.hostname:
        raise FetchRefused("no host")
    if parts.fragment or "#" in url:
        raise FetchRefused("fragment in URL")


class RestrictedFetcher:
    """Fetches one JSON object per call under the rules above."""

    def __init__(self, transport: Transport | None = None, *, max_bytes: int = MAX_DOCUMENT_BYTES) -> None:
        self._transport = transport or HttpxTransport(timeout=FETCH_TIMEOUT_SECONDS, max_body=max_bytes)
        self._max_bytes = max_bytes

    async def get_json(self, url: str) -> dict[str, object]:
        check_fetch_url(url)
        try:
            raw = await self._transport(Request("GET", url, {"Accept": _ACCEPT}))
        except SsrfRejectedError as exc:
            raise FetchRefused(str(exc)) from exc
        except ResponseTooLarge as exc:
            raise FetchRefused(str(exc)) from exc
        except TransportFailure as exc:
            raise FetchRefused(f"the document could not be fetched ({exc})") from exc
        if 300 <= raw.status < 400:
            raise FetchRefused(f"HTTP {raw.status}: redirects are not followed")
        if raw.status != 200:
            raise FetchRefused(f"HTTP {raw.status}")
        media = _media_type(getattr(raw, "headers", None) or {})
        if media != _ACCEPT and not (media.startswith("application/") and media.endswith("+json")):
            raise FetchRefused(f"media type {media or '(none)'!r} is not JSON")
        body = raw.body
        if isinstance(body, Mapping):  # a fake transport's decoded answer
            body = json.dumps(body).encode("utf-8")
        if not isinstance(body, bytes | bytearray):
            raise FetchRefused("the answer has no body")
        if len(body) > self._max_bytes:
            raise FetchRefused(f"the answer is longer than {self._max_bytes} bytes")
        try:
            decoded = json.loads(bytes(body).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise FetchRefused("the answer is not JSON") from exc
        if not isinstance(decoded, dict):
            raise FetchRefused("the answer is not a JSON object")
        return decoded
