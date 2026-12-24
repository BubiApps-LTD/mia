# SPDX-License-Identifier: AGPL-3.0-only

"""P9.06 acceptance: Google Ads writes through the real proposal and approval services (fake API only).

- every Google action type: status of a campaign, an App ad group (SP-09, warned) and an ad, the campaign
  budget, the tCPA/tROAS value and the location criteria; each goes propose → approve → one atomic mutate
  request → read-back ``applied``, and its inverse (undo) brings the live state back;
- the App campaign strategy type is locked (a target of another strategy, or a target the campaign does not
  have, is refused), a shared budget is refused, a legacy App campaign is refused at proposal time;
- Google's answers map to outcomes: 400 refused (``failed``, nothing applied), a campaign type the API does
  not change (``manual_required``), a 5xx or lost response after the request (``unknown``, reconciled by a
  live read and never sent again); a change on the platform after the proposal is ``stale`` with no mutate;
- a guardrail violation (budget increase over 30%) is refused before anything is recorded;
- ``HttpClient.send_once`` never retries, never follows a redirect and calls a lost connection ``unknown``.
"""

from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine

from mia.actions.approval import ApprovalService
from mia.actions.dispatch import DispatchRequest
from mia.actions.platforms import WRITE_SPECS
from mia.actions.proposals import ActionInput, ProposalError, ProposalService, Proposer
from mia.actions.spec import ActionRejectedError
from mia.connectors.base import make_client
from mia.connectors.base.errors import TransientError
from mia.connectors.base.http import Request, Response, TransportFailure
from mia.connectors.base.live import LiveEntity
from mia.connectors.google_ads import GoogleAdsConnector
from mia.connectors.google_ads.fake import (
    AD_GROUP_ADS,
    CAMPAIGN_CRITERIA,
    FakeGoogleAdsApi,
    docs_credential,
    docs_sample,
)
from mia.connectors.google_ads.gaql import AD_GROUPS, CAMPAIGNS
from mia.connectors.google_ads.writes import SP09_WARNING, SPECS
from mia.state import open_state, state_path
from mia.state.projects import ProjectStore
from tests.unit.test_action_proposals import enable_writes

CONN = "conn-gads"
PROJECT = "p1"
SOURCE = "google_ads"
PROPOSER = Proposer("tok-all", None)
KEY = b"k" * 32
ACTIONS = ("set_status", "set_daily_budget", "set_bid_target", "targeting_countries")


@dataclass
class Site:
    engine: Engine
    api: FakeGoogleAdsApi
    proposals: ProposalService
    approvals: ApprovalService
    after_send: list[Callable[[], None]] = field(default_factory=list)
    """Hooks run right after a mutate request was sent (a platform-side change before the read-back)."""

    def connector(self) -> GoogleAdsConnector:
        return GoogleAdsConnector(docs_credential(), transport=self.api)

    def rows(self, stream: str) -> list[dict[str, Any]]:
        return docs_rows(self.api, stream)

    async def propose(self, action: ActionInput) -> dict[str, Any]:
        proposal = await self.proposals.propose(PROPOSER, PROJECT, [action], "Test the Google Ads write.")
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


def docs_rows(api: FakeGoogleAdsApi, stream: str) -> list[dict[str, Any]]:
    account = api.account("1234567890")
    assert account is not None
    return account.rows.get(stream, [])


def campaign(api: FakeGoogleAdsApi, campaign_id: str) -> dict[str, Any]:
    return next(r for r in docs_rows(api, CAMPAIGNS.name) if r["campaign.id"] == campaign_id)


@contextmanager
def google_ads_site(tmp_path: Path) -> Iterator[Site]:
    """Project ``p1`` bound to campaigns 111/222/444/555 of the fake account, writes enabled and allowed."""
    sample = docs_sample()
    # campaign 222 bids with tROAS; 444 is a legacy App campaign (no goal type); 555 shares its budget
    for row in sample.rows[CAMPAIGNS.name]:
        if row["campaign.id"] == "222":
            row["campaign.bidding_strategy_type"] = "TARGET_ROAS"
            row["campaign.target_roas.target_roas"] = 2.5
    base = dict(sample.rows[CAMPAIGNS.name][0])
    sample.rows[CAMPAIGNS.name] += [
        {**base, "campaign.id": "444", "campaign.name": "Legacy UAC",
         "campaign.app_campaign_setting.bidding_strategy_goal_type": None,
         "campaign.campaign_budget": "customers/1234567890/campaignBudgets/8004"},
        {**base, "campaign.id": "555", "campaign.name": "Shared budget",
         "campaign.campaign_budget": "customers/1234567890/campaignBudgets/8005"},
    ]  # fmt: skip
    for row in sample.rows[CAMPAIGNS.name]:
        if row["campaign.id"] == "444":
            del row["campaign.app_campaign_setting.bidding_strategy_goal_type"]
    sample.rows[CAMPAIGN_CRITERIA].append(
        {"campaign.id": "222", "campaign_criterion.criterion_id": "2840",
         "campaign_criterion.location.geo_target_constant": "geoTargetConstants/2840"}
    )  # fmt: skip
    api = FakeGoogleAdsApi(accounts=[sample])
    engine = open_state(state_path(tmp_path))
    projects = ProjectStore(engine)
    projects.create_project("Alpha", project_id=PROJECT)
    projects.add_connection(CONN, source=SOURCE, level="account", display_name="Google Ads")
    for campaign_id in ("111", "222", "444", "555"):
        projects.bind(PROJECT, CONN, "campaign", campaign_id)
    enable_writes(engine, CONN)

    async def live_read(connection_id: str, source: str, entity: str) -> LiveEntity:
        assert (connection_id, source) == (CONN, SOURCE)
        result: LiveEntity = await GoogleAdsConnector(docs_credential(), transport=api).live_get(entity)
        if entity == "campaign/555":  # the fake has no shared budgets: mark it as the API would
            fields = {**result.fields, "budget_explicitly_shared": True}
            return LiveEntity(result.entity, fields, result.read_at)
        return result

    after_send: list[Callable[[], None]] = []

    async def dispatch(request: DispatchRequest) -> None:
        await GoogleAdsConnector(docs_credential(), transport=api).apply_write(request)
        for hook in after_send:
            hook()

    proposals = ProposalService(lambda: engine, live_read, lambda s, c: None)
    approvals = ApprovalService(lambda: engine, live_read, lambda s, c: None, dispatch, lambda: KEY)
    rules = proposals.guardrails()
    rules.set_master_switch(True, actor="test")
    for action_type in ACTIONS:
        rules.set_enabled(SOURCE, action_type, True, actor="test")
    rules.set_budget_ceiling(CONN, "campaign/111", "100", "USD", actor="test")
    rules.set_account_limit(CONN, "500", "USD", actor="test")
    try:
        yield Site(engine, api, proposals, approvals, after_send)
    finally:
        engine.dispose()


@pytest.fixture
def site(tmp_path: Path) -> Iterator[Site]:
    with google_ads_site(tmp_path) as built:
        yield built


def mutates(api: FakeGoogleAdsApi) -> list[str]:
    return [service for service, _ in api.mutations]


# --- the catalog --------------------------------------------------------------------------------------------


def test_every_google_action_type_of_the_catalog_has_a_spec() -> None:
    assert set(SPECS) == {(SOURCE, a) for a in ACTIONS}
    assert all(WRITE_SPECS[key] is spec for key, spec in SPECS.items())


# --- each action type: applied, read back, undone -----------------------------------------------------------


async def test_campaign_pause_is_applied_read_back_and_undone(site: Site) -> None:
    planned, status, detail = await site.run(
        ActionInput(SOURCE, "campaign/111", "set_status", {"status": "paused"})
    )
    assert status == "applied", detail
    assert planned["diff"] == [{"field": "status", "before": "ENABLED", "after": "PAUSED"}]
    assert campaign(site.api, "111")["campaign.status"] == "PAUSED"
    [(service, body)] = site.api.mutations
    assert service == "campaigns"
    assert body == {
        "operations": [
            {
                "update": {"resourceName": "customers/1234567890/campaigns/111", "status": "PAUSED"},
                "updateMask": "status",
            }
        ]
    }
    # undo: starting the paused campaign again counts its budget as an increase and needs re-authentication
    undo, status, detail = await site.run(site.undo(planned))
    assert status == "applied", detail
    assert undo["reauthentication_required"] is True
    assert campaign(site.api, "111")["campaign.status"] == "ENABLED"


async def test_app_ad_group_and_ad_status_follow_sp09(site: Site) -> None:
    planned, status, detail = await site.run(
        ActionInput(SOURCE, "ad_group/5001", "set_status", {"status": "paused"})
    )
    assert status == "applied", detail
    assert SP09_WARNING in planned["warnings"]
    assert (
        next(r for r in site.rows(AD_GROUPS.name) if r["ad_group.id"] == "5001")["ad_group.status"]
        == "PAUSED"
    )
    planned, status, detail = await site.run(
        ActionInput(SOURCE, "ad/7001", "set_status", {"status": "paused"})
    )
    assert status == "applied", detail
    assert site.rows(AD_GROUP_ADS)[0]["ad_group_ad.status"] == "PAUSED"
    service, body = site.api.mutations[-1]
    assert service == "adGroupAds"
    assert body["operations"][0]["update"]["resourceName"] == "customers/1234567890/adGroupAds/5001~7001"
    assert planned["campaign_id"] == "111"


async def test_campaign_budget_is_set_in_micros_with_the_average_daily_warning(site: Site) -> None:
    action = ActionInput(SOURCE, "campaign/111", "set_daily_budget", {"amount": "60", "currency": "USD"})
    planned, status, detail = await site.run(action)
    assert status == "applied", detail
    assert any("2 times" in w for w in planned["warnings"])
    assert campaign(site.api, "111")["campaign_budget.amount_micros"] == "60000000"
    [(service, body)] = site.api.mutations
    assert service == "campaignBudgets"
    assert body["operations"][0] == {
        "update": {"resourceName": "customers/1234567890/campaignBudgets/8001", "amountMicros": "60000000"},
        "updateMask": "amount_micros",
    }
    assert planned["inverse"] == {
        "action_type": "set_daily_budget",
        "params": {"amount": "50", "currency": "USD"},
    }
    _, status, _ = await site.run(site.undo(planned))
    assert status == "applied"
    assert campaign(site.api, "111")["campaign_budget.amount_micros"] == "50000000"


async def test_tcpa_and_troas_values_change_but_never_the_strategy(site: Site) -> None:
    cpa = ActionInput(SOURCE, "campaign/111", "set_bid_target", {"field": "target_cpa", "value": "2.75"})
    planned, status, detail = await site.run(cpa)
    assert status == "applied", detail
    assert campaign(site.api, "111")["campaign.target_cpa.target_cpa_micros"] == "2750000"
    assert site.api.mutations[-1][1]["operations"][0]["updateMask"] == "target_cpa.target_cpa_micros"
    assert [d["field"] for d in planned["diff"]] == ["target_cpa"]  # the strategy type stays
    roas = ActionInput(SOURCE, "campaign/222", "set_bid_target", {"field": "target_roas", "value": "2.8"})
    planned, status, detail = await site.run(roas)
    assert status == "applied", detail
    assert campaign(site.api, "222")["campaign.target_roas.target_roas"] == 2.8
    assert site.api.mutations[-1][1]["operations"][0] == {
        "update": {"resourceName": "customers/1234567890/campaigns/222", "targetRoas": {"targetRoas": 2.8}},
        "updateMask": "target_roas.target_roas",
    }
    _, status, _ = await site.run(site.undo(planned))
    assert status == "applied"
    assert campaign(site.api, "222")["campaign.target_roas.target_roas"] == 2.5
    sent = len(site.api.mutations)
    for action, expected in (
        (
            ActionInput(SOURCE, "campaign/111", "set_bid_target", {"field": "target_roas", "value": "2"}),
            "locked",
        ),
        (
            ActionInput(SOURCE, "campaign/222", "set_bid_target", {"field": "target_cpa", "value": "2"}),
            "locked",
        ),
    ):
        with pytest.raises(ProposalError, match=expected):
            await site.propose(action)
    assert len(site.api.mutations) == sent


async def test_a_target_cpa_carries_the_account_currency_and_refuses_another(site: Site) -> None:
    # P24 review r1: the plan kept no currency in `before` and never checked params.currency, so an agent's
    # "EUR" on a USD account labelled the USD amounts EUR on the approval screen, and none read as no currency
    planned = await site.propose(
        ActionInput(SOURCE, "campaign/111", "set_bid_target", {"field": "target_cpa", "value": "2.75"})
    )
    assert planned["before"]["currency"] == "USD"
    assert [d["field"] for d in planned["diff"]] == ["target_cpa"]  # the currency is read, never changed
    accepted = await site.propose(
        ActionInput(
            SOURCE,
            "campaign/111",
            "set_bid_target",
            {"field": "target_cpa", "value": "2.4", "currency": "usd"},
        )
    )
    assert accepted["before"]["currency"] == "USD"
    sent = len(site.api.mutations)
    with pytest.raises(ProposalError, match="account currency USD"):
        await site.propose(
            ActionInput(
                SOURCE,
                "campaign/111",
                "set_bid_target",
                {"field": "target_cpa", "value": "2.6", "currency": "EUR"},
            )
        )
    assert len(site.api.mutations) == sent


async def test_a_target_cpa_proposed_before_the_currency_was_read_still_executes(
    site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    # P24 review r2: a target CPA proposal recorded by the published version has no `currency` in `before`;
    # after the upgrade the plan reads it too, and the field-set check called the unchanged campaign stale
    bid = type(SPECS[(SOURCE, "set_bid_target")])
    current = bid.plan

    def published_plan(self: Any, kind: str, params: Mapping[str, Any], live: LiveEntity) -> Any:
        change = current(self, kind, params, live)
        return replace(change, touched=tuple(f for f in change.touched if f != "currency"))

    monkeypatch.setattr(bid, "plan", published_plan)
    planned = await site.propose(
        ActionInput(SOURCE, "campaign/111", "set_bid_target", {"field": "target_cpa", "value": "2.75"})
    )
    assert "currency" not in planned["before"]
    monkeypatch.setattr(bid, "plan", current)
    approval = site.approvals.approve(planned["action_id"], session_id="sess", reauthenticated=True)
    outcome = await site.approvals.execute(approval)
    assert outcome.status == "applied", outcome.detail
    assert campaign(site.api, "111")["campaign.target_cpa.target_cpa_micros"] == "2750000"


async def test_location_criteria_are_added_and_removed_in_one_atomic_request(site: Site) -> None:
    action = ActionInput(
        SOURCE, "campaign/222", "targeting_countries", {"add": ["GB", "tr"], "remove": ["US"]}
    )
    planned, status, detail = await site.run(action)
    assert status == "applied", detail
    assert planned["diff"] == [{"field": "countries", "before": ["US"], "after": ["GB", "TR"]}]
    [(service, body)] = site.api.mutations
    assert service == "campaignCriteria"
    assert body["operations"] == [
        {"create": {"campaign": "customers/1234567890/campaigns/222",
                    "location": {"geoTargetConstant": "geoTargetConstants/2826"}}},
        {"create": {"campaign": "customers/1234567890/campaigns/222",
                    "location": {"geoTargetConstant": "geoTargetConstants/2792"}}},
        {"remove": "customers/1234567890/campaignCriteria/222~2840"},
    ]  # fmt: skip
    _, status, detail = await site.run(site.undo(planned))
    assert status == "applied", detail
    live = await site.connector().live_get("campaign/222")
    assert live.fields["countries"] == ["US"]


async def test_country_rules_refuse_exclusions_duplicates_and_targeting_everywhere(site: Site) -> None:
    for params, expected in (
        ({"add": ["TR"]}, "excluded"),
        ({"add": ["US"]}, "already targeted"),
        ({"remove": ["GB"]}, "not targeted"),
        ({"remove": ["US"]}, "every country"),
        ({"add": ["USA"]}, "two-letter"),
    ):
        with pytest.raises(ProposalError, match=expected):
            await site.propose(ActionInput(SOURCE, "campaign/111", "targeting_countries", params))
    assert site.api.mutations == []


# --- platform constraints -----------------------------------------------------------------------------------


async def test_legacy_app_campaigns_and_shared_budgets_are_refused(site: Site) -> None:
    for action, expected in (
        (ActionInput(SOURCE, "campaign/444", "set_status", {"status": "paused"}), "legacy App campaign"),
        (
            ActionInput(SOURCE, "campaign/555", "set_daily_budget", {"amount": "45", "currency": "USD"}),
            "shared",
        ),
        (ActionInput(SOURCE, "campaign/111", "set_daily_budget", {"amount": "45", "currency": "EUR"}), "USD"),
        (
            ActionInput(SOURCE, "campaign/111", "set_daily_budget", {"amount": "45.005", "currency": "USD"}),
            "0.01",
        ),
        (ActionInput(SOURCE, "campaign/111", "set_status", {"status": "active"}), "already ENABLED"),
    ):
        with pytest.raises(ProposalError, match=expected):
            await site.propose(action)
    assert site.api.mutations == []


def test_specs_refuse_a_target_the_campaign_does_not_have_and_removed_entities() -> None:
    now = datetime.now(UTC)
    fields: Mapping[str, Any] = {
        "status": "ENABLED",
        "advertising_channel_sub_type": "APP_CAMPAIGN",
        "bidding_strategy_goal_type": "OPTIMIZE_INSTALLS_WITHOUT_TARGET_INSTALL_COST",
        "bidding_strategy_type": "MAXIMIZE_CONVERSIONS",
        "target_cpa": None,
        "currency": "USD",
    }
    bid = SPECS[(SOURCE, "set_bid_target")]
    with pytest.raises(ActionRejectedError, match="adding one changes how it bids"):
        bid.plan("campaign", {"field": "target_cpa", "value": "3"}, LiveEntity("campaign/1", fields, now))
    with_target = {**fields, "target_cpa": Decimal("2.000000000")}
    change = bid.plan(
        "campaign", {"field": "target_cpa", "value": "2.2"}, LiveEntity("campaign/1", with_target, now)
    )
    assert change.after == {
        "target_cpa": Decimal("2.200000000"),
        "bidding_strategy_type": "MAXIMIZE_CONVERSIONS",
    }
    removed = {**fields, "status": "REMOVED"}
    with pytest.raises(ActionRejectedError, match="REMOVED"):
        SPECS[(SOURCE, "set_status")].plan(
            "campaign", {"status": "paused"}, LiveEntity("campaign/1", removed, now)
        )


async def test_a_budget_increase_over_the_guardrail_is_refused_before_anything_is_recorded(
    site: Site,
) -> None:
    action = ActionInput(SOURCE, "campaign/111", "set_daily_budget", {"amount": "70", "currency": "USD"})
    with pytest.raises(ProposalError, match="30%"):
        await site.propose(action)
    assert site.api.mutations == []


# --- Google's answers ---------------------------------------------------------------------------------------


async def test_a_change_on_the_platform_after_the_proposal_is_stale_and_nothing_is_sent(site: Site) -> None:
    planned = await site.propose(
        ActionInput(SOURCE, "campaign/111", "set_daily_budget", {"amount": "45", "currency": "USD"})
    )
    approval = site.approvals.approve(planned["action_id"], session_id="sess")
    campaign(site.api, "111")["campaign_budget.amount_micros"] = "52000000"  # changed in the Google Ads UI
    outcome = await site.approvals.execute(approval)
    assert outcome.status == "stale"
    assert "daily_budget" in (outcome.detail or "")
    assert site.api.mutations == []


async def test_a_validation_error_fails_with_nothing_applied(site: Site) -> None:
    site.api.mutate_failure = (400, "INVALID_FIELD_VALUE")
    _, status, detail = await site.run(
        ActionInput(SOURCE, "campaign/111", "set_status", {"status": "paused"})
    )
    assert status == "failed"
    assert "INVALID_FIELD_VALUE" in (detail or "")
    assert campaign(site.api, "111")["campaign.status"] == "ENABLED"
    assert mutates(site.api) == ["campaigns"]


async def test_a_campaign_the_api_cannot_change_becomes_manual_required(site: Site) -> None:
    site.api.manual_only = frozenset({"111"})
    _, status, detail = await site.run(
        ActionInput(SOURCE, "ad_group/5001", "set_status", {"status": "paused"})
    )
    assert status == "manual_required"
    assert "OPERATION_NOT_PERMITTED_FOR_CAMPAIGN_TYPE" in (detail or "")
    assert (
        next(r for r in site.rows(AD_GROUPS.name) if r["ad_group.id"] == "5001")["ad_group.status"]
        == "ENABLED"
    )


async def test_a_lost_response_is_unknown_reconciled_by_a_live_read_and_never_resent(site: Site) -> None:
    site.api.answer_after_apply = 503
    planned, status, _ = await site.run(
        ActionInput(SOURCE, "campaign/111", "set_status", {"status": "paused"})
    )
    assert status == "unknown"
    assert mutates(site.api) == ["campaigns"]  # the 503 was not retried
    with pytest.raises(ProposalError, match="unknown outcome"):
        await site.propose(
            ActionInput(SOURCE, "campaign/111", "set_daily_budget", {"amount": "45", "currency": "USD"})
        )
    [outcome] = await site.approvals.reconcile()
    assert (outcome.action_id, outcome.status) == (planned["action_id"], "reconciled_applied")
    assert mutates(site.api) == ["campaigns"]


# --- send_once ----------------------------------------------------------------------------------------------


async def test_send_once_never_retries_a_write() -> None:
    calls: list[Request] = []

    async def lost(request: Request) -> Response:
        calls.append(request)
        raise TransportFailure("ReadTimeout")

    client = make_client(frozenset({"googleads.googleapis.com"}), lost)
    with pytest.raises(TransientError, match="may have been sent"):
        await client.send_once("POST", "https://googleads.googleapis.com/v26/x:mutate", content=b"{}")
    assert len(calls) == 1
    assert calls[0].once is True

    async def failing(request: Request) -> Response:
        calls.append(request)
        return Response(503, b"busy", {"Location": "https://googleads.googleapis.com/other"})

    client = make_client(frozenset({"googleads.googleapis.com"}), failing)
    answer = await client.send_once("POST", "https://googleads.googleapis.com/v26/x:mutate", content=b"{}")
    assert answer.status == 503
    assert len(calls) == 2
