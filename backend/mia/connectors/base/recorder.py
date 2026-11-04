# SPDX-License-Identifier: AGPL-3.0-only

"""Fixture recorder and replayer (blueprint §9.5): ``mia dev record`` writes, contract tests read.

``RecordingTransport`` wraps a transport and keeps every exchange the base client makes; nothing is kept
in a form that was not redacted. ``save_fixture`` redacts once more, scans the result with
``fixture_leaks`` and refuses to write a file that still carries a secret or personal data. There is no
switch that turns redaction off.

Redaction rules:

- **Known secret values** (the credential the developer recorded with) are replaced everywhere, in plain,
  URL-encoded, hex and base64 form (the vault redactor).
- **Credential carriers** keep their name and lose their value: request and response headers whose name
  says it carries a credential, query parameters such as ``access_token`` or ``key`` (in the request URL,
  in any URL or query string inside a header or body value, and in form-encoded bodies), and JSON keys
  such as ``client_secret`` (every scalar inside an array under such a key too).
- **Personal data** (JSON keys, CSV columns, query parameters and form fields such as ``email``,
  ``user_id``, ``idfa``, ``ip_address``, arrays under such keys included) becomes a pseudonym
  ``pii:<12 hex>``: an HMAC of the value under a random per-recording salt, so equal values stay equal
  inside one fixture (joins still work) and cannot be recovered. A pseudonym is never hashed again.
- **Patterns** in any text: e-mail addresses, bearer tokens and JWTs.
- A body that is not text (an archive, an image) cannot be checked and is refused.

``ReplayTransport`` serves a fixture back to the base client, matched by method and redacted URL, so a
connector pulls from a fixture exactly as it pulls from the source.
"""

import csv
import hashlib
import hmac
import io
import json
import re
import secrets
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Final, Protocol
from urllib.parse import parse_qsl, quote, unquote_plus, urlencode, urlsplit, urlunsplit

from mia.connectors.base.http import (
    DEFAULT_RATE_LIMIT,
    HttpxTransport,
    Request,
    Response,
    ResponseLike,
    Transport,
    make_client,
)
from mia.connectors.base.readonly import ReadOnlyTransport
from mia.vault.redact import Redactor

FORMAT: Final = "mia-connector-fixture"
VERSION: Final = 1
REDACTED: Final = "[REDACTED]"
PSEUDONYM: Final = re.compile(r"^pii:[0-9a-f]{12}$")

# Header names are matched by fragment: a header carrying a credential nearly always says so.
SECRET_HEADER_FRAGMENTS: Final = ("auth", "token", "secret", "cookie", "api-key", "apikey", "signature")
# Query parameters and JSON keys are matched exactly (normalised): ``page_token`` is a cursor, not a secret.
SECRET_FIELDS: Final = frozenset(
    {
        "access_token",
        "refresh_token",
        "id_token",
        "token",
        "auth_token",
        "bearer",
        "client_secret",
        "app_secret",
        "secret",
        "api_key",
        "apikey",
        "key",
        "developer_token",
        "private_key",
        "password",
        "passwd",
        "signature",
        "sig",
        "code",
        "authorization",
        "session",
        "session_id",
        "cookie",
    }
)
NUMERIC_STATUS_FIELDS: Final = frozenset({"code"})
"""Secret keys whose JSON *integer* value is a status, not a credential: an OAuth authorization ``code`` is
always a string, while TikTok's answer envelope carries ``"code": 0`` (P6.04). Strings stay redacted."""


def _status_number(key: str, value: Any) -> bool:
    return key in NUMERIC_STATUS_FIELDS and isinstance(value, int) and not isinstance(value, bool)


PERSONAL_FIELDS: Final = frozenset(
    {
        "email",
        "email_address",
        "user_email",
        "phone",
        "phone_number",
        "first_name",
        "last_name",
        "full_name",
        "user_name",
        "username",
        "street_address",
        "postal_code",
        "zip_code",
        "ip",
        "ip_address",
        "user_ip",
        "user_id",
        "app_user_id",
        "original_app_user_id",
        "customer_user_id",
        "customer_id",
        "device_id",
        "idfa",
        "idfv",
        "gaid",
        "adid",
        "android_id",
        "advertising_id",
    }
)
_PATTERNS: Final = (
    re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}"),  # e-mail
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{8,}"),  # bearer token in free text
    re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"),  # JWT
)
_TEXT_TYPES: Final = ("json", "text/", "csv", "xml", "javascript", "x-www-form-urlencoded")
FORM_TYPE: Final = "x-www-form-urlencoded"
# A ``name=value`` pair of a query string: after ``?`` or ``&`` anywhere in a text (URLs inside values,
# ``Link`` headers), or at the very start of a text (a bare query string or form body).
_PARAM: Final = re.compile(r"(?:(?<=[?&])|^)([A-Za-z0-9_.~%\[\]-]+)=([^&#\s\"'<>]*)")
_REDACTED_FORMS: Final = frozenset({"", REDACTED, quote(REDACTED)})


class RecordingRefused(Exception):  # noqa: N818 - the recorder's refusal, named like the other kinds
    """The exchange or the fixture cannot be redacted safely; nothing was written."""


def _norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


def secret_header(name: str) -> bool:
    lowered = name.lower()
    return any(fragment in lowered for fragment in SECRET_HEADER_FRAGMENTS)


@dataclass
class FixtureRedactor:
    """The redaction of one recording: its known secrets, its salt and the connector's extra fields."""

    secret_values: Iterable[str] = ()
    secret_fields: frozenset[str] = frozenset()
    personal_fields: frozenset[str] = frozenset()
    salt: bytes = field(default_factory=lambda: secrets.token_bytes(32))

    def __post_init__(self) -> None:
        self._values = Redactor()
        for value in self.secret_values:
            self._values.register(value)
        self._secret = SECRET_FIELDS | {_norm(f) for f in self.secret_fields}
        self._personal = PERSONAL_FIELDS | {_norm(f) for f in self.personal_fields}

    # --- building blocks ---

    def pseudonym(self, value: object) -> str | None:
        if value is None or value == "":
            return None
        if PSEUDONYM.match(str(value)):
            return str(value)  # already redacted: a second pass keeps it (and joins with it)
        digest = hmac.new(self.salt, str(value).encode(), hashlib.sha256).hexdigest()
        return f"pii:{digest[:12]}"

    def field(self, name: str, value: str) -> str:
        """The redacted value of a query parameter or form field (``value`` already decoded)."""
        key = _norm(name)
        if key in self._secret:
            return REDACTED if value not in ("", REDACTED) else value
        if key in self._personal:
            return self.pseudonym(value) or ""
        return value

    def _param(self, match: re.Match[str]) -> str:
        name, value = match.group(1), match.group(2)
        key = _norm(unquote_plus(name))
        if key not in self._secret and key not in self._personal:
            return match.group(0)
        return f"{name}={quote(self.field(unquote_plus(name), unquote_plus(value)), safe=':[]')}"

    def text(self, value: str) -> str:
        value = self._values.redact(value)
        for pattern in _PATTERNS:
            value = pattern.sub(lambda m: self.pseudonym(m.group(0)) or "", value)
        return _PARAM.sub(self._param, value)

    def query(self, query: str) -> str:
        pairs = [(k, self.field(k, v)) for k, v in parse_qsl(query, keep_blank_values=True)]
        return urlencode(pairs, safe=":/,[]*")

    def url(self, url: str) -> str:
        parts = urlsplit(self.text(url))
        netloc = parts.netloc.rsplit("@", 1)[-1]  # user info never reaches a fixture
        return urlunsplit((parts.scheme, netloc, parts.path, self.query(parts.query), ""))

    def match_url(self, url: str) -> str:
        """``url`` redacted, with personal query values blanked: replay matching across salts."""
        parts = urlsplit(self.url(url))
        pairs = [
            (k, "pii" if _norm(k) in self._personal else v)
            for k, v in parse_qsl(parts.query, keep_blank_values=True)
        ]
        return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(pairs, safe=":/,[]*"), ""))

    def _leaves(self, value: Any, scalar: Callable[[Any], Any]) -> Any:
        """``scalar`` applied to every scalar of an array under a sensitive key; objects recurse as usual."""
        if isinstance(value, list):
            return [self._leaves(v, scalar) for v in value]
        if isinstance(value, Mapping):
            return self.json(value)
        return scalar(value)

    def headers(self, headers: Mapping[str, str]) -> dict[str, str]:
        return {k: REDACTED if secret_header(k) else self.text(v) for k, v in sorted(headers.items())}

    def json(self, value: Any) -> Any:
        if isinstance(value, Mapping):
            out: dict[str, Any] = {}
            for k, v in value.items():
                key = str(k)
                if _status_number(_norm(key), v):
                    out[key] = v
                elif _norm(key) in self._secret and not isinstance(v, Mapping):
                    out[key] = self._leaves(v, lambda x: REDACTED if x not in (None, "") else x)
                elif _norm(key) in self._personal and not isinstance(v, Mapping):
                    out[key] = self._leaves(v, self.pseudonym)
                else:
                    out[key] = self.json(v)
            return out
        if isinstance(value, list):
            return [self.json(v) for v in value]
        if isinstance(value, str):
            return self.text(value)
        return value

    def delimited(self, body: str, delimiter: str) -> str:
        rows = list(csv.reader(io.StringIO(body), delimiter=delimiter))
        if not rows:
            return body
        header = [_norm(h) for h in rows[0]]
        out = io.StringIO()
        writer = csv.writer(out, delimiter=delimiter, lineterminator="\n")
        writer.writerow([self.text(h) for h in rows[0]])
        for row in rows[1:]:
            cells = []
            for i, cell in enumerate(row):
                name = header[i] if i < len(header) else ""
                if name in self._secret and cell:
                    cells.append(REDACTED)
                elif name in self._personal:
                    cells.append(self.pseudonym(cell) or "")
                else:
                    cells.append(self.text(cell))
            writer.writerow(cells)
        return out.getvalue()

    # --- one exchange ---

    def body(self, body: object, headers: Mapping[str, str]) -> dict[str, Any]:
        """``{"json": ...}`` or ``{"text": ...}``; refuses a body that is not text."""
        if isinstance(body, Mapping):
            return {"json": self.json(body)}
        if body is None or body == b"":
            return {"text": ""}
        if not isinstance(body, bytes | bytearray):
            raise RecordingRefused(f"unsupported body type {type(body).__name__}")
        ctype = next((v for k, v in headers.items() if k.lower() == "content-type"), "").lower()
        try:
            text = bytes(body).decode("utf-8")
        except UnicodeDecodeError:
            raise RecordingRefused(
                f"a non-text body ({ctype or 'no content type'}) cannot be redacted"
            ) from None
        if ctype and not any(t in ctype for t in _TEXT_TYPES):
            raise RecordingRefused(f"a {ctype} body cannot be redacted")
        try:
            decoded = json.loads(text)
        except json.JSONDecodeError:
            decoded = None
        if isinstance(decoded, dict | list):
            return {"json": self.json(decoded)}
        if "csv" in ctype or "tab-separated" in ctype:
            return {"text": self.delimited(text, "\t" if "tab" in ctype else ",")}
        if FORM_TYPE in ctype:
            return {"text": self.query(self.text(text))}
        return {"text": self.text(text)}

    def exchange(self, request: Request, response: ResponseLike) -> dict[str, Any]:
        headers = dict(getattr(response, "headers", None) or {})
        return {
            "request": {
                "method": request.method.upper(),
                "url": self.url(request.url),
                "headers": self.headers(request.headers),
                **({"body": self.body(request.content, request.headers)} if request.content else {}),
            },
            "response": {
                "status": response.status,
                "headers": self.headers(headers),
                **self.body(response.body, headers),
            },
        }


class RecordingTransport:
    """Passes every request to ``inner`` and keeps the redacted exchange."""

    def __init__(self, inner: Transport, redactor: FixtureRedactor) -> None:
        self._inner = inner
        self.redactor = redactor
        self.exchanges: list[dict[str, Any]] = []

    async def __call__(self, request: Request) -> ResponseLike:
        response = await self._inner(request)
        self.exchanges.append(self.redactor.exchange(request, response))
        return response


# --- the fixture file ---------------------------------------------------------------------------------


def fixture_document(connector: str, exchanges: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    return {
        "format": FORMAT,
        "version": VERSION,
        "connector": connector,
        "redacted": True,
        "exchanges": list(exchanges),
    }


def _scalars(value: Any) -> Iterable[Any]:
    """The scalars of ``value`` through nested arrays (objects are checked by their own keys)."""
    if isinstance(value, list):
        for v in value:
            yield from _scalars(v)
    elif not isinstance(value, Mapping):
        yield value


def _check_params(
    pairs: Iterable[tuple[str, str]],
    where: str,
    found: list[str],
    secret: frozenset[str],
    personal: frozenset[str],
) -> None:
    for k, v in pairs:
        name = _norm(k)
        if name in secret and v not in _REDACTED_FORMS:
            found.append(f"{where}: query parameter {k} not redacted")
        elif name in personal and v != "" and not PSEUDONYM.match(v):
            found.append(f"{where}: personal query parameter {k} not pseudonymised")


def _text_params(text: str) -> list[tuple[str, str]]:
    return [(unquote_plus(m.group(1)), unquote_plus(m.group(2))) for m in _PARAM.finditer(text)]


def _walk_json(
    value: Any, path: str, found: list[str], secret: frozenset[str], personal: frozenset[str]
) -> None:
    if isinstance(value, Mapping):
        for k, v in value.items():
            here = f"{path}.{k}"
            name = _norm(str(k))
            if _status_number(name, v):
                pass
            elif name in secret and any(x not in (None, "", REDACTED) for x in _scalars(v)):
                found.append(f"{here}: secret field not redacted")
            elif name in personal and any(x is not None and not PSEUDONYM.match(str(x)) for x in _scalars(v)):
                found.append(f"{here}: personal field not pseudonymised")
            _walk_json(v, here, found, secret, personal)
    elif isinstance(value, list):
        for i, v in enumerate(value):
            _walk_json(v, f"{path}[{i}]", found, secret, personal)
    elif isinstance(value, str):
        _check_params(_text_params(value), path, found, secret, personal)


def fixture_leaks(
    document: Mapping[str, Any],
    secret_values: Iterable[str] = (),
    *,
    secret_fields: frozenset[str] = frozenset(),
    personal_fields: frozenset[str] = frozenset(),
) -> list[str]:
    """Every place in a fixture document that still carries a secret or personal data."""
    found: list[str] = []
    if document.get("format") != FORMAT or document.get("version") != VERSION:
        found.append(f"not a {FORMAT} v{VERSION} document")
    if document.get("redacted") is not True:
        found.append("not marked redacted")
    secret = SECRET_FIELDS | {_norm(f) for f in secret_fields}
    personal = PERSONAL_FIELDS | {_norm(f) for f in personal_fields}
    values = Redactor()
    for value in secret_values:
        values.register(value)
    flat = json.dumps(document, ensure_ascii=False)
    if values and values.redact(flat) != flat:
        found.append("a known secret value is present")
    for pattern in _PATTERNS:
        if (match := pattern.search(flat)) is not None:
            found.append(f"pattern {pattern.pattern[:24]}... matches {match.group(0)[:6]}...")
    exchanges = document.get("exchanges")
    if not isinstance(exchanges, list):
        return [*found, "no exchanges list"]
    for i, exchange in enumerate(exchanges):
        where = f"exchanges[{i}]"
        for side in ("request", "response"):
            part = exchange.get(side, {}) if isinstance(exchange, Mapping) else {}
            headers = part.get("headers") or {}
            for name, value in headers.items():
                if secret_header(name) and value != REDACTED:
                    found.append(f"{where}.{side}.headers.{name}: credential header not redacted")
                else:
                    _walk_json(value, f"{where}.{side}.headers.{name}", found, secret, personal)
            ctype = next((str(v) for k, v in headers.items() if k.lower() == "content-type"), "").lower()
            for body in (part, part.get("body")):
                if not isinstance(body, Mapping):
                    continue
                at = f"{where}.{side}" + (".body" if body is not part else "")
                if "json" in body:
                    _walk_json(body["json"], f"{at}.json", found, secret, personal)
                if isinstance(body.get("text"), str):
                    _walk_json(body["text"], f"{at}.text", found, secret, personal)
                    if FORM_TYPE in ctype:
                        pairs = parse_qsl(body["text"], keep_blank_values=True)
                        _check_params(pairs, f"{at}.text", found, secret, personal)
        request = exchange.get("request", {}) if isinstance(exchange, Mapping) else {}
        parts = urlsplit(str(request.get("url", "")))
        if parts.username or parts.password:
            found.append(f"{where}.request.url: user info in URL")
        pairs = parse_qsl(parts.query, keep_blank_values=True)
        _check_params(pairs, f"{where}.request.url", found, secret, personal)
    return found


def save_fixture(
    path: Path,
    connector: str,
    recording: RecordingTransport,
    *,
    secret_fields: frozenset[str] = frozenset(),
    personal_fields: frozenset[str] = frozenset(),
) -> Path:
    """Write the recording to ``path`` after a final leak scan; refuse (write nothing) on any leak."""
    if not recording.exchanges:
        raise RecordingRefused("nothing was recorded")
    document = fixture_document(connector, recording.exchanges)
    leaks = fixture_leaks(
        document,
        recording.redactor.secret_values,
        secret_fields=secret_fields,
        personal_fields=personal_fields,
    )
    if leaks:
        raise RecordingRefused("the fixture still carries sensitive data: " + "; ".join(leaks[:5]))
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(
        json.dumps(document, indent=1, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    tmp.replace(path)
    return path


def load_fixture(path: Path) -> dict[str, Any]:
    document = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(document, dict) or document.get("format") != FORMAT:
        raise ValueError(f"{path} is not a {FORMAT} file")
    return document


class ReplayTransport:
    """Serves a fixture: each request gets the recorded response of the same method and redacted URL.

    Equal requests are answered in recording order and then repeat the last answer, so a connector can
    pull the same window twice (idempotency). Requests to one URL that differ only by their body (a POST
    API that takes its query in the body) are told apart by the redacted body when a recorded body equals
    it; otherwise the URL alone decides. An unrecorded request raises ``LookupError``.
    """

    def __init__(self, document: Mapping[str, Any]) -> None:
        self._redactor = FixtureRedactor(salt=b"replay")
        self._answers: dict[tuple[str, str], list[Mapping[str, Any]]] = {}
        self._by_body: dict[tuple[str, str, str], list[Mapping[str, Any]]] = {}
        for exchange in document["exchanges"]:
            key = (exchange["request"]["method"], self._redactor.match_url(exchange["request"]["url"]))
            self._answers.setdefault(key, []).append(exchange["response"])
            if "body" in exchange["request"]:
                body = json.dumps(exchange["request"]["body"], sort_keys=True)
                self._by_body.setdefault((*key, body), []).append(exchange["response"])
        self._served: dict[tuple[str, ...], int] = {}
        self.seen: list[str] = []

    def _body_key(self, request: Request, key: tuple[str, str]) -> tuple[str, str, str] | None:
        if not request.content:
            return None
        try:
            body = json.dumps(self._redactor.body(request.content, request.headers), sort_keys=True)
        except RecordingRefused:
            return None
        found = (*key, body)
        return found if found in self._by_body else None

    async def __call__(self, request: Request) -> Response:
        self.seen.append(request.url)
        key = (request.method.upper(), self._redactor.match_url(request.url))
        by_body = self._body_key(request, key)
        answers = self._by_body[by_body] if by_body is not None else self._answers.get(key)
        if not answers:
            raise LookupError(f"no recorded exchange for {key[0]} {key[1]}")
        counter: tuple[str, ...] = by_body if by_body is not None else key
        n = self._served.get(counter, 0)
        self._served[counter] = n + 1
        recorded = answers[min(n, len(answers) - 1)]
        stored: Any = recorded["json"] if "json" in recorded else str(recorded.get("text", "")).encode()
        # a JSON object is served decoded; anything else (a top-level JSON array, text) as bytes
        body: bytes | Mapping[str, object] = (
            stored if isinstance(stored, bytes | Mapping) else json.dumps(stored).encode()
        )
        return Response(int(recorded["status"]), body, dict(recorded.get("headers") or {}))


# --- mia dev record ---------------------------------------------------------------------------------


class RecordableConnector(Protocol):
    """What ``mia dev record`` needs from a connector (the contract suite's ``Connector`` plus an id)."""

    id: str
    egress_domains: frozenset[str]

    async def pull(self, client: Any, start: date, end: date) -> object: ...


async def record(
    connector: RecordableConnector,
    start: date,
    end: date,
    out: Path,
    *,
    secret_values: Sequence[str] = (),
    transport: Transport | None = None,
    salt: bytes | None = None,
) -> Path:
    """Pull ``[start, end]`` once through the base client and write the redacted exchanges to ``out``.

    Without ``transport`` the pull goes to the network under the connector's declared ``rate_limit``.
    Every request passes the read-only guard (``ReadOnlyTransport``, P4.19): a write raises
    ``WriteRefused`` before it is sent and no fixture is written.
    The connector may name extra ``secret_fields`` and ``personal_fields``; it cannot name fewer.
    """
    secret_fields = frozenset(getattr(connector, "secret_fields", frozenset()))
    personal_fields = frozenset(getattr(connector, "personal_fields", frozenset()))
    redactor = FixtureRedactor(
        secret_values=tuple(secret_values),
        secret_fields=secret_fields,
        personal_fields=personal_fields,
        **({"salt": salt} if salt is not None else {}),
    )
    network = transport is None
    inner: Transport = HttpxTransport() if transport is None else transport
    recording = RecordingTransport(inner, redactor)
    rate_limit = getattr(connector, "rate_limit", None) or (DEFAULT_RATE_LIMIT if network else None)
    # owner accounts are read-only (P4.19): a refused call is neither sent nor recorded
    guarded = ReadOnlyTransport(recording, connector.id)
    client = make_client(connector.egress_domains, guarded, rate_limit=rate_limit)
    try:
        await connector.pull(client, start, end)
    finally:
        if isinstance(inner, HttpxTransport):
            await inner.aclose()
    return save_fixture(
        out, connector.id, recording, secret_fields=secret_fields, personal_fields=personal_fields
    )
