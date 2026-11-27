# SPDX-License-Identifier: AGPL-3.0-only

"""P11.42: Google Ads ``change_events`` stay inside Google's 30-day limit (docs/connectors/google-ads.md).

- The window is clamped when the pull runs, in the account's time zone: the GAQL lower bound is the first
  account day wholly after local now - 30 days + 10 minutes, the upper bound never after local now. The
  fake refuses a lower bound older than 30 days (HTTP 400), as Google does; the pull records the clamped
  window. Checked at UTC+3, UTC-8 and UTC+14, at 23:26Z (the pilot's failed backfill) and 21:30Z.
- A scheduled pull at UTC-8 after the UTC date turned still asks for today's local changes up to now.
- Generic: a dated job window older than now - ``retention_window_days`` is clamped before the connector
  is called, and a window wholly older is not sent at all.
"""

import re
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, ClassVar
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import Engine

from mia.connectors.base import RequestRejected, make_client
from mia.connectors.google_ads import CHANGE_EVENTS_STREAM, GoogleAdsConnector
from mia.connectors.google_ads.fake import CHANGE_EVENTS, FakeGoogleAdsApi, docs_credential, docs_sample
from mia.connectors.google_ads.history import change_event_query, change_window
from mia.connectors.pulls import ConnectionPulls, retention_clamp
from mia.lake.writer import LakeWriter
from mia.scheduler import Job, JobKind, JobStatus, Priority
from mia.state import open_state
from mia.state.projects import ProjectStore

PILOT_FAILURE = datetime(2026, 11, 26, 23, 26, 10, tzinfo=UTC)
"""Backfill job 3121 failed then with HTTP 400 (window 2026-10-28..2026-11-26, account in Istanbul)."""
BOUND = re.compile(r"change_date_time >= '([^']+)' AND change_event\.change_date_time < '([^']+)'")


def _change(moment: str, n: int) -> dict[str, Any]:
    """One account-level change at local ``moment`` (no campaign: kept by the App campaign filter)."""
    return {
        "change_event.resource_name": f"customers/1234567890/changeEvents/{n}~1~0",
        "change_event.change_date_time": moment,
        "change_event.change_resource_type": "ASSET",
        "change_event.change_resource_name": f"customers/1234567890/assets/{n}",
        "change_event.client_type": "GOOGLE_ADS_WEB_CLIENT",
        "change_event.user_email": "owner@example.com",
        "change_event.resource_change_operation": "CREATE",
        "change_event.changed_fields": "",
    }


def _setup(tz: str, now: datetime, changes: list[dict[str, Any]] | None = None) -> tuple[Any, ...]:
    account = docs_sample()
    account.time_zone = tz
    account.rows[CHANGE_EVENTS] = changes or []
    api = FakeGoogleAdsApi(accounts=[account], now=lambda: now)
    connector = GoogleAdsConnector(docs_credential(), transport=api, now=lambda: now)
    return connector, api, make_client(connector.egress_domains, api)


def _local(moment: str) -> datetime:
    """A naive account-local time, the frame of ``change_date_time``."""
    return datetime.fromisoformat(moment)


def _bounds(api: FakeGoogleAdsApi) -> list[tuple[datetime, datetime]]:
    found = [BOUND.search(q) for q in api.queries if "FROM change_event" in q]
    return [(datetime.fromisoformat(m.group(1)), datetime.fromisoformat(m.group(2))) for m in found if m]


@pytest.mark.parametrize(
    ("tz", "now"),
    [
        ("Europe/Istanbul", PILOT_FAILURE),  # UTC+3: the pilot's failure
        (
            "Europe/Istanbul",
            datetime(2026, 11, 26, 21, 30, tzinfo=UTC),
        ),  # no queue delay, already 00:30 local
        ("America/Los_Angeles", PILOT_FAILURE),  # UTC-8
        ("Pacific/Kiritimati", PILOT_FAILURE),  # UTC+14
    ],
)
async def test_the_pilots_backfill_window_is_clamped_in_the_account_time_zone(
    tmp_path: Path, tz: str, now: datetime
) -> None:
    connector, api, client = _setup(tz, now)
    local_now = now.astimezone(ZoneInfo(tz)).replace(tzinfo=None)
    # what the pull sent before P11.42 is what Google refuses at UTC+3 and UTC+14
    if local_now.date() > now.date():
        with pytest.raises(RequestRejected, match="START_DATE_TOO_OLD"):
            await connector.search(
                client,
                connector._tokens_for(None),
                connector.customer_id(),
                change_event_query(_local("2026-10-28 00:00"), _local("2026-11-27 00:00")),
            )
        api.queries.clear()
    writer = LakeWriter(tmp_path, clock=lambda: now)
    records = await connector.pull_change_events_to_lake(
        client, writer, date(2026, 10, 28), date(2026, 11, 26)
    )
    [(since, until)] = _bounds(api)
    assert since >= local_now - timedelta(days=30)
    assert since.time() == datetime.min.time()  # a whole account day: a partial day never replaces a full one
    assert until <= local_now
    first_full = (local_now - timedelta(days=30) + timedelta(minutes=10)).date() + timedelta(days=1)
    assert since.date() == max(date(2026, 10, 28), first_full)
    # the pull records the clamped window, not the queued one
    [record] = records
    assert (record.window_start, record.window_end) == (
        since.date(),
        min(date(2026, 11, 26), local_now.date()),
    )


async def test_a_scheduled_pull_west_of_utc_reads_todays_local_changes_up_to_now(tmp_path: Path) -> None:
    # 2026-11-27T02:00Z is 18:00 on 2026-11-26 in Los Angeles: the UTC date is a local day ahead
    now = datetime(2026, 11, 27, 2, 0, tzinfo=UTC)
    changes = [_change("2026-11-25 09:00:00", 1), _change("2026-11-26 15:00:00", 2)]
    connector, api, client = _setup("America/Los_Angeles", now, changes)
    writer = LakeWriter(tmp_path, clock=lambda: now)
    # the scheduled pull's window: the previous day again (restatement) up to the UTC date
    [record] = await connector.pull_change_events_to_lake(
        client, writer, date(2026, 11, 26), date(2026, 11, 27)
    )
    [(since, until)] = _bounds(api)
    assert (since, until) == (_local("2026-11-26 00:00"), _local("2026-11-26 18:00"))  # never after local now
    assert (record.window_start, record.window_end) == (date(2026, 11, 26), date(2026, 11, 26))
    assert record.rows == 1  # the same-day change of 2026-11-26 local is read
    # a window of the UTC date alone (a day after local today) still reads today's local changes
    api.queries.clear()
    [today] = await connector.pull_change_events_to_lake(
        client, writer, date(2026, 11, 27), date(2026, 11, 27)
    )
    assert _bounds(api) == [(_local("2026-11-26 00:00"), _local("2026-11-26 18:00"))]
    assert (today.window_start, today.window_end, today.rows) == (date(2026, 11, 26), date(2026, 11, 26), 1)


def test_the_edge_counts_elapsed_time_across_a_dst_change() -> None:
    # 2026-11-30T04:20Z is 23:20 on 11-29 in New York (EST); 30 days earlier New York was on EDT, so
    # 30 elapsed days + 10 minutes is 00:30 on 10-31 local: 10-31 is partly gone, 11-01 is the first whole day
    assert change_window(date(2026, 10, 25), date(2026, 11, 29), datetime(2026, 11, 30, 4, 20, tzinfo=UTC),
                         "America/New_York") == (date(2026, 11, 1), date(2026, 11, 29))  # fmt: skip


async def test_a_window_wholly_outside_the_30_days_reads_nothing(tmp_path: Path) -> None:
    connector, api, client = _setup("Europe/Istanbul", PILOT_FAILURE)
    writer = LakeWriter(tmp_path, clock=lambda: PILOT_FAILURE)
    assert (
        await connector.pull_change_events_to_lake(client, writer, date(2026, 10, 1), date(2026, 10, 27))
        == []
    )
    assert _bounds(api) == []


# --- generic: any stream with retention_window_days ------------------------------------------------------


def test_retention_clamp_drops_only_the_days_the_source_no_longer_keeps() -> None:
    now = PILOT_FAILURE
    assert retention_clamp(date(2026, 10, 1), date(2026, 11, 20), 30, now) == (
        date(2026, 10, 27),
        date(2026, 11, 20),
    )
    assert retention_clamp(date(2026, 10, 28), date(2026, 11, 26), 30, now) == (
        date(2026, 10, 28),
        date(2026, 11, 26),
    )
    assert retention_clamp(date(2026, 10, 1), date(2026, 10, 20), 30, now) is None
    assert retention_clamp(date(2020, 1, 1), date(2020, 1, 2), None, now) == (
        date(2020, 1, 1),
        date(2020, 1, 2),
    )


class _Recording:
    """A connector of Google Ads' spec that records the window each pull is called with."""

    spec = GoogleAdsConnector().spec
    calls: ClassVar[list[tuple[str, date, date]]] = []

    def __init__(self, values: dict[str, str] | None = None) -> None:
        self.values = values

    async def pull_stream_to_lake(
        self, client: Any, writer: Any, stream: str, start: date, end: date
    ) -> None:
        _Recording.calls.append((stream, start, end))


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[Engine]:
    opened = open_state(tmp_path / "state.sqlite")
    store = ProjectStore(opened)
    store.add_connection("conn-ads", source=_Recording.spec.id, level="account", display_name="Google Ads")
    store.set_connection_status("conn-ads", "active")
    yield opened
    opened.dispose()


def _backfill(start: date, end: date) -> Job:
    return Job(
        1,
        JobKind.BACKFILL,
        "conn-ads",
        CHANGE_EVENTS_STREAM,
        start,
        end,
        Priority.BACKFILL,
        1,
        JobStatus.RUNNING,
    )


async def test_a_backfill_older_than_the_retention_window_is_clamped_not_sent(
    engine: Engine, tmp_path: Path
) -> None:
    _Recording.calls.clear()
    pulls = ConnectionPulls(
        engine,
        tmp_path / "lake",
        lambda _: {},
        lambda: {_Recording.spec.id: _Recording()},
        clock=lambda: PILOT_FAILURE,
    )
    handle = pulls.handlers()[JobKind.BACKFILL]
    # queued days ago: its oldest days are now beyond the 30 days Google keeps
    await handle(_backfill(date(2026, 10, 20), date(2026, 11, 18)))
    assert _Recording.calls == [(CHANGE_EVENTS_STREAM, date(2026, 10, 27), date(2026, 11, 18))]
    # every day is older: nothing is sent and the job ends
    await handle(_backfill(date(2026, 10, 1), date(2026, 10, 20)))
    assert len(_Recording.calls) == 1


class _Clocked(_Recording):
    """A connector that takes a clock: it records the moment it sees when it pulls."""

    seen: ClassVar[list[datetime]] = []

    def __init__(self, credential: dict[str, str] | None = None, *, now: Any = None) -> None:
        self._now = now or (lambda: datetime.now(UTC))

    async def pull_stream_to_lake(
        self, client: Any, writer: Any, stream: str, start: date, end: date
    ) -> None:
        _Clocked.seen.append(self._now())


async def test_the_connector_clamps_with_the_pulls_clock(engine: Engine, tmp_path: Path) -> None:
    """P11 review r1: the pulls clamp the window with their clock and the connector clamps it again in the
    account's time zone (Google Ads ``change_events``): both must use one clock, or a window valid for the
    pulls is wholly outside Google's 30 days for the connector and nothing is read."""
    _Clocked.seen.clear()
    pulls = ConnectionPulls(
        engine,
        tmp_path / "lake",
        lambda _: {},
        lambda: {_Clocked.spec.id: _Clocked()},
        clock=lambda: PILOT_FAILURE,
    )
    await pulls.handlers()[JobKind.BACKFILL](_backfill(date(2026, 11, 1), date(2026, 11, 18)))
    assert _Clocked.seen == [PILOT_FAILURE]


async def test_a_change_events_pull_on_the_pulls_clock_reads_its_window(
    engine: Engine, tmp_path: Path
) -> None:
    """The real connector under a pulls clock far from the wall clock still sends its change_event query."""
    now = datetime(2026, 1, 10, 18, 0, tzinfo=UTC)
    api = FakeGoogleAdsApi(accounts=[docs_sample()])
    pulls = ConnectionPulls(
        engine,
        tmp_path / "lake",
        lambda _: docs_credential(),
        lambda: {_Recording.spec.id: GoogleAdsConnector()},
        transport=api,
        clock=lambda: now,
    )
    await pulls.handlers()[JobKind.BACKFILL](_backfill(date(2026, 1, 1), date(2026, 1, 9)))
    assert any("FROM change_event" in q for q in api.queries)
