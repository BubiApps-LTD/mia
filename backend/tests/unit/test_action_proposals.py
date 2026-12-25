# SPDX-License-Identifier: AGPL-3.0-only

"""P9.01 acceptance: write proposals and the action state machine (docs/writes/approval-engine.md).

Against a real ``state.sqlite`` and a fake ad platform (no real account, U-02):

- ``propose`` records a plan of several actions in ``pending_approval`` with the live before state, the
  expected after state, the diff, the inverse, a payload digest, evidence snapshots and one audit event each;
- the binding check (U-09) refuses a campaign of another project before any live read, a sub-entity of a
  foreign campaign after the live read gives its campaign, and a campaign the published link does not
  assign; a refusal names nothing of the other project and records nothing (all or nothing);
- the catalog refuses action types, platforms and entity kinds outside v1 and a spec's platform constraint;
- an entity with an action of unknown outcome takes no new proposal;
- the idempotency key returns the same proposal; ``cancel`` cancels pending actions only and is repeatable;
- pending actions expire 24 hours after the proposal; the state machine refuses illegal moves;
- proposals, actions and audit events are immutable records (triggers);
- ``capabilities`` lists the catalog with support, constraints, guardrail defaults and writes off;
- the isolation site's real ``ProposalService`` accepts the project's own campaign; through the tool layer
  the evidence queries run in the project scope of the query sandbox and every result matches its schema.
"""

import sqlite3
from collections.abc import Callable, Iterator, Mapping
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, delete, update

from mia.actions import state_machine
from mia.actions.proposals import (
    LIFETIME,
    ActionInput,
    EvidenceInput,
    ProposalError,
    ProposalService,
    Proposer,
)
from mia.actions.spec import ActionRejectedError, Change, WriteSpec
from mia.actions.store import EntityChange, ProposalStore, pending_counts
from mia.connectors.base.live import EntityNotFoundError, LiveEntity
from mia.mcp.action_tools import (
    ActionArg,
    ActionToolService,
    CancelResult,
    Capabilities,
    EvidenceArg,
    GetResult,
    ListResult,
    ProposeResult,
)
from mia.mcp.reader import Caller, ReadError
from mia.mcp.scope import make_service
from mia.state import SqliteRecordStore, open_state, state_path
from mia.state.connections import write_credential_record_id
from mia.state.projects import ProjectStore
from mia.state.schema import action_events, action_proposals, proposal_actions
from mia.vault import MasterKey, Vault
from tests.gates.test_isolation import FIXTURE

T0 = datetime(2026, 10, 31, 9, 0, tzinfo=UTC)
CONN = "conn-meta"
ALL = Proposer("tok-all", None)
P2_ONLY = Proposer("tok-p2", ("p2",))
FOREIGN_MARKS = ("p2", "Bravo", "c2")


class Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> datetime:
        return self.now


@dataclass
class FakePlatform:
    """A fake Meta account: entity -> live fields; counts the live reads."""

    entities: dict[str, dict[str, Any]] = field(
        default_factory=lambda: {
            "campaign/c1": {
                "campaign_id": "c1",
                "name": "Alpha",
                "status": "ACTIVE",
                "daily_budget": "100.00",
            },
            "adset/s1": {
                "campaign_id": "c1",
                "name": "Alpha set",
                "status": "ACTIVE",
                "daily_budget": "40.00",
            },
            "campaign/c2": {
                "campaign_id": "c2",
                "name": "Bravo",
                "status": "ACTIVE",
                "daily_budget": "70.00",
            },
            "adset/s2": {
                "campaign_id": "c2",
                "name": "Bravo set",
                "status": "PAUSED",
                "daily_budget": "9.00",
            },
            "campaign/c3": {
                "campaign_id": "c3",
                "name": "Linked",
                "status": "PAUSED",
                "daily_budget": "5.00",
            },
            "campaign/c4": {
                "campaign_id": "c4",
                "name": "Nobody",
                "status": "ACTIVE",
                "daily_budget": "5.00",
            },
        }
    )
    reads: list[str] = field(default_factory=list)

    async def live_read(self, connection_id: str, source: str, entity: str) -> LiveEntity:
        self.reads.append(entity)
        if connection_id != CONN or source != "meta_ads" or entity not in self.entities:
            raise EntityNotFoundError(entity)
        return LiveEntity(entity, dict(self.entities[entity]), T0)


class SetStatus:
    source = "meta_ads"
    action_type = "set_status"
    params = frozenset({"status"})

    def plan(self, kind: str, params: Mapping[str, Any], live: LiveEntity) -> Change:
        wanted = {"paused": "PAUSED", "active": "ACTIVE"}.get(str(params.get("status")))
        if wanted is None:
            raise ActionRejectedError("status must be paused or active")
        back = "paused" if live.fields["status"] == "PAUSED" else "active"
        return Change(("status",), {"status": wanted}, "set_status", {"status": back})


class SetBudget:
    source = "meta_ads"
    action_type = "set_daily_budget"
    params = frozenset({"amount", "currency"})

    def plan(self, kind: str, params: Mapping[str, Any], live: LiveEntity) -> Change:
        amount = str(params.get("amount"))
        if not amount.replace(".", "", 1).isdigit():
            raise ActionRejectedError("amount must be a positive number")
        return Change(
            ("daily_budget",),
            {"daily_budget": amount},
            "set_daily_budget",
            {"amount": live.fields["daily_budget"], "currency": params.get("currency")},
            ("Meta allows at most 4 budget changes per ad set per hour.",),
        )


SPECS: dict[tuple[str, str], WriteSpec] = {
    ("meta_ads", "set_status"): SetStatus(),
    ("meta_ads", "set_daily_budget"): SetBudget(),
}
LINK = {("meta_ads", "c3"): "p1"}


@dataclass
class Site:
    engine: Engine
    service: ProposalService
    platform: FakePlatform
    clock: Clock

    def store(self) -> ProposalStore:
        return ProposalStore(self.engine)


def enable_writes(engine: Engine, connection_id: str = CONN) -> None:
    """The "Enable writes" step's result (D-13, P9.05): a sealed write credential for the connection."""
    Vault(MasterKey.generate(), SqliteRecordStore(engine)).put(
        write_credential_record_id(connection_id), '{"token": "write-token"}'
    )


@pytest.fixture
def site(tmp_path: Path) -> Iterator[Site]:
    engine = open_state(state_path(tmp_path))
    projects = ProjectStore(engine)
    projects.create_project("Alpha", project_id="p1")
    projects.create_project("Bravo", project_id="p2")
    projects.add_connection(CONN, source="meta_ads", level="account", display_name="Shared Meta")
    projects.bind("p1", CONN, "campaign", "c1")
    projects.bind("p2", CONN, "campaign", "c2")
    enable_writes(engine)
    clock = Clock()
    platform = FakePlatform()
    service = ProposalService(
        lambda: engine,
        platform.live_read,
        lambda source, campaign: LINK.get((source, campaign)),
        specs=SPECS,
        clock=clock,
        panel_base=lambda: "https://mia.example.com",
    )
    rules = service.guardrails()  # P9.02: writes are off by default; these tests propose with them on
    rules.set_master_switch(True, actor="test")
    rules.set_enabled("meta_ads", "set_status", True, actor="test")
    rules.set_enabled("meta_ads", "set_daily_budget", True, actor="test")
    yield Site(engine, service, platform, clock)
    engine.dispose()


def evidence_run(sql: str) -> dict[str, Any]:
    return {"columns": ["campaign", "spend"], "rows": [["c1", "12.50"]], "truncated": False, "query": sql}


PAUSE_C1 = ActionInput("meta_ads", "campaign/c1", "set_status", {"status": "paused"})
BUDGET_S1 = ActionInput("meta_ads", "adset/s1", "set_daily_budget", {"amount": "50.00", "currency": "USD"})


async def propose(site: Site, *actions: ActionInput, **kw: Any) -> dict[str, Any]:
    return await site.service.propose(ALL, "p1", list(actions), "Spend rose without installs.", **kw)


async def refused(site: Site, *actions: ActionInput, who: Proposer = ALL, project: str = "p1") -> str:
    with pytest.raises(ProposalError) as info:
        await site.service.propose(who, project, list(actions), "why")
    return str(info.value)


def rows(engine: Engine, table: str) -> int:
    with engine.connect() as conn:
        return int(conn.exec_driver_sql(f"SELECT count(*) FROM {table}").scalar_one())  # noqa: S608


# --- propose -----------------------------------------------------------------------------------------------


async def test_a_plan_is_recorded_pending_with_diff_inverse_digest_evidence_and_audit(site: Site) -> None:
    result = await propose(
        site,
        PAUSE_C1,
        BUDGET_S1,
        evidence=[EvidenceInput("SELECT campaign, spend FROM core.ad_daily", "spend by campaign")],
        evidence_run=evidence_run,
        idempotency_key="k-1",
    )
    assert result["replayed"] is False
    assert result["project_id"] == "p1"
    assert result["statuses"] == {"pending_approval": 2}
    assert result["panel_url"] == f"https://mia.example.com/actions/{result['proposal_id']}"
    assert result["expires_at"] == "2026-11-01T09:00:00Z"
    assert result["rationale"] == "Spend rose without installs."
    pause, budget = result["actions"]
    assert pause["entity"] == "campaign/c1"
    assert pause["campaign_id"] == "c1"
    assert pause["seq"] == 1
    assert pause["diff"] == [{"field": "status", "before": "ACTIVE", "after": "PAUSED"}]
    assert pause["inverse"] == {"action_type": "set_status", "params": {"status": "active"}}
    assert budget["campaign_id"] == "c1"  # the ad set's campaign from the live read
    assert budget["before"] == {"daily_budget": "40.00", "status": "ACTIVE"}  # touched + status, no name
    assert budget["diff"] == [{"field": "daily_budget", "before": "40.00", "after": "50.00"}]
    assert budget["inverse"]["params"] == {"amount": "40.00", "currency": "USD"}
    assert budget["warnings"] == ["Meta allows at most 4 budget changes per ad set per hour."]
    assert len(pause["payload_digest"]) == 64
    assert pause["payload_digest"] != budget["payload_digest"]
    assert result["evidence"] == [
        {
            "label": "spend by campaign",
            "sql": "SELECT campaign, spend FROM core.ad_daily",
            "columns": ["campaign", "spend"],
            "rows": [["c1", "12.50"]],
            "truncated": False,
            "query": "SELECT campaign, spend FROM core.ad_daily",
        }
    ]
    detail = site.service.get(ALL, "p1", result["proposal_id"])
    assert [(e["to_status"], e["from_status"], e["actor"]) for e in detail["events"]] == [
        ("pending_approval", None, "token:tok-all")
    ] * 2
    assert pending_counts(site.engine, None, site.clock()) == {"p1": 2}


async def test_the_same_idempotency_key_returns_the_same_proposal(site: Site) -> None:
    first = await propose(site, PAUSE_C1, idempotency_key="k-1")
    again = await propose(site, PAUSE_C1, idempotency_key="k-1")
    assert again["replayed"] is True
    assert again["proposal_id"] == first["proposal_id"]
    assert rows(site.engine, "action_proposals") == 1
    other = await propose(site, PAUSE_C1, idempotency_key="k-2")
    assert other["proposal_id"] != first["proposal_id"]


async def test_a_campaign_of_another_project_is_refused_before_any_live_read(site: Site) -> None:
    message = await refused(site, ActionInput("meta_ads", "campaign/c2", "set_status", {"status": "paused"}))
    assert "not assigned to this project" in message
    assert site.platform.reads == []
    assert not any(mark in message for mark in FOREIGN_MARKS)


async def test_a_sub_entity_of_a_foreign_campaign_is_refused_after_the_live_read(site: Site) -> None:
    message = await refused(
        site, PAUSE_C1, ActionInput("meta_ads", "adset/s2", "set_status", {"status": "paused"})
    )
    assert message.startswith("proposal refused, nothing recorded: action 2:")
    assert "not assigned to this project" in message
    assert not any(mark in message for mark in FOREIGN_MARKS)
    assert rows(site.engine, "action_proposals") == rows(site.engine, "proposal_actions") == 0


async def test_the_published_link_assignment_decides_without_a_state_binding(site: Site) -> None:
    ok = await propose(site, ActionInput("meta_ads", "campaign/c3", "set_status", {"status": "active"}))
    assert ok["actions"][0]["diff"] == [{"field": "status", "before": "PAUSED", "after": "ACTIVE"}]
    message = await refused(site, ActionInput("meta_ads", "campaign/c4", "set_status", {"status": "paused"}))
    assert "not assigned to this project" in message
    assert "not assigned" in await refused(
        site, ActionInput("meta_ads", "campaign/c999", "set_status", {"status": "paused"})
    )


async def test_a_restricted_token_cannot_propose_for_another_project(site: Site) -> None:
    assert "may not use that project" in await refused(site, PAUSE_C1, who=P2_ONLY)
    assert "unknown project" in await refused(site, PAUSE_C1, project="p9")


@pytest.mark.parametrize(
    ("action", "expected"),
    [
        (ActionInput("meta_ads", "campaign/c1", "create_campaign", {}), "is not a v1 action"),
        (ActionInput("meta_ads", "campaign/c1", "set_bid_strategy", {}), "strategy type changes"),
        (ActionInput("snapchat_ads", "campaign/c1", "set_status", {}), "platform must be one of"),
        (ActionInput("meta_ads", "keyword/k1", "set_status", {"status": "paused"}), "applies to: campaign"),
        (ActionInput("meta_ads", "c1", "set_status", {"status": "paused"}), "entity must be <kind>/<id>"),
        (ActionInput("meta_ads", "adset/s1", "targeting_countries", {"add": ["DE"]}), "not supported"),
        (ActionInput("meta_ads", "campaign/c1", "set_status", {"status": "archived"}), "paused or active"),
        (ActionInput("meta_ads", "adset/s1", "set_daily_budget", {"amount": "-5"}), "positive number"),
        (ActionInput("tiktok_ads", "campaign/t1", "set_status", {"status": "paused"}), "not supported"),
    ],
)
async def test_actions_outside_the_catalog_or_breaking_a_constraint_are_refused(
    site: Site, action: ActionInput, expected: str
) -> None:
    assert expected in await refused(site, action)
    assert rows(site.engine, "proposal_actions") == 0


async def test_request_limits(site: Site) -> None:
    with pytest.raises(ProposalError, match="rationale is required"):
        await site.service.propose(ALL, "p1", [PAUSE_C1], "  ")
    with pytest.raises(ProposalError, match="1 to 20 actions"):
        await site.service.propose(ALL, "p1", [], "why")
    with pytest.raises(ProposalError, match="evidence queries need the read scope"):
        await site.service.propose(ALL, "p1", [PAUSE_C1], "why", evidence=[EvidenceInput("SELECT 1")])


async def test_an_inactive_connection_takes_no_proposal(site: Site) -> None:
    ProjectStore(site.engine).set_connection_status(CONN, "auth_error")
    assert "renew it" in await refused(site, PAUSE_C1)


async def test_an_entity_with_an_unknown_outcome_takes_no_new_action(site: Site) -> None:
    first = await propose(site, PAUSE_C1)
    action_id = first["actions"][0]["action_id"]
    for status in ("approved", "dispatching", "unknown"):
        site.store().transition(action_id, status, actor="system", now=T0)
    assert "unknown outcome" in await refused(site, PAUSE_C1)
    site.store().transition(action_id, "reconciled_applied", actor="system", now=T0)
    assert (await propose(site, PAUSE_C1))["statuses"] == {"pending_approval": 1}


# --- cancel, expiry, list ------------------------------------------------------------------------------


async def test_cancel_moves_pending_actions_only_and_is_repeatable(site: Site) -> None:
    result = await propose(site, PAUSE_C1, BUDGET_S1)
    pid = result["proposal_id"]
    first_id, second_id = (a["action_id"] for a in result["actions"])
    one = site.service.cancel(ALL, "p1", pid, [first_id])
    assert one["cancelled"] == [first_id]
    assert one["statuses"] == {"cancelled": 1, "pending_approval": 1}
    rest = site.service.cancel(ALL, "p1", pid)
    assert rest["cancelled"] == [second_id]
    assert site.service.cancel(ALL, "p1", pid)["cancelled"] == []
    with pytest.raises(ProposalError, match="unknown proposal"):
        site.service.cancel(ALL, "p2", pid)
    with pytest.raises(ProposalError, match="may not use"):
        site.service.cancel(P2_ONLY, "p1", pid)
    events = site.service.get(ALL, "p1", pid)["events"]
    assert [(e["action_id"], e["to_status"]) for e in events if e["to_status"] == "cancelled"] == [
        (first_id, "cancelled"),
        (second_id, "cancelled"),
    ]


async def test_pending_actions_expire_after_24_hours(site: Site) -> None:
    result = await propose(site, PAUSE_C1)
    site.clock.now = T0 + LIFETIME - timedelta(seconds=1)
    assert site.service.get(ALL, "p1", result["proposal_id"])["statuses"] == {"pending_approval": 1}
    site.clock.now = T0 + LIFETIME
    detail = site.service.get(ALL, "p1", result["proposal_id"])
    assert detail["statuses"] == {"expired": 1}
    assert detail["events"][-1]["actor"] == "system"
    assert detail["events"][-1]["detail"] == "proposal lifetime ended"
    assert site.service.cancel(ALL, "p1", result["proposal_id"])["cancelled"] == []
    assert pending_counts(site.engine, None, site.clock()) == {}


async def test_list_filters_by_project_status_and_token(site: Site) -> None:
    a = await propose(site, PAUSE_C1)
    site.clock.now = T0 + timedelta(minutes=1)
    b = await propose(site, BUDGET_S1)
    site.service.cancel(ALL, "p1", a["proposal_id"])
    listed = site.service.list_proposals(ALL, "p1")
    assert [p["proposal_id"] for p in listed["proposals"]] == [b["proposal_id"], a["proposal_id"]]
    assert listed["pending_approval"] == 1
    pending = site.service.list_proposals(ALL, "p1", ["pending_approval"])
    assert [p["proposal_id"] for p in pending["proposals"]] == [b["proposal_id"]]
    assert site.service.list_proposals(ALL, "p2")["proposals"] == []
    assert site.service.list_proposals(P2_ONLY, None)["proposals"] == []
    assert len(site.service.list_proposals(ALL, None)["proposals"]) == 2
    with pytest.raises(ProposalError, match="unknown status"):
        site.service.list_proposals(ALL, "p1", ["done"])
    with pytest.raises(ProposalError, match="unknown proposal"):
        site.service.get(P2_ONLY, "p2", a["proposal_id"])


async def test_list_pages_past_the_limit_with_the_next_before_cursor(site: Site) -> None:
    """P24.21: a proposal past the first page is reached through ``next_before``, ties included."""
    made = [await propose(site, PAUSE_C1) for _ in range(3)]  # one clock second: created_at ties
    site.clock.now = T0 - timedelta(minutes=5)
    older = await propose(site, BUDGET_S1)
    site.clock.now = T0
    newest_first = [*sorted((p["proposal_id"] for p in made), reverse=True), older["proposal_id"]]
    first = site.service.list_proposals(ALL, "p1", None, 2)
    assert [p["proposal_id"] for p in first["proposals"]] == newest_first[:2]
    assert first["next_before"] == newest_first[1]
    second = site.service.list_proposals(ALL, "p1", None, 2, first["next_before"])
    assert [p["proposal_id"] for p in second["proposals"]] == newest_first[2:]
    assert second["next_before"] is None
    assert second["pending_approval"] == first["pending_approval"] == 4
    assert site.service.list_proposals(ALL, "p1", None, 4)["next_before"] is None
    # a cursor of another project, or none at all, is unknown in the scope (U-09)
    with pytest.raises(ProposalError, match="unknown proposal in before"):
        site.service.list_proposals(ALL, "p2", None, 2, older["proposal_id"])
    with pytest.raises(ProposalError, match="unknown proposal in before"):
        site.service.list_proposals(ALL, "p1", None, 2, "prop_gone")


# --- state machine and immutable records ----------------------------------------------------------------


def test_the_state_machine_allows_only_the_documented_moves() -> None:
    state_machine.check("pending_approval", "approved")
    state_machine.check("dispatching", "unknown")
    state_machine.check("unknown", "reconciled_failed")
    for current, new in [
        ("pending_approval", "dispatching"),  # never without an approval
        ("pending_approval", "applied"),
        ("unknown", "dispatching"),  # never retried before the outcome is known
        ("expired", "approved"),
        ("cancelled", "pending_approval"),
        ("applied", "failed"),
        ("approved", "nonsense"),
    ]:
        with pytest.raises(state_machine.TransitionError):
            state_machine.check(current, new)
    assert "applied" in state_machine.FINAL
    assert "pending_approval" in state_machine.OPEN


async def test_store_transitions_follow_the_state_machine(site: Site) -> None:
    action_id = (await propose(site, PAUSE_C1))["actions"][0]["action_id"]
    site.store().transition(action_id, "rejected", actor="panel:s1", now=T0)
    with pytest.raises(state_machine.TransitionError):
        site.store().transition(action_id, "approved", actor="panel:s1", now=T0)
    with pytest.raises(LookupError):
        site.store().transition("act_missing", "approved", actor="panel:s1", now=T0)


async def test_proposals_actions_and_events_are_immutable_records(site: Site) -> None:
    await propose(site, PAUSE_C1)
    for statement in (
        update(proposal_actions).values(params='{"status":"active"}'),
        update(proposal_actions).values(before_state="{}"),
        update(proposal_actions).values(payload_digest="0" * 64),
        delete(proposal_actions),
        delete(action_proposals),
        update(action_events).values(actor="someone else"),
        delete(action_events),
    ):
        with (
            pytest.raises(Exception, match=r"immutable|never changes|append-only"),
            site.engine.begin() as conn,
        ):
            conn.execute(statement)
    assert rows(site.engine, "proposal_actions") == 1
    assert rows(site.engine, "action_events") == 1


def test_the_triggers_exist_in_a_migrated_database(tmp_path: Path) -> None:
    open_state(state_path(tmp_path)).dispose()
    names = {
        r[0]
        for r in sqlite3.connect(state_path(tmp_path)).execute(
            "SELECT name FROM sqlite_master WHERE type = 'trigger'"
        )
    }
    assert {
        "tr_action_proposals_no_delete",
        "tr_proposal_actions_no_delete",
        "tr_proposal_actions_payload_fixed",
        "tr_action_events_no_update",
        "tr_action_events_no_delete",
    } <= names


# --- capabilities and the isolation site ----------------------------------------------------------------


def test_capabilities_list_the_catalog_with_support_constraints_and_writes_off(site: Site) -> None:
    site.service.guardrails().set_master_switch(False, actor="test")
    caps = site.service.capabilities(ALL, "p1")
    assert caps["master_switch"] == "off"
    assert caps["proposal_lifetime_hours"] == 24
    meta = next(p for p in caps["platforms"] if p["platform"] == "meta_ads")
    assert meta["connections"] == [CONN]
    assert any("4 budget changes" in c for c in meta["constraints"])
    by_type = {a["action_type"]: a for a in meta["actions"]}
    assert by_type["set_status"]["supported"] is True
    assert by_type["set_status"]["entity_kinds"] == ["campaign", "adset", "ad"]
    assert by_type["targeting_countries"]["supported"] is False
    assert all(a["enabled"] is False for p in caps["platforms"] for a in p["actions"])
    assert "keywords_add" not in by_type
    apple = next(p for p in caps["platforms"] if p["platform"] == "apple_ads")
    assert apple["connections"] == []
    assert "keywords_add" in {a["action_type"] for a in apple["actions"]}
    assert ("budget_increase_per_action", "at most 30%", "at most 30%") in {
        (g["rule"], g["default"], g["current"]) for g in caps["guardrails"]
    }
    assert by_type["set_status"]["why_not_enabled"].startswith("writes are off")
    site.service.guardrails().set_master_switch(True, actor="test")
    on = site.service.capabilities(ALL, "p1")
    assert on["master_switch"] == "on"
    meta_on = {
        a["action_type"]: a for p in on["platforms"] if p["platform"] == "meta_ads" for a in p["actions"]
    }
    assert meta_on["set_status"]["enabled"] is True
    assert meta_on["set_status"]["why_not_enabled"] is None
    assert meta_on["targeting_countries"]["enabled"] is False
    with pytest.raises(ProposalError, match="may not use"):
        site.service.capabilities(P2_ONLY, "p1")


def test_the_isolation_site_accepts_the_projects_own_campaign() -> None:
    service = make_service(FIXTURE)
    try:
        proposal_id = service.propose("tok-p1", "p1", "c-alpha")
        assert proposal_id.startswith("prop_")
        with pytest.raises(ProposalError, match="not assigned to this project"):
            service.propose("tok-all", "p1", "c-bravo")
        with pytest.raises(ProposalError, match="may not use"):
            service.propose("tok-p1", "p2", "c-bravo")
    finally:
        service.close()


async def test_the_tool_layer_runs_evidence_in_the_sandbox_and_matches_its_schemas() -> None:
    site = make_service(FIXTURE)
    try:
        tools = ActionToolService(site.proposals, site.reader)
        caller = Caller("tok-x", ("read", "propose"), ("p1",))
        pause = ActionArg(
            source="meta_ads",
            entity="campaign/c-alpha",
            action_type="set_status",
            params={"status": "paused"},
        )
        evidence = [
            EvidenceArg(sql="SELECT campaign, day FROM core.campaign_days ORDER BY day", label="days"),
            EvidenceArg(sql="SELECT campaign FROM core.campaign_days WHERE campaign = 'c-bravo'"),
        ]
        data = await tools.propose(caller, "p1", [pause], "Paused for the test.", evidence, "key-1")
        ProposeResult.model_validate(data)
        assert list(data)[:2] == ["provenance", "untrusted"]
        assert "evidence[].rows" in data["untrusted"]["fields"]
        days, foreign = data["evidence"]
        assert days["rows"] == [["c-alpha", "2026-10-01"], ["c-alpha", "2026-10-02"]]  # project scope only
        assert days["query_provenance"].startswith("provenance: ")
        # P24.04: the tables the query read, for the trail of the Approvals inbox (J-15)
        assert days["tables"] == ["core.campaign_days"]
        # P24.29: and when each was last pulled, as the query saw it (GROWTH-01)
        # (the isolation fixture publishes no pull of it, so the query saw none)
        # P24.53: with its catalog title, null here (the fixture table is not in the shipped catalog)
        never = [{"table": "core.campaign_days", "last_pull": None, "state": "never_pulled", "title": None}]
        assert days["table_pulls"] == never
        assert foreign["rows"] == []
        assert data["validation"] == "valid"
        pid = data["proposal_id"]
        got = GetResult.model_validate(await tools.get(caller, "p1", pid))
        assert got.evidence[0]["table_pulls"] == never  # actions_get serves the stored snapshot (P24.29)
        assert got.events[0].to_status == "pending_approval"
        listed = ListResult.model_validate(tools.list_actions(caller, "p1", None, None))
        assert [p.proposal_id for p in listed.proposals] == [pid]
        # P24.26: the summary carries the action's stored connection and campaign, still project-scoped
        (summary,) = listed.proposals[0].actions
        assert (summary.connection_id, summary.campaign_id) == ("conn-shared-ads", "c-alpha")
        assert summary.connection_id == got.actions[0].connection_id
        assert listed.proposals[0].project_id == "p1"
        assert listed.pending_approval == 1
        Capabilities.model_validate(tools.capabilities(caller, "p1"))
        cancelled = CancelResult.model_validate(tools.cancel(caller, "p1", pid, None))
        assert cancelled.statuses == {"cancelled": 1}
        with pytest.raises(ReadError, match="token for all projects"):
            tools.list_actions(caller, "portfolio", None, None)
        with pytest.raises(ReadError, match="one project"):
            await tools.propose(caller, "portfolio", [pause], "why", [], None)
        with pytest.raises(ReadError, match="no propose scope"):
            await tools.propose(Caller("tok-r", ("read",), None), "p1", [pause], "why", [], None)
        with pytest.raises(ProposalError, match="read scope"):
            await tools.propose(Caller("tok-p", ("propose",), None), "p1", [pause], "why", evidence, None)
        bad = [EvidenceArg(sql="SELECT * FROM information_schema.tables")]
        with pytest.raises(ProposalError, match="evidence 1: query rejected"):
            await tools.propose(caller, "p1", [pause], "why", bad, None)
    finally:
        site.close()


def test_an_evidence_table_pull_keeps_the_source_time_in_utc_and_its_state() -> None:
    """P24.29: a pulled table keeps its newest pull as UTC ISO; no age, no threshold (U-01)."""
    from mia.mcp.action_tools import _table_pull
    from mia.mcp.provenance import NOT_BOUND, PULLED, TableProvenance

    istanbul = timezone(timedelta(hours=3))
    pulled = TableProvenance("core.ad_daily", datetime(2026, 12, 22, 6, 0, tzinfo=istanbul), 7, PULLED)
    assert _table_pull(pulled) == {
        "table": "core.ad_daily",
        "last_pull": "2026-12-22T03:00:00+00:00",
        "state": "pulled",
    }
    unbound = TableProvenance("core.revenue_daily", None, None, NOT_BOUND)
    assert _table_pull(unbound) == {"table": "core.revenue_daily", "last_pull": None, "state": "not_bound"}


async def test_saved_evidence_is_authorized_against_the_reading_token() -> None:
    """P9 review r1 (S-10): a token with narrower table access reads a proposal of its project without the
    evidence results another token saved, in ``actions_get`` and ``actions_cancel`` alike. A token with the
    same access gets them back."""
    site = make_service(FIXTURE)
    try:
        tools = ActionToolService(site.proposals, site.reader)
        author = Caller("tok-a", ("read", "propose"), ("p1",))
        same = Caller("tok-same", ("read", "propose"), ("p1",))
        narrow = Caller("tok-b", ("read", "propose"), ("p1",), ("core.ad_campaigns",), False)
        pause = ActionArg(
            source="meta_ads",
            entity="campaign/c-alpha",
            action_type="set_status",
            params={"status": "paused"},
        )
        evidence = [
            EvidenceArg(sql="SELECT campaign, day FROM core.campaign_days ORDER BY day", label="days")
        ]
        data = await tools.propose(author, "p1", [pause], "Paused for the test.", evidence, "key-ev")
        pid = data["proposal_id"]
        assert data["evidence"][0]["rows"] == [["c-alpha", "2026-10-01"], ["c-alpha", "2026-10-02"]]
        assert "access" not in data["evidence"][0]

        assert (await tools.get(same, "p1", pid))["evidence"] == data["evidence"]
        for shown in (
            await tools.get(narrow, "p1", pid),
            tools.cancel(narrow, "p1", pid, None),
        ):
            (item,) = shown["evidence"]
            assert set(item) == {"label", "sql", "withheld"}, item
            assert "c-alpha" not in str(shown["evidence"])
            assert "rerun the evidence sql" in item["withheld"]
        GetResult.model_validate(await tools.get(narrow, "p1", pid))
        assert (await tools.get(author, "p1", pid))["evidence"] == data["evidence"]
    finally:
        site.close()


# --- outcome_kind (P24.49) ---------------------------------------------------------------------------------


def _kind(
    before: dict[str, Any],
    after: dict[str, Any],
    detail: str | None,
    kept: Any,
    to_status: str = "failed",
    actor: str = "system",
) -> str | None:
    from types import SimpleNamespace
    from typing import cast

    from mia.actions.proposals import outcome_kind
    from mia.actions.store import ActionRecord, EventRecord

    action = cast(ActionRecord, SimpleNamespace(before=before, after=after))
    event = EventRecord(1, "act_1", "2026-10-31T09:00:00Z", "approved", to_status, actor, detail, None, kept)
    return outcome_kind(action, event)


def _field(name: str, expected: str, live: str) -> dict[str, Any]:
    return {"field": name, "expected": expected, "live": live, "held": expected == live}


def test_outcome_kind_names_the_moved_budget_and_the_guardrail_refusal_only() -> None:
    moved = {
        "read_at": "2026-10-31T09:00:00Z",
        "fields": [
            _field("budget_resource", "budgets/9", "budgets/7"),
            _field("daily_budget", "48.00", "48.00"),
        ],
    }
    before = {"daily_budget": "40.00", "budget_resource": "budgets/9", "status": "ACTIVE"}
    after = {"daily_budget": "48.00", "budget_resource": "budgets/9"}
    assert _kind(before, after, "read-back at …: applied none; …", moved) == "not_confirmed"
    real = {
        "read_at": "2026-10-31T09:00:00Z",
        "fields": [_field("countries", "DE,FR", "DE,FR"), _field("daily_budget", "41.00", "40.00")],
    }
    two = {"countries": "DE", "daily_budget": "40.00"}
    assert _kind(two, {"countries": "DE,FR", "daily_budget": "41.00"}, "read-back …", real) is None
    assert _kind(before, after, "the platform refused it: no", None) is None  # no read-back
    guarded = "guardrail: the budget increase of 60.0% exceeds the limit of 50% per action; nothing was sent"
    assert _kind(before, after, guarded, None) == "guardrail"
    stale = {
        "read_at": "2026-10-31T09:00:00Z",
        "check": "staleness",
        "fields": [_field("daily_budget", "40.00", "50.00")],
    }
    assert _kind(before, after, "changed on the platform since the proposal: daily_budget", stale) is None
    assert _kind(before, after, None, None) is None


def test_a_guardrail_prefix_typed_by_a_person_is_not_a_guardrail_refusal() -> None:
    """P24.73: only the engine's own refusal (status ``failed``, actor ``system``) is classified."""
    note = "guardrail: I do not want this paused before the launch"
    assert _kind({"status": "ACTIVE"}, {"status": "PAUSED"}, note, None, "rejected", "panel:s1") is None
    assert _kind({"status": "ACTIVE"}, {"status": "PAUSED"}, note, None, "failed", "panel:s1") is None
    assert _kind({"status": "ACTIVE"}, {"status": "PAUSED"}, note, None, "rejected", "system") is None
    assert _kind({"status": "ACTIVE"}, {"status": "PAUSED"}, note, None, "failed", "system") == "guardrail"


async def test_a_manual_reject_note_starting_with_guardrail_reads_rejected_without_outcome_kind(
    site: Site,
) -> None:
    """P24.73: ``actions_get`` and ``actions_list`` keep ``outcome_kind`` None for a human reject."""
    result = await propose(site, PAUSE_C1)
    action_id = result["actions"][0]["action_id"]
    site.store().transition(
        action_id, "rejected", actor="panel:s1", now=T0, detail="guardrail: not before the launch"
    )
    view = site.service.get(ALL, "p1", result["proposal_id"])
    listed = site.service.list_proposals(ALL, "p1")
    (summary,) = [p for p in listed["proposals"] if p["proposal_id"] == result["proposal_id"]]
    for action in (view["actions"][0], summary["actions"][0]):
        assert (action["status"], action["outcome_kind"]) == ("rejected", None)


# --- params outside the action type (P24.87) ---------------------------------------------------------------


async def test_params_outside_the_action_type_are_refused_and_nothing_is_recorded(site: Site) -> None:
    """An agent-chosen key such as ``approved`` never sits in a pending proposal (U-02 hygiene)."""
    from mia.actions.platforms import WRITE_SPECS

    service = ProposalService(
        lambda: site.engine,
        site.platform.live_read,
        lambda source, campaign: LINK.get((source, campaign)),
        specs=WRITE_SPECS,
        clock=site.clock,
    )
    action = ActionInput(
        "apple_ads", "campaign/c1", "set_status", {"status": "paused", "approved": True, "apply_now": True}
    )
    with pytest.raises(ProposalError) as info:
        await service.propose(ALL, "p1", [action], "Spend rose without installs.")
    assert str(info.value) == (
        "proposal refused, nothing recorded: action 1: params of set_status on apple_ads take only: "
        "keywords, negative_keywords, status; not taken: apply_now, approved"
    )
    assert site.platform.reads == []  # refused before any live read
    for table in ("action_proposals", "proposal_actions", "action_events"):
        assert rows(site.engine, table) == 0
    # the test site's own specs refuse the same way: params of a fake spec are its declared keys
    extra = ActionInput("meta_ads", "campaign/c1", "set_status", {"status": "paused", "approved": True})
    assert "set_status on meta_ads take only: status; not taken: approved" in await refused(site, extra)
    assert rows(site.engine, "proposal_actions") == 0
    assert (await propose(site, PAUSE_C1))["actions"][0]["status"] == "pending_approval"


async def test_every_spec_declares_its_params_and_its_inverse_fits_them(tmp_path: Path) -> None:
    """Undo stays possible: the inverse params of a planned change on each connector's fake API are keys
    the inverse action takes."""
    from mia.actions.platforms import WRITE_SPECS
    from mia.connectors.apple_ads import fake as apple_fake
    from mia.connectors.meta_ads import fake as meta_fake
    from mia.connectors.tiktok_ads import fake as tiktok_fake
    from tests.unit.test_apple_ads_writes import NEW_KEYWORDS, apple_ads_site
    from tests.unit.test_google_ads_writes import google_ads_site
    from tests.unit.test_meta_ads_writes import meta_ads_site
    from tests.unit.test_tiktok_ads_writes import ADGROUP_DEEP, tiktok_ads_site

    for spec in WRITE_SPECS.values():
        assert spec.params, (spec.source, spec.action_type)
        assert all(isinstance(k, str) and k for k in spec.params)
    a_campaign, a_adgroup = f"campaign/{apple_fake.CAMPAIGN_IOS}", f"adgroup/{apple_fake.ADGROUP_IOS}"
    m_campaign, m_adset = f"campaign/{meta_fake.CAMPAIGN_ANDROID}", f"adset/{meta_fake.ADSET_ANDROID}"
    t_campaign, t_adgroup = f"campaign/{tiktok_fake.CAMPAIGN_ANDROID}", f"adgroup/{tiktok_fake.ADGROUP_IOS}"
    plan_type = list[tuple[str, str, dict[str, Any]]]
    sites: dict[str, tuple[Callable[[Path], AbstractContextManager[Any]], plan_type]] = {
        "apple_ads": (apple_ads_site, [
            (a_campaign, "set_status", {"status": "paused"}),
            (a_adgroup, "set_status",
             {"status": "paused", "keywords": [{"text": "weather app", "match_type": "exact"}]}),
            (a_campaign, "set_daily_budget", {"amount": "60", "currency": "USD"}),
            (a_adgroup, "set_bid_target", {"field": "bid", "value": "1.80"}),
            (a_campaign, "targeting_countries", {"add": ["GB"], "remove": ["TR"]}),
            (a_adgroup, "keywords_add", {"keywords": NEW_KEYWORDS}),
            (a_campaign, "negative_keywords_add",
             {"keywords": [{"text": "free radar", "match_type": "exact"}]}),
        ]),
        "google_ads": (google_ads_site, [
            ("campaign/111", "set_status", {"status": "paused"}),
            ("campaign/111", "set_daily_budget", {"amount": "60", "currency": "USD"}),
            ("campaign/111", "set_bid_target", {"field": "target_cpa", "value": "2.75"}),
            ("campaign/222", "set_bid_target", {"field": "target_roas", "value": "2.8"}),
            ("campaign/222", "targeting_countries", {"add": ["GB"], "remove": ["US"]}),
        ]),
        "meta_ads": (meta_ads_site, [
            (m_campaign, "set_status", {"status": "paused"}),
            (m_adset, "set_daily_budget", {"amount": "30", "currency": "USD"}),
            (m_adset, "set_bid_target", {"field": "bid_amount", "value": "1.70"}),
            (m_adset, "targeting_countries", {"add": ["TR", "GB"]}),
        ]),
        "tiktok_ads": (tiktok_ads_site, [
            (t_campaign, "set_status", {"status": "paused"}),
            (t_adgroup, "set_daily_budget", {"amount": "50", "currency": "USD"}),
            (t_adgroup, "set_bid_target", {"field": "conversion_bid_price", "value": "2.6"}),
            (f"adgroup/{ADGROUP_DEEP}", "targeting_countries", {"add": ["GB", "TR"]}),
        ]),
    }  # fmt: skip
    covered: set[tuple[str, str]] = set()
    for source, (make, plan) in sites.items():
        for n, (entity, action_type, params) in enumerate(plan):
            with make(tmp_path / f"{source}-{n}") as built:
                planned = await built.propose(ActionInput(source, entity, action_type, params))
            inverse = planned["inverse"]
            taken = WRITE_SPECS[(source, inverse["action_type"])].params
            assert set(inverse["params"]) <= taken, (source, action_type, inverse)
            covered.add((source, action_type))
    assert covered == set(WRITE_SPECS)


# --- entity_changed_since (P24.88) -------------------------------------------------------------------------


async def test_a_pending_action_names_a_later_applied_action_on_its_entity(site: Site) -> None:
    """P24.88 (P9): a pending action whose entity MIA changed after its live read says so, in the review
    view and in the list summary; before the apply, for the applied action itself and for any action on
    another entity it is None. MIA's own store only: no platform call."""
    first = await propose(site, PAUSE_C1)
    second = await propose(site, PAUSE_C1)
    other = await propose(site, BUDGET_S1)
    first_id = first["actions"][0]["action_id"]

    def flags(result: dict[str, Any]) -> tuple[object, object]:
        view = site.service.get(ALL, "p1", result["proposal_id"])
        listed = site.service.list_proposals(ALL, "p1")
        (summary,) = [p for p in listed["proposals"] if p["proposal_id"] == result["proposal_id"]]
        return view["actions"][0]["entity_changed_since"], summary["actions"][0]["entity_changed_since"]

    assert flags(second) == (None, None)  # nothing applied yet
    for status in ("approved", "dispatching"):
        site.store().transition(first_id, status, actor="system", now=T0)
    assert flags(second) == (None, None)  # sent, not applied
    reads = len(site.platform.reads)
    applied_at = T0 + timedelta(minutes=3)
    site.store().transition(first_id, "applied", actor="system", now=applied_at)
    changed = {"action_id": first_id, "action_type": "set_status", "applied_at": "2026-10-31T09:03:00Z"}
    assert flags(second) == (changed, changed)
    assert flags(first) == (None, None)  # applied itself: not pending, never flagged
    assert flags(other) == (None, None)  # another entity
    assert len(site.platform.reads) == reads  # no live read
    # a proposal read after that apply holds the current value: nothing to flag
    site.clock.now = applied_at + timedelta(minutes=1)
    site.platform.entities["campaign/c1"]["status"] = "PAUSED"
    later_read = LiveEntity("campaign/c1", dict(site.platform.entities["campaign/c1"]), site.clock.now)
    store = site.store()
    assert store.changed_since(CONN, "campaign/c1", later_read.read_at, "act_none", "p1") == EntityChange()
    # a rejected action is not pending any more: the flag is None again
    site.store().transition(second["actions"][0]["action_id"], "rejected", actor="panel:s1", now=T0)
    assert flags(second) == (None, None)


async def test_a_change_applied_by_another_project_is_a_bare_flag(site: Site) -> None:
    """U-09: a campaign moves to another project while a suggestion on it is pending, and that project
    applies a change. A reader of the first project learns only that the value may have changed: no action
    ID, type or time of the other project's action. A later change of the own project is still named, also
    when the other project's change is the newer one."""
    from mia.state.projects import ProjectStore

    p1_only = Proposer("tok-p1", ("p1",))
    projects = ProjectStore(site.engine)
    own = await propose(site, PAUSE_C1)
    pending = await propose(site, PAUSE_C1)
    other = await propose(site, BUDGET_S1)
    assert projects.unbind("p1", CONN, "campaign", "c1")
    projects.bind("p2", CONN, "campaign", "c1")
    moved = await site.service.propose(P2_ONLY, "p2", [PAUSE_C1], "Bravo decides now.")
    moved_id = moved["actions"][0]["action_id"]

    def flags(result: dict[str, Any], who: Proposer, project: str) -> tuple[object, object]:
        view = site.service.get(who, project, result["proposal_id"])
        listed = site.service.list_proposals(who, project)
        (summary,) = [p for p in listed["proposals"] if p["proposal_id"] == result["proposal_id"]]
        for text in (str(view), str(listed)):
            if project == "p1":
                assert moved_id not in text
                assert "2026-10-31T09:03:00Z" not in text
        for action in (view["actions"][0], summary["actions"][0]):
            seen.append((action["entity_changed_since"], action["entity_may_have_changed"]))
        return seen[-2], seen[-1]

    seen: list[tuple[object, object]] = []
    quiet = (None, False)
    assert flags(pending, p1_only, "p1") == (quiet, quiet)
    for status, minutes in (("approved", 1), ("dispatching", 2), ("applied", 3)):
        site.store().transition(moved_id, status, actor="system", now=T0 + timedelta(minutes=minutes))
    bare = (None, True)
    assert flags(pending, p1_only, "p1") == (bare, bare)
    assert flags(pending, ALL, "p1") == (bare, bare)  # the project decides, not the token
    assert flags(other, p1_only, "p1") == (quiet, quiet)  # another entity
    assert flags(moved, P2_ONLY, "p2") == (quiet, quiet)  # applied itself: not pending

    own_id = own["actions"][0]["action_id"]
    for status in ("approved", "dispatching", "applied"):
        site.store().transition(own_id, status, actor="system", now=T0 + timedelta(minutes=2))
    named = ({"action_id": own_id, "action_type": "set_status", "applied_at": "2026-10-31T09:02:00Z"}, True)
    assert flags(pending, p1_only, "p1") == (named, named)
