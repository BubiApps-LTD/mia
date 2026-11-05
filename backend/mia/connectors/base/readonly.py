# SPDX-License-Identifier: AGPL-3.0-only

"""Read-only guard for owner accounts (P4.19): ``mia dev live-check`` and ``mia dev record``.

Both developer commands run against the maintainer's live production accounts, where only read calls are
allowed. They send every request through :class:`ReadOnlyTransport`, which passes ``GET`` and ``HEAD`` and
the explicit read-only ``POST`` calls of the connector (``READ_POSTS``: token exchanges, report queries,
read sessions) and refuses every other method or path with :class:`WriteRefused` before the request
reaches the inner transport, so it never leaves the process. A ``GET`` that changes state at the source
(RevenueCat v1 ``GET /v1/subscribers/<id>`` creates the customer) is refused too (``REFUSED_READS``).

A stream that can only be read after a write (App Store Connect Analytics Reports need a report request,
Google Play releases are read inside an edit) is never called by the two commands: ``WRITE_STREAMS`` names
it with the reason, and the live check reports it as skipped.

The table is keyed by connector id and holds plain host and path patterns, so the base layer imports no
connector. A connector cannot widen its own allowlist; a new read POST is added here, reviewed, and the
record tests of every connector's fake API prove the table covers its pull.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final
from urllib.parse import unquote, urlsplit

from mia.connectors.base.errors import ConnectorError
from mia.connectors.base.http import Request, ResponseLike, Transport

READ_METHODS: Final = frozenset({"GET", "HEAD"})


class WriteRefused(ConnectorError):  # noqa: N818 - an error kind name, like EgressRefused
    """The read-only guard refused a call that is not a known read; nothing was sent."""


@dataclass(frozen=True, slots=True)
class Call:
    """One method on one host whose URL path fully matches ``path`` (a regular expression)."""

    method: str
    host: str
    path: str
    why: str

    def matches(self, method: str, host: str, path: str, *, ignore_case: bool = False) -> bool:
        flags = re.IGNORECASE if ignore_case else 0
        return (
            method == self.method and host == self.host and re.fullmatch(self.path, path, flags) is not None
        )


@dataclass(frozen=True, slots=True)
class SkippedStream:
    stream: str
    reason: str


_SEGMENT: Final = r"[^/]+"
_GOOGLE_TOKEN: Final = Call("POST", "oauth2.googleapis.com", "/token", "OAuth token exchange")

READ_POSTS: Final[Mapping[str, tuple[Call, ...]]] = {
    "admob": (
        _GOOGLE_TOKEN,
        Call(
            "POST",
            "admob.googleapis.com",
            rf"/v1/accounts/{_SEGMENT}/(networkReport|mediationReport):generate",
            "report query",
        ),
    ),
    "adapty": (
        Call(
            "POST",
            "api-admin.adapty.io",
            "/api/v1/client-api/metrics/analytics/",
            "Analytics Export query",
        ),
    ),
    "apple_ads": (
        Call("POST", "appleid.apple.com", "/auth/oauth2/token", "OAuth client-credentials token"),
        Call("POST", "api.ads.apple.com", "/v1/reports/apps/(campaigns|searchterms)/query", "report query"),
        Call(
            "POST",
            "api.ads.apple.com",
            "/v1/insights/apps/(impression-share|search-term-popularity)/query",
            "impression share and search term popularity query (P11.21)",
        ),
        Call("POST", "api.ads.apple.com", "/v1/change-history/query", "change history query (P11.22)"),
        Call(
            "POST",
            "api.ads.apple.com",
            "/v1/(campaigns|adgroups|keywords|negative-keywords)/query",
            "entity list query (P11.20)",
        ),
    ),
    "bigquery_bridge": (
        _GOOGLE_TOKEN,
        Call(
            "POST",
            "bigquerystorage.googleapis.com",
            rf"/v1/projects/{_SEGMENT}/datasets/{_SEGMENT}/tables/{_SEGMENT}",
            "Storage Read API read session",
        ),
    ),
    "ga4": (
        _GOOGLE_TOKEN,
        Call(
            "POST", "analyticsdata.googleapis.com", rf"/v1beta/properties/{_SEGMENT}:runReport", "runReport"
        ),
        Call(
            "POST",
            "analyticsdata.googleapis.com",
            rf"/v1alpha/properties/{_SEGMENT}:runFunnelReport",
            "runFunnelReport",
        ),
    ),
    "google_ads": (
        _GOOGLE_TOKEN,
        Call(
            "POST",
            "googleads.googleapis.com",
            rf"/v26/customers/{_SEGMENT}/googleAds:(searchStream|search)",
            "GAQL query",
        ),
    ),
    "google_play": (
        _GOOGLE_TOKEN,
        Call(
            "POST",
            "playdeveloperreporting.googleapis.com",
            rf"/v1beta1/apps/{_SEGMENT}/[A-Za-z]+MetricSet:query",
            "vitals metric set query",
        ),
    ),
    "meta_ads": (
        Call(
            "POST",
            "graph.facebook.com",
            r"/v26\.0/act_[0-9]+/insights",
            "asynchronous insights report run (a report job, no ad-account change)",
        ),
    ),
    "superwall": (
        Call("POST", "api.superwall.com", rf"/v2/organizations/{_SEGMENT}/query", "read-only SQL query"),
    ),
    "tiktok_ads": (
        Call(
            "POST",
            "business-api.tiktok.com",
            "/open_api/v1.3/report/task/create/",
            "asynchronous report task (a report job, no ad-account change)",
        ),
    ),
}
"""Connector id → the only non-GET calls the two commands may send for it. Absent means none."""

REFUSED_READS: Final[Mapping[str, tuple[Call, ...]]] = {
    "revenuecat": (
        Call("GET", "api.revenuecat.com", r"/v1/subscribers(/.*)?", "v1 GET subscriber creates the customer"),
    ),
}
"""Connector id → GET calls that change state at the source and are refused like a write."""

WRITE_STREAMS: Final[Mapping[str, tuple[SkippedStream, ...]]] = {
    "app_store_connect": (
        SkippedStream(
            "analytics_engagement_daily, analytics_downloads_daily",
            "Analytics Reports need a report request: POST /v1/analyticsReportRequests creates one on the "
            "account",
        ),
    ),
    "google_play": (
        SkippedStream(
            "releases",
            "track releases are read inside an edit: POST …/edits opens one and DELETE removes it",
        ),
    ),
    "bigquery_bridge": (
        SkippedStream(
            "events (extract fallback)",
            "an extract job (POST …/jobs) writes Parquet files into the bucket; only read sessions run",
        ),
    ),
}
"""Connector id → streams the two commands skip because reading them needs a write, with the reason."""


def skipped_streams(connector_id: str) -> tuple[SkippedStream, ...]:
    return WRITE_STREAMS.get(connector_id, ())


def transport_path(path: str) -> str:
    """The path the transport sends: literal ``.``/``..`` segments removed before anything is decoded.

    The same order as HTTPX (RFC 3986 section 5.2.4 on the raw path): an encoded ``%2e%2e`` is an ordinary
    segment here, and a literal ``..`` removes the segment before it even when that one is encoded."""
    components = path.split("/")
    if "." not in components and ".." not in components:
        return path
    out: list[str] = []
    for component in components:
        if component == "..":
            if out and out != [""]:
                out.pop()
        elif component != ".":
            out.append(component)
    return "/".join(out)


def canonical_path(path: str) -> str:
    """The path the source resolves: dot segments removed as the transport does, then percent escapes
    decoded, repeated slashes merged and the dot segments the decoding revealed removed.

    HTTPX removes literal ``.``/``..`` segments before it sends a request and a server decodes escapes,
    so the guard never decides on the literal string alone (RFC 3986 section 5.2.4)."""
    return _decoded_path(transport_path(path))


def _decoded_path(path: str) -> str:
    path = re.sub(r"/{2,}", "/", "/" + unquote(path).lstrip("/"))
    out: list[str] = []
    for segment in path.split("/")[1:]:
        if segment == "..":
            if out:
                out.pop()
        elif segment != ".":
            out.append(segment)
    trailing = "/" if path.rsplit("/", 1)[-1] in {".", ".."} and out else ""
    return "/" + "/".join(out) + trailing


def _ambiguous(path: str) -> bool:
    """Whether the transport-first and decode-first readings of ``path`` name different resources."""
    return canonical_path(path) != _decoded_path(path)


def allowed(connector_id: str, method: str, url: str) -> bool:
    """Whether the guard lets ``method url`` of ``connector_id`` through.

    The decision is taken on the canonical host (lower case, trailing dot removed, as the egress check
    accepts it) and path (:func:`canonical_path`, in the transport's normalization order). A path whose
    reading depends on that order (an encoded dot segment next to a literal one) is refused for every
    method. A read is refused when its raw, sent or canonical form matches a refused read, ignoring case;
    a read POST passes only when its URL is already canonical and matches an allowlisted call exactly."""
    method = method.upper()
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    raw_host = (parts.hostname or "").lower()
    host = raw_host.rstrip(".")
    raw_path = parts.path or "/"
    if _ambiguous(raw_path):
        return False
    sent = transport_path(raw_path)
    path = canonical_path(raw_path)
    if method in READ_METHODS:
        return not any(
            c.matches("GET", host, p, ignore_case=True)
            for c in REFUSED_READS.get(connector_id, ())
            for p in (raw_path, sent, unquote(sent), path)
        )
    if raw_host != host or raw_path != path:
        return False
    return any(c.matches(method, host, path) for c in READ_POSTS.get(connector_id, ()))


class ReadOnlyTransport:
    """Passes the read calls of one connector to ``inner``; refuses everything else before it is sent.

    ``refused`` keeps ``METHOD host/path`` of every refused call (never the query string or a header)."""

    def __init__(self, inner: Transport, connector_id: str) -> None:
        self._inner = inner
        self.connector_id = connector_id
        self.refused: list[str] = []

    async def __call__(self, request: Request) -> ResponseLike:
        if not allowed(self.connector_id, request.method, request.url):
            parts = urlsplit(request.url)
            where = f"{request.method.upper()} {parts.hostname or ''}{parts.path}"
            self.refused.append(where)
            raise WriteRefused(
                f"read-only guard: {where} is not a read call of {self.connector_id} (owner accounts are "
                "read-only; nothing was sent)"
            )
        return await self._inner(request)
