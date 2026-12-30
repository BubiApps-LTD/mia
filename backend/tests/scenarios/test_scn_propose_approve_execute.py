# SPDX-License-Identifier: AGPL-3.0-only

"""scn_propose_approve_execute (J-05), per platform with its fake API: Google Ads (P9.06), Meta (P9.07),
Apple Ads (P9.08), TikTok (P9.09).

P9.11 completes the journey: every platform with write specs has one here (checked below), and for each,
through the real proposal and approval services:

- every (action type, entity kind) the catalog allows on the platform goes propose → approve → execute →
  read-back ``applied``, and its inverse (undo, a new proposal) brings the live state back;
- a change on the platform after the proposal is ``stale`` and nothing is sent;
- a guardrail violation is refused at proposal time, and a guardrail tightened after the approval (master
  switch off) refuses the execution with nothing sent;
- partial success: a read-back where only some touched fields hold is ``partially_applied``, and a plan
  whose second action the platform refuses ends with one action applied and one failed;
- a lost response is ``unknown``, never sent again and settled by reconciliation;
- every applied action and its undo are in the action log's applied changes, the ``mia_action:<id>``
  evidence the warehouse publishes into ``hist.ad_entity_changes`` (P9.16).

Meta adds its fixed platform rules: the fifth budget change of an ad set within an hour is refused, and a
legacy Advantage+ campaign is ``manual_required`` with nothing sent, and once the user applied it in Ads
Manager through the direct link the read-back verifies it as ``applied`` (P9.10). Apple Ads adds keywords: an
added keyword or negative keyword is paused by its undo (the catalog has no keyword delete), and a bulk add
Apple refuses in part is ``partially_applied``. TikTok adds its CBO rule (the budget on the campaign under
CBO, else on the ad group; the other level is refused with nothing sent), every bid field and ``roas_bid``
within 0.01-10.
"""

import json
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import anyio
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, update

from mia.actions.approval import ApprovalService
from mia.actions.catalog import ACTION_TYPES, entity_kinds
from mia.actions.guardrails import GuardrailStore
from mia.actions.platforms import WRITE_SPECS
from mia.actions.proposals import ActionInput, ProposalError, ProposalService
from mia.actions.store import ProposalStore
from mia.app import create_app
from mia.connectors.apple_ads.fake import ADGROUP_IOS, ADGROUP_SKY, KEYWORD_WEATHER
from mia.connectors.apple_ads.fake import CAMPAIGN_IOS as APPLE_CAMPAIGN
from mia.connectors.meta_ads.fake import ADSET_ANDROID, ADSET_SKY, CAMPAIGN_ANDROID, CAMPAIGN_IOS
from mia.connectors.tiktok_ads.fake import AD_IOS as TIKTOK_AD
from mia.connectors.tiktok_ads.fake import ADGROUP_ANDROID as TIKTOK_CBO_ADGROUP
from mia.connectors.tiktok_ads.fake import ADGROUP_IOS as TIKTOK_ADGROUP
from mia.connectors.tiktok_ads.fake import ADGROUP_WEB as TIKTOK_WEB_ADGROUP
from mia.connectors.tiktok_ads.fake import CAMPAIGN_ANDROID as TIKTOK_ANDROID
from mia.connectors.tiktok_ads.fake import CAMPAIGN_IOS as TIKTOK_IOS
from mia.mcp.tokens import TokenStore
from mia.panel_api.security import CSRF_HEADER, totp_code
from mia.state.action_log import applied_changes
from mia.state.projects import ProjectStore
from mia.state.records import SqliteRecordStore
from mia.state.schema import action_approvals, action_events, proposal_actions
from mia.vault import MasterKey
from mia.vault.rotate import rotate_records
from tests._admin_setup import setup_code
from tests.scenarios._mcp_agent import HumanBrowser, McpAgent
from tests.unit import test_apple_ads_writes as apple
from tests.unit import test_meta_ads_writes as meta
from tests.unit import test_tiktok_ads_writes as tiktok
from tests.unit.test_action_proposals import CONN, LINK, Clock, enable_writes
from tests.unit.test_approval_service import ALL_SPECS, Platform
from tests.unit.test_google_ads_writes import PROJECT, PROPOSER, SOURCE, Site, campaign, google_ads_site
from tests.unit.test_panel_actions_api import KEY

EVERY_ACTION: list[ActionInput] = [
    ActionInput(SOURCE, "campaign/111", "set_status", {"status": "paused"}),
    ActionInput(SOURCE, "ad_group/5001", "set_status", {"status": "paused"}),
    ActionInput(SOURCE, "ad/7001", "set_status", {"status": "paused"}),
    ActionInput(SOURCE, "campaign/111", "set_daily_budget", {"amount": "60", "currency": "USD"}),
    ActionInput(SOURCE, "campaign/111", "set_bid_target", {"field": "target_cpa", "value": "2.75"}),
    ActionInput(SOURCE, "campaign/222", "set_bid_target", {"field": "target_roas", "value": "2.8"}),
    ActionInput(SOURCE, "campaign/222", "targeting_countries", {"add": ["GB"], "remove": ["US"]}),
]


@pytest.fixture
def site(tmp_path: Path) -> Iterator[Site]:
    with google_ads_site(tmp_path) as built:
        yield built


def assert_published(engine: Any, *planned: dict[str, Any]) -> None:
    """Each applied action is mia_action evidence: one change per field whose value it changed (P9.16)."""
    entities = {p["action_id"]: p["entity"] for p in planned}
    published: dict[str, set[str]] = {}
    for change in applied_changes(engine):
        published.setdefault(change.action_id, set()).add(change.field)
        assert f"{change.entity_type}/{change.entity_id}" == entities[change.action_id]
    for p in planned:
        changed = {d["field"] for d in p["diff"] if d.get("before") != d.get("after")}
        assert published.get(p["action_id"]) == changed, p["action_id"]


def status(site: Site, action_id: str) -> str:
    record = ProposalStore(site.engine).action(action_id)
    assert record is not None
    return record.status


def test_the_journey_covers_every_action_type_the_platform_writes() -> None:
    allowed = {(a, kind) for a in ACTION_TYPES for kind in entity_kinds(a, SOURCE)}
    covered = {(a.action_type, a.entity.split("/")[0]) for a in EVERY_ACTION}
    assert covered == allowed
    assert {a for a, _ in allowed} == {a for s, a in WRITE_SPECS if s == SOURCE}


@pytest.mark.parametrize("action", EVERY_ACTION, ids=lambda a: f"{a.action_type}-{a.entity}")
async def test_each_action_is_applied_read_back_and_undone(site: Site, action: ActionInput) -> None:
    before = (await site.connector().live_get(action.entity)).fields
    planned, outcome, detail = await site.run(action)
    assert outcome == "applied", detail
    assert status(site, planned["action_id"]) == "applied"
    assert len(site.api.mutations) == 1
    changed = (await site.connector().live_get(action.entity)).fields
    assert changed != before
    undo, outcome, detail = await site.run(site.undo(planned))
    assert outcome == "applied", detail
    assert status(site, undo["action_id"]) == "applied"
    after_undo = (await site.connector().live_get(action.entity)).fields
    touched = {d["field"] for d in planned["diff"]}
    assert {k: after_undo.get(k) for k in touched} == {k: before.get(k) for k in touched}
    assert_published(site.engine, planned, undo)


async def test_a_platform_change_after_the_proposal_is_stale_and_nothing_is_sent(site: Site) -> None:
    planned = await site.propose(EVERY_ACTION[0])
    approval = site.approvals.approve(planned["action_id"], session_id="sess", reauthenticated=True)
    campaign(site.api, "111")["campaign.status"] = "PAUSED"  # paused in the Google Ads UI meanwhile
    outcome = await site.approvals.execute(approval)
    assert outcome.status == "stale"
    assert site.api.mutations == []


async def test_guardrail_violations_send_nothing(site: Site) -> None:
    over = ActionInput(SOURCE, "campaign/111", "set_daily_budget", {"amount": "70", "currency": "USD"})
    with pytest.raises(ProposalError, match="30%"):
        await site.propose(over)
    planned = await site.propose(EVERY_ACTION[3])
    approval = site.approvals.approve(planned["action_id"], session_id="sess", reauthenticated=True)
    site.proposals.guardrails().set_master_switch(False, actor="test")  # switched off after the approval
    outcome = await site.approvals.execute(approval)
    assert outcome.status == "failed"
    assert "master switch" in (outcome.detail or "")
    assert site.api.mutations == []


async def test_an_unchanged_field_that_moves_after_the_send_keeps_the_action_from_applied(site: Site) -> None:
    # P11 review r1: the strategy type is kept in ``after`` unchanged; once it moved on the platform the
    # target value read back belongs to another strategy, so the read-back does not confirm the plan
    def strategy_changed_on_the_platform() -> None:
        campaign(site.api, "111")["campaign.bidding_strategy_type"] = "TARGET_ROAS"

    site.after_send.append(strategy_changed_on_the_platform)
    planned, outcome, detail = await site.run(EVERY_ACTION[4])
    assert outcome == "partially_applied", detail
    assert "not applied bidding_strategy_type" in (detail or "")
    assert status(site, planned["action_id"]) == "partially_applied"
    assert len(site.api.mutations) == 1


async def test_a_budget_read_back_on_another_budget_resource_is_not_applied(site: Site) -> None:
    # P11 review r1 (reverses P11.68): 50 -> 60 reads back ``daily_budget: 60`` but the campaign now uses
    # another budget resource; the 60 is that budget's, so the moved ``budget_resource`` decides against
    # ``applied`` and only the confirmed changed field is evidence.
    def campaign_moved_to_another_budget() -> None:
        campaign(site.api, "111")["campaign.campaign_budget"] = "customers/1234567890/campaignBudgets/8009"

    site.after_send.append(campaign_moved_to_another_budget)
    planned, outcome, detail = await site.run(EVERY_ACTION[3])
    assert outcome == "partially_applied", detail
    assert "not applied budget_resource" in (detail or "")
    assert status(site, planned["action_id"]) == "partially_applied"
    # P11 review r2: the 60 read through the other budget is not evidence of MIA's change
    assert [c for c in applied_changes(site.engine) if c.action_id == planned["action_id"]] == []


async def test_a_plan_with_a_refused_action_ends_partly_applied(site: Site) -> None:
    proposal = await site.proposals.propose(
        PROPOSER, PROJECT, [EVERY_ACTION[1], EVERY_ACTION[5]], "Pause the ad group and lift the tROAS."
    )
    first, second = (a["action_id"] for a in proposal["actions"])
    results: dict[str, Any] = {}
    for action_id in (first, second):
        approval = site.approvals.approve(action_id, session_id="sess", reauthenticated=True)
        if action_id == second:
            site.api.mutate_failure = (400, "INVALID_FIELD_VALUE")
        results[action_id] = (await site.approvals.execute(approval)).status
    assert results == {first: "applied", second: "failed"}
    assert (status(site, first), status(site, second)) == ("applied", "failed")
    assert campaign(site.api, "222")["campaign.target_roas.target_roas"] == 2.5


async def test_a_lost_response_is_unknown_never_resent_and_reconciled(site: Site) -> None:
    site.api.answer_after_apply = 503
    planned, outcome, _ = await site.run(EVERY_ACTION[0])
    assert outcome == "unknown"
    [settled] = await site.approvals.reconcile()
    assert (settled.action_id, settled.status) == (planned["action_id"], "reconciled_applied")
    assert len(site.api.mutations) == 1


async def test_a_reconciled_budget_read_on_another_budget_resource_is_not_applied(site: Site) -> None:
    # P11 review r1 regression: the 50 -> 60 request was never applied and its response was lost; before the
    # reconciliation the campaign moved to another budget resource that already holds 60. The 60 read back
    # belongs to that other budget, so the moved ``budget_resource`` keeps the action from ``applied``.
    site.api.mutate_failure = (503, "UNAVAILABLE")
    planned, outcome, _ = await site.run(EVERY_ACTION[3])
    assert outcome == "unknown"
    site.api.mutate_failure = None
    row = campaign(site.api, "111")
    assert row["campaign_budget.amount_micros"] == "50000000"
    row["campaign.campaign_budget"] = "customers/1234567890/campaignBudgets/8009"
    row["campaign_budget.amount_micros"] = "60000000"
    [settled] = await site.approvals.reconcile()
    assert (settled.action_id, settled.status) == (planned["action_id"], "reconciled_partially_applied")
    assert "not applied budget_resource" in (settled.detail or "")
    # P11 review r2: budget A stayed at 50, so neither the note nor the published log claims 50 -> 60
    assert "applied daily_budget" not in (settled.detail or "").replace("not applied", "")
    assert [c for c in applied_changes(site.engine) if c.action_id == planned["action_id"]] == []
    assert len(site.api.mutations) == 1


# --- Meta (P9.07) -------------------------------------------------------------------------------------------

META = meta.SOURCE
EVERY_META_ACTION: list[ActionInput] = [
    meta.act(f"campaign/{CAMPAIGN_ANDROID}", "set_status", status="paused"),
    meta.act(f"adset/{ADSET_ANDROID}", "set_status", status="paused"),
    meta.act(f"ad/{meta.AD_ANDROID}", "set_status", status="paused"),
    meta.act(f"campaign/{meta.CAMPAIGN_CBO}", "set_daily_budget", amount="90", currency="USD"),
    meta.act(f"adset/{ADSET_ANDROID}", "set_daily_budget", amount="30", currency="USD"),
    meta.act(f"adset/{ADSET_ANDROID}", "set_bid_target", field="bid_amount", value="1.7"),
    meta.act(f"adset/{ADSET_SKY}", "set_bid_target", field="roas_average_floor", value="1.6"),
    meta.act(f"adset/{ADSET_ANDROID}", "targeting_countries", add=["GB"], remove=["US"]),
]


@pytest.fixture
def meta_site(tmp_path: Path) -> Iterator[meta.Site]:
    with meta.meta_ads_site(tmp_path) as built:
        yield built


def meta_status(site: meta.Site, action_id: str) -> str:
    record = ProposalStore(site.engine).action(action_id)
    assert record is not None
    return record.status


def test_the_meta_journey_covers_every_action_type_meta_writes() -> None:
    allowed = {(a, kind) for a in ACTION_TYPES for kind in entity_kinds(a, META)}
    covered = {(a.action_type, a.entity.split("/")[0]) for a in EVERY_META_ACTION}
    assert covered == allowed
    assert {a for a, _ in allowed} == {a for s, a in WRITE_SPECS if s == META}


@pytest.mark.parametrize("action", EVERY_META_ACTION, ids=lambda a: f"{a.action_type}-{a.entity}")
async def test_each_meta_action_is_applied_read_back_and_undone(
    meta_site: meta.Site, action: ActionInput
) -> None:
    site = meta_site
    before = (await site.connector().live_get(action.entity)).fields
    planned, outcome, detail = await site.run(action)
    assert outcome == "applied", detail
    assert meta_status(site, planned["action_id"]) == "applied"
    assert len(site.api.updates) == 1
    changed = (await site.connector().live_get(action.entity)).fields
    assert changed != before
    undo, outcome, detail = await site.run(site.undo(planned))
    assert outcome == "applied", detail
    assert meta_status(site, undo["action_id"]) == "applied"
    after_undo = (await site.connector().live_get(action.entity)).fields
    touched = {d["field"] for d in planned["diff"]}
    assert {k: after_undo.get(k) for k in touched} == {k: before.get(k) for k in touched}
    assert_published(site.engine, planned, undo)


async def test_a_meta_change_after_the_proposal_is_stale_and_nothing_is_sent(meta_site: meta.Site) -> None:
    site = meta_site
    planned = await site.propose(EVERY_META_ACTION[0])
    approval = site.approvals.approve(planned["action_id"], session_id="sess", reauthenticated=True)
    site.obj(CAMPAIGN_ANDROID)["status"] = "PAUSED"  # paused in Ads Manager meanwhile
    outcome = await site.approvals.execute(approval)
    assert outcome.status == "stale"
    assert site.api.updates == []


async def test_meta_guardrail_violations_send_nothing(meta_site: meta.Site) -> None:
    site = meta_site
    over = meta.act(f"adset/{ADSET_ANDROID}", "set_daily_budget", amount="40", currency="USD")
    with pytest.raises(ProposalError, match="30%"):
        await site.propose(over)
    planned = await site.propose(EVERY_META_ACTION[4])
    approval = site.approvals.approve(planned["action_id"], session_id="sess", reauthenticated=True)
    site.proposals.guardrails().set_master_switch(False, actor="test")  # switched off after the approval
    outcome = await site.approvals.execute(approval)
    assert outcome.status == "failed"
    assert "master switch" in (outcome.detail or "")
    assert site.api.updates == []


async def test_the_fifth_budget_change_of_an_ad_set_within_an_hour_is_refused(meta_site: meta.Site) -> None:
    site = meta_site
    entity = f"adset/{ADSET_ANDROID}"
    for amount in ("30", "25.5", "30", "25.5"):
        _, outcome, detail = await site.run(
            meta.act(entity, "set_daily_budget", amount=amount, currency="USD")
        )
        assert outcome == "applied", detail
    with pytest.raises(ProposalError, match="4 budget changes per ad set per hour"):
        await site.propose(meta.act(entity, "set_daily_budget", amount="30", currency="USD"))
    assert len(site.api.updates) == 4


async def test_a_legacy_advantage_plus_campaign_is_manual_required_with_nothing_sent(
    meta_site: meta.Site,
) -> None:
    site = meta_site
    planned, outcome, _ = await site.run(meta.act(f"campaign/{CAMPAIGN_IOS}", "set_status", status="paused"))
    assert outcome == "manual_required"
    assert meta_status(site, planned["action_id"]) == "manual_required"
    assert site.api.updates == []
    # P9.10: the user applies it in Ads Manager through the direct link; MIA verifies by reading back.
    action_id = planned["action_id"]
    link = await site.approvals.manual_link(action_id)
    assert link is not None
    assert link.startswith("https://adsmanager.facebook.com/adsmanager/manage/campaigns?act=")
    assert f"selected_campaign_ids={CAMPAIGN_IOS}" in link
    not_yet = await site.approvals.verify_manual(action_id, session_id="sess")
    assert not_yet.status == "manual_required"
    site.obj(CAMPAIGN_IOS)["status"] = "PAUSED"  # changed by the user in Ads Manager
    verified = await site.approvals.verify_manual(action_id, session_id="sess")
    assert verified.status == "applied", verified.detail
    assert meta_status(site, action_id) == "applied"
    assert site.api.updates == []  # MIA never sent the change


async def test_a_meta_read_back_with_only_some_fields_is_partially_applied(meta_site: meta.Site) -> None:
    site = meta_site

    def currency_changed_on_the_platform() -> None:  # the minor units hold, the amount does not
        site.api.accounts[0].currency = "JPY"

    site.after_send.append(currency_changed_on_the_platform)
    _, outcome, detail = await site.run(EVERY_META_ACTION[4])
    assert outcome == "partially_applied", detail
    assert "not applied daily_budget" in (detail or "")
    assert len(site.api.updates) == 1


async def test_a_meta_plan_with_a_refused_action_ends_partly_applied(meta_site: meta.Site) -> None:
    site = meta_site
    proposal = await site.proposals.propose(
        PROPOSER, PROJECT, [EVERY_META_ACTION[2], EVERY_META_ACTION[6]], "Pause the ad and lift the floor."
    )
    first, second = (a["action_id"] for a in proposal["actions"])
    results: dict[str, Any] = {}
    for action_id in (first, second):
        approval = site.approvals.approve(action_id, session_id="sess", reauthenticated=True)
        if action_id == second:
            site.api.write_failure = (400, 100, None, "(#100) Invalid parameter")
        results[action_id] = (await site.approvals.execute(approval)).status
    assert results == {first: "applied", second: "failed"}
    assert site.obj(ADSET_SKY)["bid_constraints"] == {"roas_average_floor": 15000}


async def test_a_meta_lost_response_is_unknown_never_resent_and_reconciled(meta_site: meta.Site) -> None:
    site = meta_site
    site.api.answer_after_apply = 503
    planned, outcome, _ = await site.run(EVERY_META_ACTION[0])
    assert outcome == "unknown"
    [settled] = await site.approvals.reconcile()
    assert (settled.action_id, settled.status) == (planned["action_id"], "reconciled_applied")
    assert len(site.api.updates) == 1


# --- Apple Ads (P9.08) --------------------------------------------------------------------------------------

APPLE = apple.SOURCE
RADAR = [{"text": "radar", "match_type": "EXACT"}]
EVERY_APPLE_ACTION: list[ActionInput] = [
    apple.act(f"campaign/{APPLE_CAMPAIGN}", "set_status", status="paused"),
    apple.act(f"adgroup/{ADGROUP_IOS}", "set_status", status="paused"),
    apple.act(f"keyword/{KEYWORD_WEATHER}", "set_status", status="paused"),
    apple.act(f"campaign/{APPLE_CAMPAIGN}", "set_daily_budget", amount="60", currency="USD"),
    apple.act(f"adgroup/{ADGROUP_IOS}", "set_bid_target", field="bid", value="1.80"),
    apple.act(f"keyword/{KEYWORD_WEATHER}", "set_bid_target", field="bid", value="2.50"),
    apple.act(f"campaign/{APPLE_CAMPAIGN}", "targeting_countries", add=["GB"], remove=["TR"]),
    apple.act(f"adgroup/{ADGROUP_IOS}", "keywords_add", keywords=apple.NEW_KEYWORDS),
    apple.act(f"campaign/{APPLE_CAMPAIGN}", "negative_keywords_add", keywords=RADAR),
    apple.act(f"adgroup/{ADGROUP_IOS}", "negative_keywords_add", keywords=RADAR),
]
ADDS = ("keywords_add", "negative_keywords_add")


@pytest.fixture
def apple_site(tmp_path: Path) -> Iterator[apple.Site]:
    with apple.apple_ads_site(tmp_path) as built:
        yield built


def apple_status(site: apple.Site, action_id: str) -> str:
    record = ProposalStore(site.engine).action(action_id)
    assert record is not None
    return record.status


def test_the_apple_journey_covers_every_action_type_apple_ads_writes() -> None:
    allowed = {(a, kind) for a in ACTION_TYPES for kind in entity_kinds(a, APPLE)}
    covered = {(a.action_type, a.entity.split("/")[0]) for a in EVERY_APPLE_ACTION}
    assert covered == allowed
    assert {a for a, _ in allowed} == {a for s, a in WRITE_SPECS if s == APPLE}


@pytest.mark.parametrize("action", EVERY_APPLE_ACTION, ids=lambda a: f"{a.action_type}-{a.entity}")
async def test_each_apple_action_is_applied_read_back_and_undone(
    apple_site: apple.Site, action: ActionInput
) -> None:
    site = apple_site
    before = await site.fields(action.entity)
    planned, outcome, detail = await site.run(action)
    assert outcome == "applied", detail
    assert apple_status(site, planned["action_id"]) == "applied"
    assert len(site.api.writes) == 1
    assert await site.fields(action.entity) != before
    undo, outcome, detail = await site.run(site.undo(planned))
    assert outcome == "applied", detail
    assert apple_status(site, undo["action_id"]) == "applied"
    after_undo = await site.fields(action.entity)
    touched = {d["field"] for d in planned["diff"]}
    if action.action_type in ADDS:  # an added keyword is paused by its undo: no keyword delete in the catalog
        assert all(
            (v["status"] if isinstance(v, dict) else v) == "PAUSED" for v in (after_undo[k] for k in touched)
        )
    else:
        assert {k: after_undo.get(k) for k in touched} == {k: before.get(k) for k in touched}
    assert_published(site.engine, planned, undo)


async def test_an_apple_change_after_the_proposal_is_stale_and_nothing_is_sent(
    apple_site: apple.Site,
) -> None:
    site = apple_site
    planned = await site.propose(EVERY_APPLE_ACTION[1])
    approval = site.approvals.approve(planned["action_id"], session_id="sess", reauthenticated=True)
    site.obj("adgroups", ADGROUP_IOS)["status"] = "PAUSED"  # paused in Apple Ads meanwhile
    outcome = await site.approvals.execute(approval)
    assert outcome.status == "stale"
    assert site.api.writes == []


async def test_apple_guardrail_violations_send_nothing(apple_site: apple.Site) -> None:
    site = apple_site
    with pytest.raises(ProposalError, match="25%"):
        await site.propose(apple.act(f"adgroup/{ADGROUP_IOS}", "set_bid_target", field="bid", value="2.50"))
    planned = await site.propose(EVERY_APPLE_ACTION[3])
    approval = site.approvals.approve(planned["action_id"], session_id="sess", reauthenticated=True)
    site.proposals.guardrails().set_enabled(APPLE, "set_daily_budget", False, actor="test")
    outcome = await site.approvals.execute(approval)
    assert outcome.status == "failed"
    assert site.api.writes == []


async def test_an_apple_bulk_add_refused_in_part_is_partially_applied(apple_site: apple.Site) -> None:
    site = apple_site
    site.api.refuse_texts = frozenset({"rain alert"})
    _, outcome, detail = await site.run(EVERY_APPLE_ACTION[7])
    assert outcome == "partially_applied", detail
    assert len(site.api.writes) == 1


async def test_an_apple_plan_with_a_refused_action_ends_partly_applied(apple_site: apple.Site) -> None:
    site = apple_site
    proposal = await site.proposals.propose(
        PROPOSER, PROJECT, [EVERY_APPLE_ACTION[2], EVERY_APPLE_ACTION[4]], "Pause a keyword, raise the bid."
    )
    first, second = (a["action_id"] for a in proposal["actions"])
    results: dict[str, Any] = {}
    for action_id in (first, second):
        approval = site.approvals.approve(action_id, session_id="sess", reauthenticated=True)
        if action_id == second:
            site.api.write_failure = (400, "INVALID_ATTRIBUTE", "Invalid bid")
        results[action_id] = (await site.approvals.execute(approval)).status
    assert results == {first: "applied", second: "failed"}
    assert site.obj("keywords", KEYWORD_WEATHER)["status"] == "PAUSED"
    assert site.obj("adgroups", ADGROUP_IOS)["bidStrategy"]["bid"]["amount"] == "1.50"


async def test_an_apple_lost_response_is_unknown_never_resent_and_reconciled(apple_site: apple.Site) -> None:
    site = apple_site
    site.api.answer_after_apply = 503
    planned, outcome, _ = await site.run(EVERY_APPLE_ACTION[0])
    assert outcome == "unknown"
    [settled] = await site.approvals.reconcile()
    assert (settled.action_id, settled.status) == (planned["action_id"], "reconciled_applied")
    assert len(site.api.writes) == 1
    assert site.obj("adgroups", ADGROUP_SKY)["status"] == "PAUSED"


# --- TikTok (P9.09) -----------------------------------------------------------------------------------------

TIKTOK = tiktok.SOURCE
EVERY_TIKTOK_ACTION: list[ActionInput] = [
    tiktok.act(f"campaign/{TIKTOK_ANDROID}", "set_status", status="paused"),
    tiktok.act(f"adgroup/{TIKTOK_ADGROUP}", "set_status", status="paused"),
    tiktok.act(f"ad/{TIKTOK_AD}", "set_status", status="paused"),
    tiktok.act(f"campaign/{TIKTOK_ANDROID}", "set_daily_budget", amount="90", currency="USD"),
    tiktok.act(f"adgroup/{TIKTOK_ADGROUP}", "set_daily_budget", amount="50", currency="USD"),
    tiktok.act(f"adgroup/{TIKTOK_ADGROUP}", "set_bid_target", field="conversion_bid_price", value="2.6"),
    tiktok.act(f"adgroup/{tiktok.ADGROUP_DEEP}", "set_bid_target", field="deep_cpa_bid", value="10.5"),
    tiktok.act(f"adgroup/{TIKTOK_WEB_ADGROUP}", "set_bid_target", field="bid_price", value="0.9"),
    tiktok.act(f"adgroup/{TIKTOK_CBO_ADGROUP}", "set_bid_target", field="roas_bid", value="1.4"),
    tiktok.act(f"adgroup/{TIKTOK_ADGROUP}", "targeting_countries", add=["GB"], remove=["TR"]),
]


@pytest.fixture
def tiktok_site(tmp_path: Path) -> Iterator[tiktok.Site]:
    with tiktok.tiktok_ads_site(tmp_path) as built:
        yield built


def tiktok_status(site: tiktok.Site, action_id: str) -> str:
    record = ProposalStore(site.engine).action(action_id)
    assert record is not None
    return record.status


def test_the_tiktok_journey_covers_every_action_type_tiktok_writes() -> None:
    allowed = {(a, kind) for a in ACTION_TYPES for kind in entity_kinds(a, TIKTOK)}
    covered = {(a.action_type, a.entity.split("/")[0]) for a in EVERY_TIKTOK_ACTION}
    assert covered == allowed
    assert {a for a, _ in allowed} == {a for s, a in WRITE_SPECS if s == TIKTOK}
    fields = {a.params["field"] for a in EVERY_TIKTOK_ACTION if a.action_type == "set_bid_target"}
    assert fields == {"bid_price", "conversion_bid_price", "deep_cpa_bid", "roas_bid"}


@pytest.mark.parametrize("action", EVERY_TIKTOK_ACTION, ids=lambda a: f"{a.action_type}-{a.entity}")
async def test_each_tiktok_action_is_applied_read_back_and_undone(
    tiktok_site: tiktok.Site, action: ActionInput
) -> None:
    site = tiktok_site
    before = (await site.connector().live_get(action.entity)).fields
    planned, outcome, detail = await site.run(action)
    assert outcome == "applied", detail
    assert tiktok_status(site, planned["action_id"]) == "applied"
    assert len(site.api.updates) == 1
    assert (await site.connector().live_get(action.entity)).fields != before
    undo, outcome, detail = await site.run(site.undo(planned))
    assert outcome == "applied", detail
    assert tiktok_status(site, undo["action_id"]) == "applied"
    after_undo = (await site.connector().live_get(action.entity)).fields
    touched = {d["field"] for d in planned["diff"]}
    assert {k: after_undo.get(k) for k in touched} == {k: before.get(k) for k in touched}
    assert_published(site.engine, planned, undo)


async def test_a_tiktok_change_after_the_proposal_is_stale_and_nothing_is_sent(
    tiktok_site: tiktok.Site,
) -> None:
    site = tiktok_site
    planned = await site.propose(EVERY_TIKTOK_ACTION[0])
    approval = site.approvals.approve(planned["action_id"], session_id="sess", reauthenticated=True)
    site.obj("campaign", TIKTOK_ANDROID)["operation_status"] = "DISABLE"  # paused in Ads Manager meanwhile
    outcome = await site.approvals.execute(approval)
    assert outcome.status == "stale"
    assert site.api.updates == []


async def test_tiktok_guardrail_violations_send_nothing(tiktok_site: tiktok.Site) -> None:
    site = tiktok_site
    over = tiktok.act(f"adgroup/{TIKTOK_ADGROUP}", "set_daily_budget", amount="60", currency="USD")
    with pytest.raises(ProposalError, match="30%"):
        await site.propose(over)
    planned = await site.propose(EVERY_TIKTOK_ACTION[4])
    approval = site.approvals.approve(planned["action_id"], session_id="sess", reauthenticated=True)
    site.proposals.guardrails().set_master_switch(False, actor="test")  # switched off after the approval
    outcome = await site.approvals.execute(approval)
    assert outcome.status == "failed"
    assert "master switch" in (outcome.detail or "")
    assert site.api.updates == []


async def test_the_tiktok_cbo_rule_refuses_the_other_level_with_nothing_sent(
    tiktok_site: tiktok.Site,
) -> None:
    site = tiktok_site
    with pytest.raises(ProposalError, match="CBO"):
        await site.propose(
            tiktok.act(f"adgroup/{TIKTOK_CBO_ADGROUP}", "set_daily_budget", amount="30", currency="USD")
        )
    with pytest.raises(ProposalError, match="CBO"):
        await site.propose(
            tiktok.act(f"campaign/{TIKTOK_IOS}", "set_daily_budget", amount="30", currency="USD")
        )
    with pytest.raises(ProposalError, match=r"0\.01 and 10"):
        await site.propose(
            tiktok.act(f"adgroup/{TIKTOK_CBO_ADGROUP}", "set_bid_target", field="roas_bid", value="12")
        )
    assert site.api.updates == []


async def test_a_tiktok_read_back_with_only_some_fields_is_partially_applied(
    tiktok_site: tiktok.Site,
) -> None:
    site = tiktok_site

    def region_withdrawn_on_the_platform() -> None:  # the location id holds, the country no longer maps
        site.api.regions = [r for r in site.api.regions if r["region_code"] != "GB"]

    site.after_send.append(region_withdrawn_on_the_platform)
    _, outcome, detail = await site.run(EVERY_TIKTOK_ACTION[9])
    assert outcome == "partially_applied", detail
    assert "not applied countries" in (detail or "")
    assert len(site.api.updates) == 1


async def test_a_tiktok_plan_with_a_refused_action_ends_partly_applied(tiktok_site: tiktok.Site) -> None:
    site = tiktok_site
    proposal = await site.proposals.propose(
        PROPOSER,
        PROJECT,
        [EVERY_TIKTOK_ACTION[2], EVERY_TIKTOK_ACTION[8]],
        "Pause the ad, raise the ROAS bid.",
    )
    first, second = (a["action_id"] for a in proposal["actions"])
    results: dict[str, Any] = {}
    for action_id in (first, second):
        approval = site.approvals.approve(action_id, session_id="sess", reauthenticated=True)
        if action_id == second:
            site.api.write_failure = (40002, "roas_bid is invalid.")
        results[action_id] = (await site.approvals.execute(approval)).status
    assert results == {first: "applied", second: "failed"}
    assert site.obj("ad", TIKTOK_AD)["operation_status"] == "DISABLE"
    assert site.obj("adgroup", TIKTOK_CBO_ADGROUP)["roas_bid"] == 1.2


async def test_a_tiktok_lost_response_is_unknown_never_resent_and_reconciled(
    tiktok_site: tiktok.Site,
) -> None:
    site = tiktok_site
    site.api.answer_after_apply = 503
    planned, outcome, _ = await site.run(EVERY_TIKTOK_ACTION[0])
    assert outcome == "unknown"
    [settled] = await site.approvals.reconcile()
    assert (settled.action_id, settled.status) == (planned["action_id"], "reconciled_applied")
    assert len(site.api.updates) == 1


# --- every platform (P9.11) ---------------------------------------------------------------------------------

JOURNEYS: dict[str, list[ActionInput]] = {
    SOURCE: EVERY_ACTION,
    META: EVERY_META_ACTION,
    APPLE: EVERY_APPLE_ACTION,
    TIKTOK: EVERY_TIKTOK_ACTION,
}


def test_every_platform_that_writes_has_a_complete_journey() -> None:
    assert set(JOURNEYS) == {s for s, _ in WRITE_SPECS}
    for source, actions in JOURNEYS.items():
        assert {a.source for a in actions} == {source}
        covered = {(a.action_type, a.entity.split("/")[0]) for a in actions}
        assert covered == {(a, kind) for a in ACTION_TYPES for kind in entity_kinds(a, source)}, source


# --- the per-action review link (P17.27, ADR-0044, M31 option 1) --------------------------------------------

REVIEW_ORIGIN = "http://127.0.0.1:8790"
REVIEW_PASSWORD = "a panel password for the review scenario"  # noqa: S105 - a test password


@dataclass
class ReviewSite:
    client: TestClient
    engine: Engine
    platform: Platform
    token: str
    app_key: Callable[[], bytes]
    """The approval key the app reads from its vault (the fixture's service signs with a fixed one)."""


@pytest.fixture
def review_site() -> Iterator[ReviewSite]:
    """The real app on the default loopback origin with the fake Meta account of the panel Actions tests: an
    agent token that may read and propose, writes on for pausing a campaign and changing a budget."""
    app = create_app()
    with TestClient(app, base_url=REVIEW_ORIGIN) as client:
        setup = client.post("/api/auth/setup", json={"password": REVIEW_PASSWORD, "code": setup_code(client)})
        assert setup.status_code == 201
        client.cookies.clear()  # the human signs in on the page, in their own browser
        engine: Engine = app.state.state_engine
        projects = ProjectStore(engine)
        projects.create_project("Alpha", project_id="p1")
        projects.add_connection(CONN, source="meta_ads", level="account", display_name="Shared Meta")
        projects.bind("p1", CONN, "campaign", "c1")
        enable_writes(engine)
        clock = Clock()
        clock.now = datetime.now(UTC)
        platform = Platform(engine=engine)

        def assignment(source: str, campaign: str) -> str | None:
            return LINK.get((source, campaign))

        app.state.proposals = ProposalService(
            lambda: engine, platform.live_read, assignment, specs=ALL_SPECS, clock=clock
        )
        app_key = app.state.approvals._key
        app.state.approvals = ApprovalService(
            lambda: engine, platform.live_read, assignment, platform.dispatch, lambda: KEY, specs=ALL_SPECS
        )
        rules = GuardrailStore(engine)
        rules.set_master_switch(True, actor="test")
        rules.set_enabled("meta_ads", "set_status", True, actor="test")
        rules.set_enabled("meta_ads", "set_daily_budget", True, actor="test")
        token = TokenStore(engine).create("agent", scopes=("read", "propose")).token
        yield ReviewSite(client, engine, platform, token, app_key)


def _approval_rows(engine: Engine) -> int:
    with engine.connect() as conn:
        return len(conn.execute(select(action_approvals)).all())


def _propose(agent: McpAgent, *actions: dict[str, Any]) -> list[str]:
    made = agent.call(
        "actions_propose", {"project": "p1", "actions": list(actions), "rationale": "Pause c1."}
    )
    assert not made.get("isError"), made
    return [a["action_id"] for a in made["structuredContent"]["actions"]]


def _ask(agent: McpAgent, action_id: str) -> tuple[dict[str, Any], str, str]:
    """The first round of ``actions_review_link``: the result, the request key and the page URL."""
    first = agent._post("actions_review_link", {"project": "p1", "action_id": action_id}, None, None)
    assert first.get("resultType") == "input_required", first
    [(key, request)] = first["inputRequests"].items()
    assert request["params"]["mode"] == "url"
    return first, key, str(request["params"]["url"])


def _outcome(agent: McpAgent, action_id: str, first: dict[str, Any], key: str) -> dict[str, Any]:
    """The retry with the first round's ``requestState``: the outcome only."""
    again = agent._post(
        "actions_review_link",
        {"project": "p1", "action_id": action_id},
        first["requestState"],
        {key: {"action": "accept"}},
    )
    assert not again.get("isError"), again
    return dict(again["structuredContent"])


def test_review_link_approves_once_after_reauthentication(review_site: ReviewSite) -> None:
    site = review_site
    agent = McpAgent(site.client, site.token)
    browser = HumanBrowser(site.client, {}, password=REVIEW_PASSWORD)
    pause = {"source": "meta_ads", "entity": "campaign/c1", "action_type": "set_status",
             "params": {"status": "paused"}}  # fmt: skip

    # the agent proposes and opens the review link: one URL request to MIA's own page on the loopback origin
    [action_id] = _propose(agent, pause)
    first, key, url = _ask(agent, action_id)
    assert key == "review"
    assert url.startswith(f"{REVIEW_ORIGIN}/review/")
    assert action_id not in url  # the link carries only its random ID

    # the page signs the human in first and shows the one action as the panel's review does
    _, form = browser.page(url)
    assert form.status_code == 200, form.text
    shown = form.json()
    assert shown["action"]["action_id"] == action_id
    assert shown["action"]["diff"] == [{"field": "status", "before": "ACTIVE", "after": "PAUSED"}]
    assert shown["rationale"] == "Pause c1."
    assert set(shown["untrusted"]) >= {"rationale", "evidence"}
    assert shown["reauthentication_required"] is True  # always, not only for high-risk actions
    # P24.07 (J-15): the page names who asked and carries the trail's start: when and which tables were read
    assert shown["requester"] == "agent"
    assert shown["proposed_by"] == "agent"
    assert shown["created_at"].endswith("Z")
    assert isinstance(shown["read_tables"], list)

    # without re-authentication (or with a wrong password) nothing is approved or sent
    for body in ({"decision": "approve"}, {"decision": "approve", "password": "not the password"}):
        refused = browser.submit(url, body)
        assert refused.status_code == 403, refused.text
    assert site.platform.sent == []
    assert _approval_rows(site.engine) == 0
    assert _outcome(agent, action_id, first, key)["outcome"] == "pending"

    # with the password the action is approved and applied: the fake platform gets exactly one write
    done = browser.submit(url, {"decision": "approve", "password": REVIEW_PASSWORD})
    assert done.status_code == 200, done.text
    assert done.json()["outcome"] == "approved_and_applied"
    assert len(site.platform.sent) == 1
    assert site.platform.entities["campaign/c1"]["status"] == "PAUSED"
    assert _approval_rows(site.engine) == 1
    told = _outcome(agent, action_id, first, key)
    assert told["outcome"] == "approved_and_applied"
    assert told["action_id"] == action_id

    # a second use of the link is refused and sends nothing
    again = browser.submit(url, {"decision": "approve", "password": REVIEW_PASSWORD})
    assert again.status_code == 404, again.text
    assert len(site.platform.sent) == 1

    # an action whose payload changed after its link was made is refused on the page
    [budget] = _propose(
        agent,
        {
            "source": "meta_ads",
            "entity": "adset/s1",
            "action_type": "set_daily_budget",
            "params": {"amount": "30.00"},
        },
    )
    changed_first, changed_key, changed_url = _ask(agent, budget)
    with site.engine.begin() as conn:  # the stored payload is fixed by a trigger; past it (a tampered file)
        conn.exec_driver_sql("DROP TRIGGER tr_proposal_actions_payload_fixed")
        conn.execute(
            update(proposal_actions)
            .where(proposal_actions.c.action_id == budget)
            .values(params='{"amount": "3000.00"}')
        )
    _, form = browser.page(changed_url)
    assert form.status_code == 409, form.text
    changed = browser.submit(changed_url, {"decision": "approve", "password": REVIEW_PASSWORD})
    assert changed.status_code == 409, changed.text
    assert len(site.platform.sent) == 1
    assert _approval_rows(site.engine) == 1
    assert _outcome(agent, budget, changed_first, changed_key)["outcome"] == "pending"

    # the human may reject from a link too; the agent learns only that
    [other] = _propose(agent, pause | {"params": {"status": "active"}})
    reject_first, reject_key, reject_url = _ask(agent, other)
    # P24 review r1 (P24-R0-5): a rejection from the link names its code like the panel's, and the agent
    # reads code and note back; one without a code is refused and leaves the link unused
    bare = browser.submit(reject_url, {"decision": "reject"})
    assert bare.status_code == 422, bare.text
    # P24 review r2 (P24-R1-3): a credential pasted into the note is refused before the link is used, so it
    # never reaches actions_get; the same link then rejects with a clean note
    pasted = "mia_" + "Xk7Pq2Rw9Lm4Tz8Vb3Nc6Hd1Gf5Js0Ya" * 2
    leaked = browser.submit(
        reject_url, {"decision": "reject", "reason_code": "wrong_target", "reason": f"oops {pasted}"}
    )
    assert leaked.status_code == 422, leaked.text
    assert pasted not in leaked.text
    with site.engine.connect() as conn:
        trail = conn.execute(select(action_events.c.detail).where(action_events.c.action_id == other)).all()
    assert all(pasted not in (row.detail or "") for row in trail)
    # P24.13: the panel password matches no credential shape; it is found against its hash and refused too
    typed = browser.submit(
        reject_url,
        {"decision": "reject", "reason_code": "wrong_target", "reason": f"pw: {REVIEW_PASSWORD}, sorry"},
    )
    assert typed.status_code == 422, typed.text
    assert REVIEW_PASSWORD not in typed.text
    with site.engine.connect() as conn:
        trail = conn.execute(select(action_events.c.detail).where(action_events.c.action_id == other)).all()
    assert all(REVIEW_PASSWORD not in (row.detail or "") for row in trail)
    rejected = browser.submit(
        reject_url, {"decision": "reject", "reason_code": "wrong_target", "reason": "Kampagne 東京 stays"}
    )
    assert rejected.status_code == 200, rejected.text
    assert _outcome(agent, other, reject_first, reject_key)["outcome"] == "rejected"
    with site.engine.connect() as conn:
        stored = conn.execute(
            select(action_events.c.reason_code, action_events.c.detail).where(
                action_events.c.action_id == other, action_events.c.to_status == "rejected"
            )
        ).one()
    assert (stored.reason_code, stored.detail) == ("wrong_target", "Kampagne 東京 stays")
    assert len(site.platform.sent) == 1

    # the MCP outputs never carry an approval ID or anything execute accepts
    with site.engine.connect() as conn:
        approval_ids = [r.approval_id for r in conn.execute(select(action_approvals.c.approval_id)).all()]
    dumped = json.dumps(agent.rounds)
    assert approval_ids
    assert not [a for a in approval_ids if a in dumped]
    assert "apr_" not in dumped
    assert "approval_id" not in dumped


def test_review_link_with_two_factor_on_needs_the_password_and_the_code(review_site: ReviewSite) -> None:
    """P24.51 (ADR-0044 decision (d)): with two-factor sign-in on, a review approval with one factor is
    refused, nothing is sent and the link stays usable; the password and a current code approve and apply."""
    site = review_site
    agent = McpAgent(site.client, site.token)
    browser = HumanBrowser(site.client, {}, password=REVIEW_PASSWORD)
    pause = {"source": "meta_ads", "entity": "campaign/c1", "action_type": "set_status",
             "params": {"status": "paused"}}  # fmt: skip
    [action_id] = _propose(agent, pause)
    first, key, url = _ask(agent, action_id)
    browser.page(url)  # signs in
    http = browser._http
    csrf = {CSRF_HEADER: browser._csrf()}
    secret = http.post("/api/auth/totp/setup", json={"password": REVIEW_PASSWORD}, headers=csrf).json()[
        "secret"
    ]
    step = int(datetime.now(UTC).timestamp()) // 30
    enabled = http.post("/api/auth/totp/enable", json={"code": totp_code(secret, step)}, headers=csrf)
    assert enabled.status_code == 204, enabled.text

    for body in (
        {"decision": "approve", "password": REVIEW_PASSWORD},
        {"decision": "approve", "totp_code": totp_code(secret, step + 1)},
    ):
        refused = browser.submit(url, body)
        assert refused.status_code == 403, refused.text
        assert "password and your authenticator code" in refused.json()["detail"]
    assert site.platform.sent == []
    assert _approval_rows(site.engine) == 0
    _, form = browser.page(url)
    assert form.status_code == 200, form.text  # the link stays usable
    assert _outcome(agent, action_id, first, key)["outcome"] == "pending"

    done = browser.submit(
        url, {"decision": "approve", "password": REVIEW_PASSWORD, "totp_code": totp_code(secret, step + 1)}
    )
    assert done.status_code == 200, done.text
    assert done.json()["outcome"] == "approved_and_applied"
    assert len(site.platform.sent) == 1


def test_after_a_key_rotation_an_approval_answers_503_and_keeps_the_review_link(
    review_site: ReviewSite, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P24.98: between ``mia rotate-key`` and the restart MIA cannot open its approval key. The review page
    and the Approvals page both say to restart; nothing is approved or sent and the link is not spent."""
    site = review_site
    monkeypatch.setattr(site.client._transport, "raise_server_exceptions", False)  # a 500, as in production
    app = cast(Any, site.client.app)
    app.state.approvals._key = site.app_key
    assert len(site.app_key()) == 32  # made and sealed under the first master key
    agent = McpAgent(site.client, site.token)
    browser = HumanBrowser(site.client, {}, password=REVIEW_PASSWORD)
    pause = {"source": "meta_ads", "entity": "campaign/c1", "action_type": "set_status",
             "params": {"status": "paused"}}  # fmt: skip
    [action_id] = _propose(agent, pause)
    first, key, url = _ask(agent, action_id)
    browser.page(url)  # signs in
    auth = app.state.panel_auth
    auth._vault.put(f"connection_write.{CONN}", "fake")  # the fixture seals it under a key of its own
    old = auth._vault._master
    rotate_records(SqliteRecordStore(site.engine), old, MasterKey.generate())

    approve = {"decision": "approve", "password": REVIEW_PASSWORD}
    refused = browser.submit(url, approve)
    assert refused.status_code == 503, refused.text
    assert "Restart MIA with the new master key" in refused.json()["detail"]
    panel = browser._http.post(
        f"/api/actions/{action_id}/approve",
        json={"password": REVIEW_PASSWORD},
        headers={CSRF_HEADER: browser._csrf()},
    )
    assert panel.status_code == 503, panel.text
    for text in (refused.text, panel.text):
        assert old.key_id not in text
        assert "writes.approval_key" not in text
    assert site.platform.sent == []
    assert _approval_rows(site.engine) == 0
    _, form = browser.page(url)
    assert form.status_code == 200, form.text
    assert _outcome(agent, action_id, first, key)["outcome"] == "pending"

    app.state.approvals._key = lambda: KEY  # the restart: the key opens again
    done = browser.submit(url, approve)
    assert done.status_code == 200, done.text
    assert done.json()["outcome"] == "approved_and_applied"


def test_review_link_reports_applied_once_a_lost_response_is_reconciled(review_site: ReviewSite) -> None:
    """P17 review r1: the platform applies the approved write but its response is lost, so the action is
    ``unknown`` when the page answers. Once a live read reconciles it as applied, the agent's retry reports
    ``approved_and_applied``, not the ``failed`` the link recorded while the outcome was still unknown."""
    site = review_site
    agent = McpAgent(site.client, site.token)
    browser = HumanBrowser(site.client, {}, password=REVIEW_PASSWORD)
    pause = {"source": "meta_ads", "entity": "campaign/c1", "action_type": "set_status",
             "params": {"status": "paused"}}  # fmt: skip
    [action_id] = _propose(agent, pause)
    first, key, url = _ask(agent, action_id)
    browser.page(url)
    site.platform.fault = "timeout"  # applied on the platform, the response never arrives
    done = browser.submit(url, {"decision": "approve", "password": REVIEW_PASSWORD})
    assert done.status_code == 200, done.text
    assert done.json()["status"] == "unknown"
    assert site.platform.entities["campaign/c1"]["status"] == "PAUSED"
    assert _outcome(agent, action_id, first, key)["outcome"] != "approved_and_applied"

    approvals: ApprovalService = site.client.app.state.approvals  # type: ignore[attr-defined]
    [settled] = anyio.run(approvals.reconcile)
    assert (settled.action_id, settled.status) == (action_id, "reconciled_applied")
    told = _outcome(agent, action_id, first, key)
    assert told["outcome"] == "approved_and_applied", told
    assert told["reason"] is None
    assert len(site.platform.sent) == 1
