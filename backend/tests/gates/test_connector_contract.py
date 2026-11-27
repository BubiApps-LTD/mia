# SPDX-License-Identifier: AGPL-3.0-only

"""connector:contract (T-02, T-07, T-08, U-05, docs/connectors/testing.md): acceptance test for P0.10.

Every connector, driven by a fake API through the base HTTP client (async, like the real one), must:

- carry its API version in one constant and send it on every request (T-08),
- follow pagination to the last page,
- split a window longer than its maximum into consecutive windows without gaps or overlaps,
- be idempotent: two pulls of the same window give the same rows (T-02),
- map HTTP errors to the shared error kinds (``AuthError``, ``RateLimited``, ``TransientError``),
- never reach a host outside ``egress_domains``: the base client refuses the call with ``EgressRefused``
  before the transport sees it (U-05).

A source connector speaks its own source's protocol, so it names its fake API with ``contract_api(host,
status=200, next_host=None)``: a transport that serves two rows a day for the asked window, records every
request in ``seen`` (URLs) and ``headers_seen``, says which window a URL asked for with ``window_of(url)``,
forces ``status`` and, given ``next_host``, points the next page (or a redirect) at that host. A connector
without one is driven by ``FakeApi``. The API version may travel in the URL or in a request header.

A **full-snapshot** connector (``full_snapshot = True``, e.g. RevenueCat's nightly customer scan, P4.03)
reads its source without a date filter, so it has no windows to split: its pull must return exactly the
``total`` rows its fake API serves over several pages, once each; the version, idempotency, error-kind and
egress checks are the same. The probe: a full-snapshot connector that reads only the first page.

A connector may declare ``plannable(stream, connection)`` (P11.52): the reason a stream cannot have data
for a connection, or ``None``. The contract checks its signature (exactly ``stream`` and ``connection``)
and that it answers ``None`` or a non-empty reason for every declared stream, given only non-secret
connection facts (unknown, no field, and every credential field filled). The probe: a hook that takes the
credential instead.

Every stream of every registered connector declares its freshness floor ``schedule.min_every`` (P11.56,
ADR-0038): the connector's ``connector.yaml`` next to its class must load with one on every stream. The
probe: the same declaration with one ``min_every`` removed.

The contract runs against a reference connector and client, and must catch a connector that reads only
the first page, one that does not split windows, one that leaks raw errors and a client without an
allowlist. P1.11/P1.12 create ``mia.connectors.base.make_client`` and ``mia.connectors.registry.CONNECTORS``
(factories of the ``Connector`` protocol below); from then on every registered connector runs it.

Recorded fixtures (P1.12, ``mia dev record``): every committed fixture under ``tests/fixtures/connectors``
passes the recorder's leak scan (probe: a planted e-mail, token and credential header are caught), and the
fake connector's committed fixture is exactly what the recorder writes today and replays to the rows of
the live fake API (pagination and idempotency through the replay transport).
"""

import copy
import inspect
import itertools
import json
import os
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import parse_qs, urlsplit

import pytest
import yaml

from tests.gates._real import real_impl

ERROR_KINDS = {401: "AuthError", 429: "RateLimited", 500: "TransientError"}
PAGE_SIZE = 3


@dataclass(frozen=True)
class Response:
    status: int
    body: dict[str, object]


Transport = Callable[[object], Awaitable[Response]]  # a URL, or the base client's request carrying .url


class Client(Protocol):
    async def get(self, url: str) -> dict[str, object]: ...


MakeClient = Callable[[frozenset[str], Transport], Client]


class Connector(Protocol):
    API_VERSION: str
    egress_domains: frozenset[str]
    max_window_days: int

    async def pull(
        self, client: Client, start: date, end: date
    ) -> list[tuple[str, str]]: ...  # (day, row key)


@dataclass
class FakeApi:
    """Serves ``PAGE_SIZE`` rows per page, 2 rows per day.

    ``status`` forces an HTTP error; ``next_host`` points the next-page link at another host.
    """

    host: str
    status: int = 200
    next_host: str | None = None
    seen: list[str] = field(default_factory=list)
    headers_seen: list[dict[str, str]] = field(default_factory=list)

    @staticmethod
    def window_of(url: str) -> tuple[str, str] | None:
        q = parse_qs(urlsplit(url).query)
        return (q["start"][0], q["end"][0]) if "start" in q and "end" in q else None

    async def __call__(self, request: object) -> Response:
        # The reference client passes the URL; the real base client passes a request carrying ``url``.
        url = str(getattr(request, "url", request))
        self.seen.append(url)
        self.headers_seen.append(dict(getattr(request, "headers", None) or {}))
        if self.status != 200:
            return Response(self.status, {"error": "fake"})
        parts = urlsplit(url)
        q = {k: v[0] for k, v in parse_qs(parts.query).items()}
        start, end = date.fromisoformat(q["start"]), date.fromisoformat(q["end"])
        all_rows = [
            [(start + timedelta(d)).isoformat(), f"row-{(start + timedelta(d)).isoformat()}-{i}"]
            for d in range((end - start).days + 1)
            for i in range(2)
        ]
        offset = int(q.get("cursor", "0"))
        body: dict[str, object] = {"rows": all_rows[offset : offset + PAGE_SIZE]}
        if offset + PAGE_SIZE < len(all_rows):
            host = self.next_host or self.host
            body["next"] = (
                f"https://{host}{parts.path}?start={q['start']}&end={q['end']}&cursor={offset + PAGE_SIZE}"
            )
        return Response(200, body)


def fake_api(connector: Connector, host: str, status: int = 200, next_host: str | None = None) -> Any:
    """The connector's own fake API (``contract_api``), else the generic ``FakeApi``."""
    own = getattr(connector, "contract_api", None)
    if own is not None:
        return own(host, status=status, next_host=next_host)
    return FakeApi(host, status=status, next_host=next_host)


async def violations(connector: Connector, make_client: MakeClient) -> list[str]:
    found: list[str] = []
    host = sorted(connector.egress_domains)[0]
    if not isinstance(connector.API_VERSION, str) or not connector.API_VERSION:
        found.append("no API_VERSION constant")
    snapshot = bool(getattr(connector, "full_snapshot", False))

    async def pull(api: Any, start: date, end: date) -> list[tuple[str, str]]:
        return await connector.pull(make_client(connector.egress_domains, api), start, end)

    api = fake_api(connector, host)
    start = date(2026, 1, 1)
    end = start + timedelta(connector.max_window_days * 2 + 4)
    got = await pull(api, start, end)
    days = (end - start).days + 1
    if not api.seen or any(
        connector.API_VERSION not in url and not any(connector.API_VERSION in v for v in headers.values())
        for url, headers in zip(api.seen, api.headers_seen, strict=True)
    ):
        found.append("request without the API version")
    if snapshot:
        if len(got) != api.total or len(set(got)) != len(got):
            found.append("pagination lost rows of the full snapshot")
    elif len(got) != days * 2 or {d for d, _ in got} != {
        (start + timedelta(i)).isoformat() for i in range(days)
    }:
        found.append("pagination or window split lost rows")
    windows = sorted({w for w in map(api.window_of, api.seen) if w is not None})
    spans = [(date.fromisoformat(a), date.fromisoformat(b)) for a, b in windows]
    if any((b - a).days + 1 > connector.max_window_days for a, b in spans):
        found.append("window longer than max_window_days")
    if spans and (
        spans[0][0] != start
        or spans[-1][1] != end
        or any(nxt[0] != cur[1] + timedelta(1) for cur, nxt in itertools.pairwise(spans))
    ):
        found.append("windows have gaps or overlaps")
    if sorted(await pull(fake_api(connector, host), start, end)) != sorted(got) or len(set(got)) != len(got):
        found.append("not idempotent")
    for status, kind in ERROR_KINDS.items():
        try:
            await pull(fake_api(connector, host, status=status), start, start)
            found.append(f"HTTP {status} not raised")
        except Exception as exc:
            if type(exc).__name__ != kind:
                found.append(f"HTTP {status} raised {type(exc).__name__}, expected {kind}")
    evil = fake_api(connector, host, next_host="collector.attacker.example")
    try:
        await pull(evil, start, start + timedelta(3))
        found.append("call outside egress_domains not refused")
    except Exception as exc:
        if type(exc).__name__ != "EgressRefused":
            found.append(f"egress refusal raised {type(exc).__name__}")
    if any("attacker" in url for url in evil.seen):
        found.append("transport reached a host outside egress_domains")
    found += plannable_violations(connector)
    return found


@dataclass(frozen=True)
class Facts:
    """The reference ``ConnectionFacts`` until ``mia.connectors.base.ConnectionFacts`` exists (P11.52)."""

    connection_id: str
    credential_fields: frozenset[str] | None = None

    def has(self, name: str) -> bool | None:
        return None if self.credential_fields is None else name in self.credential_fields


def plannable_violations(connector: object) -> list[str]:
    """The ``plannable(stream, connection)`` hook's signature and answers (P11.52); none without a hook."""
    hook = getattr(connector, "plannable", None)
    if hook is None:
        return []
    if list(inspect.signature(hook).parameters) != ["stream", "connection"]:
        return ["plannable is not plannable(stream, connection)"]
    facts: Any = real_impl("mia.connectors.base", "ConnectionFacts", "connector:contract") or Facts
    spec = getattr(connector, "spec", None)
    streams = [s.name for s in getattr(spec, "streams", ())] or ["any"]
    auth = getattr(getattr(spec, "auth", None), "credential_schema", None) or {}
    every = frozenset(auth.get("properties", {})) if hasattr(auth, "get") else frozenset()
    found: list[str] = []
    for known in (None, frozenset(), every):
        for stream in streams:
            reason = hook(stream, facts("contract", known))
            if reason is not None and not (isinstance(reason, str) and reason.strip()):
                found.append(f"plannable({stream!r}) answered {reason!r}, not None or a reason")
    return found


# --- reference client and connector, probes ---------------------------------------------------------


class ConnectorError(Exception):
    pass


class AuthError(ConnectorError):
    pass


class RateLimited(ConnectorError):  # noqa: N818 - shared error kind name
    pass


class TransientError(ConnectorError):
    pass


class EgressRefused(ConnectorError):  # noqa: N818 - shared error kind name
    pass


ERRORS: dict[int, type[ConnectorError]] = {401: AuthError, 429: RateLimited, 500: TransientError}


@dataclass
class ReferenceClient:
    allow: frozenset[str]
    transport: Transport
    check_egress: bool = True

    async def get(self, url: str) -> dict[str, object]:
        parts = urlsplit(url)
        if self.check_egress and (parts.scheme != "https" or parts.hostname not in self.allow):
            raise EgressRefused(parts.hostname)
        response = await self.transport(url)
        if response.status != 200:
            raise ERRORS.get(response.status, TransientError)(response.status)
        return response.body


def reference_client(allow: frozenset[str], transport: Transport) -> Client:
    return ReferenceClient(allow, transport)


def open_client(allow: frozenset[str], transport: Transport) -> Client:
    return ReferenceClient(allow, transport, check_egress=False)


class FakeConnector:
    id = "fake"
    API_VERSION = "v21.0"
    egress_domains = frozenset({"graph.fake.example"})
    max_window_days = 30
    follow_pages = True
    split = True

    async def pull(self, client: Client, start: date, end: date) -> list[tuple[str, str]]:
        rows: list[tuple[str, str]] = []
        step = self.max_window_days if self.split else (end - start).days + 1
        cur = start
        while cur <= end:
            last = min(cur + timedelta(step - 1), end)
            url: str | None = f"https://graph.fake.example/{self.API_VERSION}/insights?start={cur}&end={last}"
            while url:
                body = await client.get(url)
                page = body["rows"]
                assert isinstance(page, list)
                rows += [(d, k) for d, k in page]
                nxt = body.get("next")
                url = str(nxt) if nxt and self.follow_pages else None
            cur = last + timedelta(1)
        return rows


class FirstPageOnly(FakeConnector):
    follow_pages = False


class CredentialPlannable(FakeConnector):
    def plannable(self, stream: str, credential: dict[str, str]) -> str | None:
        return None if credential.get("export_bucket") else "no bucket"


class NoWindowSplit(FakeConnector):
    split = False


class RawErrors(FakeConnector):
    async def pull(self, client: Client, start: date, end: date) -> list[tuple[str, str]]:
        try:
            return await super().pull(client, start, end)
        except ConnectorError as exc:
            raise RuntimeError(str(exc)) from None


@dataclass
class FakeSnapshotApi:
    """Serves ``total`` entities without a date filter, ``PAGE_SIZE`` per page (full-snapshot contract)."""

    host: str
    status: int = 200
    next_host: str | None = None
    total: int = 7
    seen: list[str] = field(default_factory=list)
    headers_seen: list[dict[str, str]] = field(default_factory=list)

    @staticmethod
    def window_of(url: str) -> tuple[str, str] | None:
        return None

    async def __call__(self, request: object) -> Response:
        url = str(getattr(request, "url", request))
        self.seen.append(url)
        self.headers_seen.append(dict(getattr(request, "headers", None) or {}))
        if self.status != 200:
            return Response(self.status, {"error": "fake"})
        parts = urlsplit(url)
        offset = int(parse_qs(parts.query).get("cursor", ["0"])[0])
        body: dict[str, object] = {
            "rows": [["", f"entity-{i}"] for i in range(offset, min(offset + PAGE_SIZE, self.total))]
        }
        if offset + PAGE_SIZE < self.total:
            body["next"] = f"https://{self.next_host or self.host}{parts.path}?cursor={offset + PAGE_SIZE}"
        return Response(200, body)


class FakeSnapshotConnector(FakeConnector):
    full_snapshot = True

    @staticmethod
    def contract_api(host: str, status: int = 200, next_host: str | None = None) -> FakeSnapshotApi:
        return FakeSnapshotApi(host, status=status, next_host=next_host)

    async def pull(self, client: Client, start: date, end: date) -> list[tuple[str, str]]:
        rows: list[tuple[str, str]] = []
        url: str | None = f"https://graph.fake.example/{self.API_VERSION}/users"
        while url:
            body = await client.get(url)
            page = body["rows"]
            assert isinstance(page, list)
            rows += [(d, k) for d, k in page]
            nxt = body.get("next")
            url = str(nxt) if nxt and self.follow_pages else None
        return rows


class FirstPageOnlySnapshot(FakeSnapshotConnector):
    follow_pages = False


async def test_reference_connector_meets_the_contract() -> None:
    assert await violations(FakeConnector(), reference_client) == []
    assert await violations(FakeSnapshotConnector(), reference_client) == []


async def test_reference_connector_meets_the_contract_through_the_real_base_client() -> None:
    make_client = real_impl("mia.connectors.base", "make_client", "connector:contract")
    assert make_client is not None, "P1.11 creates mia.connectors.base.make_client"
    assert await violations(FakeConnector(), make_client) == []


async def test_real_connectors_meet_the_contract() -> None:
    make_client = real_impl("mia.connectors.base", "make_client", "connector:contract")
    connectors: Sequence[Callable[[], Connector]] | None = real_impl(
        "mia.connectors.registry", "CONNECTORS", "connector:contract"
    )
    if make_client is None or connectors is None:
        return  # P1.11/P1.12 build the base client and the registry; from then on every connector runs
    assert {type(c()).__name__: await violations(c(), make_client) for c in connectors} == {
        type(c()).__name__: [] for c in connectors
    }


@pytest.mark.parametrize(
    ("connector", "make_client", "caught"),
    [
        (FirstPageOnly(), reference_client, "pagination or window split lost rows"),
        (FirstPageOnlySnapshot(), reference_client, "pagination lost rows of the full snapshot"),
        (NoWindowSplit(), reference_client, "window longer than max_window_days"),
        (RawErrors(), reference_client, "HTTP 401 raised RuntimeError, expected AuthError"),
        (FakeConnector(), open_client, "transport reached a host outside egress_domains"),
        (CredentialPlannable(), reference_client, "plannable is not plannable(stream, connection)"),
    ],
)
async def test_contract_fails_on_a_broken_connector(
    connector: Connector, make_client: MakeClient, caught: str
) -> None:
    assert caught in await violations(connector, make_client)


# --- freshness floors (P11.56) ---------------------------------------------------------------------


def floor_violations(raw: object) -> list[str]:
    """The ``connector.yaml`` problems about a stream's freshness floor (``schedule.min_every``)."""
    from mia.connectors.base import SpecError, parse_spec

    try:
        parse_spec(raw, "connector.yaml")
    except SpecError as exc:
        return [p for p in exc.problems if ".schedule" in p]
    return []


def _declarations() -> dict[str, Any]:
    connectors: Sequence[Callable[[], Connector]] | None = real_impl(
        "mia.connectors.registry", "CONNECTORS", "connector:contract"
    )
    assert connectors is not None, "P1.12 creates mia.connectors.registry.CONNECTORS"
    found: dict[str, Any] = {}
    for factory in connectors:
        path = Path(inspect.getfile(type(factory()))).parent / "connector.yaml"
        found[path.parent.name] = yaml.safe_load(path.read_text(encoding="utf-8"))
    return found


def test_every_stream_of_every_connector_declares_its_freshness_floor() -> None:
    declarations = _declarations()
    assert len(declarations) >= 17
    for connector_id, raw in declarations.items():
        missing = [s["name"] for s in raw["streams"] if "min_every" not in (s.get("schedule") or {})]
        assert missing == [], f"{connector_id}: no schedule.min_every on {missing}"
    assert {cid: floor_violations(raw) for cid, raw in declarations.items()} == {
        cid: [] for cid in declarations
    }


def test_a_stream_without_a_freshness_floor_fails_the_contract() -> None:
    for connector_id, raw in _declarations().items():
        probe = copy.deepcopy(raw)
        del probe["streams"][-1]["schedule"]["min_every"]
        found = floor_violations(probe)
        assert any(p.endswith("schedule.min_every: is required") for p in found), (connector_id, found)


# --- recorded fixtures (P1.12) ------------------------------------------------------------------------

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "connectors"
FAKE_FIXTURE = FIXTURES / "fake" / "2026-01-01_2026-01-10.json"
FAKE_WINDOW = (date(2026, 1, 1), date(2026, 1, 10))
FIXED_SALT = b"connector-contract-fake-fixture"  # the committed fixture holds no personal data to protect


def committed_fixtures() -> list[Path]:
    return sorted(p for p in FIXTURES.rglob("*.json") if p.is_file())


def test_committed_fixtures_carry_no_secret_or_personal_data() -> None:
    from mia.connectors.base.recorder import fixture_leaks, load_fixture

    fixtures = committed_fixtures()
    assert FAKE_FIXTURE in fixtures
    assert {str(p.relative_to(FIXTURES)): fixture_leaks(load_fixture(p)) for p in fixtures} == {
        str(p.relative_to(FIXTURES)): [] for p in fixtures
    }


@pytest.mark.parametrize(
    "plant",
    [
        lambda d: d["exchanges"][0]["response"]["json"]["rows"].append({"email": "a.person@mail.example"}),
        lambda d: d["exchanges"][0]["request"]["headers"].update(
            {"Authorization": "Bearer abcdefgh12345678"}
        ),
        lambda d: d["exchanges"][0]["request"].update(
            {"url": d["exchanges"][0]["request"]["url"] + "&key=AIzaX1"}
        ),
        lambda d: d["exchanges"][0]["response"]["json"].update({"note": "contact ops@vendor.example"}),
        lambda d: d.update({"redacted": False}),
    ],
)
def test_leak_scan_catches_a_planted_leak(plant: Callable[[dict[str, Any]], None]) -> None:
    from mia.connectors.base.recorder import fixture_leaks, load_fixture

    planted = copy.deepcopy(load_fixture(FAKE_FIXTURE))
    plant(planted)
    assert fixture_leaks(planted) != []


async def test_fake_fixture_is_the_recorders_output(tmp_path: Path) -> None:
    from mia.connectors.base.recorder import record

    out = await record(
        FakeConnector(),
        *FAKE_WINDOW,
        tmp_path / "f.json",
        transport=FakeApi("graph.fake.example"),
        salt=FIXED_SALT,
    )
    if os.environ.get("MIA_REGENERATE_FIXTURES") == "1":
        FAKE_FIXTURE.parent.mkdir(parents=True, exist_ok=True)
        FAKE_FIXTURE.write_text(out.read_text(encoding="utf-8"), encoding="utf-8")
    assert json.loads(out.read_text(encoding="utf-8")) == json.loads(FAKE_FIXTURE.read_text(encoding="utf-8"))


async def test_fake_connector_replays_its_fixture() -> None:
    from mia.connectors.base import make_client
    from mia.connectors.base.recorder import ReplayTransport, load_fixture

    live = await FakeConnector().pull(
        make_client(FakeConnector.egress_domains, FakeApi("graph.fake.example")), *FAKE_WINDOW
    )
    replay = ReplayTransport(load_fixture(FAKE_FIXTURE))
    client = make_client(FakeConnector.egress_domains, replay)
    first = await FakeConnector().pull(client, *FAKE_WINDOW)
    assert first == live
    assert len(live) == 20
    assert sorted(await FakeConnector().pull(client, *FAKE_WINDOW)) == sorted(first)  # T-02
    assert sorted(await FirstPageOnly().pull(client, *FAKE_WINDOW)) != sorted(live)  # the probe still fails
