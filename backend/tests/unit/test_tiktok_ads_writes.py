# SPDX-License-Identifier: AGPL-3.0-only

"""P9.09 acceptance: TikTok writes through the real proposal and approval services (fake TikTok API only).

- every TikTok action type: status of a campaign, an ad group and an ad; the daily budget by the CBO rule
  (the campaign when campaign budget optimization is on, else the ad group); ``bid_price``,
  ``conversion_bid_price``, ``deep_cpa_bid`` and ``roas_bid`` (0.01-10) within the ad group's bid strategy;
  the ad group's countries as ``location_ids`` (written back whole with only those countries changed). Each
  goes propose → approve → one ``POST`` → read-back ``applied``, and its inverse (undo) brings the live state
  back;
- TikTok's answers: a validation, permission, token or throttling refusal is ``failed`` with nothing
  applied; a 5xxxx code or a lost response is ``unknown`` (reconciled by a live read, never resent); a change
  on the platform after the proposal (also switching CBO) is ``stale`` with no request.
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine

from mia.actions.approval import ApprovalService
from mia.actions.catalog import PLATFORM_CONSTRAINTS, entity_kinds
from mia.actions.dispatch import DispatchRejectedError, DispatchRequest
from mia.actions.platforms import WRITE_SPECS
from mia.actions.proposals import ActionInput, ProposalError, ProposalService, Proposer
from mia.connectors.base.live import LiveEntity
from mia.connectors.tiktok_ads.connector import TikTokAdsConnector
from mia.connectors.tiktok_ads.fake import (
    AD_IOS,
    ADGROUP_ANDROID,
    ADGROUP_IOS,
    ADGROUP_WEB,
    CAMPAIGN_ANDROID,
    CAMPAIGN_IOS,
    CAMPAIGN_WEB,
    DOCS_ADVERTISER,
    FakeTikTokApi,
    docs_credential,
    docs_sample,
)
from mia.connectors.tiktok_ads.writes import BID_WARNING, COUNTRIES_WARNING, SPECS
from mia.state import open_state, state_path
from mia.state.projects import ProjectStore
from tests.unit.test_action_proposals import enable_writes

CONN = "conn-tiktok"
PROJECT = "p1"
SOURCE = "tiktok_ads"
PROPOSER = Proposer("tok-all", None)
KEY = b"k" * 32
ACTIONS = ("set_status", "set_daily_budget", "set_bid_target", "targeting_countries")
ADGROUP_DEEP = "1780000000000004444"
"""An ad group of the iOS campaign (CBO off) with a deep CPA bid and a province among its locations."""
US, TR, GB, CALIFORNIA = "6252001", "298795", "2635167", "5332921"
T0 = datetime(2026, 10, 31, 9, 0, tzinfo=UTC)


class Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> datetime:
        return self.now


@dataclass
class Site:
    engine: Engine
    api: FakeTikTokApi
    proposals: ProposalService
    approvals: ApprovalService
    clock: Clock
    after_send: list[Callable[[], None]] = field(default_factory=list)
    """Hooks run right after an update request was sent (a platform-side change before the read-back)."""

    def connector(self) -> TikTokAdsConnector:
        return TikTokAdsConnector(docs_credential(), transport=self.api)

    def obj(self, kind: str, entity_id: str) -> dict[str, Any]:
        found = self.api.find(kind, entity_id)
        assert found is not None
        return found

    async def propose(self, action: ActionInput) -> dict[str, Any]:
        proposal = await self.proposals.propose(PROPOSER, PROJECT, [action], "Test the TikTok write.")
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
def tiktok_ads_site(tmp_path: Path) -> Iterator[Site]:
    """Project ``p1`` bound to the fake advertiser's campaigns, writes enabled and allowed."""
    sample = docs_sample()
    sample.adgroups.append(
        {"adgroup_id": ADGROUP_DEEP, "adgroup_name": "MW iOS deep", "campaign_id": CAMPAIGN_IOS,
         "advertiser_id": DOCS_ADVERTISER, "operation_status": "ENABLE",
         "secondary_status": "ADGROUP_STATUS_DELIVERY_OK", "budget_mode": "BUDGET_MODE_DAY", "budget": 20,
         "bid_type": "BID_TYPE_CUSTOM", "conversion_bid_price": 3, "deep_cpa_bid": 9.5,
         "optimization_goal": "INSTALL", "optimization_event": "ACTIVE_PAY", "billing_event": "OCPM",
         "location_ids": [US, CALIFORNIA]}
    )  # fmt: skip
    api = FakeTikTokApi(advertisers=[sample])
    clock = Clock()
    engine = open_state(state_path(tmp_path))
    projects = ProjectStore(engine)
    projects.create_project("Alpha", project_id=PROJECT)
    projects.add_connection(CONN, source=SOURCE, level="account", display_name="TikTok Ads")
    for campaign_id in (CAMPAIGN_IOS, CAMPAIGN_ANDROID, CAMPAIGN_WEB):
        projects.bind(PROJECT, CONN, "campaign", campaign_id)
    enable_writes(engine, CONN)

    async def live_read(connection_id: str, source: str, entity: str) -> LiveEntity:
        assert (connection_id, source) == (CONN, SOURCE)
        result: LiveEntity = await TikTokAdsConnector(docs_credential(), transport=api).live_get(entity)
        return result

    after_send: list[Callable[[], None]] = []

    async def dispatch(request: DispatchRequest) -> None:
        await TikTokAdsConnector(docs_credential(), transport=api).apply_write(request)
        for hook in after_send:
            hook()

    proposals = ProposalService(lambda: engine, live_read, lambda s, c: None, clock=clock)
    approvals = ApprovalService(
        lambda: engine, live_read, lambda s, c: None, dispatch, lambda: KEY, clock=clock
    )
    rules = proposals.guardrails()
    rules.set_master_switch(True, actor="test")
    for action_type in ACTIONS:
        rules.set_enabled(SOURCE, action_type, True, actor="test")
    rules.set_budget_ceiling(CONN, f"campaign/{CAMPAIGN_ANDROID}", "200", "USD", actor="test")
    rules.set_budget_ceiling(CONN, f"adgroup/{ADGROUP_IOS}", "100", "USD", actor="test")
    rules.set_budget_ceiling(CONN, f"adgroup/{ADGROUP_DEEP}", "100", "USD", actor="test")
    rules.set_account_limit(CONN, "500", "USD", actor="test")
    try:
        yield Site(engine, api, proposals, approvals, clock, after_send)
    finally:
        engine.dispose()


@pytest.fixture
def site(tmp_path: Path) -> Iterator[Site]:
    with tiktok_ads_site(tmp_path) as built:
        yield built


def act(entity: str, action_type: str, **params: Any) -> ActionInput:
    return ActionInput(SOURCE, entity, action_type, params)


# --- the catalog --------------------------------------------------------------------------------------------


def test_every_tiktok_action_type_of_the_catalog_has_a_spec() -> None:
    assert set(SPECS) == {(SOURCE, a) for a in ACTIONS}
    assert all(WRITE_SPECS[key] is spec for key, spec in SPECS.items())
    assert entity_kinds("set_bid_target", SOURCE) == ("adgroup",)
    assert entity_kinds("set_daily_budget", SOURCE) == ("campaign", "adgroup")
    assert any("CBO" in rule for rule in PLATFORM_CONSTRAINTS[SOURCE])


async def test_an_ad_groups_live_state_carries_the_cbo_flag_and_its_countries(site: Site) -> None:
    group = (await site.connector().live_get(f"adgroup/{ADGROUP_IOS}")).fields
    assert (group["campaign_budget_optimize_on"], group["countries"]) == (False, ["TR", "US"])
    assert group["country_locations"]["GB"] == GB
    under_cbo = (await site.connector().live_get(f"adgroup/{ADGROUP_ANDROID}")).fields
    assert under_cbo["campaign_budget_optimize_on"] is True
    deep = (await site.connector().live_get(f"adgroup/{ADGROUP_DEEP}")).fields
    assert (deep["countries"], deep["location_ids"]) == (["US"], [CALIFORNIA, US])
    assert any("tool/region/" in url for url in site.api.seen)


# --- each action type: applied, read back, undone -----------------------------------------------------------


async def test_status_of_a_campaign_an_ad_group_and_an_ad_is_applied_and_undone(site: Site) -> None:
    planned, status, detail = await site.run(
        act(f"campaign/{CAMPAIGN_ANDROID}", "set_status", status="paused")
    )
    assert status == "applied", detail
    assert planned["diff"] == [{"field": "status", "before": "ENABLE", "after": "DISABLE"}]
    assert site.api.updates == [
        (
            "campaign/status/update/",
            {
                "advertiser_id": DOCS_ADVERTISER,
                "campaign_ids": [CAMPAIGN_ANDROID],
                "operation_status": "DISABLE",
            },
        )
    ]
    _, status, detail = await site.run(site.undo(planned))
    assert status == "applied", detail
    assert site.obj("campaign", CAMPAIGN_ANDROID)["operation_status"] == "ENABLE"
    for kind, entity_id in (("adgroup", ADGROUP_IOS), ("ad", AD_IOS)):
        planned, status, detail = await site.run(act(f"{kind}/{entity_id}", "set_status", status="paused"))
        assert status == "applied", detail
        assert planned["campaign_id"] == CAMPAIGN_IOS
        assert site.api.updates[-1][0] == f"{kind}/status/update/"
        assert site.obj(kind, entity_id)["operation_status"] == "DISABLE"
    # starting the paused ad group again counts its own daily budget as an increase
    planned, status, detail = await site.run(act(f"adgroup/{ADGROUP_IOS}", "set_status", status="active"))
    assert status == "applied", detail
    assert any(c["rule"] == "start_paused_entity" for c in planned["guardrails"])
    with pytest.raises(ProposalError, match="paused or active"):
        await site.propose(act(f"ad/{AD_IOS}", "set_status", status="deleted"))


async def test_the_budget_follows_the_cbo_rule(site: Site) -> None:
    planned, status, detail = await site.run(
        act(f"campaign/{CAMPAIGN_ANDROID}", "set_daily_budget", amount="90", currency="USD")
    )
    assert status == "applied", detail
    assert site.api.updates[-1] == (
        "campaign/update/",
        {"advertiser_id": DOCS_ADVERTISER, "campaign_id": CAMPAIGN_ANDROID, "budget": 90.0},
    )
    assert planned["inverse"] == {
        "action_type": "set_daily_budget",
        "params": {"amount": "75.5", "currency": "USD"},
    }
    _, status, detail = await site.run(site.undo(planned))
    assert status == "applied", detail
    assert Decimal(str(site.obj("campaign", CAMPAIGN_ANDROID)["budget"])) == Decimal("75.5")
    planned, status, detail = await site.run(
        act(f"adgroup/{ADGROUP_IOS}", "set_daily_budget", amount="50", currency="USD")
    )
    assert status == "applied", detail
    assert site.api.updates[-1] == (
        "adgroup/budget/update/",
        {"advertiser_id": DOCS_ADVERTISER, "budget": [{"adgroup_id": ADGROUP_IOS, "budget": 50.0}]},
    )
    assert "campaign_budget_optimize_on" in {d["field"] for d in planned["diff"]} | set(planned["before"])
    sent = len(site.api.updates)
    for action, expected in (
        (
            act(f"campaign/{CAMPAIGN_IOS}", "set_daily_budget", amount="30", currency="USD"),
            "on its ad groups",
        ),
        (
            act(f"adgroup/{ADGROUP_ANDROID}", "set_daily_budget", amount="30", currency="USD"),
            f"campaign/{CAMPAIGN_ANDROID}",
        ),
        (act(f"campaign/{CAMPAIGN_WEB}", "set_daily_budget", amount="30", currency="USD"), "CBO"),
        (act(f"adgroup/{ADGROUP_IOS}", "set_daily_budget", amount="50.005", currency="USD"), "2 decimals"),
        (act(f"adgroup/{ADGROUP_IOS}", "set_daily_budget", amount="50", currency="EUR"), "USD"),
        (act(f"ad/{AD_IOS}", "set_daily_budget", amount="30", currency="USD"), "applies to: campaign"),
    ):
        with pytest.raises(ProposalError, match=expected):
            await site.propose(action)
    assert len(site.api.updates) == sent


async def test_switching_cbo_after_the_proposal_is_stale(site: Site) -> None:
    planned = await site.propose(
        act(f"adgroup/{ADGROUP_IOS}", "set_daily_budget", amount="45", currency="USD")
    )
    approval = site.approvals.approve(planned["action_id"], session_id="sess", reauthenticated=True)
    site.obj("campaign", CAMPAIGN_IOS)["budget_optimize_on"] = True
    outcome = await site.approvals.execute(approval)
    assert outcome.status == "stale"
    assert site.api.updates == []


async def test_each_bid_field_changes_within_the_ad_groups_strategy(site: Site) -> None:
    for entity_id, bid, value, before in (
        (ADGROUP_IOS, "conversion_bid_price", "2.6", "2.35"),
        (ADGROUP_DEEP, "deep_cpa_bid", "10.5", "9.5"),
        (ADGROUP_WEB, "bid_price", "0.9", "0.8"),
        (ADGROUP_ANDROID, "roas_bid", "1.4", "1.2"),
    ):
        planned, status, detail = await site.run(
            act(f"adgroup/{entity_id}", "set_bid_target", field=bid, value=value)
        )
        assert status == "applied", detail
        assert BID_WARNING in planned["warnings"]
        assert site.api.updates[-1] == (
            "adgroup/update/",
            {"advertiser_id": DOCS_ADVERTISER, "adgroup_id": entity_id, bid: float(value)},
        )
        assert [d["field"] for d in planned["diff"]] == [bid]  # the bid type stays
        assert planned["inverse"]["params"] == {"field": bid, "value": before}
        _, status, detail = await site.run(site.undo(planned))
        assert status == "applied", detail
        assert Decimal(str(site.obj("adgroup", entity_id)[bid])) == Decimal(before)
    sent = len(site.api.updates)
    for action, expected in (
        (act(f"adgroup/{ADGROUP_ANDROID}", "set_bid_target", field="roas_bid", value="10.5"), "0.01 and 10"),
        (
            act(f"adgroup/{ADGROUP_ANDROID}", "set_bid_target", field="roas_bid", value="1.23456"),
            "4 decimals",
        ),
        (act(f"adgroup/{ADGROUP_IOS}", "set_bid_target", field="roas_bid", value="2"), "never changed"),
        (act(f"adgroup/{ADGROUP_IOS}", "set_bid_target", field="bid_type", value="2"), "params.field"),
        (
            act(f"campaign/{CAMPAIGN_IOS}", "set_bid_target", field="bid_price", value="2"),
            "applies to: adgroup",
        ),
        (act(f"adgroup/{ADGROUP_IOS}", "set_bid_target", field="conversion_bid_price", value="3.5"), "25%"),
    ):
        with pytest.raises(ProposalError, match=expected):
            await site.propose(action)
    assert len(site.api.updates) == sent


async def test_countries_are_written_as_the_whole_location_ids_list(site: Site) -> None:
    planned, status, detail = await site.run(
        act(f"adgroup/{ADGROUP_DEEP}", "targeting_countries", add=["gb", "TR"])
    )
    assert status == "applied", detail
    assert COUNTRIES_WARNING in planned["warnings"]
    assert {d["field"]: d["after"] for d in planned["diff"]}["countries"] == ["GB", "TR", "US"]
    assert site.api.updates[-1] == (
        "adgroup/update/",
        {"advertiser_id": DOCS_ADVERTISER, "adgroup_id": ADGROUP_DEEP,
         "location_ids": sorted([GB, TR, US, CALIFORNIA])},
    )  # fmt: skip
    _, status, detail = await site.run(site.undo(planned))
    assert status == "applied", detail
    live = await site.connector().live_get(f"adgroup/{ADGROUP_DEEP}")
    assert (live.fields["countries"], live.fields["location_ids"]) == (["US"], [CALIFORNIA, US])
    _, status, detail = await site.run(act(f"adgroup/{ADGROUP_IOS}", "targeting_countries", remove=["TR"]))
    assert status == "applied", detail
    assert site.obj("adgroup", ADGROUP_IOS)["location_ids"] == [US]
    sent = len(site.api.updates)
    for action, expected in (
        (act(f"adgroup/{ADGROUP_IOS}", "targeting_countries", add=["US"]), "already targeted"),
        (act(f"adgroup/{ADGROUP_IOS}", "targeting_countries", remove=["FR"]), "not targeted"),
        (act(f"adgroup/{ADGROUP_IOS}", "targeting_countries", remove=["US"]), "without a location"),
        (act(f"adgroup/{ADGROUP_IOS}", "targeting_countries", add=["BR"]), "does not offer BR"),
        (act(f"adgroup/{ADGROUP_IOS}", "targeting_countries", add=["USA"]), "two-letter"),
        (act(f"campaign/{CAMPAIGN_IOS}", "targeting_countries", add=["FR"]), "applies to: adgroup"),
        (
            act(f"adgroup/{ADGROUP_DEEP}", "targeting_countries", add=["GB", "DE", "FR", "JP", "CA", "TR"]),
            "countries",
        ),
    ):
        with pytest.raises(ProposalError, match=expected):
            await site.propose(action)
    assert len(site.api.updates) == sent


async def test_another_location_change_after_the_proposal_is_stale(site: Site) -> None:
    planned = await site.propose(act(f"adgroup/{ADGROUP_IOS}", "targeting_countries", add=["GB"]))
    approval = site.approvals.approve(planned["action_id"], session_id="sess", reauthenticated=True)
    site.obj("adgroup", ADGROUP_IOS)["location_ids"] = [US]
    outcome = await site.approvals.execute(approval)
    assert outcome.status == "stale"
    assert site.api.updates == []


# --- TikTok's answers ---------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("failure", "expected"),
    [
        ((40002, "Ad group budget cannot be modified when CBO is enabled."), "TikTok refused the change"),
        ((40001, "No permission to operate advertiser."), "management scope"),
        ((40105, "Access token is incorrect or has been revoked."), "write token"),
        ((40100, "Too many requests."), "throttled"),
    ],
)
async def test_a_refusal_fails_with_nothing_applied(
    site: Site, failure: tuple[int, str], expected: str
) -> None:
    site.api.write_failure = failure
    _, status, detail = await site.run(act(f"campaign/{CAMPAIGN_ANDROID}", "set_status", status="paused"))
    assert status == "failed"
    assert expected in (detail or "")
    assert site.obj("campaign", CAMPAIGN_ANDROID)["operation_status"] == "ENABLE"
    assert len(site.api.updates) == 1


async def test_a_transient_code_or_lost_response_is_unknown_never_resent_and_reconciled(site: Site) -> None:
    site.api.write_failure = (51004, "Internal service error, please try again.")
    _, status, _ = await site.run(act(f"adgroup/{ADGROUP_WEB}", "set_status", status="active"))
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
    assert "reconciled_failed" in settled.values()  # the ad group never started
    assert len(site.api.updates) == 2


async def test_an_entity_of_another_advertiser_is_refused_before_anything_is_sent(site: Site) -> None:
    request = DispatchRequest(
        "a1", CONN, SOURCE, "adgroup/999", "adgroup", "set_status", {"status": "paused"},
        {"status": "DISABLE"}, "mia-a1",
    )  # fmt: skip
    with pytest.raises(DispatchRejectedError, match="nothing was sent"):
        await site.connector().apply_write(request)
    mismatch = DispatchRequest(
        "a2", CONN, SOURCE, f"adgroup/{ADGROUP_IOS}", "campaign", "set_status", {"status": "paused"},
        {"status": "DISABLE"}, "mia-a2",
    )  # fmt: skip
    with pytest.raises(DispatchRejectedError, match="nothing was sent"):
        await site.connector().apply_write(mismatch)
    assert site.api.updates == []
