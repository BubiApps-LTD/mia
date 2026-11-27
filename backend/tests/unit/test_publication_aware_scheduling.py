# SPDX-License-Identifier: AGPL-3.0-only

"""P11.34: a not-yet-published report freezes only its own job.

A ``NotPublished`` wait re-queues just that job and leaves the source's bucket alone (a rate limit still
holds back the whole source, ``test_scheduler.py``); "today - lag" is counted in the stream's publication
time zone after its publication time plus grace, for the scheduled pull's window and for the daily gap
scan; the scan never expects today and skips days an active or the next scheduled pull will read; the ASC
404 guard and the scheduler share one publication moment (08:00 PT + 4 h).
"""

from collections.abc import Iterator
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path

import pytest
from sqlalchemy import Engine, select

from mia.connectors.app_store_connect import SALES_SUMMARY, AppStoreConnectConnector
from mia.connectors.app_store_connect.fake import (
    FakeAppStoreConnectApi,
    docs_credential,
    docs_key,
)
from mia.connectors.app_store_connect.fake import docs_sample as asc_sample
from mia.connectors.base import NotPublished, RateLimited, make_client
from mia.connectors.base.errors import job_signal
from mia.connectors.google_ads import GoogleAdsConnector
from mia.connectors.pulls import ConnectionPulls
from mia.lake.writer import LakeWriter
from mia.scheduler import (
    BucketPolicy,
    Job,
    JobKind,
    JobQueue,
    JobStatus,
    Priority,
    Scheduler,
    StreamPlan,
    scan_stream,
)
from mia.scheduler.model import from_text
from mia.state import open_state
from mia.state.schema import jobs

ASC = AppStoreConnectConnector(docs_credential(docs_key()))
ASC_SALES = ASC.spec.stream(SALES_SUMMARY.stream)


class FakeCoverage:
    def __init__(self, days: dict[tuple[str, str], set[date]]) -> None:
        self.days = days

    def covered_days(self, source_id: str, stream: str) -> set[date]:
        return set(self.days.get((source_id, stream), set()))


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[Engine]:
    eng = open_state(tmp_path / "state.sqlite")
    yield eng
    eng.dispose()


def _days(start: date, end: date) -> set[date]:
    return {start + timedelta(days=n) for n in range((end - start).days + 1)}


def _asc_plan() -> StreamPlan:
    """The ASC plan of the task: lag 1, America/Los_Angeles, publication 08:00 + 4 h grace."""
    return StreamPlan(
        "conn-asc",
        ASC_SALES.name,
        every=timedelta(hours=6),
        max_window_days=1,
        expected_from=date(2026, 11, 1),
        retention_days=365,
        publication_lag_days=1,
        publication_time=time(8, 0),
        publication_tz="America/Los_Angeles",
        publication_grace=timedelta(hours=4),
    )


def test_the_asc_declaration_and_the_404_guard_share_one_publication_moment() -> None:
    schedule = ASC_SALES.schedule
    assert (schedule.publication_time, schedule.publication_tz) == (time(8, 0), "America/Los_Angeles")
    assert schedule.publication_grace == timedelta(hours=4)
    plan = ASC_SALES.plan("conn-asc")  # the scheduler's plan carries the declared publication rule
    assert (plan.publication_time, plan.publication_tz, plan.publication_grace) == (
        time(8, 0),
        "America/Los_Angeles",
        timedelta(hours=4),
    )
    # 12:00 PT on the next day, the moment fetch_report stops treating a 404 as "not published yet"
    moment = schedule.published_at(date(2026, 11, 26))
    assert moment.astimezone(UTC) == datetime(2026, 11, 27, 20, 0, tzinfo=UTC)
    assert ASC._published_until(SALES_SUMMARY, date(2026, 11, 26)) == moment


def test_the_scan_waits_for_the_pacific_publication_of_an_asc_day(engine: Engine) -> None:
    queue = JobQueue(engine)
    plan = _asc_plan()
    coverage = FakeCoverage({("conn-asc", plan.stream): _days(date(2026, 11, 1), date(2026, 11, 25))})
    # 2026-11-26 16:00:30 PT: Apple publishes 11-26 on 11-27 at 08:00 PT (+ 4 h grace)
    result = scan_stream(plan, coverage, queue, datetime(2026, 11, 27, 0, 0, 30, tzinfo=UTC))
    assert (result.requeued_days, result.jobs) == (0, 0)
    assert queue.gaps("conn-asc") == []
    assert queue.jobs(kind=JobKind.GAP_FILL) == []
    # 13:00 PT on 11-27: the 11-26 file is due, so its missing day is a gap
    result = scan_stream(plan, coverage, queue, datetime(2026, 11, 27, 21, 0, tzinfo=UTC))
    assert (result.requeued_days, result.jobs) == (1, 1)
    [job] = queue.jobs(kind=JobKind.GAP_FILL)
    assert (job.window_start, job.window_end) == (date(2026, 11, 26), date(2026, 11, 26))


async def test_a_not_published_job_waits_alone_while_the_sources_other_jobs_run(engine: Engine) -> None:
    queue = JobQueue(engine)
    now = datetime(2026, 11, 27, 0, 2, 49, tzinfo=UTC)
    late = queue.enqueue(JobKind.GAP_FILL, "asc", "sales", priority=Priority.MANUAL, now=now,
                         window=(date(2026, 11, 26), date(2026, 11, 26)))  # fmt: skip
    others = [
        queue.enqueue(JobKind.PULL, "asc", stream, priority=Priority.PULL, now=now)
        for stream in ("subscriptions", "events", "reviews")
    ]
    ran: list[str] = []

    async def handler(job: Job) -> None:
        if job.job_id == late:
            raise job_signal(NotPublished("SALES 2026-11-26", retry_after=timedelta(hours=19)))
        ran.append(job.stream)

    sched = Scheduler(
        queue,
        {k: handler for k in (JobKind.PULL, JobKind.GAP_FILL)},
        clock=lambda: now,
        max_concurrency=1,
        default_bucket=BucketPolicy(capacity=10, refill_per_second=1, max_concurrent=1),
    )
    await sched.run_once()
    assert sorted(ran) == ["events", "reviews", "subscriptions"]  # the same tick, not 19 hours later
    by_id = {j.job_id: j for j in queue.jobs()}
    assert all(by_id[i].status is JobStatus.DONE for i in others if i is not None)
    assert (by_id[late].status, by_id[late].attempts) == (JobStatus.QUEUED, 0)  # type: ignore[index]
    with engine.connect() as conn:
        not_before = dict(conn.execute(select(jobs.c.job_id, jobs.c.not_before)).all())
    assert from_text(not_before[late]) == now + timedelta(hours=19)
    assert all(from_text(not_before[i]) == now for i in others)


def test_a_rate_limit_still_holds_back_the_whole_source() -> None:
    signal = job_signal(RateLimited("429", retry_after=timedelta(minutes=5)))
    assert getattr(signal, "penalize_source", None) is True
    assert getattr(job_signal(NotPublished("not yet")), "penalize_source", None) is False


def test_a_lag_0_stream_never_expects_today_and_queued_windows_are_not_gaps(engine: Engine) -> None:
    queue = JobQueue(engine)
    plan = StreamPlan("ads", "spend", every=timedelta(hours=6), max_window_days=30,
                      expected_from=date(2026, 11, 1), publication_lag_days=0)  # fmt: skip
    yesterday = date(2026, 11, 26)
    coverage = FakeCoverage({("ads", "spend"): _days(date(2026, 11, 1), yesterday)})
    result = scan_stream(plan, coverage, queue, datetime(2026, 11, 27, 0, 0, 10, tzinfo=UTC))
    assert (result.requeued_days, result.jobs) == (0, 0)  # today (11-27) is not missing yet
    assert queue.gaps("ads") == []

    # 11-10..11-12 are missing, but a queued backfill already reads 11-05..11-15
    held = _days(date(2026, 11, 1), yesterday) - _days(date(2026, 11, 10), date(2026, 11, 12))
    queue.enqueue(JobKind.BACKFILL, "ads", "spend", priority=Priority.BACKFILL, now=datetime.now(UTC),
                  window=(date(2026, 11, 5), date(2026, 11, 15)))  # fmt: skip
    result = scan_stream(plan, FakeCoverage({("ads", "spend"): held}), queue,
                         datetime(2026, 11, 27, 0, 0, 10, tzinfo=UTC))  # fmt: skip
    assert (result.requeued_days, result.jobs) == (0, 0)
    assert queue.gaps("ads") == []
    assert queue.jobs(kind=JobKind.GAP_FILL) == []


def test_the_scan_leaves_the_restatement_window_to_the_next_scheduled_pull(engine: Engine) -> None:
    queue = JobQueue(engine)
    plan = StreamPlan(
        "ads",
        "spend",
        every=timedelta(hours=6),
        max_window_days=30,
        expected_from=date(2026, 11, 1),
        publication_lag_days=0,
        restatement_days=3,
    )
    now = datetime(2026, 11, 27, 10, 0, tzinfo=UTC)
    queue.set_next_due("ads", "spend", now + timedelta(hours=2))
    coverage = FakeCoverage({("ads", "spend"): _days(date(2026, 11, 1), date(2026, 11, 20))})
    scan_stream(plan, coverage, queue, now)
    [job] = queue.jobs(kind=JobKind.GAP_FILL)
    # 11-24..11-27 are the next pull's restatement window; 11-21..11-23 are gaps
    assert (job.window_start, job.window_end) == (date(2026, 11, 21), date(2026, 11, 23))


def _pulls(engine: Engine, tmp_path: Path, now: datetime) -> ConnectionPulls:
    def credential(connection_id: str) -> dict[str, str]:
        raise LookupError(connection_id)

    return ConnectionPulls(engine, tmp_path / "lake", credential, dict, clock=lambda: now)


def _pull_job(stream: str) -> Job:
    return Job(1, JobKind.PULL, "conn-asc", stream, None, None, Priority.PULL, 1, JobStatus.RUNNING)


def test_an_asc_pull_after_utc_midnight_ends_at_the_last_published_pacific_day(
    engine: Engine, tmp_path: Path
) -> None:
    # 2026-11-27T00:26Z is 16:26 PT on 11-26: 11-25 is the newest Pacific day Apple has published
    pulls = _pulls(engine, tmp_path, datetime(2026, 11, 27, 0, 26, tzinfo=UTC))
    assert pulls._job_window(_pull_job(ASC_SALES.name), ASC_SALES) == (date(2026, 11, 25), date(2026, 11, 25))
    # 13:00 PT on 11-27: 11-26 is out
    pulls = _pulls(engine, tmp_path, datetime(2026, 11, 27, 21, 0, tzinfo=UTC))
    assert pulls._job_window(_pull_job(ASC_SALES.name), ASC_SALES)[1] == date(2026, 11, 26)


def test_a_lag_0_scheduled_pull_still_requests_today(engine: Engine, tmp_path: Path) -> None:
    stream = GoogleAdsConnector().spec.stream("campaign_country_daily")
    assert stream.schedule.publication_lag_days == 0
    pulls = _pulls(engine, tmp_path, datetime(2026, 11, 27, 10, 0, tzinfo=UTC))
    assert pulls._job_window(_pull_job(stream.name), stream) == (date(2026, 11, 27), date(2026, 11, 27))


async def test_an_asc_404_before_noon_pacific_is_not_published_and_writes_no_empty_day(
    tmp_path: Path,
) -> None:
    # 08:30 PT on 2026-01-07: Apple targets ~08:00, but a file missing before 12:00 PT may still come
    now = datetime(2026, 1, 7, 16, 30, tzinfo=UTC)
    key = docs_key()
    api = FakeAppStoreConnectApi(team=asc_sample(), public_key=key.public_key())
    connector = AppStoreConnectConnector(docs_credential(key), transport=api, now=lambda: now)
    lake = tmp_path / "lake"
    writer = LakeWriter(lake)
    client = make_client(connector.egress_domains, api)
    with pytest.raises(NotPublished) as caught:  # 01-06 has no sales file (404)
        await connector.pull_reports_to_lake(
            client, writer, date(2026, 1, 6), date(2026, 1, 6), [SALES_SUMMARY]
        )
    assert caught.value.retry_after == timedelta(hours=1)  # re-checked hourly, not at 12:00 PT only
    assert not lake.exists() or not any(p.is_file() for p in lake.rglob("*"))
