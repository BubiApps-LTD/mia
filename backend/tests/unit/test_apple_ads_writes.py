# SPDX-License-Identifier: AGPL-3.0-only

"""P9.08 acceptance: Apple Ads writes through the real proposal and approval services (fake API only).

- every Apple Ads action type: status of a campaign, an ad group and a keyword; the campaign's daily budget;
  the default bid of a ``MANUAL_CPT`` ad group and a keyword's bid (with the ``MAX_CONVERSIONS`` warning);
  the campaign's countries or regions; keywords added to an ad group; negative keywords added to a campaign
  and an ad group. Each goes propose → approve → one request → read-back ``applied``, and its inverse
  (undo) brings the live state back (an added keyword is paused: the catalog has no keyword delete);
- keyword status in bulk through the ad group (``params.keywords`` / ``params.negative_keywords``);
- partial success: a bulk create where Apple refuses some keywords reads back ``partially_applied``;
- Apple's answers: a refusal is ``failed`` with nothing applied, a server error or a lost response is
  ``unknown`` (reconciled by a live read, never resent); a change after the proposal is ``stale``.
"""

import json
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
from mia.actions.catalog import ACTION_TYPES, entity_kinds
from mia.actions.dispatch import DispatchRejectedError, DispatchRequest
from mia.actions.platforms import WRITE_SPECS
from mia.actions.proposals import ActionInput, ProposalError, ProposalService, Proposer
from mia.actions.store import ActionRecord, ProposalStore
from mia.connectors.apple_ads.connector import AppleAdsConnector
from mia.connectors.apple_ads.fake import (
    ADGROUP_IOS,
    ADGROUP_SKY,
    CAMPAIGN_IOS,
    CAMPAIGN_SKY,
    DOCS_ACCOUNT,
    KEYWORD_RADAR,
    KEYWORD_WEATHER,
    FakeAppleAdsApi,
    docs_credential,
    docs_sample,
)
from mia.connectors.apple_ads.writes import (
    COUNTRIES_WARNING,
    MAX_CONVERSIONS_WARNING,
    SPECS,
    UNDO_ADD_WARNING,
    check_answer,
)
from mia.connectors.base.errors import BadResponse
from mia.connectors.base.http import Response
from mia.connectors.base.live import LiveEntity
from mia.state import open_state, state_path
from mia.state.projects import ProjectStore
from tests.unit.test_action_proposals import enable_writes

CONN = "conn-apple"
PROJECT = "p1"
SOURCE = "apple_ads"
PROPOSER = Proposer("tok-all", None)
KEY = b"k" * 32
KEYWORD_SKY = "1300000003"
"""A keyword with its own bid in the ``MAX_CONVERSIONS`` ad group."""
T0 = datetime(2026, 10, 31, 9, 0, tzinfo=UTC)


class Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> datetime:
        return self.now


@dataclass
class Site:
    engine: Engine
    api: FakeAppleAdsApi
    proposals: ProposalService
    approvals: ApprovalService
    clock: Clock
    after_send: list[Callable[[], None]] = field(default_factory=list)

    def connector(self) -> AppleAdsConnector:
        return AppleAdsConnector(docs_credential(), transport=self.api)

    def obj(self, kind: str, object_id: str) -> dict[str, Any]:
        return self.api.find(kind, object_id)

    async def fields(self, entity: str) -> dict[str, Any]:
        return dict((await self.connector().live_get(entity)).fields)

    async def propose(self, action: ActionInput) -> dict[str, Any]:
        proposal = await self.proposals.propose(PROPOSER, PROJECT, [action], "Test the Apple Ads write.")
        result: dict[str, Any] = proposal["actions"][0]
        return result

    async def run(self, action: ActionInput) -> tuple[dict[str, Any], str, str | None]:
        planned = await self.propose(action)
        approval = self.approvals.approve(planned["action_id"], session_id="sess", reauthenticated=True)
        outcome = await self.approvals.execute(approval)
        return planned, outcome.status, outcome.detail

    def action(self, action_id: str) -> ActionRecord:
        record = ProposalStore(self.engine).action(action_id)
        assert record is not None
        return record

    def undo(self, planned: dict[str, Any]) -> ActionInput:
        inverse = planned["inverse"]
        return ActionInput(SOURCE, planned["entity"], inverse["action_type"], inverse["params"])


@contextmanager
def apple_ads_site(tmp_path: Path) -> Iterator[Site]:
    """Project ``p1`` bound to the fake account's campaigns, writes enabled and allowed."""
    sample = docs_sample()
    sample.keywords.append(
        {"id": int(KEYWORD_SKY), "adGroupId": int(ADGROUP_SKY), "campaignId": int(CAMPAIGN_SKY),
         "adAccountId": int(DOCS_ACCOUNT), "text": "star map", "matchType": "EXACT", "status": "ACTIVE",
         "bid": {"amount": "1.00", "currency": "USD"}, "deleted": False}
    )  # fmt: skip
    api = FakeAppleAdsApi(accounts=[sample])
    clock = Clock()
    engine = open_state(state_path(tmp_path))
    projects = ProjectStore(engine)
    projects.create_project("Alpha", project_id=PROJECT)
    projects.add_connection(CONN, source=SOURCE, level="account", display_name="Apple Ads")
    for campaign_id in (CAMPAIGN_IOS, CAMPAIGN_SKY):
        projects.bind(PROJECT, CONN, "campaign", campaign_id)
    enable_writes(engine, CONN)

    async def live_read(connection_id: str, source: str, entity: str) -> LiveEntity:
        assert (connection_id, source) == (CONN, SOURCE)
        result: LiveEntity = await AppleAdsConnector(docs_credential(), transport=api).live_get(entity)
        return result

    after_send: list[Callable[[], None]] = []

    async def dispatch(request: DispatchRequest) -> None:
        await AppleAdsConnector(docs_credential(), transport=api).apply_write(request)
        for hook in after_send:
            hook()

    proposals = ProposalService(lambda: engine, live_read, lambda s, c: None, clock=clock)
    approvals = ApprovalService(
        lambda: engine, live_read, lambda s, c: None, dispatch, lambda: KEY, clock=clock
    )
    rules = proposals.guardrails()
    rules.set_master_switch(True, actor="test")
    for action_type in ACTION_TYPES:
        if entity_kinds(action_type, SOURCE):
            rules.set_enabled(SOURCE, action_type, True, actor="test")
    rules.set_budget_ceiling(CONN, f"campaign/{CAMPAIGN_IOS}", "100", "USD", actor="test")
    rules.set_budget_ceiling(CONN, f"campaign/{CAMPAIGN_SKY}", "100", "USD", actor="test")
    rules.set_account_limit(CONN, "500", "USD", actor="test")
    try:
        yield Site(engine, api, proposals, approvals, clock, after_send)
    finally:
        engine.dispose()


@pytest.fixture
def site(tmp_path: Path) -> Iterator[Site]:
    with apple_ads_site(tmp_path) as built:
        yield built


def act(entity: str, action_type: str, **params: Any) -> ActionInput:
    return ActionInput(SOURCE, entity, action_type, params)


# --- the catalog --------------------------------------------------------------------------------------------


def test_every_apple_ads_action_type_of_the_catalog_has_a_spec() -> None:
    catalog = {(SOURCE, a) for a in ACTION_TYPES if entity_kinds(a, SOURCE)}
    assert set(SPECS) == catalog
    assert len(catalog) == 6
    assert all(WRITE_SPECS[key] is spec for key, spec in SPECS.items())


# --- status -------------------------------------------------------------------------------------------------


async def test_status_of_a_campaign_an_ad_group_and_a_keyword_is_applied_and_undone(site: Site) -> None:
    planned, status, detail = await site.run(act(f"campaign/{CAMPAIGN_IOS}", "set_status", status="paused"))
    assert status == "applied", detail
    assert planned["diff"] == [{"field": "status", "before": "ENABLED", "after": "PAUSED"}]
    assert site.api.writes == [("PUT", f"campaigns/{CAMPAIGN_IOS}", {"status": "PAUSED"})]  # no wrapper
    _, status, detail = await site.run(site.undo(planned))
    assert status == "applied", detail
    assert site.obj("campaigns", CAMPAIGN_IOS)["status"] == "ENABLED"
    planned, status, detail = await site.run(act(f"adgroup/{ADGROUP_IOS}", "set_status", status="paused"))
    assert status == "applied", detail
    assert site.api.writes[-1] == ("PUT", f"adgroups/{ADGROUP_IOS}", {"status": "PAUSED"})
    planned, status, detail = await site.run(act(f"keyword/{KEYWORD_WEATHER}", "set_status", status="paused"))
    assert status == "applied", detail
    assert site.api.writes[-1] == ("PUT", f"keywords/{KEYWORD_WEATHER}", {"status": "PAUSED"})
    assert planned["inverse"] == {"action_type": "set_status", "params": {"status": "active"}}
    _, status, detail = await site.run(site.undo(planned))
    assert status == "applied", detail
    assert site.obj("keywords", KEYWORD_WEATHER)["status"] == "ACTIVE"


async def test_starting_a_paused_campaign_counts_its_daily_budget(site: Site) -> None:
    planned, status, detail = await site.run(act(f"campaign/{CAMPAIGN_SKY}", "set_status", status="active"))
    assert status == "applied", detail
    assert any(c["rule"] == "start_paused_entity" for c in planned["guardrails"])
    assert site.obj("campaigns", CAMPAIGN_SKY)["status"] == "ENABLED"
    with pytest.raises(ProposalError, match="already ENABLED"):
        await site.propose(act(f"campaign/{CAMPAIGN_SKY}", "set_status", status="active"))


async def test_keyword_status_in_bulk_through_the_ad_group(site: Site) -> None:
    keywords = [{"text": "Weather  App", "match_type": "exact"}]
    planned, status, detail = await site.run(
        act(f"adgroup/{ADGROUP_IOS}", "set_status", status="paused", keywords=keywords)
    )
    assert status == "applied", detail
    assert site.api.writes[-1] == (
        "POST", "keywords/bulk-update",
        {"items": [{"correlationId": "1", "data": {"id": int(KEYWORD_WEATHER), "status": "PAUSED"}}]},
    )  # fmt: skip
    assert site.obj("adgroups", ADGROUP_IOS)["status"] == "ENABLED"  # the ad group itself is untouched
    assert [d["field"] for d in planned["diff"]] == ["keyword:EXACT:weather app"]
    for action, expected in (
        (act(f"adgroup/{ADGROUP_IOS}", "set_status", status="paused", keywords=keywords), "already PAUSED"),
        (
            act(f"adgroup/{ADGROUP_IOS}", "set_status", status="paused",
                keywords=[{"text": "snow", "match_type": "EXACT"}]),
            "is not a keyword of this adgroup",
        ),
        (
            act(f"campaign/{CAMPAIGN_IOS}", "set_status", status="paused", keywords=keywords),
            "applies to an adgroup",
        ),
    ):  # fmt: skip
        with pytest.raises(ProposalError, match=expected):
            await site.propose(action)


# --- budget, bids, countries --------------------------------------------------------------------------------


async def test_the_daily_budget_of_a_campaign_is_applied_and_undone(site: Site) -> None:
    planned, status, detail = await site.run(
        act(f"campaign/{CAMPAIGN_IOS}", "set_daily_budget", amount="60", currency="USD")
    )
    assert status == "applied", detail
    assert site.api.writes[-1] == (
        "PUT", f"campaigns/{CAMPAIGN_IOS}",
        {"dailyBudget": {"value": {"amount": "60", "currency": "USD"}}},
    )  # fmt: skip
    assert planned["inverse"] == {
        "action_type": "set_daily_budget",
        "params": {"amount": "50", "currency": "USD"},
    }
    _, status, detail = await site.run(site.undo(planned))
    assert status == "applied", detail
    assert site.obj("campaigns", CAMPAIGN_IOS)["dailyBudget"]["value"] == {"amount": "50", "currency": "USD"}
    sent = len(site.api.writes)
    for action, expected in (
        (act(f"campaign/{CAMPAIGN_IOS}", "set_daily_budget", amount="55.005", currency="USD"), "2 decimals"),
        (act(f"campaign/{CAMPAIGN_IOS}", "set_daily_budget", amount="55", currency="EUR"), "USD"),
        (act(f"campaign/{CAMPAIGN_IOS}", "set_daily_budget", amount="80", currency="USD"), "30%"),
        (
            act(f"adgroup/{ADGROUP_IOS}", "set_daily_budget", amount="55", currency="USD"),
            "applies to: campaign",
        ),
    ):
        with pytest.raises(ProposalError, match=expected):
            await site.propose(action)
    assert len(site.api.writes) == sent


async def test_ad_group_default_bid_only_under_manual_cpt_and_keyword_bids(site: Site) -> None:
    planned, status, detail = await site.run(
        act(f"adgroup/{ADGROUP_IOS}", "set_bid_target", field="bid", value="1.80")
    )
    assert status == "applied", detail
    assert site.api.writes[-1] == (
        "PUT", f"adgroups/{ADGROUP_IOS}",
        {"bidStrategy": {"bidStrategyType": "MANUAL_CPT", "bid": {"amount": "1.8", "currency": "USD"}}},
    )  # fmt: skip
    _, status, detail = await site.run(site.undo(planned))
    assert status == "applied", detail
    assert site.obj("adgroups", ADGROUP_IOS)["bidStrategy"]["bid"] == {"amount": "1.5", "currency": "USD"}
    with pytest.raises(ProposalError, match="MAX_CONVERSIONS; MIA changes the default bid"):
        await site.propose(act(f"adgroup/{ADGROUP_SKY}", "set_bid_target", field="bid", value="1.10"))
    planned, status, detail = await site.run(
        act(f"keyword/{KEYWORD_WEATHER}", "set_bid_target", field="bid", value="2.50")
    )
    assert status == "applied", detail
    assert planned["warnings"] == []
    assert site.api.writes[-1] == (
        "PUT", f"keywords/{KEYWORD_WEATHER}", {"bid": {"amount": "2.5", "currency": "USD"}},
    )  # fmt: skip
    with pytest.raises(ProposalError, match="no bid of its own"):
        await site.propose(act(f"keyword/{KEYWORD_RADAR}", "set_bid_target", field="bid", value="1.00"))
    with pytest.raises(ProposalError, match=r"params\.field must be bid"):
        await site.propose(act(f"keyword/{KEYWORD_WEATHER}", "set_bid_target", field="cpa_goal", value="2"))


async def test_a_keyword_bid_under_max_conversions_carries_the_warning(site: Site) -> None:
    planned, status, detail = await site.run(
        act(f"keyword/{KEYWORD_SKY}", "set_bid_target", field="bid", value="1.10")
    )
    assert planned["warnings"] == [MAX_CONVERSIONS_WARNING]
    assert status == "applied", detail


async def test_countries_or_regions_of_a_campaign(site: Site) -> None:
    planned, status, detail = await site.run(
        act(f"campaign/{CAMPAIGN_IOS}", "targeting_countries", add=["gb"], remove=["TR"])
    )
    assert status == "applied", detail
    assert COUNTRIES_WARNING in planned["warnings"]
    assert site.api.writes[-1] == (
        "PUT", f"campaigns/{CAMPAIGN_IOS}",
        {"targeting": {"countryOrRegion": {"include": ["GB", "US"]}}},
    )  # fmt: skip
    _, status, detail = await site.run(site.undo(planned))
    assert status == "applied", detail
    assert (await site.fields(f"campaign/{CAMPAIGN_IOS}"))["countries"] == ["TR", "US"]
    with pytest.raises(ProposalError, match="without a country"):
        await site.propose(act(f"campaign/{CAMPAIGN_SKY}", "targeting_countries", remove=["GB"]))
    with pytest.raises(ProposalError, match="already targeted"):
        await site.propose(act(f"campaign/{CAMPAIGN_SKY}", "targeting_countries", add=["GB"]))


# --- keywords and negative keywords -------------------------------------------------------------------------


NEW_KEYWORDS = [
    {"text": "rain alert", "match_type": "exact", "bid": "1.20"},
    {"text": "storm tracker", "match_type": "BROAD"},
]


async def test_keywords_added_to_an_ad_group_in_one_request_and_paused_by_undo(site: Site) -> None:
    planned, status, detail = await site.run(
        act(f"adgroup/{ADGROUP_IOS}", "keywords_add", keywords=NEW_KEYWORDS)
    )
    assert status == "applied", detail
    assert UNDO_ADD_WARNING in planned["warnings"]
    assert [w[:2] for w in site.api.writes] == [("POST", "keywords/bulk-create")]
    parent = {"campaignId": int(CAMPAIGN_IOS), "adGroupId": int(ADGROUP_IOS)}
    usd = {"currency": "USD"}
    assert site.api.writes[0][2] == {"items": [
        {"correlationId": "1", "data": {**parent, "text": "rain alert", "matchType": "EXACT",
                                        "status": "ACTIVE", "bid": {"amount": "1.2", **usd}}},
        {"correlationId": "2", "data": {**parent, "text": "storm tracker", "matchType": "BROAD",
                                        "status": "ACTIVE"}},
    ]}  # fmt: skip
    assert planned["inverse"] == {
        "action_type": "set_status",
        "params": {
            "status": "paused",
            "keywords": [
                {"text": "rain alert", "match_type": "EXACT"},
                {"text": "storm tracker", "match_type": "BROAD"},
            ],
        },
    }
    fields = await site.fields(f"adgroup/{ADGROUP_IOS}")
    assert fields["keyword:EXACT:rain alert"] == {"status": "ACTIVE", "bid": Decimal("1.200000000")}
    _, status, detail = await site.run(site.undo(planned))
    assert status == "applied", detail
    fields = await site.fields(f"adgroup/{ADGROUP_IOS}")
    assert fields["keyword:BROAD:storm tracker"]["status"] == "PAUSED"
    with pytest.raises(ProposalError, match="already has EXACT 'rain alert' \\(PAUSED\\)"):
        await site.propose(act(f"adgroup/{ADGROUP_IOS}", "keywords_add", keywords=NEW_KEYWORDS[:1]))


async def test_keywords_add_refuses_bad_lists_and_more_than_the_guardrail(site: Site) -> None:
    group = f"adgroup/{ADGROUP_IOS}"
    for keywords, expected in (
        ([], "non-empty list"),
        ([{"text": "a", "match_type": "phrase"}], "exact or broad"),
        ([{"text": "x" * 81, "match_type": "EXACT"}], "1 to 80 characters"),
        ([{"text": "Rain", "match_type": "EXACT"}, {"text": "rain", "match_type": "exact"}], "twice"),
        ([{"text": "weather app", "match_type": "EXACT"}], "already has"),
        ([{"text": f"kw {n}", "match_type": "EXACT"} for n in range(51)], "51 keywords added exceed"),
    ):
        with pytest.raises(ProposalError, match=expected):
            await site.propose(act(group, "keywords_add", keywords=keywords))
    with pytest.raises(ProposalError, match="applies to: adgroup"):
        await site.propose(act(f"campaign/{CAMPAIGN_IOS}", "keywords_add", keywords=NEW_KEYWORDS))
    assert site.api.writes == []


async def test_a_keyword_bid_on_a_max_conversions_ad_group_add_carries_the_warning(site: Site) -> None:
    planned = await site.propose(act(f"adgroup/{ADGROUP_SKY}", "keywords_add", keywords=NEW_KEYWORDS))
    assert MAX_CONVERSIONS_WARNING in planned["warnings"]


async def test_a_bulk_add_apple_refuses_in_part_is_partially_applied(site: Site) -> None:
    site.api.refuse_texts = frozenset({"storm tracker"})
    _, status, detail = await site.run(act(f"adgroup/{ADGROUP_IOS}", "keywords_add", keywords=NEW_KEYWORDS))
    assert status == "partially_applied", detail
    assert "applied keyword:EXACT:rain alert; not applied keyword:BROAD:storm tracker" in (detail or "")
    assert len(site.api.writes) == 1


async def test_the_undo_of_a_partial_keyword_add_pauses_only_what_was_added(site: Site) -> None:
    """P9 review r1: the undo of a partially applied add names only the keywords Apple created."""
    group = f"adgroup/{ADGROUP_IOS}"
    site.api.refuse_texts = frozenset({"storm tracker"})
    planned, status, detail = await site.run(act(group, "keywords_add", keywords=NEW_KEYWORDS))
    assert status == "partially_applied", detail
    with pytest.raises(ProposalError, match="'storm tracker' is not a keyword"):
        await site.propose(site.undo(planned))  # the stored inverse names the refused keyword too
    undo = await site.proposals.undo_input(site.action(planned["action_id"]))
    assert undo.params == {"status": "paused", "keywords": [{"text": "rain alert", "match_type": "EXACT"}]}
    _, status, detail = await site.run(undo)
    assert status == "applied", detail
    assert (await site.fields(group))["keyword:EXACT:rain alert"]["status"] == "PAUSED"

    site.api.refuse_texts = frozenset({"free storm"})
    negatives = [{"text": "free radar", "match_type": "EXACT"}, {"text": "free storm", "match_type": "EXACT"}]
    planned, status, detail = await site.run(act(group, "negative_keywords_add", keywords=negatives))
    assert status == "partially_applied", detail
    undo = await site.proposals.undo_input(site.action(planned["action_id"]))
    assert undo.params == {"status": "paused", "negative_keywords": negatives[:1]}
    _, status, detail = await site.run(undo)
    assert status == "applied", detail
    assert (await site.fields(group))["negative_keyword:EXACT:free radar"] == "PAUSED"

    planned, status, _ = await site.run(act(f"campaign/{CAMPAIGN_IOS}", "set_status", status="paused"))
    assert status == "applied"
    undo = await site.proposals.undo_input(site.action(planned["action_id"]))
    assert (undo.action_type, undo.params) == ("set_status", {"status": "active"})


async def test_negative_keywords_on_a_campaign_and_an_ad_group_are_added_and_paused_by_undo(
    site: Site,
) -> None:
    for entity, parent in (
        (f"campaign/{CAMPAIGN_IOS}", {"campaignId": int(CAMPAIGN_IOS)}),
        (f"adgroup/{ADGROUP_IOS}", {"campaignId": int(CAMPAIGN_IOS), "adGroupId": int(ADGROUP_IOS)}),
    ):
        planned, status, detail = await site.run(
            act(entity, "negative_keywords_add", keywords=[{"text": "Free Radar", "match_type": "exact"}])
        )
        assert status == "applied", detail
        assert site.api.writes[-1] == (
            "POST", "negative-keywords/bulk-create",
            {"items": [{"correlationId": "1",
                        "data": {**parent, "text": "Free Radar", "matchType": "EXACT", "status": "ACTIVE"}}]},
        )  # fmt: skip
        assert planned["diff"] == [
            {"field": "negative_keyword:EXACT:free radar", "before": None, "after": "ACTIVE"}
        ]
        _, status, detail = await site.run(site.undo(planned))
        assert status == "applied", detail
        assert site.api.writes[-1][:2] == ("POST", "negative-keywords/bulk-update")
        assert (await site.fields(entity))["negative_keyword:EXACT:free radar"] == "PAUSED"
    # the documented sample's campaign-level negative is not the ad group's, and the other way round
    with pytest.raises(ProposalError, match="already has the negative keyword BROAD 'free weather'"):
        await site.propose(
            act(f"campaign/{CAMPAIGN_IOS}", "negative_keywords_add",
                keywords=[{"text": "free weather", "match_type": "BROAD"}])
        )  # fmt: skip
    _, status, detail = await site.run(
        act(
            f"adgroup/{ADGROUP_IOS}",
            "negative_keywords_add",
            keywords=[{"text": "free weather", "match_type": "BROAD"}],
        )
    )
    assert status == "applied", detail


# --- staleness and Apple's answers --------------------------------------------------------------------------


async def test_a_budget_change_in_apple_ads_after_the_proposal_is_stale(site: Site) -> None:
    planned = await site.propose(
        act(f"campaign/{CAMPAIGN_IOS}", "set_daily_budget", amount="55", currency="USD")
    )
    approval = site.approvals.approve(planned["action_id"], session_id="sess", reauthenticated=True)
    site.obj("campaigns", CAMPAIGN_IOS)["dailyBudget"] = {"value": {"amount": "45", "currency": "USD"}}
    outcome = await site.approvals.execute(approval)
    assert outcome.status == "stale"
    assert site.api.writes == []


async def test_another_keywords_change_is_not_staleness_for_an_add(site: Site) -> None:
    planned = await site.propose(act(f"adgroup/{ADGROUP_IOS}", "keywords_add", keywords=NEW_KEYWORDS))
    approval = site.approvals.approve(planned["action_id"], session_id="sess", reauthenticated=True)
    site.obj("keywords", KEYWORD_WEATHER)["bid"] = {"amount": "2.30", "currency": "USD"}
    outcome = await site.approvals.execute(approval)
    assert outcome.status == "applied", outcome.detail


@pytest.mark.parametrize(
    ("failure", "expected"),
    [
        ((400, "INVALID_ATTRIBUTE", "Invalid status"), "Apple Ads refused the change"),
        ((403, "FORBIDDEN", "Insufficient role"), "API Read & Write role"),
        ((401, "UNAUTHORIZED", "Invalid token"), "write access token"),
        ((429, "TOO_MANY_REQUESTS", "Slow down"), "throttled"),
    ],
)
async def test_a_refusal_fails_with_nothing_applied(
    site: Site, failure: tuple[int, str, str], expected: str
) -> None:
    site.api.write_failure = failure
    _, status, detail = await site.run(act(f"campaign/{CAMPAIGN_IOS}", "set_status", status="paused"))
    assert status == "failed"
    assert expected in (detail or "")
    assert site.obj("campaigns", CAMPAIGN_IOS)["status"] == "ENABLED"
    assert len(site.api.writes) == 1


async def test_a_server_error_or_lost_response_is_unknown_never_resent_and_reconciled(site: Site) -> None:
    site.api.write_failure = (500, "INTERNAL_ERROR", "Try again")
    _, status, _ = await site.run(act(f"adgroup/{ADGROUP_SKY}", "set_status", status="active"))
    assert status == "unknown"
    site.api.write_failure = None
    site.api.answer_after_apply = 503
    planned, status, _ = await site.run(act(f"campaign/{CAMPAIGN_IOS}", "set_status", status="paused"))
    assert status == "unknown"
    assert len(site.api.writes) == 2  # neither was retried
    with pytest.raises(ProposalError, match="unknown outcome"):
        await site.propose(act(f"campaign/{CAMPAIGN_IOS}", "set_status", status="active"))
    settled = {o.action_id: o.status for o in await site.approvals.reconcile()}
    assert settled[planned["action_id"]] == "reconciled_applied"
    assert "reconciled_failed" in settled.values()  # the ad group never started
    assert len(site.api.writes) == 2


async def test_an_object_of_another_account_is_refused_before_anything_is_sent(site: Site) -> None:
    request = DispatchRequest(
        "a1", CONN, SOURCE, "campaign/999", "campaign", "set_status", {"status": "paused"},
        {"status": "PAUSED"}, "mia-a1",
    )  # fmt: skip
    with pytest.raises(DispatchRejectedError, match="nothing was sent"):
        await site.connector().apply_write(request)
    assert site.api.writes == []


# --- the Platform API write shape (P11.23) ------------------------------------------------------------------


async def test_the_campaign_management_v5_write_shapes_are_refused_by_the_platform_api(site: Site) -> None:
    """P11.23: the P9.08 bodies (a campaign update wrapped in ``campaign``, nested keyword paths, ``data``
    lists) are not the Platform API's; the fake refuses them the way the real API refuses an unknown field."""
    connector = site.connector()
    client = connector.client()
    headers = {
        "Authorization": await connector.tokens().bearer(client),
        "X-AP-Context": f"adAccountId={DOCS_ACCOUNT}",
        "Content-Type": "application/json",
    }
    base = "https://api.ads.apple.com/v1"
    for method, path, body, status in (
        ("PUT", f"campaigns/{CAMPAIGN_IOS}", {"campaign": {"status": "PAUSED"}}, 400),
        ("PUT", f"campaigns/{CAMPAIGN_IOS}",
         {"status": "PAUSED", "clearGeoTargetingOnCountryOrRegionChange": False}, 400),
        ("POST", f"adgroups/{ADGROUP_IOS}/keywords",
         {"data": [{"text": "rain alert", "matchType": "EXACT", "status": "ACTIVE"}]}, 404),
        ("POST", "keywords/bulk-create",
         {"data": [{"text": "rain alert", "matchType": "EXACT", "status": "ACTIVE"}]}, 400),
        ("POST", "keywords/bulk-create",
         {"items": [{"correlationId": "1", "data": {"adGroupId": int(ADGROUP_IOS), "text": "rain alert",
                                                    "matchType": "EXACT", "status": "ACTIVE"}}]}, 400),
        ("PUT", f"adgroups/{ADGROUP_IOS}/negative-keywords",
         {"data": [{"id": 1, "status": "PAUSED"}]}, 404),
    ):  # fmt: skip
        content = json.dumps(body).encode()
        response = await client.send_once(method, f"{base}/{path}", headers=headers, content=content)
        assert response.status == status, (method, path, body)
    assert site.obj("campaigns", CAMPAIGN_IOS)["status"] == "ENABLED"
    assert "keyword:EXACT:rain alert" not in await site.fields(f"adgroup/{ADGROUP_IOS}")


async def test_the_legacy_update_field_names_are_refused_by_the_platform_api(site: Site) -> None:
    """P11.26: the real API holds a campaign's budget in ``dailyBudget.value``, its countries in
    ``targeting.countryOrRegion.include``, an ad group's bid in ``bidStrategy.bid`` and a keyword's in
    ``bid``; the legacy update names are refused (nothing changes) and the probed ones are applied, with the
    ``bidStrategy`` keys MIA does not send (``bidStrategyGoal``) kept."""
    connector = site.connector()
    client = connector.client()
    headers = {
        "Authorization": await connector.tokens().bearer(client),
        "X-AP-Context": f"adAccountId={DOCS_ACCOUNT}",
        "Content-Type": "application/json",
    }
    base = "https://api.ads.apple.com/v1"
    usd = {"amount": "3", "currency": "USD"}
    campaign, group = f"campaigns/{CAMPAIGN_IOS}", f"adgroups/{ADGROUP_IOS}"
    keyword = f"keywords/{KEYWORD_WEATHER}"
    parent = {"campaignId": int(CAMPAIGN_IOS), "adGroupId": int(ADGROUP_IOS)}
    before = json.dumps([site.obj("campaigns", CAMPAIGN_IOS), site.obj("adgroups", ADGROUP_IOS),
                         site.obj("keywords", KEYWORD_WEATHER)], sort_keys=True)  # fmt: skip
    bodies: list[tuple[str, str, dict[str, Any], int]] = [
        ("PUT", campaign, {"dailyBudgetAmount": usd}, 400),
        ("PUT", campaign, {"countriesOrRegions": ["GB"]}, 400),
        ("PUT", campaign, {"dailyBudget": usd}, 400),
        ("PUT", campaign, {"targeting": {"countryOrRegion": ["GB"]}}, 400),
        ("PUT", campaign, {"targeting": {"countryOrRegion": {"include": []}}}, 400),
        ("PUT", group, {"defaultBidAmount": usd}, 400),
        ("PUT", group, {"bidStrategy": {"bidStrategyType": "MAX_CONVERSIONS", "bid": usd}}, 400),
        ("PUT", keyword, {"bidAmount": usd}, 400),
        ("POST", "keywords/bulk-create",
         {"items": [{"correlationId": "1", "data": {**parent, "text": "rain alert", "matchType": "EXACT",
                                                    "status": "ACTIVE", "bidAmount": usd}}]}, 400),
    ]  # fmt: skip
    for method, path, body, status in bodies:
        content = json.dumps(body).encode()
        response = await client.send_once(method, f"{base}/{path}", headers=headers, content=content)
        assert response.status == status, (method, path, body)
    after = json.dumps([site.obj("campaigns", CAMPAIGN_IOS), site.obj("adgroups", ADGROUP_IOS),
                        site.obj("keywords", KEYWORD_WEATHER)], sort_keys=True)  # fmt: skip
    assert after == before
    site.obj("adgroups", ADGROUP_IOS)["bidStrategy"]["bidStrategyGoal"] = None
    applied: list[tuple[str, dict[str, Any]]] = [
        (campaign, {"dailyBudget": {"value": usd}, "targeting": {"countryOrRegion": {"include": ["GB"]}}}),
        (group, {"bidStrategy": {"bidStrategyType": "MANUAL_CPT", "bid": usd}}),
        (keyword, {"bid": usd}),
    ]
    for path, body in applied:
        content = json.dumps(body).encode()
        response = await client.send_once("PUT", f"{base}/{path}", headers=headers, content=content)
        assert response.status == 200, (path, body)
    fields = await site.fields(f"campaign/{CAMPAIGN_IOS}")
    assert (fields["daily_budget"], fields["countries"]) == (Decimal("3.000000000"), ["GB"])
    strategy = site.obj("adgroups", ADGROUP_IOS)["bidStrategy"]
    assert strategy == {"bidStrategyType": "MANUAL_CPT", "bid": usd, "bidStrategyGoal": None}
    assert site.obj("keywords", KEYWORD_WEATHER)["bid"] == usd


def test_a_write_answer_is_the_platform_api_result_envelope() -> None:
    check_answer(Response(200, {"result": {"id": 1, "status": "PAUSED"}}, {}))
    check_answer(Response(200, json.dumps({"result": {"items": []}}).encode(), {}))
    bodies: tuple[object, ...] = ({"data": {"id": 1}}, [], b"not json", None)
    for body in bodies:
        with pytest.raises(BadResponse, match="result"):
            check_answer(Response(200, body, {}))  # type: ignore[arg-type]


async def test_a_status_write_updates_the_serving_and_display_status(site: Site) -> None:
    """P24.89: a status write on the fake moves the derived ``servingStatus`` and ``displayStatus`` the way
    the seeded records hold them: PAUSED reads NOT_RUNNING / PAUSED, ENABLED reads RUNNING / RUNNING."""
    connector = site.connector()
    client = connector.client()
    headers = {
        "Authorization": await connector.tokens().bearer(client),
        "X-AP-Context": f"adAccountId={DOCS_ACCOUNT}",
        "Content-Type": "application/json",
    }
    base = "https://api.ads.apple.com/v1"
    expected = (("PAUSED", "NOT_RUNNING", "PAUSED"), ("ENABLED", "RUNNING", "RUNNING"))
    for kind, object_id, entity in (
        ("campaigns", CAMPAIGN_IOS, f"campaign/{CAMPAIGN_IOS}"),
        ("adgroups", ADGROUP_IOS, f"adgroup/{ADGROUP_IOS}"),
    ):
        for status, serving, display in expected:
            content = json.dumps({"status": status}).encode()
            url = f"{base}/{kind}/{object_id}"
            response = await client.send_once("PUT", url, headers=headers, content=content)
            assert response.status == 200, (kind, status)
            obj = site.obj(kind, object_id)
            assert (obj["status"], obj["servingStatus"], obj["displayStatus"]) == (status, serving, display)
            fields = await site.fields(entity)
            assert (fields["status"], fields["serving_status"]) == (status, serving)
