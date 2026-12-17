# SPDX-License-Identifier: AGPL-3.0-only

"""P9.18 acceptance: ``live_entity_get`` (docs/mcp/tools.md, J-05).

Against a real ``state.sqlite`` and a fake ad platform (no real account):

- a bound campaign, and an ad set of a bound campaign, are read through the project's connection with its
  read credential (writes need not be enabled) and returned with their platform values;
- the binding check (U-09) refuses a campaign of another project before any API call and an ad set of a
  foreign campaign after the read gives its campaign; a refusal names nothing of the other project and keeps
  nothing; a campaign the published link assigns to the project is read;
- entity kinds outside the platform's catalog kinds, unknown platforms, other tokens' projects and a failing
  platform call are refused with a plain message;
- every served read is kept in ``state.sqlite`` and the writer publishes it as ``hist.live_entity_reads``,
  one row per field, which the query sandbox keeps to its project; deleting the project deletes its reads;
- through the tool layer the tool needs the read scope and one project, its result starts with its
  provenance, marks ``fields`` as source text and matches its output schema.

P9.19 acceptance (retention and rate limit):

- keeping a read prunes the project's reads older than the age limit and beyond the row cap (oldest first);
  another project's reads stay;
- P9.20: a project already over the limits (reads kept before P9.19, or limits lowered) is pruned when the
  writer reads the live reads to publish them, not only when a new read is kept;
- P9.22: a read stamped in the future (a forward clock jump) is never the point retention counts back from,
  neither in the publisher nor when that read is kept, so it deletes no older history;
- each token may make a fixed number of live reads per window; one more is refused before any platform call
  with a plain message, other tokens are not affected, and the window slides with the clock.

P9.21 acceptance: the window is measured on a monotonic clock, so a backward wall-clock correction neither
blocks a token for the size of the correction nor frees it early.
"""

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import duckdb
import pytest
from sqlalchemy import Engine, insert

from mia.actions.proposals import ProposalError, ProposalService, Proposer
from mia.connectors.base.live import LiveEntity
from mia.mcp.action_tools import ActionToolService, LiveEntityResult
from mia.mcp.reader import Caller, ReadError
from mia.mcp.scope import make_service, publish
from mia.state import open_state, state_path
from mia.state.live_reads import (
    MAX_READ_AGE,
    MAX_READS_PER_PROJECT,
    SteadyClock,
    live_reads,
    record_live_read,
)
from mia.state.project_deletion import delete_project
from mia.state.projects import ProjectStore
from mia.state.schema import live_entity_reads
from mia.warehouse.live_reads import publish_live_reads
from tests.gates.test_isolation import FIXTURE
from tests.unit.test_action_proposals import (
    ALL,
    CONN,
    FOREIGN_MARKS,
    LINK,
    P2_ONLY,
    T0,
    Clock,
    FakePlatform,
)

READ_C1 = ("meta_ads", "campaign/c1")


@dataclass
class Site:
    engine: Engine
    service: ProposalService
    platform: FakePlatform


@pytest.fixture
def site(tmp_path: Path) -> Iterator[Site]:
    engine = open_state(state_path(tmp_path))
    projects = ProjectStore(engine)
    projects.create_project("Alpha", project_id="p1")
    projects.create_project("Bravo", project_id="p2")
    projects.add_connection(CONN, source="meta_ads", level="account", display_name="Shared Meta")
    projects.bind("p1", CONN, "campaign", "c1")
    projects.bind("p2", CONN, "campaign", "c2")
    platform = FakePlatform()  # writes are never enabled here: a live read uses the read credential
    service = ProposalService(lambda: engine, platform.live_read, lambda s, c: LINK.get((s, c)))
    yield Site(engine, service, platform)
    engine.dispose()


async def refused(site: Site, source: str, entity: str, who: Proposer = ALL, project: str = "p1") -> str:
    with pytest.raises(ProposalError) as info:
        await site.service.live_entity(who, project, source, entity)
    return str(info.value)


async def test_a_bound_campaign_and_its_ad_set_are_read_live_and_kept(site: Site) -> None:
    campaign = await site.service.live_entity(ALL, "p1", *READ_C1)
    assert campaign["project_id"] == "p1"
    assert campaign["connection_id"] == CONN
    assert campaign["entity"] == "campaign/c1"
    assert campaign["entity_kind"] == "campaign"
    assert campaign["campaign_id"] == "c1"
    assert campaign["read_at"] == "2026-10-31T09:00:00Z"
    assert campaign["fields"] == {
        "campaign_id": "c1",
        "name": "Alpha",
        "status": "ACTIVE",
        "daily_budget": "100.00",
    }
    adset = await site.service.live_entity(ALL, "p1", "meta_ads", " adset/s1 ")
    assert (adset["entity"], adset["campaign_id"]) == ("adset/s1", "c1")  # the campaign from the live read
    assert site.platform.reads == ["campaign/c1", "adset/s1"]

    kept = live_reads(site.engine)
    assert {r.read_id for r in kept} == {campaign["read_id"], adset["read_id"]}
    c1 = [(r.entity_type, r.entity_id, r.field, r.value) for r in kept if r.read_id == campaign["read_id"]]
    assert c1 == [  # one row per field, in field order
        ("campaign", "c1", "campaign_id", "c1"),
        ("campaign", "c1", "daily_budget", "100.00"),
        ("campaign", "c1", "name", "Alpha"),
        ("campaign", "c1", "status", "ACTIVE"),
    ]
    assert {(r.project_id, r.connection_id, r.platform, r.campaign_id, r.read_at) for r in kept} == {
        ("p1", CONN, "meta_ads", "c1", T0)
    }


async def test_a_campaign_the_published_link_assigns_is_read(site: Site) -> None:
    assert (await site.service.live_entity(ALL, "p1", "meta_ads", "campaign/c3"))["fields"][
        "name"
    ] == "Linked"


async def test_foreign_entities_are_refused_without_naming_them_and_nothing_is_kept(site: Site) -> None:
    message = await refused(site, "meta_ads", "campaign/c2")
    assert site.platform.reads == []  # a campaign is checked before any API call
    assert "not assigned to this project" in message
    message = await refused(site, "meta_ads", "adset/s2")
    assert site.platform.reads == ["adset/s2"]  # its campaign comes from the read, which is then refused
    for text in (
        message,
        await refused(site, "meta_ads", "campaign/c4"),
        await refused(site, *READ_C1, P2_ONLY),
    ):
        assert not any(mark in text for mark in FOREIGN_MARKS), text
    assert "may not use" in await refused(site, *READ_C1, P2_ONLY)
    assert "not assigned" in await refused(site, "meta_ads", "adset/nope")
    assert live_reads(site.engine) == ()


async def test_kinds_platforms_and_connections_outside_the_project_are_refused(site: Site) -> None:
    assert "reads: campaign, adset, ad" in await refused(site, "meta_ads", "keyword/k1")
    assert "platform must be one of" in await refused(site, "facebook", "campaign/c1")
    assert "<kind>/<id>" in await refused(site, "meta_ads", "c1")
    assert "no google_ads connection" in await refused(site, "google_ads", "campaign/c1")
    assert "unknown project" in await refused(site, *READ_C1, ALL, "p9")
    with pytest.raises(ProposalError, match="connection_id is not a connection"):
        await site.service.live_entity(ALL, "p1", *READ_C1, connection_id="conn-other")
    assert site.platform.reads == []
    assert live_reads(site.engine) == ()


async def test_a_failing_platform_call_is_a_plain_refusal(site: Site) -> None:
    async def broken(connection_id: str, source: str, entity: str) -> LiveEntity:
        raise TimeoutError("socket detail that is not for the agent")

    service = ProposalService(lambda: site.engine, broken, lambda s, c: None)
    with pytest.raises(ProposalError, match=r"^the live read failed \(TimeoutError\); try again$"):
        await service.live_entity(ALL, "p1", *READ_C1)
    assert live_reads(site.engine) == ()


async def test_the_kept_reads_are_published_as_hist_rows_and_deleted_with_the_project(site: Site) -> None:
    await site.service.live_entity(ALL, "p1", *READ_C1)
    with duckdb.connect() as conn:
        publish_live_reads(conn)
        assert conn.execute("SELECT count(*) FROM hist.live_entity_reads").fetchall() == [(0,)]
        publish_live_reads(conn, live_reads(site.engine))
        got = conn.execute(
            "SELECT project_id, platform, entity_type, entity_id, campaign_id, field, value, read_at "
            "FROM hist.live_entity_reads WHERE field = 'status'"
        ).fetchall()
    assert got == [("p1", "meta_ads", "campaign", "c1", "c1", "status", "ACTIVE", T0)]
    delete_project(site.engine, "p1", clock=lambda: datetime(2026, 11, 1, tzinfo=UTC))
    assert live_reads(site.engine) == ()


async def test_the_tool_reads_in_project_scope_and_the_warehouse_keeps_it_to_the_project() -> None:
    site = make_service(FIXTURE)
    try:
        tools = ActionToolService(site.proposals, site.reader)
        reader = Caller("tok-x", ("read",), ("p1",))
        data = await tools.live(reader, "p1", "meta_ads", "campaign/c-alpha", None)
        LiveEntityResult.model_validate(data)
        assert list(data)[:2] == ["provenance", "untrusted"]
        assert data["provenance"].startswith("provenance: live read from the meta_ads API")
        assert data["read_id"] in data["provenance"]
        assert data["untrusted"]["fields"] == ["fields"]
        assert data["fields"] == {"campaign_id": "c-alpha", "status": "ACTIVE"}
        with pytest.raises(ReadError, match="no read scope"):
            await tools.live(Caller("tok-p", ("propose",), None), "p1", "meta_ads", "campaign/c-alpha", None)
        with pytest.raises(ReadError, match="one project"):
            await tools.live(reader, "portfolio", "meta_ads", "campaign/c-alpha", None)
        with pytest.raises(ProposalError, match="not assigned to this project"):
            await tools.live(Caller("tok-y", ("read",), None), "p1", "meta_ads", "campaign/c-bravo", None)

        publish(site._engine, site._folder)  # the writer's next run publishes the read into hist
        sql = "SELECT entity_id, field, value FROM hist.live_entity_reads ORDER BY field"
        assert site._all_rows(site._caller("tok-p1"), "p1", sql) == [
            {"entity_id": "c-alpha", "field": "campaign_id", "value": "c-alpha"},
            {"entity_id": "c-alpha", "field": "status", "value": "ACTIVE"},
        ]
        assert site._all_rows(site._caller("tok-all"), "p2", sql) == []  # another project sees none
    finally:
        site.close()


def keep(engine: Engine, project: str, at: datetime, *, max_age: timedelta, max_rows: int) -> str:
    return record_live_read(
        engine,
        project_id=project,
        connection_id=CONN,
        source="meta_ads",
        entity_kind="campaign",
        entity_id="c1",
        campaign_id="c1",
        fields={"status": "ACTIVE"},
        read_at=at,
        max_age=max_age,
        max_rows=max_rows,
    )


def test_keeping_a_read_prunes_the_projects_old_reads_and_those_over_the_cap(site: Site) -> None:
    assert timedelta(days=90) == MAX_READ_AGE
    assert MAX_READS_PER_PROJECT == 5000
    age = timedelta(days=10)
    old = keep(site.engine, "p1", T0 - timedelta(days=11), max_age=age, max_rows=3)
    other = keep(site.engine, "p2", T0 - timedelta(days=30), max_age=age, max_rows=3)
    edge = keep(site.engine, "p1", T0 - timedelta(days=10), max_age=age, max_rows=3)
    assert {r.read_id for r in live_reads(site.engine)} == {old, other, edge}  # nothing newer pruned them yet
    now = keep(site.engine, "p1", T0, max_age=age, max_rows=3)
    kept = {r.read_id for r in live_reads(site.engine)}
    assert kept == {other, edge, now}  # older than 10 days goes; exactly 10 days stays; p2 untouched

    later = [keep(site.engine, "p1", T0 + timedelta(minutes=n), max_age=age, max_rows=3) for n in (1, 2)]
    kept = {r.read_id for r in live_reads(site.engine)}
    assert kept == {other, now, *later}  # the cap keeps the newest three of p1; the oldest goes first


def legacy(engine: Engine, project: str, read_id: str, read_at: str) -> str:
    """A read stored before P9.19, whose time text has no microseconds when they are zero."""
    with engine.begin() as conn:
        conn.execute(
            insert(live_entity_reads).values(
                read_id=read_id,
                project_id=project,
                connection_id=CONN,
                source="meta_ads",
                entity_kind="campaign",
                entity_id="c1",
                campaign_id="c1",
                fields='{"status": "ACTIVE"}',
                read_at=read_at,
            )
        )
    return read_id


def test_retention_compares_times_not_texts_for_reads_stored_before_p9_19(site: Site) -> None:
    # "...12:00:00Z" sorts after "...12:00:00.100000Z" as text, yet it is the older time.
    base = datetime(2026, 12, 12, 12, 0, tzinfo=UTC)
    ten_days = timedelta(days=10)
    older = legacy(site.engine, "p1", "read_legacy_old", "2026-12-12T12:00:00Z")
    newer = keep(site.engine, "p1", base + timedelta(milliseconds=100), max_age=ten_days, max_rows=5)
    now = keep(site.engine, "p1", base + timedelta(seconds=1), max_age=ten_days, max_rows=2)
    assert {r.read_id for r in live_reads(site.engine)} == {newer, now}  # the cap drops the older read
    assert older not in {r.read_id for r in live_reads(site.engine)}

    # A legacy read past the age cutoff goes, though "...T12:00:00Z" > "...T12:00:00.000001Z" as text.
    stale = legacy(site.engine, "p2", "read_legacy_stale", "2026-12-02T12:00:00Z")
    fresh = keep(site.engine, "p2", base + timedelta(microseconds=1), max_age=ten_days, max_rows=5)
    assert stale not in {r.read_id for r in live_reads(site.engine)}
    assert fresh in {r.read_id for r in live_reads(site.engine)}

    # Kept reads are served in time order whatever their stored text looks like (T-04).
    legacy(site.engine, "p2", "read_legacy_mid", "2026-12-12T12:00:00Z")
    p2 = [r.read_at for r in live_reads(site.engine) if r.project_id == "p2"]
    assert p2 == sorted(p2)


def test_the_publisher_prunes_a_project_already_over_the_limits(site: Site) -> None:
    # Reads stored before P9.19 were never pruned: p1 holds five, one of them 11 days before its newest.
    stale = legacy(site.engine, "p1", "read_p1_stale", "2026-12-01T12:00:00Z")
    p1 = [legacy(site.engine, "p1", f"read_p1_{n}", f"2026-12-12T12:0{n}:00Z") for n in range(4)]
    p2 = [legacy(site.engine, "p2", f"read_p2_{n}", f"2026-12-0{n + 1}T12:00:00Z") for n in range(2)]
    assert len({r.read_id for r in live_reads(site.engine)}) == 7  # under the default limits all stay

    published = live_reads(site.engine, max_age=timedelta(days=10), max_rows=3)
    assert {r.read_id for r in published} == {*p1[1:], *p2}  # p1: stale and over-cap oldest go; p2 stays
    assert stale not in {r.read_id for r in live_reads(site.engine)}  # deleted from state.sqlite, not hidden
    assert {r.read_id for r in live_reads(site.engine)} == {*p1[1:], *p2}

    # Every publisher goes through live_reads: the warehouse gets only the kept reads.
    conn = duckdb.connect()
    try:
        publish_live_reads(conn, live_reads(site.engine, max_age=timedelta(days=10), max_rows=1))
        rows = conn.execute("SELECT DISTINCT read_id FROM hist.live_entity_reads ORDER BY 1").fetchall()
    finally:
        conn.close()
    assert rows == [("read_p1_3",), ("read_p2_1",)]  # the newest read of each project


def kept_ids(engine: Engine, now: datetime | None = None) -> set[str]:
    return {r.read_id for r in live_reads(engine, now=now)}


def test_a_future_dated_read_does_not_make_the_publisher_delete_older_history(site: Site) -> None:
    now = datetime(2026, 12, 12, 12, 0, tzinfo=UTC)
    expired = legacy(site.engine, "p1", "read_expired", "2026-09-12T11:59:59Z")  # 91 days before the newest
    edge = legacy(site.engine, "p1", "read_edge", "2026-09-13T12:00:00Z")  # exactly 90 days before it
    newest = legacy(site.engine, "p1", "read_newest", "2026-12-12T12:00:00Z")  # at the current time itself
    future = legacy(site.engine, "p1", "read_future", "2027-12-12T12:00:00Z")  # the clock was a year ahead
    only_future = legacy(site.engine, "p2", "read_p2_future", "2027-12-12T12:00:00Z")
    p2_old = legacy(site.engine, "p2", "read_p2_old", "2026-01-01T00:00:00Z")
    # p1 is pruned against its newest read that is not in the future; p2 against its only such read.
    assert kept_ids(site.engine, now) == {edge, newest, future, only_future, p2_old}
    assert expired not in kept_ids(site.engine, now)
    # Once the clock really gets there the read counts like any other.
    assert kept_ids(site.engine, datetime(2027, 12, 12, 12, 0, tzinfo=UTC)) == {future, only_future}


def test_a_project_with_only_future_reads_is_not_pruned_by_age_but_keeps_its_cap(site: Site) -> None:
    now = datetime(2026, 12, 12, tzinfo=UTC)
    ids = [legacy(site.engine, "p1", f"read_f{n}", f"202{7 + n}-01-01T00:00:00Z") for n in range(3)]
    assert kept_ids(site.engine, now) == set(ids)
    assert {r.read_id for r in live_reads(site.engine, max_rows=2, now=now)} == set(ids[1:])


def test_keeping_a_read_during_a_forward_clock_jump_deletes_no_history(
    site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    wall, ticks = Clock(), Ticks()
    monkeypatch.setattr("mia.state.live_reads._clock", SteadyClock(wall, ticks))
    age, cap = MAX_READ_AGE, MAX_READS_PER_PROJECT
    old = keep(site.engine, "p1", T0 - timedelta(days=80), max_age=age, max_rows=cap)
    wall.now, ticks.now = T0 + timedelta(days=365), 1060.0  # a minute later the wall clock says a year
    jumped = keep(site.engine, "p1", wall.now, max_age=age, max_rows=cap)
    assert kept_ids(site.engine) == {old, jumped}
    wall.now, ticks.now = T0 + timedelta(days=20), 1000.0 + timedelta(days=20).total_seconds()
    # The clock is right again and the old read is 100 days old.
    later = keep(site.engine, "p1", wall.now, max_age=age, max_rows=cap)
    assert kept_ids(site.engine) == {jumped, later}


def test_the_steady_clock_follows_a_backward_correction_but_not_a_forward_jump() -> None:
    wall, ticks = Clock(), Ticks()
    clock = SteadyClock(wall, ticks)
    assert clock() == T0
    wall.now, ticks.now = T0 + timedelta(seconds=30), 1030.0
    assert clock() == T0 + timedelta(seconds=30)
    wall.now = T0 + timedelta(days=365)
    assert clock() == T0 + timedelta(seconds=30)
    wall.now = T0 - timedelta(hours=1)
    assert clock() == T0 - timedelta(hours=1)


@dataclass
class Ticks:
    """A fake monotonic clock in seconds."""

    now: float = 1000.0

    def __call__(self) -> float:
        return self.now


def limited(site: Site, clock: Clock, ticks: Ticks) -> ProposalService:
    return ProposalService(
        lambda: site.engine,
        site.platform.live_read,
        lambda s, c: LINK.get((s, c)),
        clock=clock,
        monotonic=ticks,
        live_read_limit=(2, timedelta(minutes=1)),
    )


async def test_each_token_has_a_live_read_rate_limit(site: Site) -> None:
    clock, ticks = Clock(), Ticks()
    service = limited(site, clock, ticks)
    await service.live_entity(ALL, "p1", *READ_C1)
    clock.now, ticks.now = T0 + timedelta(seconds=30), 1030.0
    await service.live_entity(ALL, "p1", *READ_C1)
    with pytest.raises(ProposalError, match=r"^live_entity_get allows 2 reads per 60 seconds per token; "):
        await service.live_entity(ALL, "p1", *READ_C1)
    assert site.platform.reads == ["campaign/c1", "campaign/c1"]  # refused before the platform call
    await service.live_entity(Proposer("tok-other", None), "p1", *READ_C1)  # another token has its own
    clock.now, ticks.now = T0 + timedelta(seconds=61), 1061.0  # the first read left the window
    await service.live_entity(ALL, "p1", *READ_C1)
    assert len(live_reads(site.engine)) == 4 * 4


async def test_a_backward_clock_correction_does_not_block_the_rate_limit(site: Site) -> None:
    clock, ticks = Clock(), Ticks()
    service = limited(site, clock, ticks)
    await service.live_entity(ALL, "p1", *READ_C1)
    ticks.now = 1030.0
    await service.live_entity(ALL, "p1", *READ_C1)
    clock.now, ticks.now = T0 - timedelta(hours=1), 1040.0  # NTP moves the wall clock back one hour
    with pytest.raises(ProposalError, match=r"try again in 20 seconds$"):  # the real wait, not an hour
        await service.live_entity(ALL, "p1", *READ_C1)
    ticks.now = 1061.0  # 61 real seconds after the first read: it left the window
    await service.live_entity(ALL, "p1", *READ_C1)
    assert len(site.platform.reads) == 3


async def test_a_forward_clock_jump_does_not_free_the_rate_limit_early(site: Site) -> None:
    clock, ticks = Clock(), Ticks()
    service = limited(site, clock, ticks)
    await service.live_entity(ALL, "p1", *READ_C1)
    await service.live_entity(ALL, "p1", *READ_C1)
    clock.now, ticks.now = T0 + timedelta(hours=1), 1005.0  # the wall clock jumps, real time barely moves
    with pytest.raises(ProposalError, match=r"try again in 55 seconds$"):
        await service.live_entity(ALL, "p1", *READ_C1)
    assert len(site.platform.reads) == 2
