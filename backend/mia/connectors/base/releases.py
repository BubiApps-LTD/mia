# SPDX-License-Identifier: AGPL-3.0-only

"""The opt-in update check's one request (P10.06, U-05): the newest MIA release on GitHub.

The check is off by default (``updates.check``); with it off this module is never called. When on, it sends
one ``GET`` to ``RELEASES_URL`` through the allowlisted base client: its egress allowlist is
``UPDATE_EGRESS`` (``api.github.com`` only), every redirect hop is checked against it, the transport applies
the SSRF policy (S-11) and the body is capped. The request carries no version, no instance id and no
credential: GitHub learns only that some MIA asked (no telemetry, U-05).
"""

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import timedelta
from typing import Final

from mia.connectors.base.errors import ConnectorError, EgressRefused
from mia.connectors.base.http import HttpClient, HttpxTransport, Transport, TransportFailure
from mia.connectors.base.spec import RateLimitSpec

__all__ = ["RELEASES_URL", "UPDATE_EGRESS", "Release", "ReleaseCheckError", "latest_release"]

RELEASES_URL: Final = "https://api.github.com/repos/BubiApps-LTD/mia/releases/latest"
UPDATE_EGRESS: Final = frozenset({"api.github.com"})
MAX_BODY: Final = 256 * 1024
TIMEOUT_SECONDS: Final = 10.0
_RATE: Final = RateLimitSpec(
    requests_per_second=1.0,
    requests_per_hour=None,
    quota_headers=(),
    retry_after_headers=("Retry-After",),
    max_inline_wait=timedelta(seconds=0),
)
_VERSION: Final = re.compile(r"^v?(\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?)$")
_HEADERS: Final = {"Accept": "application/vnd.github+json", "User-Agent": "MIA"}


class ReleaseCheckError(Exception):
    """The newest release could not be learned; ``str(exc)`` says why (never a secret: none is sent)."""


@dataclass(frozen=True)
class Release:
    version: str
    url: str


async def latest_release(transport: Transport | None = None) -> Release:
    """The newest published release (drafts and pre-releases are never "latest" on GitHub)."""
    client = HttpClient(
        UPDATE_EGRESS,
        transport or HttpxTransport(timeout=TIMEOUT_SECONDS, max_body=MAX_BODY),
        rate_limit=_RATE,
    )
    try:
        response = await client.request("GET", RELEASES_URL, headers=_HEADERS)
    except (EgressRefused, ConnectorError, TransportFailure) as exc:
        raise ReleaseCheckError(f"the release feed could not be read ({type(exc).__name__})") from None
    if response.status != 200:
        raise ReleaseCheckError(f"the release feed answered HTTP {response.status}")
    body = response.body
    try:
        data = dict(body) if isinstance(body, Mapping) else json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ReleaseCheckError("the release feed did not answer JSON") from None
    if not isinstance(data, dict):
        raise ReleaseCheckError("the release feed did not answer a JSON object")
    tag = data.get("tag_name")
    match = _VERSION.match(tag) if isinstance(tag, str) else None
    if match is None:
        raise ReleaseCheckError("the newest release has no SemVer tag")
    url = data.get("html_url")
    page = url if isinstance(url, str) and url.startswith("https://github.com/") else ""
    return Release(version=match.group(1), url=page)
