# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P1.11: the connector base (blueprint §9.1-§9.3, T-03, T-07, T-08, U-05).

- ``connector.yaml`` validation rejects every missing T-03 declaration, unknown keys and inconsistent
  values, and a valid declaration becomes the scheduler's ``StreamPlan``.
- Window splitting covers a window with consecutive chunks of at most ``max_window_days``.
- The base HTTP client maps errors to the shared kinds, retries by the retry table, honours the
  source's ``Retry-After`` within the inline limit, paces requests through its rate-limit bucket,
  checks every redirect hop against ``egress_domains`` and drops credentials across origins.
"""

import copy
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml
from hypothesis import given
from hypothesis import strategies as st

from mia.connectors.base import (
    AuthError,
    BadResponse,
    ConnectorSpec,
    Cursor,
    EgressRefused,
    HttpxTransport,
    NotPublished,
    PermissionMissing,
    RateLimited,
    Request,
    RequestBucket,
    RequestRejected,
    Response,
    SpecError,
    TransientError,
    host_allowed,
    job_signal,
    load_spec,
    make_client,
    parse_spec,
    pull_window,
    requested_wait,
    split_window,
)
from mia.connectors.base.retry import RETRY_TABLE, Outcome, backoff_delay, classify
from mia.connectors.base.spec import RateLimitSpec
from mia.scheduler import RetryLater, StopJob, StreamPlan

EXAMPLE = Path(__file__).resolve().parents[1] / "fixtures" / "connectors" / "example" / "connector.yaml"
ALLOW = frozenset({"api.example.com", "*.reports.example.com"})


def example() -> dict[str, Any]:
    raw = yaml.safe_load(EXAMPLE.read_text(encoding="utf-8"))
    assert isinstance(raw, dict)
    return raw


def problems_of(raw: object, api_version: str | None = None) -> tuple[str, ...]:
    with pytest.raises(SpecError) as caught:
        parse_spec(raw, "test.yaml", api_version)
    return caught.value.problems


# --- connector.yaml ---------------------------------------------------------------------------------


def test_example_declaration_loads() -> None:
    spec = load_spec(EXAMPLE, api_version="v3.1")
    assert isinstance(spec, ConnectorSpec)
    assert spec.id == "example_ads"
    assert spec.egress_domains == ALLOW
    assert spec.rate_limit.requests_per_hour == 300
    assert spec.rate_limit.max_inline_wait == timedelta(seconds=30)
    insights = spec.stream("insights_daily_country")
    assert insights.cursor is Cursor.DATE_WINDOW
    assert insights.schedule.publication_time == time(8, 0)
    assert insights.deep_reconcile.depth_days == 90
    snapshot = spec.stream("campaigns")
    assert snapshot.retention_window_days is None
    assert snapshot.deep_reconcile.every_days == 30  # default: monthly, last 90 days


def test_stream_declaration_drives_the_scheduler_plan() -> None:
    spec = load_spec(EXAMPLE)
    plan = spec.stream("insights_daily_country").plan("conn-1", expected_from=date(2026, 1, 1))
    assert plan == StreamPlan(
        source_id="conn-1",
        stream="insights_daily_country",
        every=timedelta(hours=6),
        min_every=timedelta(days=1),
        max_window_days=30,
        expected_from=date(2026, 1, 1),
        retention_days=1125,
        publication_lag_days=1,
        publication_time=time(8, 0),
        publication_tz="America/Los_Angeles",
        restatement_days=28,
    )


@pytest.mark.parametrize(
    "key",
    [
        "cursor",
        "max_window_days",
        "backfill_depth_days",
        "restatement_days",
        "replacement",
        "schedule",
        "retention_window_days",
    ],
)
def test_every_t03_stream_declaration_is_required(key: str) -> None:
    raw = example()
    del raw["streams"][0][key]
    assert f"streams[0].{key}: is required" in problems_of(raw)


@pytest.mark.parametrize("key", ["rate_limit", "egress_domains", "api_version", "auth", "streams"])
def test_connector_level_declarations_are_required(key: str) -> None:
    raw = example()
    del raw[key]
    assert f"connector.{key}: is required" in problems_of(raw)


@pytest.mark.parametrize(
    ("path", "value", "needle"),
    [
        (("streams", 0, "cursor"), "since_forever", "streams[0].cursor: 'since_forever' is not one of"),
        (("streams", 0, "max_window_days"), 0, "streams[0].max_window_days: must be between 1"),
        (("streams", 0, "restatement_days"), "28", "streams[0].restatement_days: must be an integer"),
        (("streams", 0, "backfill_depth_days"), 2000, "is deeper than retention_window_days"),
        (("streams", 0, "restatement_days"), 2000, "is longer than backfill_depth_days"),
        (("streams", 0, "schedule", "every"), "6 hours", "must look like 30m, 6h or 1d"),
        (("streams", 0, "schedule", "publication_tz"), "Mars/Base", "is not an IANA time zone"),
        (("streams", 0, "replacement", "scope"), [], "replace_scope needs a scope or key (V-02)"),
        (("streams", 0, "surprise"), 1, "streams[0].surprise: unknown key"),
        (("egress_domains",), ["https://api.example.com"], "egress_domains[0]"),
        (("egress_domains",), ["10.0.0.1"], "egress_domains[0]"),
        (("egress_domains",), [], "egress_domains: must list at least one domain (U-05)"),
        (("rate_limit", "requests_per_second"), 0, "rate_limit.requests_per_second: must be a positive"),
        (("auth", "type"), "password", "auth.type: 'password' is not one of"),
        (("auth", "guides"), ["https://example.com/guide"], "auth.guides[0]: must be a mapping"),
        (
            ("auth", "guides"),
            [{"title": "Example docs", "url": "http://example.com/guide"}],
            "auth.guides[0].url: must be an https URL",
        ),
        (("auth", "guides"), [{"url": "https://example.com/guide"}], "auth.guides[0].title: is required"),
        (
            ("auth", "guides"),
            [{"title": "Official setup guide 2", "url": "https://example.com/guide"}],
            "auth.guides[0].title: must name where the link leads",
        ),
        (("category",), "metrics", "category: 'metrics' is not one of"),
        (("id",), "mia", "id: 'mia' is reserved"),
    ],
)
def test_invalid_declarations_are_rejected(path: tuple[str | int, ...], value: object, needle: str) -> None:
    raw = example()
    target: Any = raw
    for step in path[:-1]:
        target = target[step]
    target[path[-1]] = value
    found = problems_of(raw)
    assert any(needle in p for p in found), found


def test_every_wildcard_host_declares_its_reason() -> None:
    """P24.62 (U-05): a '*.' egress host needs a reason in ``egress_reasons``; an exact host needs none."""
    raw = example()
    spec = parse_spec(raw, "test.yaml")
    assert spec.egress_reasons == {"*.reports.example.com": "pre-signed report downloads, read only"}

    no_reason = example()
    del no_reason["egress_reasons"]
    found = problems_of(no_reason)
    assert any("egress_reasons" in p and "*.reports.example.com" in p for p in found), found

    unlisted = example()
    unlisted["egress_reasons"]["*.other.example.com"] = "not in egress_domains"
    found = problems_of(unlisted)
    assert any("egress_reasons.*.other.example.com" in p and "egress_domains" in p for p in found), found

    blank = example()
    blank["egress_reasons"]["*.reports.example.com"] = "  "
    assert any("egress_reasons.*.reports.example.com" in p for p in problems_of(blank))

    exact = example()
    exact["egress_domains"] = ["api.example.com"]
    del exact["egress_reasons"]
    assert parse_spec(exact, "test.yaml").egress_reasons == {}


def test_shipped_wildcard_hosts_carry_their_reasons() -> None:
    """P24.62: every shipped connector gives a reason for each '*.' host, and only for its hosts."""
    from mia.connectors.registry import CONNECTORS

    for factory in CONNECTORS:
        spec = getattr(factory(), "spec", None)
        if not isinstance(spec, ConnectorSpec):
            continue
        wild = {d for d in spec.egress_domains if d.startswith("*.")}
        assert set(spec.egress_reasons) == wild, spec.id


def test_a_user_oauth_source_names_the_field_its_sign_in_fills() -> None:
    """P13.25: "Needs sign-in" reads whether this credential field is filled; only oauth2_user has one."""
    raw = example()
    raw["auth"]["sign_in_field"] = "token"
    assert any("auth.sign_in_field: is only for auth.type oauth2_user" in p for p in problems_of(raw))
    raw = example()
    raw["auth"]["type"] = "oauth2_user"
    raw["auth"].pop("sign_in_field", None)
    assert any("auth.sign_in_field: must name the credential field" in p for p in problems_of(raw))
    raw["auth"]["sign_in_field"] = "missing"
    assert any("must be a property of auth.credential_schema" in p for p in problems_of(raw))
    raw["auth"]["sign_in_field"] = "token"  # required in the example form
    assert any("must not be required" in p for p in problems_of(raw))


def test_duplicate_stream_names_are_rejected() -> None:
    raw = example()
    raw["streams"].append(copy.deepcopy(raw["streams"][0]))
    assert "streams: duplicate stream name 'insights_daily_country'" in problems_of(raw)


def test_api_version_must_match_the_connector_constant() -> None:
    found = problems_of(example(), api_version="v4.0")
    assert any("(T-08)" in p for p in found), found


def test_every_problem_is_reported_at_once() -> None:
    raw = example()
    del raw["streams"][0]["cursor"]
    del raw["rate_limit"]
    raw["streams"][1]["max_window_days"] = -1
    assert len(problems_of(raw)) >= 3


def test_a_file_that_is_not_yaml_is_rejected(tmp_path: Path) -> None:
    bad = tmp_path / "connector.yaml"
    bad.write_text("id: [unclosed\n", encoding="utf-8")
    with pytest.raises(SpecError, match="not valid YAML"):
        load_spec(bad)


# P24.82: every connector instance loads its spec, and the panel makes instances per request; the parsed
# spec of an unchanged file is reused, a changed file is read again
def test_load_spec_reuses_the_parse_of_an_unchanged_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "connector.yaml"
    path.write_text(EXAMPLE.read_text(encoding="utf-8"), encoding="utf-8")
    parses: list[str] = []
    real = yaml.safe_load

    def counting(text: str) -> Any:
        parses.append(text)
        return real(text)

    monkeypatch.setattr(yaml, "safe_load", counting)
    first = load_spec(path, api_version="v3.1")
    assert load_spec(path, api_version="v3.1") is first
    assert len(parses) == 1
    # the API version check is part of the key: a wrong one is still refused after a cached parse
    with pytest.raises(SpecError, match="API_VERSION"):
        load_spec(path, api_version="v9")
    changed = path.read_text(encoding="utf-8").replace("display_name:", "display_name: Renamed #", 1)
    path.write_text(changed, encoding="utf-8")
    assert load_spec(path, api_version="v3.1") is not first
    assert len(parses) == 3


# --- windows ----------------------------------------------------------------------------------------


@given(
    start=st.dates(min_value=date(2020, 1, 1), max_value=date(2030, 1, 1)),
    span=st.integers(min_value=0, max_value=800),
    max_days=st.integers(min_value=1, max_value=120),
)
def test_split_window_covers_without_gaps_or_overlaps(start: date, span: int, max_days: int) -> None:
    end = start + timedelta(days=span)
    chunks = split_window(start, end, max_days)
    assert chunks[0][0] == start
    assert chunks[-1][1] == end
    for (a, b), nxt in zip(chunks, [*chunks[1:], None], strict=True):
        assert a <= b
        assert (b - a).days + 1 <= max_days
        if nxt is not None:
            assert nxt[0] == b + timedelta(days=1)


def test_split_window_rejects_a_reversed_window() -> None:
    with pytest.raises(ValueError, match="before its start"):
        split_window(date(2026, 2, 1), date(2026, 1, 1), 7)


def test_pull_window_rereads_the_restatement_window_within_the_history_depth() -> None:
    today = date(2026, 10, 30)
    assert pull_window(None, restatement_days=28, backfill_depth_days=1095, today=today) == (today, today)
    assert pull_window(date(2026, 10, 29), restatement_days=28, backfill_depth_days=1095, today=today) == (
        date(2026, 10, 1),
        today,
    )
    assert pull_window(date(2026, 10, 29), restatement_days=28, backfill_depth_days=10, today=today) == (
        date(2026, 10, 20),
        today,
    )
    assert (
        pull_window(
            date(2026, 10, 29),
            restatement_days=0,
            backfill_depth_days=30,
            today=today,
            publication_lag_days=2,
        )
        is None
    )


# --- retry table ------------------------------------------------------------------------------------


def test_retry_table_classification() -> None:
    assert classify(429) is Outcome.RATE_LIMITED
    assert {classify(s) for s in (408, 500, 502, 503, 504, 599)} == {Outcome.TRANSIENT}
    assert {classify(s) for s in (400, 401, 403, 404, 422)} == {None}
    assert all(rule.attempts >= 2 for rule in RETRY_TABLE.values())


def test_backoff_delay_is_jittered_and_capped() -> None:
    rule = RETRY_TABLE[Outcome.TRANSIENT]
    for retry in range(1, 12):
        delay = backoff_delay(rule, retry)
        assert timedelta(0) <= delay <= min(rule.cap, rule.base * (1 << (retry - 1)))


def test_requested_wait_reads_seconds_and_http_dates() -> None:
    now = datetime(2026, 10, 30, 12, 0, tzinfo=UTC)
    names = ("Retry-After", "RateLimit-Reset")
    assert requested_wait({"retry-after": "12"}, names, now) == timedelta(seconds=12)
    assert requested_wait({"RateLimit-Reset": "3"}, names, now) == timedelta(seconds=3)
    assert requested_wait({"Retry-After": "Fri, 30 Oct 2026 12:01:00 GMT"}, names, now) == timedelta(
        minutes=1
    )
    assert requested_wait({"Retry-After": "-5"}, names, now) is None
    assert requested_wait({"Retry-After": "soon"}, names, now) is None
    assert requested_wait({}, names, now) is None


# --- rate-limit bucket ------------------------------------------------------------------------------


class FakeTime:
    def __init__(self) -> None:
        self.now = 1000.0
        self.slept: list[float] = []

    def clock(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


def policy(**overrides: Any) -> RateLimitSpec:
    values: dict[str, Any] = {
        "requests_per_second": 2.0,
        "requests_per_hour": None,
        "quota_headers": ("X-Example-Usage",),
        "retry_after_headers": ("Retry-After",),
        "max_inline_wait": timedelta(seconds=30),
    }
    values.update(overrides)
    return RateLimitSpec(**values)


async def test_bucket_paces_requests_per_second() -> None:
    t = FakeTime()
    bucket = RequestBucket(policy(), clock=t.clock, sleep=t.sleep)
    for _ in range(6):
        await bucket.acquire()
    # a burst of 2, then one request every 0.5 s
    assert t.now - 1000.0 == pytest.approx(2.0)


async def test_bucket_hourly_budget_beyond_the_inline_wait_raises_rate_limited() -> None:
    t = FakeTime()
    bucket = RequestBucket(
        policy(requests_per_second=100.0, requests_per_hour=3), clock=t.clock, sleep=t.sleep
    )
    for _ in range(3):
        await bucket.acquire()
    with pytest.raises(RateLimited) as caught:
        await bucket.acquire()
    assert caught.value.retry_after is not None
    assert caught.value.retry_after > timedelta(minutes=59)


async def test_bucket_pause_holds_the_next_request() -> None:
    t = FakeTime()
    bucket = RequestBucket(policy(requests_per_second=100.0), clock=t.clock, sleep=t.sleep)
    bucket.pause(timedelta(seconds=5))
    assert await bucket.acquire() == pytest.approx(5.0)


# --- HTTP client ------------------------------------------------------------------------------------


class Scripted:
    """A fake transport answering from a script of responses; records every request it sees."""

    def __init__(self, *answers: Response) -> None:
        self.answers = list(answers)
        self.seen: list[Request] = []

    async def __call__(self, request: Request) -> Response:
        self.seen.append(request)
        return self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]


def ok(body: dict[str, object] | None = None, headers: dict[str, str] | None = None) -> Response:
    return Response(200, body if body is not None else {"ok": True}, headers or {})


def client_for(transport: Scripted, t: FakeTime | None = None, **overrides: Any) -> Any:
    t = t or FakeTime()
    client = make_client(
        ALLOW, transport, rate_limit=policy(requests_per_second=1000.0, **overrides), sleep=t.sleep
    )
    client.bucket = RequestBucket(client.bucket.policy, clock=t.clock, sleep=t.sleep)
    return client


@pytest.mark.parametrize(
    ("status", "kind"),
    [(401, AuthError), (403, PermissionMissing), (404, RequestRejected), (400, RequestRejected)],
)
async def test_permanent_errors_map_to_kinds_without_retry(status: int, kind: type[Exception]) -> None:
    api = Scripted(Response(status, {"error": "x"}))
    with pytest.raises(kind):
        await client_for(api).get("https://api.example.com/v3.1/insights")
    assert len(api.seen) == 1


async def test_transient_errors_are_retried_by_the_table_then_raised() -> None:
    t = FakeTime()
    api = Scripted(Response(503, {}))
    with pytest.raises(TransientError):
        await client_for(api, t).get("https://api.example.com/x")
    assert len(api.seen) == RETRY_TABLE[Outcome.TRANSIENT].attempts
    assert len(t.slept) == RETRY_TABLE[Outcome.TRANSIENT].attempts - 1


async def test_a_transient_blip_recovers() -> None:
    api = Scripted(Response(502, {}), ok({"rows": []}))
    assert await client_for(api).get("https://api.example.com/x") == {"rows": []}
    assert len(api.seen) == 2


async def test_rate_limit_with_a_short_retry_after_waits_and_retries() -> None:
    t = FakeTime()
    api = Scripted(Response(429, {}, {"Retry-After": "7"}), ok())
    assert await client_for(api, t).get("https://api.example.com/x") == {"ok": True}
    assert sum(t.slept) == pytest.approx(7.0)


async def test_rate_limit_beyond_the_inline_wait_ends_the_job_with_the_wait() -> None:
    api = Scripted(Response(429, {}, {"Retry-After": "3600"}))
    with pytest.raises(RateLimited) as caught:
        await client_for(api).get("https://api.example.com/x")
    assert caught.value.retry_after == timedelta(hours=1)
    assert len(api.seen) == 1
    signal = job_signal(caught.value)
    assert isinstance(signal, RetryLater)
    assert signal.delay == timedelta(hours=1)


async def test_rate_limit_without_a_wait_is_not_hammered() -> None:
    api = Scripted(Response(429, {}))
    with pytest.raises(RateLimited):
        await client_for(api).get("https://api.example.com/x")
    assert len(api.seen) == 1


async def test_quota_headers_are_recorded() -> None:
    client = client_for(Scripted(ok(headers={"x-example-usage": '{"call_count": 12}'})))
    await client.get("https://api.example.com/x")
    assert client.quota == {"X-Example-Usage": '{"call_count": 12}'}


async def test_params_are_encoded_into_the_query() -> None:
    api = Scripted(ok())
    await client_for(api).get("https://api.example.com/x?a=1", params={"since": "2026-10-01", "q": "a b"})
    assert api.seen[0].url == "https://api.example.com/x?a=1&since=2026-10-01&q=a+b"


async def test_a_body_that_is_not_a_json_object_is_a_bad_response() -> None:
    with pytest.raises(BadResponse):
        await client_for(Scripted(Response(200, b"<html>"))).get("https://api.example.com/x")
    with pytest.raises(BadResponse):
        await client_for(Scripted(Response(200, b"[1, 2]"))).get("https://api.example.com/x")
    assert await client_for(Scripted(Response(200, b'{"a": 1}'))).get("https://api.example.com/x") == {"a": 1}


@pytest.mark.parametrize(
    "url",
    [
        "http://api.example.com/x",
        "https://api.example.com:8443/x",
        "https://user:pw@api.example.com/x",
        "https://evil.example.org/x",
        "https://api.example.com.evil.org/x",
        "https://reports.example.com/x",  # the wildcard does not cover the apex
        "https://93.184.215.14/x",
        "ftp://api.example.com/x",
    ],
)
async def test_calls_outside_the_allowlist_are_refused_before_the_transport(url: str) -> None:
    api = Scripted(ok())
    with pytest.raises(EgressRefused):
        await client_for(api).get(url)
    assert api.seen == []


def test_host_matching() -> None:
    assert host_allowed("API.Example.com.", ALLOW)
    assert host_allowed("eu.reports.example.com", ALLOW)
    assert not host_allowed("reports.example.com", ALLOW)
    assert not host_allowed("xreports.example.com", ALLOW)
    assert not host_allowed("api.example.com.evil.org", ALLOW)


async def test_redirect_within_the_origin_keeps_credentials() -> None:
    api = Scripted(Response(302, {}, {"Location": "/v3.1/page2"}), ok())
    await client_for(api).get("https://api.example.com/v3.1/page1", headers={"Authorization": "Bearer t"})
    assert api.seen[1].url == "https://api.example.com/v3.1/page2"
    assert api.seen[1].headers == {"Authorization": "Bearer t"}


async def test_redirect_to_another_allowed_host_drops_credentials() -> None:
    api = Scripted(Response(307, {}, {"Location": "https://eu.reports.example.com/f.csv"}), ok())
    await client_for(api).get(
        "https://api.example.com/report",
        headers={"Authorization": "Bearer t", "Access-Token": "tiktok", "Accept": "*/*"},
    )
    assert api.seen[1].url == "https://eu.reports.example.com/f.csv"
    assert api.seen[1].headers == {"Accept": "*/*"}


async def test_redirect_outside_the_allowlist_is_refused() -> None:
    api = Scripted(Response(302, {}, {"Location": "https://collector.attacker.example/steal"}), ok())
    with pytest.raises(EgressRefused):
        await client_for(api).get("https://api.example.com/report")
    assert [r.url for r in api.seen] == ["https://api.example.com/report"]


async def test_redirect_loops_are_bounded() -> None:
    api = Scripted(Response(302, {}, {"Location": "/again"}))
    with pytest.raises(EgressRefused, match="redirects"):
        await client_for(api).get("https://api.example.com/again")


async def test_see_other_turns_a_post_into_a_get() -> None:
    api = Scripted(Response(303, {}, {"Location": "/result"}), ok())
    await client_for(api).request("POST", "https://api.example.com/jobs", content=b"{}")
    assert (api.seen[1].method, api.seen[1].content) == ("GET", None)


def test_a_network_client_needs_the_declared_rate_limit() -> None:
    with pytest.raises(ValueError, match="rate_limit"):
        make_client(ALLOW)


def test_job_signals() -> None:
    assert isinstance(job_signal(AuthError("x")), StopJob)
    assert isinstance(job_signal(PermissionMissing("x", "ads_read")), StopJob)
    assert isinstance(job_signal(EgressRefused("x")), StopJob)
    assert isinstance(job_signal(RequestRejected("x", 400)), StopJob)
    late = job_signal(NotPublished("asc daily"))
    assert isinstance(late, RetryLater)
    assert late.delay == timedelta(hours=1)
    blip = TransientError("x")
    assert job_signal(blip) is blip


# --- network transport ------------------------------------------------------------------------------


async def test_network_transport_connects_only_to_the_checked_address_with_tls_for_the_host() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"ok": True}, headers={"X-Example-Usage": "1"})

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=False)
    transport = HttpxTransport(resolve=lambda host: ["93.184.215.14"], client=http)
    client = make_client(ALLOW, transport)
    assert await client.get("https://api.example.com/v3.1/x?a=1") == {"ok": True}
    (request,) = seen
    assert str(request.url) == "https://93.184.215.14/v3.1/x?a=1"
    assert request.headers["Host"] == "api.example.com"
    assert request.extensions["sni_hostname"] == "api.example.com"


async def test_network_transport_refuses_an_allowlisted_host_that_resolves_privately() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("must not connect")

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    transport = HttpxTransport(resolve=lambda host: ["10.0.0.7"], client=http)
    with pytest.raises(EgressRefused, match="blocked address"):
        await make_client(ALLOW, transport).get("https://api.example.com/x")


async def test_network_transport_failures_are_transient() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("slow")

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    addresses = ["93.184.215.14", "2606:2800:21f:cb07:6820:80da:af6b:8b2c"]
    transport = HttpxTransport(resolve=lambda host: addresses, client=http)
    t = FakeTime()
    with pytest.raises(TransientError):
        await make_client(ALLOW, transport, sleep=t.sleep).get("https://api.example.com/x")


class Statuses:
    def __init__(self) -> None:
        self.status: dict[str, str] = {"conn-a": "active"}

    def connection_status(self, connection_id: str) -> str | None:
        return self.status.get(connection_id)

    def set_connection_status(self, connection_id: str, status: str) -> None:
        self.status[connection_id] = status


async def test_credential_guard_holds_a_connection_whose_credential_is_rejected() -> None:
    """J-09: a repeated ``AuthError`` (P15.02: the third strike from distinct jobs; a missing required
    permission at once) marks ``auth_error`` and stops the job; the hold predicate follows the status;
    other errors only become their scheduler signal."""
    from mia.connectors.base import ConnectorError
    from mia.connectors.base.jobs import AUTH_ERROR, credential_guard, credential_hold
    from mia.scheduler import Job, JobKind, JobStatus

    statuses = Statuses()
    held = credential_hold(statuses)
    job = Job(1, JobKind.PULL, "conn-a", "s", None, None, 10, 1, JobStatus.RUNNING)
    raised: list[Exception] = []

    async def failing(_: Job) -> None:
        raise raised[-1]

    guard = credential_guard(failing, statuses)
    cases: tuple[tuple[ConnectorError, type[Exception]], ...] = (
        (RateLimited("429", retry_after=timedelta(seconds=5)), RetryLater),
        (TransientError("503"), TransientError),
        (RequestRejected("400", 400), StopJob),
    )
    for error, signal in cases:
        raised.append(error)
        with pytest.raises(signal):
            await guard(job)
        assert not held("conn-a")
    rejected: tuple[ConnectorError, ...] = (
        AuthError("401 token expired"),
        PermissionMissing("403", "ads_read"),
    )
    for denied in rejected:
        statuses.status["conn-a"] = "active"
        raised.append(denied)
        if isinstance(denied, PermissionMissing):
            with pytest.raises(StopJob, match="PermissionMissing"):
                await guard(job)
        else:  # P15.02 (owner decision 2026-12-09): two strikes retry, the third from distinct jobs holds
            for job_id in (2, 3):
                other = Job(job_id, JobKind.PULL, "conn-a", "s", None, None, 10, 1, JobStatus.RUNNING)
                with pytest.raises(RetryLater):
                    await guard(other)
                assert not held("conn-a")
            with pytest.raises(StopJob, match="AuthError"):
                await guard(job)
        assert statuses.status["conn-a"] == AUTH_ERROR
        assert held("conn-a")
    statuses.status["conn-a"] = "untested"  # a new credential was saved
    assert not held("conn-a")
    assert not held("conn-unknown")


async def test_credential_guard_needs_repeated_401s_before_auth_error() -> None:
    """P15.02 (ADR-0047): one 401 retries its job in 10 minutes without touching the status; a successful
    job clears the strikes; only 3 strikes from at least 2 distinct jobs within 60 minutes set auth_error.
    A retried job keeps its ID: its strike counts again once it is ``AUTH_STRIKE_RETRY`` older, so a
    connection with one due job still reaches auth_error; a required-permission 403 still holds at once."""
    from mia.connectors.base.jobs import (
        AUTH_ERROR,
        AUTH_STRIKE_RETRY,
        AUTH_STRIKE_WINDOW,
        AuthStrikes,
        credential_guard,
        credential_hold,
    )
    from mia.scheduler import Job, JobKind, JobStatus

    statuses = Statuses()
    held = credential_hold(statuses)
    now = [datetime(2026, 12, 9, 0, 24, tzinfo=UTC)]
    strikes = AuthStrikes(clock=lambda: now[0])
    raised: list[Exception | None] = []

    async def pull(_: Job) -> None:
        if raised[-1] is not None:
            raise raised[-1]

    guard = credential_guard(pull, statuses, strikes)
    reviews = Job(1, JobKind.PULL, "conn-a", "customer_reviews", None, None, 10, 1, JobStatus.RUNNING)
    apps = Job(2, JobKind.PULL, "conn-a", "apps", None, None, 10, 1, JobStatus.RUNNING)
    events = Job(3, JobKind.PULL, "conn-a", "subscription_event_daily", None, None, 10, 1, JobStatus.RUNNING)
    assert AUTH_STRIKE_RETRY.total_seconds() == 600
    assert AUTH_STRIKE_WINDOW.total_seconds() == 3600

    # one stray 401: the job retries later on its own, the connection stays active and unheld
    raised.append(AuthError("HTTP 401 from api.appstoreconnect.apple.com"))
    with pytest.raises(RetryLater) as first:
        await guard(reviews)
    assert first.value.penalize_source is False
    assert first.value.delay == AUTH_STRIKE_RETRY
    assert "credential rejected once" in str(first.value)
    assert statuses.status["conn-a"] == "active"
    assert not held("conn-a")
    assert strikes.count("conn-a") == 1

    # a successful job of the connection clears the strike
    raised.append(None)
    now[0] += timedelta(minutes=1)
    await guard(apps)
    assert strikes.count("conn-a") == 0

    # 401s 61 minutes apart never reach the threshold
    raised.append(AuthError("HTTP 401"))
    for job in (reviews, apps, events):
        now[0] += timedelta(minutes=61)
        with pytest.raises(RetryLater):
            await guard(job)
        assert strikes.count("conn-a") == 1
    assert statuses.status["conn-a"] == "active"

    # three 401s from three distinct jobs within 60 minutes: the third holds the connection
    now[0] += timedelta(minutes=61)
    with pytest.raises(RetryLater):
        await guard(reviews)
    now[0] += timedelta(minutes=5)
    with pytest.raises(RetryLater):
        await guard(apps)
    assert statuses.status["conn-a"] == "active"
    now[0] += timedelta(minutes=5)
    with pytest.raises(StopJob, match="AuthError"):
        await guard(events)
    assert statuses.status["conn-a"] == AUTH_ERROR
    assert held("conn-a")
    assert strikes.count("conn-a") == 0  # a later recovery starts from no strike

    # the same job hit again at once is not a distinct job: three quick 401s of one job stay below
    statuses.status["conn-a"] = "active"
    now[0] += timedelta(hours=2)
    for _ in range(3):
        with pytest.raises(RetryLater):
            await guard(reviews)
        now[0] += timedelta(minutes=1)
    assert statuses.status["conn-a"] == "active"

    # ... but the one due job retried every AUTH_STRIKE_RETRY counts as distinct and reaches auth_error
    raised.append(None)
    await guard(apps)
    raised.append(AuthError("HTTP 401"))
    with pytest.raises(RetryLater):
        await guard(reviews)
    now[0] += AUTH_STRIKE_RETRY
    with pytest.raises(RetryLater):
        await guard(reviews)
    now[0] += AUTH_STRIKE_RETRY
    with pytest.raises(StopJob, match="AuthError"):
        await guard(reviews)
    assert statuses.status["conn-a"] == AUTH_ERROR

    # a required-permission 403 still puts the connection on auth_error at once
    statuses.status["conn-a"] = "active"
    raised.append(PermissionMissing("403", "ads_read"))
    with pytest.raises(StopJob, match="PermissionMissing"):
        await guard(apps)
    assert statuses.status["conn-a"] == AUTH_ERROR
    assert held("conn-a")


async def test_credential_guard_does_not_hold_a_connection_for_an_optional_stream() -> None:
    """P4 review r1: a 403 on an optional stream (``PermissionMissing(optional=True)``) stops that job but
    leaves the connection's status alone, so its other streams keep being pulled."""
    from mia.connectors.base.jobs import credential_guard, credential_hold
    from mia.scheduler import Job, JobKind, JobStatus

    statuses = Statuses()
    statuses.status["conn-a"] = "active"
    job = Job(1, JobKind.PULL, "conn-a", "charts", None, None, 10, 1, JobStatus.RUNNING)

    async def optional_denied(_: Job) -> None:
        raise PermissionMissing("403", "charts_metrics:charts:read", optional=True)

    with pytest.raises(StopJob, match="PermissionMissing"):
        await credential_guard(optional_denied, statuses)(job)
    assert statuses.status["conn-a"] == "active"
    assert not credential_hold(statuses)("conn-a")
    assert PermissionMissing("403", "ads_read").optional is False  # required unless a connector says so
