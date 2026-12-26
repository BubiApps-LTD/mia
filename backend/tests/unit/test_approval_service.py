# SPDX-License-Identifier: AGPL-3.0-only

"""P9.03 acceptance: approvals and executor isolation (docs/writes/approval-engine.md).

Against a real ``state.sqlite`` and a fake ad platform (no real account, U-02):

- an approval is HMAC-signed, bound to the payload digest and single use; a forged, foreign-key or rebound
  approval executes nothing; a high-risk action needs re-authentication;
- execute checks again the binding (U-09), the connection, the master switch, the enablement and the
  guardrails with the reservation, and refuses a stale action (only the touched fields and ``status`` count);
- the dispatch intent and the entity lock exist before the platform is called; read-back decides applied /
  partially applied / failed; a platform refusal is failed, an API-locked change ``manual_required``;
- a timeout is ``unknown``, never retried, blocks the entity until reconciliation, and reconciliation (also
  after a crash during dispatch or before the intent) settles it by a live read;
- approvals and dispatch intents are immutable records.
"""

import hashlib
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, cast

import pytest
from sqlalchemy import Engine, insert, select, update

from mia.actions.approval import GUARDRAIL_PREFIX, ApprovalError, ApprovalService, sign
from mia.actions.dispatch import DispatchRejectedError, DispatchRequest, ManualRequiredError
from mia.actions.manual import field_outcomes
from mia.actions.proposals import ActionInput, ProposalService
from mia.actions.spec import Change, Impact, WriteSpec
from mia.actions.store import ProposalStore
from mia.connectors.base.live import LiveEntity
from mia.mcp.action_tools import ActionToolService, GetResult
from mia.mcp.reader import Caller, ReadService
from mia.state import open_state, state_path
from mia.state.projects import ProjectStore
from mia.state.schema import action_approvals, action_dispatches, action_events
from tests.unit.test_action_proposals import ALL, CONN, LINK, SPECS, Clock, FakePlatform, enable_writes

KEY = hashlib.sha256(b"test approval key").digest()
SESSION = "sess-1"


class SetBudget:
    """Meta daily budget with the guardrail impact (whole currency units)."""

    source = "meta_ads"
    action_type = "set_daily_budget"
    params = frozenset({"amount", "currency"})

    def plan(self, kind: str, params: Mapping[str, Any], live: LiveEntity) -> Change:
        before, after = Decimal(str(live.fields["daily_budget"])), Decimal(str(params["amount"]))
        return Change(
            ("daily_budget",),
            {"daily_budget": f"{after:.2f}"},
            "set_daily_budget",
            {"amount": f"{before:.2f}", "currency": "USD"},
            impact=Impact(currency="USD", budget_before=before, budget_after=after),
        )


class BudgetOnResource:
    """A Google-style budget change whose ``after`` also pins the unchanged budget resource (P9.13)."""

    source = "meta_ads"
    action_type = "set_daily_budget"
    params = frozenset({"amount", "currency"})

    def plan(self, kind: str, params: Mapping[str, Any], live: LiveEntity) -> Change:
        before, after = Decimal(str(live.fields["daily_budget"])), Decimal(str(params["amount"]))
        return Change(
            ("daily_budget", "budget_resource"),
            {"daily_budget": f"{after:.2f}", "budget_resource": live.fields["budget_resource"]},
            "set_daily_budget",
            {"amount": f"{before:.2f}", "currency": "USD"},
            impact=Impact(currency="USD", budget_before=before, budget_after=after),
        )


class Rename:
    """Two touched fields, so a read-back can match only one of them."""

    source = "meta_ads"
    action_type = "targeting_countries"
    params = frozenset({"add", "remove"})

    def plan(self, kind: str, params: Mapping[str, Any], live: LiveEntity) -> Change:
        return Change(
            ("countries", "daily_budget"),
            {"countries": "DE,FR", "daily_budget": "41.00"},
            "targeting_countries",
            {"remove": ["FR"]},
        )


ALL_SPECS: dict[tuple[str, str], WriteSpec] = {
    **SPECS,
    ("meta_ads", "set_daily_budget"): SetBudget(),
    ("meta_ads", "targeting_countries"): Rename(),
}


@dataclass
class Platform(FakePlatform):
    """The P9.01 fake account plus writes: ``fault`` decides what the next dispatch does."""

    sent: list[DispatchRequest] = field(default_factory=list)
    fault: str | None = None  # reject | manual | timeout | lost | partial | ignore | drift | move
    seen_at_call: list[tuple[str, bool]] = field(default_factory=list)
    engine: Engine | None = None

    async def dispatch(self, request: DispatchRequest) -> None:
        assert self.engine is not None
        with self.engine.connect() as conn:  # the intent and the lock exist before the API call
            status = conn.exec_driver_sql(
                "SELECT status FROM proposal_actions WHERE action_id = ?", (request.action_id,)
            ).scalar_one()
            locked = conn.execute(
                select(action_dispatches).where(
                    action_dispatches.c.action_id == request.action_id,
                    action_dispatches.c.released_at.is_(None),
                )
            ).first()
        self.seen_at_call.append((status, locked is not None))
        self.sent.append(request)
        fault, self.fault = self.fault, None
        if fault == "reject":
            raise DispatchRejectedError("invalid budget")
        if fault == "manual":
            raise ManualRequiredError("Advantage+ campaign is locked for API updates")
        fields = self.entities[request.entity]
        if fault == "ignore":
            return
        if fault == "drift":  # nothing applied and the platform's own automation set another value
            fields["daily_budget"] = "42.00"
            return
        if fault == "lost":  # an HTTP 503 that applied nothing: the outcome is unknown
            raise TimeoutError
        changes = dict(request.after)
        if fault == "partial":
            changes.popitem()
        fields.update(changes)
        if fault == "move":  # the platform moved the entity to another budget resource
            fields["budget_resource"] = "budgets/7"
        if fault == "timeout":
            raise TimeoutError


@dataclass
class Site:
    engine: Engine
    proposals: ProposalService
    approvals: ApprovalService
    platform: Platform
    clock: Clock

    def store(self) -> ProposalStore:
        return ProposalStore(self.engine)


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
    platform = Platform(engine=engine)

    def assignment(source: str, campaign: str) -> str | None:
        return LINK.get((source, campaign))

    proposals = ProposalService(lambda: engine, platform.live_read, assignment, specs=ALL_SPECS, clock=clock)
    approvals = ApprovalService(
        lambda: engine,
        platform.live_read,
        assignment,
        platform.dispatch,
        lambda: KEY,
        specs=ALL_SPECS,
        clock=clock,
    )
    rules = proposals.guardrails()
    rules.set_master_switch(True, actor="test")
    for action_type in ("set_status", "set_daily_budget", "targeting_countries"):
        rules.set_enabled("meta_ads", action_type, True, actor="test")
    yield Site(engine, proposals, approvals, platform, clock)
    engine.dispose()


PAUSE_C1 = ActionInput("meta_ads", "campaign/c1", "set_status", {"status": "paused"})
BUDGET_S1 = ActionInput("meta_ads", "adset/s1", "set_daily_budget", {"amount": "48.00"})
DECREASE_S1 = ActionInput("meta_ads", "adset/s1", "set_daily_budget", {"amount": "30.00"})
START_C3 = ActionInput("meta_ads", "campaign/c3", "set_status", {"status": "active"})
TWO_FIELDS_S1 = ActionInput("meta_ads", "adset/s1", "targeting_countries", {"add": ["FR"]})


async def proposed(site: Site, *actions: ActionInput) -> list[str]:
    result = await site.proposals.propose(ALL, "p1", list(actions), "why")
    return [a["action_id"] for a in result["actions"]]


async def approved(site: Site, action: ActionInput = PAUSE_C1, **kw: Any) -> tuple[str, str]:
    (action_id,) = await proposed(site, action)
    return action_id, site.approvals.approve(action_id, session_id=SESSION, **kw)


def status(site: Site, action_id: str) -> str:
    record = site.store().action(action_id)
    assert record is not None
    return record.status


def trail(site: Site, action_id: str) -> list[tuple[str | None, str, str]]:
    return [(e.from_status, e.to_status, e.actor) for e in site.store().events([action_id])]


def unreleased(site: Site) -> list[str]:
    with site.engine.connect() as conn:
        return list(
            conn.execute(
                select(action_dispatches.c.action_id).where(action_dispatches.c.released_at.is_(None))
            ).scalars()
        )


# --- the happy path ---------------------------------------------------------------------------------------


async def test_an_approved_action_runs_once_after_its_intent_and_is_verified_by_read_back(site: Site) -> None:
    action_id, approval_id = await approved(site)
    outcome = await site.approvals.execute(approval_id)
    assert (outcome.status, outcome.action_id) == ("applied", action_id)
    assert site.platform.entities["campaign/c1"]["status"] == "PAUSED"
    assert site.platform.seen_at_call == [("dispatching", True)]  # intent + lock before the API call
    request = site.platform.sent[0]
    assert request.idempotency_key == f"mia-{action_id}"
    assert request.after == {"status": "PAUSED"}
    assert trail(site, action_id) == [
        (None, "pending_approval", "token:tok-all"),
        ("pending_approval", "approved", f"panel:{SESSION}"),
        ("approved", "dispatching", "system"),
        ("dispatching", "applied", "system"),
    ]
    assert unreleased(site) == []  # the lock is released once the outcome is known
    again = await site.approvals.execute(approval_id)  # single use
    assert (again.status, again.detail) == ("applied", "the approval was already used")
    assert len(site.platform.sent) == 1


# --- approval integrity -------------------------------------------------------------------------------------


async def test_a_forged_or_foreign_key_approval_executes_nothing(site: Site) -> None:
    (action_id,) = await proposed(site, PAUSE_C1)
    digest = site.store().action(action_id).digest()  # type: ignore[union-attr]
    with site.engine.begin() as conn:  # a row written around the approval service: no valid signature
        conn.execute(
            insert(action_approvals).values(
                approval_id="apr_forged",
                action_id=action_id,
                payload_digest=digest,
                session_id=SESSION,
                approved_at="2026-10-31T09:00:00Z",
                reauthenticated=0,
                signature=sign(
                    b"x" * 32, "apr_forged", action_id, digest, SESSION, "2026-10-31T09:00:00Z", False
                ),
            )
        )
        site.store().move(conn, action_id, "approved", actor="attacker", now=site.clock(), detail=None)
    with pytest.raises(ApprovalError, match="signature does not verify"):
        await site.approvals.execute("apr_forged")
    with pytest.raises(ApprovalError, match="unknown approval"):
        await site.approvals.execute("apr_missing")
    assert site.platform.sent == []
    assert status(site, action_id) == "approved"


async def test_an_approval_is_bound_to_its_action_payload_digest(site: Site) -> None:
    first, second = await proposed(site, PAUSE_C1, DECREASE_S1)
    other_digest = site.store().action(second).digest()  # type: ignore[union-attr]
    at = "2026-10-31T09:00:00Z"
    with site.engine.begin() as conn:  # validly signed, but for another payload than the action's
        conn.execute(
            insert(action_approvals).values(
                approval_id="apr_rebound",
                action_id=first,
                payload_digest=other_digest,
                session_id=SESSION,
                approved_at=at,
                reauthenticated=0,
                signature=sign(KEY, "apr_rebound", first, other_digest, SESSION, at, False),
            )
        )
        site.store().move(conn, first, "approved", actor="attacker", now=site.clock(), detail=None)
    with pytest.raises(ApprovalError, match="not bound to this action's payload"):
        await site.approvals.execute("apr_rebound")
    assert site.platform.sent == []


async def test_only_pending_actions_are_approved_and_high_risk_ones_need_reauthentication(site: Site) -> None:
    rules = site.proposals.guardrails()
    rules.set_budget_ceiling(CONN, "adset/s1", "60", "USD", actor="test")
    rules.set_account_limit(CONN, "20", "USD", actor="test")
    (increase,) = await proposed(site, BUDGET_S1)  # a budget increase needs re-authentication
    with pytest.raises(ApprovalError, match="re-authentication"):
        site.approvals.approve(increase, session_id=SESSION)
    approval = site.approvals.approve(increase, session_id=SESSION, reauthenticated=True)
    assert site.approvals.approval_of(increase) == approval
    with pytest.raises(ApprovalError, match="only a pending action"):
        site.approvals.approve(increase, session_id=SESSION, reauthenticated=True)
    with pytest.raises(ApprovalError, match="panel session"):
        site.approvals.approve(increase, session_id="")
    (pause,) = await proposed(site, PAUSE_C1)
    site.approvals.reject(pause, session_id=SESSION, reason="not now")
    assert status(site, pause) == "rejected"
    with pytest.raises(ApprovalError, match="only a pending action"):
        site.approvals.approve(pause, session_id=SESSION)
    site.clock.now += timedelta(hours=25)
    (late,) = await proposed(site, DECREASE_S1)
    site.clock.now += timedelta(hours=25)
    with pytest.raises(ApprovalError, match="expired"):
        site.approvals.approve(late, session_id=SESSION)


# --- re-checks before dispatch -----------------------------------------------------------------------------


async def test_a_change_of_a_touched_field_is_stale_and_unrelated_changes_are_not(site: Site) -> None:
    _, approval_id = await approved(site)
    site.platform.entities["campaign/c1"]["name"] = "Renamed by the platform"  # not touched: not stale
    site.platform.entities["campaign/c1"]["daily_budget"] = "120.00"
    assert (await site.approvals.execute(approval_id)).status == "applied"
    other, approval = await approved(site, DECREASE_S1)
    site.platform.entities["adset/s1"]["daily_budget"] = "45.00"  # touched: stale
    outcome = await site.approvals.execute(approval)
    assert outcome.status == "stale"
    assert "daily_budget" in (outcome.detail or "")
    assert len(site.platform.sent) == 1
    assert status(site, other) == "stale"


async def test_a_binding_moved_during_the_execution_live_read_sends_nothing(site: Site) -> None:
    """P9 review r1 (U-09): the dispatch intent rechecks the binding in its own transaction."""
    projects = ProjectStore(site.engine)
    projects.bind("p1", CONN, "campaign", "c5")  # the connection stays bound to p1
    action_id, approval = await approved(site)

    async def moving_read(connection_id: str, source: str, entity: str) -> LiveEntity:
        projects.assign_campaign(CONN, "c1", "p2")  # reassigned after the static recheck passed
        return await site.platform.live_read(connection_id, source, entity)

    approvals = ApprovalService(
        lambda: site.engine,
        moving_read,
        lambda source, campaign: LINK.get((source, campaign)),
        site.platform.dispatch,
        lambda: KEY,
        specs=ALL_SPECS,
        clock=site.clock,
    )
    outcome = await approvals.execute(approval)
    assert outcome.status == "failed"
    assert "no longer assigned" in (outcome.detail or "")
    assert site.platform.sent == []
    assert status(site, action_id) == "failed"
    assert unreleased(site) == []


async def test_a_status_change_is_stale(site: Site) -> None:
    _, approval = await approved(site, DECREASE_S1)
    site.platform.entities["adset/s1"]["status"] = "PAUSED"
    assert (await site.approvals.execute(approval)).status == "stale"
    assert site.platform.sent == []


async def test_the_binding_connection_and_switch_are_checked_again(site: Site) -> None:
    projects = ProjectStore(site.engine)
    projects.bind("p1", CONN, "campaign", "c5")  # the connection stays bound to p1
    a1, approval1 = await approved(site)
    projects.assign_campaign(CONN, "c1", "p2")  # the campaign moved to another project (U-09)
    outcome = await site.approvals.execute(approval1)
    assert outcome.status == "failed"
    assert "no longer assigned" in (outcome.detail or "")
    projects.assign_campaign(CONN, "c1", "p1")
    _, approval2 = await approved(site, DECREASE_S1)
    site.proposals.guardrails().set_master_switch(False, actor="test")
    assert "master switch" in ((await site.approvals.execute(approval2)).detail or "")
    site.proposals.guardrails().set_master_switch(True, actor="test")
    _, approval3 = await approved(site, DECREASE_S1)
    projects.set_connection_status(CONN, "auth_error")
    assert "auth_error" in ((await site.approvals.execute(approval3)).detail or "")
    assert site.platform.sent == []
    assert status(site, a1) == "failed"


async def test_the_guardrails_run_again_with_the_reservation(site: Site) -> None:
    rules = site.proposals.guardrails()
    rules.set_budget_ceiling(CONN, "adset/s1", "60", "USD", actor="test")
    rules.set_account_limit(CONN, "20", "USD", actor="test")
    _, approval = await approved(site, BUDGET_S1, reauthenticated=True)
    rules.set_account_limit(CONN, "5", "USD", actor="test")  # lowered after the approval
    outcome = await site.approvals.execute(approval)
    assert outcome.status == "failed"
    assert "daily budget increase limit" in (outcome.detail or "")
    assert site.platform.sent == []
    assert unreleased(site) == []


# --- outcomes ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("fault", "expected", "budget"),
    [
        ("reject", "failed", "40.00"),
        ("manual", "manual_required", "40.00"),
        ("partial", "partially_applied", "40.00"),
        ("ignore", "failed", "40.00"),
    ],
)
async def test_the_platform_answer_and_read_back_decide_the_status(
    site: Site, fault: str, expected: str, budget: str
) -> None:
    action_id, approval = await approved(site, TWO_FIELDS_S1)
    site.platform.fault = fault
    outcome = await site.approvals.execute(approval)
    assert outcome.status == expected
    assert site.platform.entities["adset/s1"]["daily_budget"] == budget
    assert len(site.platform.sent) == 1
    assert unreleased(site) == []
    assert status(site, action_id) == expected


async def test_a_timeout_is_unknown_never_retried_and_blocks_the_entity_until_reconciled(site: Site) -> None:
    first, approval = await approved(site, DECREASE_S1)
    (second,) = await proposed(site, PAUSE_C1)  # another entity: not blocked
    (third,) = await proposed(site, TWO_FIELDS_S1)  # proposed before: same entity
    third_approval = site.approvals.approve(third, session_id=SESSION)
    site.platform.fault = "timeout"
    assert (await site.approvals.execute(approval)).status == "unknown"
    assert unreleased(site) == [first]  # the lock stays while the outcome is unknown
    assert (await site.approvals.execute(approval)).detail == "the approval was already used"
    with pytest.raises(ApprovalError, match="unknown outcome"):
        await site.approvals.execute(third_approval)  # refused without using the approval
    assert len(site.platform.sent) == 1
    assert "unknown outcome" in str(
        await _refusal(site, ActionInput("meta_ads", "adset/s1", "set_status", {"status": "paused"}))
    )
    outcomes = await site.approvals.reconcile()
    assert [(o.action_id, o.status) for o in outcomes] == [(first, "reconciled_applied")]
    assert unreleased(site) == []
    assert (await site.approvals.execute(third_approval)).status == "stale"  # budget changed: 30.00
    second_approval = site.approvals.approve(second, session_id=SESSION)
    assert (await site.approvals.execute(second_approval)).status == "applied"
    assert len(site.platform.sent) == 2


async def _refusal(site: Site, action: ActionInput) -> Exception:
    try:
        await site.proposals.propose(ALL, "p1", [action], "why")
    except Exception as exc:
        return exc
    raise AssertionError("not refused")


async def test_reconciliation_after_a_crash_during_dispatch_or_before_the_intent(site: Site) -> None:
    applied, approval = await approved(site, DECREASE_S1)
    store = site.store()
    with site.engine.begin() as conn:  # a crash after the intent, the platform applied the change
        conn.execute(
            update(action_approvals)
            .where(action_approvals.c.approval_id == approval)
            .values(consumed_at="2026-10-31T09:00:00Z")
        )
        conn.execute(
            insert(action_dispatches).values(
                action_id=applied,
                approval_id=approval,
                source="meta_ads",
                connection_id=CONN,
                entity="adset/s1",
                idempotency_key=f"mia-{applied}",
                intent_at="2026-10-31T09:00:00Z",
            )
        )
        store.move(conn, applied, "dispatching", actor="system", now=site.clock(), detail="intent")
    site.platform.entities["adset/s1"]["daily_budget"] = "30.00"
    interrupted, approval2 = await approved(site)
    with site.engine.begin() as conn:  # a crash after consuming, before the intent: nothing was sent
        conn.execute(
            update(action_approvals)
            .where(action_approvals.c.approval_id == approval2)
            .values(consumed_at="2026-10-31T09:00:00Z")
        )
    waiting, _ = await approved(site, START_C3)  # approved, not executed yet: left alone
    outcomes = {o.action_id: o.status for o in await site.approvals.reconcile()}
    assert outcomes == {applied: "reconciled_applied", interrupted: "failed"}
    assert [t for _, t, _ in trail(site, applied)][-2:] == ["unknown", "reconciled_applied"]
    assert status(site, waiting) == "approved"
    assert (await site.approvals.execute(approval)).detail == "the approval was already used"
    assert site.platform.sent == []


async def test_a_failed_read_back_leaves_the_outcome_unknown(site: Site) -> None:
    action_id, approval = await approved(site)
    reads = site.platform.reads

    async def flaky(connection_id: str, source: str, entity: str) -> LiveEntity:
        if len(reads) >= 2:  # proposal, pre-dispatch check, then the read-back fails
            raise TimeoutError
        return await site.platform.live_read(connection_id, source, entity)

    site.approvals._live_read = flaky
    assert (await site.approvals.execute(approval)).status == "unknown"
    site.approvals._live_read = site.platform.live_read
    assert [o.status for o in await site.approvals.reconcile()] == ["reconciled_applied"]
    assert status(site, action_id) == "reconciled_applied"


@pytest.mark.parametrize("fault", ["lost", "ignore"])
async def test_an_unchanged_dependency_never_makes_an_unapplied_change_partial(
    site: Site, monkeypatch: pytest.MonkeyPatch, fault: str
) -> None:
    """P9.13: a budget increase 40 -> 48 that applied nothing is not applied, not partially applied."""
    monkeypatch.setitem(ALL_SPECS, ("meta_ads", "set_daily_budget"), BudgetOnResource())
    site.platform.entities["adset/s1"]["budget_resource"] = "budgets/9"
    rules = site.proposals.guardrails()
    rules.set_budget_ceiling(CONN, "adset/s1", "60", "USD", actor="test")
    rules.set_account_limit(CONN, "20", "USD", actor="test")
    action_id, approval = await approved(site, BUDGET_S1, reauthenticated=True)
    site.platform.fault = fault
    outcome = await site.approvals.execute(approval)
    if fault == "lost":
        assert outcome.status == "unknown"
        (outcome,) = await site.approvals.reconcile()
    prefix = "reconciled_" if fault == "lost" else ""
    assert outcome.status == f"{prefix}failed"
    assert "not applied (daily_budget)" in str(outcome.detail)
    assert "budget_resource" not in str(outcome.detail)
    assert status(site, action_id) == f"{prefix}failed"
    assert site.platform.entities["adset/s1"]["daily_budget"] == "40.00"
    assert unreleased(site) == []
    assert len(site.platform.sent) == 1


async def test_a_changed_field_that_holds_with_an_unchanged_dependency_is_applied(
    site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(ALL_SPECS, ("meta_ads", "set_daily_budget"), BudgetOnResource())
    site.platform.entities["adset/s1"]["budget_resource"] = "budgets/9"
    rules = site.proposals.guardrails()
    rules.set_budget_ceiling(CONN, "adset/s1", "60", "USD", actor="test")
    rules.set_account_limit(CONN, "20", "USD", actor="test")
    _, approval = await approved(site, BUDGET_S1, reauthenticated=True)
    assert (await site.approvals.execute(approval)).status == "applied"


# --- immutable records -------------------------------------------------------------------------------------


async def test_approvals_and_dispatch_intents_are_immutable(site: Site) -> None:
    _, approval = await approved(site)
    await site.approvals.execute(approval)
    statements = [
        "DELETE FROM action_approvals",
        "UPDATE action_approvals SET consumed_at = NULL",
        "UPDATE action_approvals SET consumed_at = '2030-01-01T00:00:00Z'",
        "UPDATE action_approvals SET payload_digest = 'x'",
        "DELETE FROM action_dispatches",
        "UPDATE action_dispatches SET released_at = '2030-01-01T00:00:00Z'",
        "UPDATE action_dispatches SET idempotency_key = 'x'",
        "DELETE FROM action_events",
    ]
    for sql in statements:
        with (
            pytest.raises(Exception, match=r"immutable|only consumed|only released|append-only"),
            site.engine.begin() as conn,
        ):
            conn.exec_driver_sql(sql)
    with site.engine.connect() as conn:
        assert conn.execute(select(action_events.c.to_status)).scalars().all()[-1] == "applied"


# --- reject reason codes (P24.12) ------------------------------------------------------------------------

REJECT_CODES = ("too_large", "wrong_target", "stale_data", "not_now", "other")
"""The five codes of CEO answer P9, from the task spec (not read from the code under test)."""
GERMAN_JAPANESE = "Budget zu hoch — 価格"


async def _agent_reads(site: Site, action_id: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """What ``actions_get`` returns the agent for the action: its detail and its events."""
    record = site.store().action(action_id)
    assert record is not None
    tools = ActionToolService(site.proposals, cast(ReadService, None))
    data = await tools.get(Caller("tok-all", ("read",), None), "p1", record.proposal_id)
    GetResult.model_validate(data)  # the output schema carries the new fields
    (action,) = [a for a in data["actions"] if a["action_id"] == action_id]
    return action, [e for e in data["events"] if e["action_id"] == action_id]


async def test_reject_records_reason_code_and_agent_reads_it(site: Site) -> None:
    for code in REJECT_CODES:
        (action_id,) = await proposed(site, PAUSE_C1)
        text = GERMAN_JAPANESE if code == "other" else None
        site.approvals.reject(action_id, session_id=SESSION, reason=text, reason_code=code)
        assert status(site, action_id) == "rejected"
        action, events = await _agent_reads(site, action_id)
        assert (action["reject_reason_code"], action["reject_reason"]) == (code, text)
        assert events[-1]["to_status"] == "rejected"
        assert events[-1]["reason_code"] == code
        with site.engine.connect() as conn:
            stored = conn.execute(
                select(action_events.c.reason_code, action_events.c.detail).where(
                    action_events.c.action_id == action_id, action_events.c.to_status == "rejected"
                )
            ).one()
        assert stored.reason_code == code
        if text is not None:
            assert stored.detail == text  # stored intact, umlaut, dash and CJK included

    # the agent's result marks the human's text as untrusted data (S-08)
    action, _ = await _agent_reads(site, action_id)
    record = site.store().action(action_id)
    assert record is not None
    tools = ActionToolService(site.proposals, cast(ReadService, None))
    data = await tools.get(Caller("tok-all", ("read",), None), "p1", record.proposal_id)
    assert "actions[].reject_reason" in data["untrusted"]["fields"]

    # refused: an unknown code, ``other`` without text, a text over 500 characters; the action stays pending
    (pending,) = await proposed(site, PAUSE_C1)
    for code, text in (
        ("TOO_LARGE ", None),
        ("", None),
        ("other", None),
        ("other", "   "),
        ("not_now", "x" * 501),
    ):
        with pytest.raises(ApprovalError):
            site.approvals.reject(pending, session_id=SESSION, reason=text, reason_code=code)
        assert status(site, pending) == "pending_approval"
    site.approvals.reject(pending, session_id=SESSION, reason="y" * 500, reason_code="too_large")
    action, _ = await _agent_reads(site, pending)
    assert action["reject_reason"] == "y" * 500

    # an older rejection, made before the codes existed, reads null for the code
    (old,) = await proposed(site, PAUSE_C1)
    site.store().transition(old, "rejected", actor=f"panel:{SESSION}", now=site.clock(), detail="not now")
    action, events = await _agent_reads(site, old)
    assert (action["reject_reason_code"], action["reject_reason"]) == (None, "not now")
    assert events[-1]["reason_code"] is None
    # an action that is not rejected has neither
    (fresh,) = await proposed(site, PAUSE_C1)
    action, _ = await _agent_reads(site, fresh)
    assert (action["reject_reason_code"], action["reject_reason"]) == (None, None)


# --- the kept read-back (P24.28) -------------------------------------------------------------------------

READ_AT = "2026-10-31T09:00:00Z"
"""The fake platform's read time (``T0``)."""


def read_back(site: Site, action_id: str) -> tuple[str, dict[str, Any] | None]:
    """The last event of the action: its detail and the read-back it kept."""
    last = site.store().events([action_id])[-1]
    return str(last.detail), last.read_back


async def test_a_mismatch_keeps_each_field_s_live_value_and_the_detail_unchanged(site: Site) -> None:
    action_id, approval = await approved(site, DECREASE_S1)
    site.platform.fault = "drift"
    assert (await site.approvals.execute(approval)).status == "failed"
    detail, kept = read_back(site, action_id)
    assert detail == f"read-back at {READ_AT}: not applied (daily_budget)"
    assert kept == {
        "read_at": READ_AT,
        "fields": [{"field": "daily_budget", "expected": "30.00", "live": "42.00", "held": False}],
    }
    _, events = await _agent_reads(site, action_id)  # actions_get carries it (output schema validated)
    # P24.49: served with its check and the engine's per-field outcome; the stored read-back is unchanged
    assert events[-1]["read_back"] == {
        "read_at": READ_AT,
        "check": "read_back",
        "fields": [{**kept["fields"][0], "outcome": "not_applied"}],
    }
    assert [e["read_back"] for e in events[:-1]] == [None] * (len(events) - 1)


async def test_an_applied_change_keeps_every_field_held(site: Site) -> None:
    action_id, approval = await approved(site)
    assert (await site.approvals.execute(approval)).status == "applied"
    detail, kept = read_back(site, action_id)
    assert detail == f"read-back at {READ_AT} matches every changed field"
    assert kept == {
        "read_at": READ_AT,
        "fields": [{"field": "status", "expected": "PAUSED", "live": "PAUSED", "held": True}],
    }


async def test_a_partial_change_keeps_both_fields(site: Site) -> None:
    action_id, approval = await approved(site, TWO_FIELDS_S1)
    site.platform.fault = "partial"
    assert (await site.approvals.execute(approval)).status == "partially_applied"
    _, kept = read_back(site, action_id)
    assert kept is not None
    assert kept["fields"] == [
        {"field": "countries", "expected": "DE,FR", "live": "DE,FR", "held": True},
        {"field": "daily_budget", "expected": "41.00", "live": "40.00", "held": False},
    ]


async def test_a_moved_budget_resource_is_kept_as_not_held(
    site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(ALL_SPECS, ("meta_ads", "set_daily_budget"), BudgetOnResource())
    site.platform.entities["adset/s1"]["budget_resource"] = "budgets/9"
    rules = site.proposals.guardrails()
    rules.set_budget_ceiling(CONN, "adset/s1", "60", "USD", actor="test")
    rules.set_account_limit(CONN, "20", "USD", actor="test")
    action_id, approval = await approved(site, BUDGET_S1, reauthenticated=True)
    site.platform.fault = "move"
    assert (await site.approvals.execute(approval)).status == "partially_applied"
    detail, kept = read_back(site, action_id)
    assert detail.startswith(f"read-back at {READ_AT}: applied none; not applied budget_resource")
    assert kept == {
        "read_at": READ_AT,
        "fields": [
            {"field": "budget_resource", "expected": "budgets/9", "live": "budgets/7", "held": False},
            {"field": "daily_budget", "expected": "48.00", "live": "48.00", "held": True},
        ],
    }


async def test_reconciliation_keeps_the_read_back(site: Site) -> None:
    action_id, approval = await approved(site, DECREASE_S1)
    site.platform.fault = "timeout"
    assert (await site.approvals.execute(approval)).status == "unknown"
    assert read_back(site, action_id)[1] is None  # nothing was read back yet
    assert [o.status for o in await site.approvals.reconcile()] == ["reconciled_applied"]
    _, kept = read_back(site, action_id)
    assert kept == {
        "read_at": READ_AT,
        "fields": [{"field": "daily_budget", "expected": "30.00", "live": "30.00", "held": True}],
    }


async def test_a_manual_verification_keeps_the_read_back_open_or_applied(site: Site) -> None:
    action_id, approval = await approved(site)
    site.platform.fault = "manual"
    assert (await site.approvals.execute(approval)).status == "manual_required"
    assert read_back(site, action_id)[1] is None
    not_yet = await site.approvals.verify_manual(action_id, session_id=SESSION)
    assert not_yet.status == "manual_required"
    detail, kept = read_back(site, action_id)
    assert detail == f"not verified: read-back at {READ_AT} shows no change yet (status)"
    assert kept == {
        "read_at": READ_AT,
        "fields": [{"field": "status", "expected": "PAUSED", "live": "ACTIVE", "held": False}],
    }
    site.platform.entities["campaign/c1"]["status"] = "PAUSED"  # the user applied it in the platform UI
    assert (await site.approvals.verify_manual(action_id, session_id=SESSION)).status == "applied"
    _, kept = read_back(site, action_id)
    assert kept == {
        "read_at": READ_AT,
        "fields": [{"field": "status", "expected": "PAUSED", "live": "PAUSED", "held": True}],
    }


# --- field outcomes, the staleness read and the guardrail prefix (P24.49) --------------------------------


def _record(site: Site, action_id: str) -> Any:
    record = site.store().action(action_id)
    assert record is not None
    return record


async def test_the_moved_budget_reads_not_confirmed_and_its_note_is_unchanged(
    site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(ALL_SPECS, ("meta_ads", "set_daily_budget"), BudgetOnResource())
    site.platform.entities["adset/s1"]["budget_resource"] = "budgets/9"
    rules = site.proposals.guardrails()
    rules.set_budget_ceiling(CONN, "adset/s1", "60", "USD", actor="test")
    rules.set_account_limit(CONN, "20", "USD", actor="test")
    action_id, approval = await approved(site, BUDGET_S1, reauthenticated=True)
    site.platform.fault = "move"
    assert (await site.approvals.execute(approval)).status == "partially_applied"
    detail, kept = read_back(site, action_id)
    assert kept is not None
    assert field_outcomes(_record(site, action_id), kept) == {
        "budget_resource": "not_applied",
        "daily_budget": "not_confirmed",
    }
    assert detail == (
        f"read-back at {READ_AT}: applied none; not applied budget_resource; "
        "daily_budget read through the moved budget_resource, not confirmed"
    )


async def test_a_real_partial_reads_applied_and_not_applied_and_its_note_is_unchanged(site: Site) -> None:
    action_id, approval = await approved(site, TWO_FIELDS_S1)
    site.platform.fault = "partial"
    assert (await site.approvals.execute(approval)).status == "partially_applied"
    detail, kept = read_back(site, action_id)
    assert kept is not None
    assert field_outcomes(_record(site, action_id), kept) == {
        "countries": "applied",
        "daily_budget": "not_applied",
    }
    assert detail == f"read-back at {READ_AT}: applied countries; not applied daily_budget"


async def test_applied_and_failed_notes_are_unchanged(site: Site) -> None:
    applied, approval = await approved(site)
    assert (await site.approvals.execute(approval)).status == "applied"
    detail, kept = read_back(site, applied)
    assert detail == f"read-back at {READ_AT} matches every changed field"
    assert kept is not None
    assert field_outcomes(_record(site, applied), kept) == {"status": "applied"}
    failed, approval = await approved(site, DECREASE_S1)
    site.platform.fault = "ignore"
    assert (await site.approvals.execute(approval)).status == "failed"
    detail, kept = read_back(site, failed)
    assert detail == f"read-back at {READ_AT}: not applied (daily_budget)"
    assert kept is not None
    assert field_outcomes(_record(site, failed), kept) == {"daily_budget": "not_applied"}


async def test_a_platform_change_before_execute_keeps_a_staleness_read(site: Site) -> None:
    action_id, approval = await approved(site, DECREASE_S1)
    site.platform.entities["adset/s1"]["daily_budget"] = "50.00"  # changed on the platform meanwhile
    assert (await site.approvals.execute(approval)).status == "stale"
    assert site.platform.sent == []
    detail, kept = read_back(site, action_id)
    assert detail == "changed on the platform since the proposal: daily_budget; nothing was sent"
    assert kept == {
        "read_at": READ_AT,
        "check": "staleness",
        "fields": [{"field": "daily_budget", "expected": "40.00", "live": "50.00", "held": False}],
    }
    assert field_outcomes(_record(site, action_id), kept) == {"daily_budget": "not_applied"}
    _, events = await _agent_reads(site, action_id)
    assert events[-1]["read_back"]["check"] == "staleness"
    assert events[-1]["read_back"]["fields"][0]["live"] == "50.00"


async def test_a_staleness_read_keeps_every_proposed_field_it_read(site: Site) -> None:
    """P24.74: only the status changed on the platform; the budget MIA was to change was read and is
    still the value of proposal time, so the kept read carries it (held) instead of leaving it out."""
    action_id, approval = await approved(site, DECREASE_S1)
    site.platform.entities["adset/s1"]["status"] = "PAUSED"  # changed on the platform meanwhile
    assert (await site.approvals.execute(approval)).status == "stale"
    assert site.platform.sent == []
    detail, kept = read_back(site, action_id)
    assert detail == "changed on the platform since the proposal: status; nothing was sent"
    assert kept == {
        "read_at": READ_AT,
        "check": "staleness",
        "fields": [
            {"field": "daily_budget", "expected": "40.00", "live": "40.00", "held": True},
            {"field": "status", "expected": "ACTIVE", "live": "PAUSED", "held": False},
        ],
    }
    assert field_outcomes(_record(site, action_id), kept) == {
        "daily_budget": "unchanged",
        "status": "not_applied",
    }


async def test_a_guardrail_refusal_at_execute_starts_with_the_guardrail_prefix(site: Site) -> None:
    rules = site.proposals.guardrails()
    rules.set_budget_ceiling(CONN, "adset/s1", "60", "USD", actor="test")
    rules.set_account_limit(CONN, "20", "USD", actor="test")
    action_id, approval = await approved(site, BUDGET_S1, reauthenticated=True)
    rules.set_account_limit(CONN, "5", "USD", actor="test")  # lowered after the approval
    assert (await site.approvals.execute(approval)).status == "failed"
    detail, kept = read_back(site, action_id)
    assert GUARDRAIL_PREFIX == "guardrail: "
    assert detail.startswith(GUARDRAIL_PREFIX)
    assert detail.endswith("; nothing was sent")
    assert kept is None


# --- the master switch at approval (P24.50) ----------------------------------------------------------------


async def test_approve_while_the_master_switch_is_off_leaves_the_action_pending(site: Site) -> None:
    """P24.50: with ad account changes off nothing is approved; the change waits, and once the switch is
    on the same action approves and applies."""
    (action_id,) = await proposed(site, PAUSE_C1)
    site.proposals.guardrails().set_master_switch(False, actor="test")
    with pytest.raises(ApprovalError, match="ad account changes are off: nothing was approved"):
        site.approvals.approve(action_id, session_id=SESSION)
    assert status(site, action_id) == "pending_approval"
    with site.engine.connect() as conn:
        rows = conn.execute(
            select(action_approvals.c.approval_id).where(action_approvals.c.action_id == action_id)
        ).all()
    assert rows == []
    assert site.approvals.approval_of(action_id) is None
    assert site.platform.sent == []
    site.proposals.guardrails().set_master_switch(True, actor="test")
    approval_id = site.approvals.approve(action_id, session_id=SESSION)
    assert (await site.approvals.execute(approval_id)).status == "applied"
    assert len(site.platform.sent) == 1
