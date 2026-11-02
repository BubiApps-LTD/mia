# SPDX-License-Identifier: AGPL-3.0-only

"""P9.07 acceptance: Meta writes through the real proposal and approval services (fake Graph API only).

- every Meta action type: status of a campaign, an ad set and an ad; the daily budget at the level that
  holds it (Advantage campaign budget on the campaign, else the ad set); ``bid_amount`` and the
  ``roas_average_floor`` within the ad set's bid strategy; the ad set's countries written as the entire
  targeting object with only the countries changed. Each goes propose → approve → one ``POST /<id>`` →
  read-back ``applied``, and its inverse (undo) brings the live state back;
- at most 4 budget changes per ad set per hour (pending, in flight and applied in the last hour count), and
  Meta's own refusal of a fifth (613/1487632) is ``failed``;
- legacy Advantage+ campaigns (API updates closed in v26.0) are ``manual_required`` without a request, and a
  refusal by Meta naming Advantage+ is ``manual_required`` too;
- Meta's answers: a validation or permission error is ``failed`` with nothing applied, a transient error or a
  lost response is ``unknown`` (reconciled by a live read, never resent); a change on the platform after the
  proposal is ``stale`` with no request.
"""

import json
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine

from mia.actions.approval import ApprovalService
from mia.actions.catalog import entity_kinds
from mia.actions.dispatch import DispatchRequest
from mia.actions.platforms import WRITE_SPECS
from mia.actions.proposals import ActionInput, ProposalError, ProposalService, Proposer
from mia.connectors.base.live import LiveEntity
from mia.connectors.meta_ads.connector import MetaAdsConnector
from mia.connectors.meta_ads.fake import (
    AD_IOS,
    ADSET_ANDROID,
    ADSET_IOS,
    ADSET_SKY,
    CAMPAIGN_ANDROID,
    CAMPAIGN_IOS,
    CAMPAIGN_SKY,
    DOCS_ACCOUNT,
    FakeMetaApi,
    docs_credential,
    docs_sample,
)
from mia.connectors.meta_ads.writes import BID_WARNING, LOCKED_WARNING, SPECS
from mia.state import open_state, state_path
from mia.state.projects import ProjectStore
from tests.unit.test_action_proposals import enable_writes

CONN = "conn-meta"
PROJECT = "p1"
SOURCE = "meta_ads"
PROPOSER = Proposer("tok-all", None)
KEY = b"k" * 32
ACTIONS = ("set_status", "set_daily_budget", "set_bid_target", "targeting_countries")
CAMPAIGN_CBO = "120210000000000444"
"""A campaign with Advantage campaign budget (the budget is on the campaign), not a legacy Advantage+ one."""
ADSET_CBO = "120210000000004444"
AD_ANDROID = "120210000000022222"
T0 = datetime(2026, 10, 31, 9, 0, tzinfo=UTC)


class Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> datetime:
        return self.now


@dataclass
class Site:
    engine: Engine
    api: FakeMetaApi
    proposals: ProposalService
    approvals: ApprovalService
    clock: Clock
    after_send: list[Callable[[], None]] = field(default_factory=list)
    """Hooks run right after an update request was sent (a platform-side change before the read-back)."""

    def connector(self) -> MetaAdsConnector:
        return MetaAdsConnector(docs_credential(), transport=self.api)

    def obj(self, object_id: str) -> dict[str, Any]:
        found = self.api.find(object_id)
        assert found is not None
        return found[2]

    async def propose(self, action: ActionInput) -> dict[str, Any]:
        proposal = await self.proposals.propose(PROPOSER, PROJECT, [action], "Test the Meta write.")
        result: dict[str, Any] = proposal["actions"][0]
        return result

    async def run(
        self, action: ActionInput, *, reauth: bool = True
    ) -> tuple[dict[str, Any], str, str | None]:
        planned = await self.propose(action)
        approval = self.approvals.approve(planned["action_id"], session_id="sess", reauthenticated=reauth)
        outcome = await self.approvals.execute(approval)
        return planned, outcome.status, outcome.detail

    def undo(self, planned: dict[str, Any]) -> ActionInput:
        inverse = planned["inverse"]
        return ActionInput(SOURCE, planned["entity"], inverse["action_type"], inverse["params"])


@contextmanager
def meta_ads_site(tmp_path: Path) -> Iterator[Site]:
    """Project ``p1`` bound to the fake account's campaigns, writes enabled and allowed."""
    sample = docs_sample()
    sample.campaigns.append(
        {"id": CAMPAIGN_CBO, "name": "MW Android CBO", "objective": "OUTCOME_APP_PROMOTION",
         "account_id": DOCS_ACCOUNT, "status": "ACTIVE", "effective_status": "ACTIVE",
         "bid_strategy": "LOWEST_COST_WITHOUT_CAP", "daily_budget": "8000",
         "smart_promotion_type": "GUIDED_CREATION",
         "advantage_state_info": {"advantage_state": "DISABLED"}}
    )  # fmt: skip
    sample.adsets.append(
        {"id": ADSET_CBO, "name": "MW Android CBO DE", "account_id": DOCS_ACCOUNT,
         "campaign_id": CAMPAIGN_CBO, "status": "ACTIVE", "effective_status": "ACTIVE",
         "bid_strategy": "LOWEST_COST_WITHOUT_CAP", "optimization_goal": "APP_INSTALLS",
         "targeting": {"geo_locations": {"countries": ["DE"]},
                       "excluded_geo_locations": {"countries": ["AT"]}}}
    )  # fmt: skip
    sample.ads.append(
        {"id": AD_ANDROID, "name": "MW Android video", "account_id": DOCS_ACCOUNT,
         "campaign_id": CAMPAIGN_ANDROID, "adset_id": ADSET_ANDROID, "status": "ACTIVE",
         "effective_status": "ACTIVE"}
    )  # fmt: skip
    api = FakeMetaApi(accounts=[sample])
    clock = Clock()
    engine = open_state(state_path(tmp_path))
    projects = ProjectStore(engine)
    projects.create_project("Alpha", project_id=PROJECT)
    projects.add_connection(CONN, source=SOURCE, level="account", display_name="Meta Ads")
    for campaign_id in (CAMPAIGN_IOS, CAMPAIGN_ANDROID, CAMPAIGN_SKY, CAMPAIGN_CBO):
        projects.bind(PROJECT, CONN, "campaign", campaign_id)
    enable_writes(engine, CONN)

    async def live_read(connection_id: str, source: str, entity: str) -> LiveEntity:
        assert (connection_id, source) == (CONN, SOURCE)
        result: LiveEntity = await MetaAdsConnector(docs_credential(), transport=api).live_get(entity)
        return result

    after_send: list[Callable[[], None]] = []

    async def dispatch(request: DispatchRequest) -> None:
        await MetaAdsConnector(docs_credential(), transport=api).apply_write(request)
        for hook in after_send:
            hook()

    proposals = ProposalService(lambda: engine, live_read, lambda s, c: None, clock=clock)

    async def ui_link(connection_id: str, source: str, entity: str, campaign_id: str) -> str | None:
        return MetaAdsConnector(docs_credential(), transport=api).ui_link(entity, campaign_id)

    approvals = ApprovalService(
        lambda: engine, live_read, lambda s, c: None, dispatch, lambda: KEY, clock=clock, ui_link=ui_link
    )
    rules = proposals.guardrails()
    rules.set_master_switch(True, actor="test")
    for action_type in ACTIONS:
        rules.set_enabled(SOURCE, action_type, True, actor="test")
    rules.set_budget_ceiling(CONN, f"adset/{ADSET_ANDROID}", "100", "USD", actor="test")
    rules.set_budget_ceiling(CONN, f"campaign/{CAMPAIGN_CBO}", "200", "USD", actor="test")
    rules.set_account_limit(CONN, "500", "USD", actor="test")
    try:
        yield Site(engine, api, proposals, approvals, clock, after_send)
    finally:
        engine.dispose()


@pytest.fixture
def site(tmp_path: Path) -> Iterator[Site]:
    with meta_ads_site(tmp_path) as built:
        yield built


def act(entity: str, action_type: str, **params: Any) -> ActionInput:
    return ActionInput(SOURCE, entity, action_type, params)


# --- the catalog --------------------------------------------------------------------------------------------


def test_every_meta_action_type_of_the_catalog_has_a_spec() -> None:
    assert set(SPECS) == {(SOURCE, a) for a in ACTIONS}
    assert all(WRITE_SPECS[key] is spec for key, spec in SPECS.items())
    assert entity_kinds("set_bid_target", SOURCE) == ("adset",)
    assert entity_kinds("set_daily_budget", SOURCE) == ("campaign", "adset")


# --- each action type: applied, read back, undone -----------------------------------------------------------


async def test_status_of_a_campaign_an_ad_set_and_an_ad_is_applied_and_undone(site: Site) -> None:
    planned, status, detail = await site.run(
        act(f"campaign/{CAMPAIGN_ANDROID}", "set_status", status="paused")
    )
    assert status == "applied", detail
    assert planned["diff"] == [{"field": "status", "before": "ACTIVE", "after": "PAUSED"}]
    assert site.api.updates == [(CAMPAIGN_ANDROID, {"status": "PAUSED"})]
    assert site.obj(CAMPAIGN_ANDROID)["status"] == "PAUSED"
    _, status, detail = await site.run(site.undo(planned))
    assert status == "applied", detail
    assert site.obj(CAMPAIGN_ANDROID)["status"] == "ACTIVE"
    for object_id, kind in ((ADSET_ANDROID, "adset"), (AD_ANDROID, "ad")):
        planned, status, detail = await site.run(act(f"{kind}/{object_id}", "set_status", status="paused"))
        assert status == "applied", detail
        assert planned["campaign_id"] == CAMPAIGN_ANDROID
        assert site.obj(object_id)["status"] == "PAUSED"
    # starting the paused ad set again counts its own daily budget as an increase
    planned, status, detail = await site.run(act(f"adset/{ADSET_ANDROID}", "set_status", status="active"))
    assert status == "applied", detail
    assert any(c["rule"] == "start_paused_entity" for c in planned["guardrails"])


async def test_the_budget_is_set_at_the_level_that_holds_it(site: Site) -> None:
    planned, status, detail = await site.run(
        act(f"adset/{ADSET_ANDROID}", "set_daily_budget", amount="30", currency="USD")
    )
    assert status == "applied", detail
    assert site.api.updates[-1] == (ADSET_ANDROID, {"daily_budget": "3000"})
    assert planned["inverse"] == {
        "action_type": "set_daily_budget",
        "params": {"amount": "25.5", "currency": "USD"},
    }
    _, status, detail = await site.run(site.undo(planned))
    assert status == "applied", detail
    assert site.obj(ADSET_ANDROID)["daily_budget"] == "2550"
    _, status, detail = await site.run(
        act(f"campaign/{CAMPAIGN_CBO}", "set_daily_budget", amount="90", currency="USD")
    )
    assert status == "applied", detail
    assert site.api.updates[-1] == (CAMPAIGN_CBO, {"daily_budget": "9000"})
    sent = len(site.api.updates)
    for action, expected in (
        (
            act(f"campaign/{CAMPAIGN_ANDROID}", "set_daily_budget", amount="30", currency="USD"),
            "on its ad sets",
        ),
        (
            act(f"adset/{ADSET_CBO}", "set_daily_budget", amount="30", currency="USD"),
            f"campaign/{CAMPAIGN_CBO}",
        ),
        (act(f"adset/{ADSET_ANDROID}", "set_daily_budget", amount="30.005", currency="USD"), "0.01"),
        (act(f"adset/{ADSET_ANDROID}", "set_daily_budget", amount="30", currency="EUR"), "USD"),
        (act(f"ad/{AD_ANDROID}", "set_daily_budget", amount="30", currency="USD"), "applies to: campaign"),
    ):
        with pytest.raises(ProposalError, match=expected):
            await site.propose(action)
    assert len(site.api.updates) == sent


async def test_bid_and_roas_floor_change_within_the_ad_sets_strategy(site: Site) -> None:
    planned, status, detail = await site.run(
        act(f"adset/{ADSET_ANDROID}", "set_bid_target", field="bid_amount", value="1.70")
    )
    assert status == "applied", detail
    assert BID_WARNING in planned["warnings"]
    assert site.api.updates[-1] == (ADSET_ANDROID, {"bid_amount": "170"})
    assert [d["field"] for d in planned["diff"]] == ["bid_amount", "bid_amount_minor"]  # the strategy stays
    _, status, _ = await site.run(site.undo(planned))
    assert status == "applied"
    assert site.obj(ADSET_ANDROID)["bid_amount"] == "150"
    planned, status, detail = await site.run(
        act(f"adset/{ADSET_SKY}", "set_bid_target", field="roas_average_floor", value="1.6")
    )
    assert status == "applied", detail
    object_id, fields = site.api.updates[-1]
    assert (object_id, json.loads(fields["bid_constraints"])) == (ADSET_SKY, {"roas_average_floor": 16000})
    assert planned["inverse"]["params"] == {"field": "roas_average_floor", "value": "1.5"}
    _, status, _ = await site.run(site.undo(planned))
    assert status == "applied"
    assert site.obj(ADSET_SKY)["bid_constraints"] == {"roas_average_floor": 15000}
    sent = len(site.api.updates)
    for action, expected in (
        (
            act(f"adset/{ADSET_ANDROID}", "set_bid_target", field="roas_average_floor", value="2"),
            "never changed",
        ),
        (act(f"adset/{ADSET_CBO}", "set_bid_target", field="bid_amount", value="2"), "never changed"),
        (
            act(f"campaign/{CAMPAIGN_ANDROID}", "set_bid_target", field="bid_amount", value="2"),
            "applies to: adset",
        ),
        (
            act(f"adset/{ADSET_SKY}", "set_bid_target", field="roas_average_floor", value="1.55555"),
            "4 decimals",
        ),
        (act(f"adset/{ADSET_ANDROID}", "set_bid_target", field="bid_amount", value="2.5"), "25%"),
    ):
        with pytest.raises(ProposalError, match=expected):
            await site.propose(action)
    assert len(site.api.updates) == sent


async def test_countries_are_written_as_the_entire_targeting_object(site: Site) -> None:
    planned, status, detail = await site.run(
        act(f"adset/{ADSET_ANDROID}", "targeting_countries", add=["tr", "GB"])
    )
    assert status == "applied", detail
    assert planned["diff"] == [{"field": "countries", "before": ["US"], "after": ["GB", "TR", "US"]}]
    object_id, fields = site.api.updates[-1]
    assert object_id == ADSET_ANDROID
    assert json.loads(fields["targeting"]) == {
        "geo_locations": {"countries": ["GB", "TR", "US"]},
        "age_min": 18,
    }
    _, status, detail = await site.run(site.undo(planned))
    assert status == "applied", detail
    live = await site.connector().live_get(f"adset/{ADSET_ANDROID}")
    assert live.fields["countries"] == ["US"]
    assert live.fields["targeting"]["age_min"] == 18
    sent = len(site.api.updates)
    for action, expected in (
        (act(f"adset/{ADSET_CBO}", "targeting_countries", add=["AT"]), "excluded"),
        (act(f"adset/{ADSET_CBO}", "targeting_countries", add=["DE"]), "already targeted"),
        (act(f"adset/{ADSET_CBO}", "targeting_countries", remove=["FR"]), "not targeted"),
        (act(f"adset/{ADSET_CBO}", "targeting_countries", remove=["DE"]), "without a location"),
        (act(f"campaign/{CAMPAIGN_CBO}", "targeting_countries", add=["FR"]), "applies to: adset"),
    ):
        with pytest.raises(ProposalError, match=expected):
            await site.propose(action)
    assert len(site.api.updates) == sent


async def test_another_targeting_change_after_the_proposal_is_stale(site: Site) -> None:
    planned = await site.propose(act(f"adset/{ADSET_ANDROID}", "targeting_countries", add=["GB"]))
    approval = site.approvals.approve(planned["action_id"], session_id="sess", reauthenticated=True)
    site.obj(ADSET_ANDROID)["targeting"] = {"geo_locations": {"countries": ["us"]}, "age_min": 21}
    outcome = await site.approvals.execute(approval)
    assert outcome.status == "stale"
    assert "targeting" in (outcome.detail or "")
    assert site.api.updates == []


# --- 4 budget changes per ad set per hour -------------------------------------------------------------------


async def test_at_most_four_budget_changes_per_ad_set_per_hour(site: Site) -> None:
    entity = f"adset/{ADSET_ANDROID}"
    for amount in ("30", "25.5", "30", "25.5"):
        _, status, detail = await site.run(act(entity, "set_daily_budget", amount=amount, currency="USD"))
        assert status == "applied", detail
        site.clock.now += timedelta(minutes=5)
    with pytest.raises(ProposalError, match="at most 4 budget changes per ad set per hour"):
        await site.propose(act(entity, "set_daily_budget", amount="30", currency="USD"))
    assert len(site.api.updates) == 4
    # another ad set and other action types on the same ad set are not limited
    planned = await site.propose(act(entity, "set_status", status="paused"))
    assert planned["status"] == "pending_approval"
    site.clock.now += timedelta(minutes=50)  # the first two changes are now more than an hour old
    planned = await site.propose(act(entity, "set_daily_budget", amount="30", currency="USD"))
    assert any(c["rule"] == "budget_changes_per_hour" and c["value"] == "3" for c in planned["guardrails"])


async def test_pending_budget_changes_count_against_the_hourly_limit(site: Site) -> None:
    entity = f"adset/{ADSET_ANDROID}"
    proposal = await site.proposals.propose(
        PROPOSER,
        PROJECT,
        [act(entity, "set_daily_budget", amount=a, currency="USD") for a in ("30", "26", "27", "28")],
        "Four budget steps.",
    )
    assert len(proposal["actions"]) == 4
    with pytest.raises(ProposalError, match="4 on adset/"):
        await site.propose(act(entity, "set_daily_budget", amount="29", currency="USD"))
    with pytest.raises(ProposalError, match="per ad set per hour"):
        await site.proposals.propose(
            PROPOSER,
            PROJECT,
            [
                act(f"campaign/{CAMPAIGN_CBO}", "set_daily_budget", amount=a, currency="USD")
                for a in ("81", "82", "83", "84", "85")
            ],
            "Five steps in one plan.",
        )


async def test_metas_own_budget_change_limit_fails_with_nothing_applied(site: Site) -> None:
    site.api.write_failure = (400, 613, 1487632, "Budget change limit reached for this ad set")
    _, status, detail = await site.run(
        act(f"adset/{ADSET_ANDROID}", "set_daily_budget", amount="30", currency="USD")
    )
    assert status == "failed"
    assert "4 budget changes per ad set per hour" in (detail or "")
    assert site.obj(ADSET_ANDROID)["daily_budget"] == "2550"


# --- Advantage+ ---------------------------------------------------------------------------------------------


async def test_legacy_advantage_plus_campaigns_are_manual_required_without_a_request(site: Site) -> None:
    for entity in (f"campaign/{CAMPAIGN_IOS}", f"adset/{ADSET_IOS}", f"ad/{AD_IOS}"):
        planned, status, detail = await site.run(act(entity, "set_status", status="paused"))
        assert LOCKED_WARNING in planned["warnings"]
        assert status == "manual_required", detail
        assert "Ads Manager" in (detail or "")
    assert site.api.updates == []
    assert site.obj(CAMPAIGN_IOS)["status"] == "ACTIVE"


async def test_a_refusal_naming_advantage_plus_is_manual_required(site: Site) -> None:
    site.api.api_locked = frozenset({CAMPAIGN_ANDROID})
    _, status, detail = await site.run(act(f"adset/{ADSET_ANDROID}", "set_status", status="paused"))
    assert status == "manual_required"
    assert "Advantage+" in (detail or "")
    assert site.obj(ADSET_ANDROID)["status"] == "ACTIVE"
    assert len(site.api.updates) == 1


# --- Meta's answers -----------------------------------------------------------------------------------------


async def test_a_budget_change_in_ads_manager_after_the_proposal_is_stale(site: Site) -> None:
    planned = await site.propose(
        act(f"adset/{ADSET_ANDROID}", "set_daily_budget", amount="28", currency="USD")
    )
    approval = site.approvals.approve(planned["action_id"], session_id="sess", reauthenticated=True)
    site.obj(ADSET_ANDROID)["daily_budget"] = "2600"
    outcome = await site.approvals.execute(approval)
    assert outcome.status == "stale"
    assert site.api.updates == []


@pytest.mark.parametrize(
    ("failure", "expected"),
    [
        ((400, 100, None, "(#100) Invalid parameter"), "Meta refused the change"),
        ((403, 200, None, "(#200) Requires ads_management permission"), "ads_management"),
        ((400, 190, 460, "Error validating access token"), "write token"),
        ((400, 17, 2446079, "User request limit reached"), "throttled"),
    ],
)
async def test_a_refusal_fails_with_nothing_applied(
    site: Site, failure: tuple[int, int, int | None, str], expected: str
) -> None:
    site.api.write_failure = failure
    _, status, detail = await site.run(act(f"campaign/{CAMPAIGN_ANDROID}", "set_status", status="paused"))
    assert status == "failed"
    assert expected in (detail or "")
    assert site.obj(CAMPAIGN_ANDROID)["status"] == "ACTIVE"
    assert len(site.api.updates) == 1


async def test_a_transient_error_or_lost_response_is_unknown_never_resent_and_reconciled(site: Site) -> None:
    site.api.write_failure = (500, 2, None, "Service temporarily unavailable")
    _, status, _ = await site.run(act(f"adset/{ADSET_SKY}", "set_status", status="active"))
    assert status == "unknown"
    site.api.write_failure = None
    site.api.answer_after_apply = 503
    planned, status, _ = await site.run(act(f"campaign/{CAMPAIGN_ANDROID}", "set_status", status="paused"))
    assert status == "unknown"
    assert len(site.api.updates) == 2  # neither was retried
    with pytest.raises(ProposalError, match="unknown outcome"):
        await site.propose(act(f"campaign/{CAMPAIGN_ANDROID}", "set_status", status="active"))
    settled = {o.action_id: o.status for o in await site.approvals.reconcile()}
    assert settled[planned["action_id"]] == "reconciled_applied"
    assert "reconciled_failed" in settled.values()  # the ad set never started
    assert len(site.api.updates) == 2


async def test_an_object_of_another_account_is_refused_before_anything_is_sent(site: Site) -> None:
    request = DispatchRequest(
        "a1", CONN, SOURCE, "adset/999", "adset", "set_status", {"status": "paused"},
        {"status": "PAUSED"}, "mia-a1",
    )  # fmt: skip
    from mia.actions.dispatch import DispatchRejectedError

    with pytest.raises(DispatchRejectedError, match="nothing was sent"):
        await site.connector().apply_write(request)
    assert site.api.updates == []
