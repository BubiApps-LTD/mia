# SPDX-License-Identifier: AGPL-3.0-only

"""The only HTTP client a connector may use (T-07), with the egress allowlist built in (U-05).

``HttpClient`` is async (connectors use httpx async, blueprint §7). It checks every request and every
redirect hop against the connector's ``egress_domains`` before the transport sees it, paces requests
through the connection's ``RequestBucket``, retries by the retry table and maps every failure to a
shared error kind. ``HttpxTransport`` is the network transport: it applies the SSRF policy (S-11,
``mia.net.ssrf``) to the resolved addresses and connects only to them, with TLS verified against the
original host name. Tests pass a fake transport instead.
"""

import asyncio
import json
import logging
import re
import socket
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any, Protocol
from urllib.parse import urlencode, urljoin, urlsplit, urlunsplit

import httpx

from mia.connectors.base.errors import (
    AuthError,
    BadResponse,
    ConnectorError,
    EgressRefused,
    PermissionMissing,
    RateLimited,
    RequestRejected,
    TransientError,
)
from mia.connectors.base.ratelimit import RequestBucket, Sleep
from mia.connectors.base.retry import RETRY_TABLE, Outcome, backoff_delay, classify, requested_wait
from mia.connectors.base.spec import RateLimitSpec
from mia.net.ssrf import Resolver, SsrfRejectedError, check_url
from mia.vault.redact import REDACTOR

log = logging.getLogger(__name__)

DEFAULT_RATE_LIMIT = RateLimitSpec(
    requests_per_second=5.0,
    requests_per_hour=None,
    quota_headers=(),
    retry_after_headers=("Retry-After", "RateLimit-Reset"),
    max_inline_wait=timedelta(seconds=60),
)
# Pacing of a client over a fake transport (fixtures, contract tests): nothing to protect.
UNPACED = RateLimitSpec(
    requests_per_second=1_000_000.0,
    requests_per_hour=None,
    quota_headers=(),
    retry_after_headers=("Retry-After", "RateLimit-Reset"),
    max_inline_wait=timedelta(seconds=60),
)
MAX_REDIRECTS = 5
# Headers that carry a credential; they are dropped when a redirect leaves the origin.
CREDENTIAL_HEADERS = frozenset(
    {"authorization", "proxy-authorization", "cookie", "x-api-key", "api-key", "access-token"}
)
"""Dropped when a redirect leaves the origin (``Access-Token``: TikTok API for Business, P6.04)."""


@dataclass(frozen=True, slots=True)
class Request:
    method: str
    url: str
    headers: Mapping[str, str] = field(default_factory=dict)
    content: bytes | None = None
    once: bool = False
    """A write (``HttpClient.send_once``): the transport may move to the next address only when the
    connection was never made; once the request may have reached the source it is not sent again."""


@dataclass(frozen=True, slots=True)
class Response:
    status: int
    body: bytes | Mapping[str, object]  # raw bytes, or an already decoded JSON object (fake transports)
    headers: Mapping[str, str] = field(default_factory=dict)


class ResponseLike(Protocol):
    @property
    def status(self) -> int: ...

    @property
    def body(self) -> Any: ...


Transport = Callable[[Request], Awaitable[ResponseLike]]


class TransportFailure(Exception):  # noqa: N818 - a transport outcome, mapped to TransientError
    """The transport could not complete the exchange (timeout, refused or reset connection)."""


class ResponseTooLarge(TransportFailure):
    """The answer's body is longer than the transport's ``max_body`` (the rest is never read)."""


def host_allowed(host: str, egress_domains: frozenset[str]) -> bool:
    """Exact names match themselves; ``*.example.com`` matches any subdomain, not the apex."""
    host = host.lower().rstrip(".")
    for domain in egress_domains:
        if domain.startswith("*."):
            if host.endswith(domain[1:]) and host != domain[2:]:
                return True
        elif host == domain:
            return True
    return False


MAX_REASON_CHARS = 300
"""A vendor reason kept on an error is cut to this many characters (P11.38)."""
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_BEARER = re.compile(r"(?i)\b(bearer|basic)\s+[\w.~+/=-]+")
_QUERY_SECRET = re.compile(
    r"(?i)\b(access_token|refresh_token|id_token|token|key|api_key|apikey|client_secret|secret|password|"
    r"signature|sig|code)=[^&\s\"']+"
)
_TOP_LEVEL_MESSAGE_KEYS = ("message", "error_description", "error_message", "detail", "title")


def _text(value: object) -> str | None:
    return value.strip() or None if isinstance(value, str) else None


def _first_error_code(details: object) -> str | None:
    """Google Ads' ``details[].errors[].errorCode``: its first key and value (``queryError: BAD_VALUE``)."""
    if not isinstance(details, list):
        return None
    for detail in details:
        errors = detail.get("errors") if isinstance(detail, Mapping) else None
        for item in errors if isinstance(errors, list) else ():
            code = item.get("errorCode") if isinstance(item, Mapping) else None
            if isinstance(code, Mapping) and code:
                key, value = next(iter(code.items()))
                return f"{key}: {value}" if isinstance(value, str | int) else str(key)
        reason = detail.get("reason") if isinstance(detail, Mapping) else None
        if isinstance(reason, str) and reason:
            return reason  # google.rpc.ErrorInfo (Play Developer Reporting, Android Publisher)
    return None


def _reason_of(decoded: object) -> str | None:
    if isinstance(decoded, list) and decoded:
        decoded = decoded[0]  # Google Ads searchStream answers an error as a one-element list
    if isinstance(decoded, str):
        return _text(decoded.splitlines()[0] if decoded else "")
    if not isinstance(decoded, Mapping):
        return None
    error = decoded.get("error")
    if isinstance(error, Mapping):  # Google APIs: {"error": {"code", "message", "status", "details"}}
        parts = [
            _text(error.get("status")),
            _text(error.get("message")),
            _first_error_code(error.get("details")),
        ]
        found = [p for p in parts if p]
        if found:
            return " ".join(found[:1]) + (": " + " | ".join(found[1:]) if found[1:] else "")
        decoded = error
    for key in _TOP_LEVEL_MESSAGE_KEYS:
        if text := _text(decoded.get(key)):
            return text
    if text := _text(decoded.get("error")):
        return text
    errors = decoded.get("errors")
    if isinstance(errors, list) and errors and isinstance(errors[0], Mapping):
        return _text(errors[0].get("message")) or _text(errors[0].get("detail"))
    return None


def scrub_reason(text: str) -> str:
    """A vendor text made safe to store: registered secrets (S-01), bearer and basic credentials, query
    secrets and e-mail addresses removed, whitespace folded, cut to ``MAX_REASON_CHARS``."""
    text = REDACTOR.redact(text)
    text = _BEARER.sub(r"\1 [REDACTED]", text)
    text = _QUERY_SECRET.sub(r"\1=[REDACTED]", text)
    text = _EMAIL.sub("[email]", text)
    text = " ".join(text.split())
    return text if len(text) <= MAX_REASON_CHARS else text[: MAX_REASON_CHARS - 1] + "…"


def vendor_reason(body: object) -> str | None:
    """The short reason a source gives in an error answer, scrubbed (P11.38), or ``None``.

    Google APIs (Google Ads, Play Developer Reporting, Android Publisher, GA4): ``error.status``,
    ``error.message`` and the first ``details[].errors[].errorCode`` (or ``ErrorInfo.reason``); other
    sources: a top-level message. The rest of the body (Google Ads echoes the GAQL query and customer IDs
    in its per-error details) is never kept.
    """
    decoded: object = body
    if isinstance(body, bytes | bytearray):
        try:
            decoded = json.loads(body)
        except (UnicodeDecodeError, json.JSONDecodeError):
            try:
                decoded = bytes(body).decode("utf-8")
            except UnicodeDecodeError:
                return None
            if decoded.lstrip().startswith("<"):
                return None  # an HTML error page says nothing a short reason could keep
    try:
        reason = _reason_of(decoded)
    except Exception:  # a body of an unexpected shape never hides the error itself
        return None
    return scrub_reason(reason) if reason else None


def with_reason(text: str, body: object) -> str:
    """``text`` with the source's scrubbed reason appended when the answer carries one."""
    reason = vendor_reason(body)
    return f"{text}: {reason}" if reason else text


def _origin(url: str) -> tuple[str, str, int]:
    parts = urlsplit(url)
    return parts.scheme.lower(), (parts.hostname or "").lower().rstrip("."), parts.port or 443


def _with_params(url: str, params: Mapping[str, str] | None) -> str:
    if not params:
        return url
    parts = urlsplit(url)
    query = "&".join(q for q in (parts.query, urlencode(params)) if q)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, query, parts.fragment))


class HttpClient:
    """Allowlisted, paced, retrying HTTP client of one connection."""

    def __init__(
        self,
        egress_domains: frozenset[str],
        transport: Transport,
        *,
        rate_limit: RateLimitSpec = DEFAULT_RATE_LIMIT,
        bucket: RequestBucket | None = None,
        sleep: Sleep = asyncio.sleep,
    ) -> None:
        if not egress_domains:
            raise ValueError("a connector client needs at least one egress domain (U-05)")
        self.egress_domains = frozenset(d.lower() for d in egress_domains)
        self._transport = transport
        self._policy = rate_limit
        self._sleep = sleep
        self.bucket = bucket or RequestBucket(rate_limit, sleep=sleep)
        self.quota: dict[str, str] = {}  # last seen value of each quota header

    def check_egress(self, url: str) -> None:
        """Raise ``EgressRefused`` unless ``url`` is https on the default port to an allowlisted host."""
        try:
            parts = urlsplit(url)
            port = parts.port
        except ValueError as exc:
            raise EgressRefused(f"malformed URL: {exc}") from exc
        host = (parts.hostname or "").lower()
        if parts.scheme.lower() != "https":
            raise EgressRefused(f"scheme {parts.scheme or '(none)'!r} is not https")
        if parts.username is not None or parts.password is not None:
            raise EgressRefused("user info in URL")
        if port not in (None, 443):
            raise EgressRefused(f"port {port} is not allowed")
        if not host or not host_allowed(host, self.egress_domains):
            raise EgressRefused(f"host {host or '(none)'!r} is not in egress_domains")

    async def request(
        self,
        method: str,
        url: str,
        *,
        params: Mapping[str, str] | None = None,
        headers: Mapping[str, str] | None = None,
        content: bytes | None = None,
        pace: Callable[[], Awaitable[None]] | None = None,
        reauthorize: Callable[[], Mapping[str, str]] | None = None,
    ) -> Response:
        """Send ``method url`` with retries and redirects. ``pace``, when given, is awaited before every
        attempt that goes out (each retry and each redirect hop too), after the client's own bucket.

        ``reauthorize``, when given, answers one HTTP 401 per request (ADR-0047): it returns fresh credential
        headers (a newly signed token), which replace the request's, and the request goes out once more
        through the same path (egress check, pacing, bucket). A second 401 raises ``AuthError``; a 403 is
        never resent, nor is a request whose redirect left the original origin (its credential was
        dropped)."""
        current = Request(method.upper(), _with_params(url, params), dict(headers or {}), content)
        first_url = current.url  # its origin is read only after _send has checked the URL
        reauthorized = False
        hops = 0
        while True:
            try:
                response = await self._send(current, pace)
            except AuthError as exc:
                if (
                    reauthorize is None
                    or reauthorized
                    or isinstance(exc, PermissionMissing)
                    or _origin(current.url) != _origin(first_url)
                ):
                    raise
                reauthorized = True
                # one scrubbed line, never the credential (S-01)
                host = _origin(current.url)[1]
                log.warning("HTTP 401 from %s: credential renewed, sending the request once more", host)
                fresh = dict(reauthorize())
                names = {name.lower() for name in fresh}
                kept = {k: v for k, v in current.headers.items() if k.lower() not in names}
                current = Request(current.method, current.url, {**kept, **fresh}, current.content)
                continue
            location = response.headers.get("location") or response.headers.get("Location")
            if response.status not in (301, 302, 303, 307, 308) or not location:
                return response
            hops += 1
            if hops > MAX_REDIRECTS:
                raise EgressRefused(f"more than {MAX_REDIRECTS} redirects")
            current = self._redirect(current, response.status, location)

    async def get(
        self,
        url: str,
        *,
        params: Mapping[str, str] | None = None,
        headers: Mapping[str, str] | None = None,
        pace: Callable[[], Awaitable[None]] | None = None,
        reauthorize: Callable[[], Mapping[str, str]] | None = None,
    ) -> dict[str, object]:
        """GET a JSON object (``pace``, ``reauthorize``: as in :meth:`request`)."""
        response = await self.request(
            "GET", url, params=params, headers=headers, pace=pace, reauthorize=reauthorize
        )
        body = response.body
        if isinstance(body, Mapping):
            return dict(body)
        try:
            decoded = json.loads(body)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise BadResponse(f"response from {_origin(url)[1]} is not JSON") from exc
        if not isinstance(decoded, dict):
            raise BadResponse(f"response from {_origin(url)[1]} is not a JSON object")
        return decoded

    async def send_once(
        self, method: str, url: str, *, headers: Mapping[str, str] | None = None, content: bytes | None = None
    ) -> Response:
        """Send one request exactly once, for a write (docs/writes/approval-engine.md): egress checked and
        paced like every request, but never retried, never redirected and never mapped to an error kind.

        Every answer is returned as is (the caller decides what a status means for the write); a transport
        failure after the connection may have been made is :class:`TransientError`, an outcome that is not
        known."""
        request = Request(method.upper(), url, dict(headers or {}), content, once=True)
        self.check_egress(request.url)
        await self.bucket.acquire()
        try:
            raw = await self._transport(request)
        except SsrfRejectedError as exc:
            raise EgressRefused(str(exc)) from exc
        except TransportFailure as exc:
            host = _origin(request.url)[1]
            failure = f"transport failure to {host} ({exc}); the request may have been sent"
            raise TransientError(failure) from exc
        response = Response(
            status=raw.status, body=raw.body, headers=dict(getattr(raw, "headers", None) or {})
        )
        self._record_quota(response.headers)
        return response

    def _redirect(self, previous: Request, status: int, location: str) -> Request:
        target = urljoin(previous.url, location)
        self.check_egress(target)
        headers = dict(previous.headers)
        if _origin(target) != _origin(previous.url):
            headers = {k: v for k, v in headers.items() if k.lower() not in CREDENTIAL_HEADERS}
        if status == 303 or (status in (301, 302) and previous.method == "POST"):
            return Request("GET", target, headers, None)
        return Request(previous.method, target, headers, previous.content)

    async def _send(self, request: Request, pace: Callable[[], Awaitable[None]] | None = None) -> Response:
        self.check_egress(request.url)
        host = _origin(request.url)[1]
        tries = {outcome: 0 for outcome in Outcome}
        while True:
            await self.bucket.acquire()
            if pace is not None:
                await pace()
            try:
                raw = await self._transport(request)
            except SsrfRejectedError as exc:
                raise EgressRefused(str(exc)) from exc
            except TransportFailure as exc:
                tries[Outcome.TRANSIENT] += 1
                failure = f"transport failure to {host} ({scrub_reason(str(exc))})"
                await self._back_off(tries[Outcome.TRANSIENT], failure, None)
                continue
            response = Response(
                status=raw.status, body=raw.body, headers=dict(getattr(raw, "headers", None) or {})
            )
            self._record_quota(response.headers)
            if 200 <= response.status < 400:
                return response
            text = f"HTTP {response.status} from {host}"
            outcome = classify(response.status)
            if outcome is None:
                raise self._permanent(response, with_reason(text, response.body))
            tries[outcome] += 1
            if outcome is Outcome.TRANSIENT:
                await self._back_off(tries[outcome], with_reason(text, response.body), response)
                continue
            wait = requested_wait(response.headers, self._policy.retry_after_headers)
            self.bucket.pause(wait if wait is not None else self._policy.max_inline_wait)
            if (
                wait is None
                or wait > self._policy.max_inline_wait
                or tries[outcome] >= RETRY_TABLE[outcome].attempts
            ):
                raise RateLimited(text, retry_after=wait)
            # the paused bucket makes the next acquire wait the requested time

    async def _back_off(self, tries: int, text: str, last: Response | None) -> None:
        rule = RETRY_TABLE[Outcome.TRANSIENT]
        if tries >= rule.attempts:
            if last is None:
                raise TransientError(text)
            raise TransientError(text, body=last.body, headers=last.headers)
        # every in-request retry leaves a trace with its reason (P11.38); the text is already scrubbed
        log.warning("transient failure, retry %s of %s: %s", tries, rule.attempts - 1, text)
        await self._sleep(backoff_delay(rule, tries).total_seconds())

    def _record_quota(self, headers: Mapping[str, str]) -> None:
        lowered = {k.lower(): v for k, v in headers.items()}
        for name in self._policy.quota_headers:
            if name.lower() in lowered:
                self.quota[name] = lowered[name.lower()]

    @staticmethod
    def _permanent(response: Response, text: str) -> ConnectorError:
        if response.status == 401:
            return AuthError(text)
        if response.status == 403:
            return PermissionMissing(text)
        return RequestRejected(text, response.status, body=response.body, headers=response.headers)


# --- network transport ---------------------------------------------------------------------------


def system_resolve(host: str) -> Sequence[str]:
    """Every address ``host`` resolves to, through the system resolver."""
    infos = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    return list(dict.fromkeys(str(info[4][0]) for info in infos))


class HttpxTransport:
    """Sends one request over httpx to the SSRF-checked addresses of its host (no redirects, no env proxy).

    With ``max_body`` the body is streamed and the exchange ends with ``ResponseTooLarge`` as soon as it
    grows past that many bytes (the restricted fetcher, ``mia.connectors.base.fetch``)."""

    def __init__(
        self,
        resolve: Resolver = system_resolve,
        timeout: float = 60.0,
        *,
        client: httpx.AsyncClient | None = None,
        max_body: int | None = None,
    ) -> None:
        self._resolve = resolve
        self._client = client or httpx.AsyncClient(follow_redirects=False, trust_env=False, timeout=timeout)
        self._max_body = max_body

    async def aclose(self) -> None:
        await self._client.aclose()

    async def __call__(self, request: Request) -> Response:
        try:
            # one lookup, off the event loop; only the returned addresses are connected to (S-11)
            checked = await asyncio.to_thread(check_url, request.url, self._resolve)
        except OSError as exc:  # resolution failed
            raise TransportFailure(f"cannot resolve the host: {exc.__class__.__name__}") from exc
        parts = urlsplit(request.url)
        last: Exception | None = None
        for address in checked.addresses:
            literal = f"[{address}]" if ":" in address else address
            pinned = urlunsplit(("https", f"{literal}:{checked.port}", parts.path, parts.query, ""))
            headers = {**request.headers, "Host": parts.netloc.rsplit("@", 1)[-1]}
            try:
                if self._max_body is None:
                    return await self._whole(request, pinned, headers, checked.host)
                return await self._limited(request, pinned, headers, checked.host, self._max_body)
            except httpx.TransportError as exc:
                if request.once and not isinstance(exc, httpx.ConnectError | httpx.ConnectTimeout):
                    raise TransportFailure(type(exc).__name__) from exc
                last = exc
                continue
        raise TransportFailure(type(last).__name__ if last else "no address")

    async def _whole(self, request: Request, pinned: str, headers: Mapping[str, str], host: str) -> Response:
        async with self._client.stream(
            request.method,
            pinned,
            headers=headers,
            content=request.content,
            extensions={"sni_hostname": host},
        ) as answer:
            if answer.is_stream_consumed:  # an in-memory answer httpx has already read
                body = answer.content
            else:
                body = _content_decoded(b"".join([c async for c in answer.aiter_raw()]), answer.headers)
            return Response(status=answer.status_code, body=body, headers=dict(answer.headers))

    async def _limited(
        self, request: Request, pinned: str, headers: Mapping[str, str], host: str, limit: int
    ) -> Response:
        async with self._client.stream(
            request.method,
            pinned,
            headers=headers,
            content=request.content,
            extensions={"sni_hostname": host},
        ) as answer:
            body = bytearray()
            async for chunk in answer.aiter_bytes():
                body.extend(chunk)
                if len(body) > limit:
                    raise ResponseTooLarge(f"the answer is longer than {limit} bytes")
            return Response(status=answer.status_code, body=bytes(body), headers=dict(answer.headers))


def _content_decoded(raw: bytes, headers: httpx.Headers) -> bytes:
    """``raw`` with its ``Content-Encoding`` undone, or ``raw`` itself when it is not in that encoding.

    Apple labels a report it sends as a ZIP archive ``Content-Encoding: gzip`` (P11.72, review r1); httpx
    then fails the exchange before the connector sees the body, so the raw bytes are handed on and the
    connector's own parser decides what they are."""
    if not headers.get("content-encoding"):
        return raw
    labelled = httpx.Response(200, headers=headers, stream=httpx.ByteStream(raw))
    try:
        return labelled.read()
    except httpx.DecodingError:
        return raw


def make_client(
    egress_domains: frozenset[str],
    transport: Transport | None = None,
    *,
    rate_limit: RateLimitSpec | None = None,
    sleep: Sleep = asyncio.sleep,
) -> HttpClient:
    """The client a connector gets for one connection.

    Without ``transport`` it talks to the network and must be given the connector's declared
    ``rate_limit`` (T-03). A fake transport (fixtures, contract tests) has no source to protect, so it
    runs unpaced unless a policy is given.
    """
    if transport is None:
        if rate_limit is None:
            raise ValueError("a network client needs the connector's declared rate_limit (T-03)")
        return HttpClient(egress_domains, HttpxTransport(), rate_limit=rate_limit, sleep=sleep)
    return HttpClient(egress_domains, transport, rate_limit=rate_limit or UNPACED, sleep=sleep)
