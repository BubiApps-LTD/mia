# SPDX-License-Identifier: AGPL-3.0-only

"""P11.38: a source's error reason is kept on the job, scrubbed, and every retry leaves a trace."""

import json
import logging
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import Engine

from mia.connectors.base import ConnectorError, job_signal
from mia.connectors.base.errors import PermissionMissing, RequestRejected, TransientError
from mia.connectors.base.http import (
    UNPACED,
    HttpClient,
    Request,
    Response,
    TransportFailure,
    vendor_reason,
)
from mia.scheduler import BucketPolicy, Job, JobKind, JobQueue, JobStatus, Priority, Scheduler
from mia.state import open_state
from mia.vault import REDACTOR

T0 = datetime(2026, 11, 27, 9, 0, tzinfo=UTC)
UNLIMITED = BucketPolicy(capacity=1000, refill_per_second=1000, max_concurrent=100)
ALLOW = frozenset({"googleads.googleapis.com"})
URL = "https://googleads.googleapis.com/v21/customers/1234567890/googleAds:searchStream"
BEARER_CANARY = "planted-canary-bearer-1234567890"
EMAIL = "owner.person@example.com"
QUERY_CANARY = "planted-canary-query-1234567890"


class Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> datetime:
        return self.now


class Scripted:
    def __init__(self, *answers: Response) -> None:
        self.answers = list(answers)

    async def __call__(self, request: Request) -> Response:
        return self.answers.pop(0)


async def no_sleep(seconds: float) -> None:
    return None


def client(*answers: Response) -> HttpClient:
    return HttpClient(ALLOW, Scripted(*answers), rate_limit=UNPACED, sleep=no_sleep)


def google_ads_400() -> bytes:
    """Google Ads' error answer, with a credential, an e-mail and a query secret echoed in its text."""
    return json.dumps(
        {
            "error": {
                "code": 400,
                "message": (
                    f"Request contains an invalid argument. Caller {EMAIL} sent Bearer {BEARER_CANARY} "
                    f"to https://x.example/cb?key={QUERY_CANARY}&a=1"
                ),
                "status": "INVALID_ARGUMENT",
                "details": [
                    {
                        "@type": "type.googleapis.com/google.ads.googleads.v21.errors.GoogleAdsFailure",
                        "errors": [
                            {
                                "errorCode": {"queryError": "INVALID_VALUE_WITH_DURING_OPERATOR"},
                                "message": "SELECT change_event.change_date_time FROM change_event ...",
                            }
                        ],
                        "requestId": "abc",
                    }
                ],
            }
        }
    ).encode()


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[Engine]:
    eng = open_state(tmp_path / "state.sqlite")
    yield eng
    eng.dispose()


@pytest.fixture
def queue(engine: Engine) -> JobQueue:
    return JobQueue(engine)


async def test_a_google_400_keeps_its_reason_on_the_job_without_secrets(queue: JobQueue) -> None:
    REDACTOR.register(BEARER_CANARY)
    try:
        api = client(Response(400, google_ads_400()), Response(400, google_ads_400()))  # retried once

        async def pull(job: Job) -> None:
            try:
                await api.get(URL)
            except ConnectorError as exc:
                raise job_signal(exc) from exc

        job_id = queue.enqueue(
            JobKind.BACKFILL, "google_ads", "change_events", priority=Priority.BACKFILL, now=T0
        )
        assert job_id is not None
        clock = Clock()
        scheduler = Scheduler(queue, {JobKind.BACKFILL: pull}, clock=clock, default_bucket=UNLIMITED)
        await scheduler.run_once()
        # P11.39: the first rejection is retried once, with the reason kept for the retry
        assert [j.job_id for j in queue.jobs(status=JobStatus.QUEUED)] == [job_id]
        assert (queue.last_retry_error_of(job_id) or "").startswith("stopped, retrying once: RequestRejected")
        clock.now += timedelta(hours=1, seconds=1)
        await scheduler.run_once()
        assert [j.job_id for j in queue.jobs(status=JobStatus.FAILED)] == [job_id]
        error = queue.error_of(job_id) or ""
        assert error.startswith("stopped: RequestRejected: HTTP 400 from googleads.googleapis.com: ")
        assert "INVALID_ARGUMENT" in error
        assert "queryError: INVALID_VALUE_WITH_DURING_OPERATOR" in error
        assert "Request contains an invalid argument." in error
        for secret in (BEARER_CANARY, EMAIL, QUERY_CANARY, "SELECT change_event"):
            assert secret not in error
    finally:
        REDACTOR.clear()


async def test_a_403_names_the_vendor_reason() -> None:
    body = {
        "error": {
            "code": 403,
            "message": "The caller does not have permission",
            "status": "PERMISSION_DENIED",
        }
    }
    with pytest.raises(PermissionMissing, match="PERMISSION_DENIED: The caller does not have permission"):
        await client(Response(403, body)).get(URL)


@pytest.mark.parametrize(
    ("body", "reason"),
    [
        ({"message": "invalid app id"}, "invalid app id"),
        ({"error": "invalid_grant", "error_description": "Token has been expired"}, "Token has been expired"),
        ({"errors": [{"message": "bad window"}]}, "bad window"),
        ([{"error": {"status": "NOT_FOUND", "message": "gone"}}], "NOT_FOUND: gone"),
        (
            {"error": {"status": "FAILED_PRECONDITION", "details": [{"reason": "APP_NOT_FOUND"}]}},
            "FAILED_PRECONDITION: APP_NOT_FOUND",
        ),
        (b"plain text reason\nsecond line", "plain text reason"),
        (b"<html><body>error</body></html>", None),
        (b"\xff\xfe", None),
        ({}, None),
    ],
)
def test_vendor_reason_shapes(body: object, reason: str | None) -> None:
    assert vendor_reason(body) == reason


def test_vendor_reason_is_cut_to_300_characters() -> None:
    reason = vendor_reason({"message": "x" * 1000}) or ""
    assert len(reason) == 300


async def test_a_rejected_request_without_a_body_keeps_the_status_line() -> None:
    with pytest.raises(RequestRejected) as caught:
        await client(Response(400, b"")).get(URL)
    assert str(caught.value) == "HTTP 400 from googleads.googleapis.com"


async def test_an_in_request_retry_logs_its_reason(caplog: pytest.LogCaptureFixture) -> None:
    body = {
        "error": {"code": 503, "message": "The service is currently unavailable.", "status": "UNAVAILABLE"}
    }
    api = client(Response(503, body), Response(200, {"results": []}))
    with caplog.at_level(logging.WARNING, logger="mia.connectors.base.http"):
        assert await api.get(URL) == {"results": []}
    [record] = [r for r in caplog.records if r.name == "mia.connectors.base.http"]
    assert record.levelno == logging.WARNING
    assert "retry 1" in record.getMessage()
    assert "UNAVAILABLE: The service is currently unavailable." in record.getMessage()
    assert "googleads.googleapis.com" in record.getMessage()  # P24.85: the retry names the request host


async def test_a_transport_failure_retry_names_the_host(caplog: pytest.LogCaptureFixture) -> None:
    """P24.85: 'transport failure to <host> (ReadTimeout)', so the log says which host did not answer."""
    answers: list[Response | Exception] = [TransportFailure("ReadTimeout"), Response(200, {"results": []})]

    async def flaky(request: Request) -> Response:
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    api = HttpClient(ALLOW, flaky, rate_limit=UNPACED, sleep=no_sleep)
    with caplog.at_level(logging.WARNING, logger="mia.connectors.base.http"):
        assert await api.get(URL) == {"results": []}
    [record] = [r for r in caplog.records if r.name == "mia.connectors.base.http"]
    assert "retry 1 of 2: transport failure to googleads.googleapis.com (ReadTimeout)" in record.getMessage()


async def test_a_write_transport_failure_names_the_host() -> None:
    async def down(request: Request) -> Response:
        raise TransportFailure("ConnectError")

    api = HttpClient(ALLOW, down, rate_limit=UNPACED, sleep=no_sleep)
    with pytest.raises(TransientError, match=r"transport failure to googleads\.googleapis\.com"):
        await api.send_once("POST", URL, content=b"{}")


async def test_transient_error_after_the_retries_carries_the_reason() -> None:
    body = {"error": {"code": 503, "message": "Backend error", "status": "UNAVAILABLE"}}
    with pytest.raises(TransientError, match="UNAVAILABLE: Backend error"):
        await client(*[Response(503, body)] * 10).get(URL)


async def test_a_job_that_retried_once_keeps_the_reason_after_it_succeeds(
    queue: JobQueue, caplog: pytest.LogCaptureFixture
) -> None:
    clock = Clock()
    calls = 0

    async def flaky(job: Job) -> None:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise TransientError("HTTP 503 from play.googleapis.com: UNAVAILABLE: Backend error")

    job_id = queue.enqueue(JobKind.PULL, "google_play", "vitals_daily", priority=Priority.PULL, now=T0)
    assert job_id is not None
    sched = Scheduler(queue, {JobKind.PULL: flaky}, clock=clock, default_bucket=UNLIMITED)
    with caplog.at_level(logging.WARNING, logger="mia.scheduler.runner"):
        await sched.run_once()
        clock.now += timedelta(hours=1)
        await sched.run_once()
    assert calls == 2
    assert [j.job_id for j in queue.jobs(status=JobStatus.DONE)] == [job_id]
    assert queue.error_of(job_id) is None  # done clears the error ...
    kept = queue.last_retry_error_of(job_id) or ""
    assert "TransientError" in kept  # ... but not the reason of the retry
    assert "UNAVAILABLE: Backend error" in kept
    [record] = [r for r in caplog.records if r.name == "mia.scheduler.runner"]
    assert record.levelno == logging.WARNING
    message = record.getMessage()
    assert "attempt 1" in message
    assert "UNAVAILABLE: Backend error" in message


async def test_a_job_that_never_retried_has_no_retry_reason(queue: JobQueue) -> None:
    async def fine(job: Job) -> None:
        return None

    job_id = queue.enqueue(JobKind.PULL, "s", "x", priority=Priority.PULL, now=T0)
    assert job_id is not None
    await Scheduler(queue, {JobKind.PULL: fine}, clock=Clock(), default_bucket=UNLIMITED).run_once()
    assert queue.last_retry_error_of(job_id) is None
