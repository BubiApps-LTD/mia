# SPDX-License-Identifier: AGPL-3.0-only

"""P9.10 acceptance: the ``manual_required`` fallback (docs/writes/approval-engine.md#as-built-p910).

Against a real ``state.sqlite``, the real approval service and a fake ad platform (U-02, S-05):

- an action the platform does not allow over its API is ``manual_required`` with its lock released, and the
  service gives a direct link into the platform UI built from the connection's account and the entity;
- verification only reads: a read-back that does not match yet (none or some fields) keeps the step open
  and is audited with the panel session as actor; once the user applied the change in the platform UI the
  read-back makes it ``applied``, and its undo is available like any applied action;
- a step can be closed as ``cancelled``, expires after 24 hours (then it reserves no limit), and no other
  status can be verified or closed;
- the panel API: the review carries ``manual_link``, ``verify-manual`` and ``dismiss-manual`` need a session
  and a CSRF token; the platform links of all four ad networks.
"""

from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from mia.actions.approval import ApprovalError, ApprovalService
from mia.actions.guardrails import reservation
from mia.actions.links import HOMES, platform_link
from mia.app import create_app
from mia.connectors.apple_ads.connector import AppleAdsConnector
from mia.connectors.google_ads.connector import GoogleAdsConnector
from mia.connectors.meta_ads.connector import MetaAdsConnector
from mia.connectors.tiktok_ads.connector import TikTokAdsConnector
from tests.unit.test_action_proposals import ALL, CONN
from tests.unit.test_approval_service import (
    KEY,
    PAUSE_C1,
    SESSION,
    TWO_FIELDS_S1,
    Site,
    approved,
    site,  # noqa: F401 - the fixture
    status,
    unreleased,
)
from tests.unit.test_panel_actions_api import Panel, panel  # noqa: F401 - the fixture

OTHER_SESSION = "sess-other"
LINK = "https://adsmanager.facebook.com/adsmanager/manage/campaigns?act=42&selected_campaign_ids=c1"


async def manual(site: Site, action: Any = PAUSE_C1) -> str:  # noqa: F811
    action_id, approval = await approved(site, action)
    site.platform.fault = "manual"
    outcome = await site.approvals.execute(approval)
    assert outcome.status == "manual_required"
    assert "apply it in the platform UI" in (outcome.detail or "")
    return action_id


def linked(site: Site) -> ApprovalService:  # noqa: F811
    async def ui_link(connection_id: str, source: str, entity: str, campaign_id: str) -> str | None:
        assert (connection_id, source) == (CONN, "meta_ads")
        return platform_link(source, "42", entity, campaign_id)

    return ApprovalService(
        lambda: site.engine,
        site.platform.live_read,
        lambda s, c: None,
        site.platform.dispatch,
        lambda: KEY,
        specs=site.approvals._specs,
        clock=site.clock,
        ui_link=ui_link,
    )


def events(site: Site, action_id: str) -> list[tuple[str | None, str, str, str | None]]:  # noqa: F811
    return [(e.from_status, e.to_status, e.actor, e.detail) for e in site.store().events([action_id])]


async def test_a_manual_step_has_a_direct_link_and_sends_nothing(site: Site) -> None:  # noqa: F811
    action_id = await manual(site)
    assert unreleased(site) == []  # the entity is not locked by a manual step
    assert site.platform.entities["campaign/c1"]["status"] == "ACTIVE"
    assert await linked(site).manual_link(action_id) == LINK
    assert await site.approvals.manual_link(action_id) is None  # no link source configured
    (pending,) = await _pending(site)
    assert await linked(site).manual_link(pending) is None  # only a manual step has a link


async def _pending(site: Site) -> list[str]:  # noqa: F811
    result = await site.proposals.propose(ALL, "p1", [TWO_FIELDS_S1], "why")
    return [a["action_id"] for a in result["actions"]]


async def test_verification_reads_back_and_applies_only_when_every_field_holds(site: Site) -> None:  # noqa: F811
    action_id = await manual(site, TWO_FIELDS_S1)
    sent = len(site.platform.sent)
    reads = len(site.platform.reads)

    outcome = await site.approvals.verify_manual(action_id, session_id=SESSION)
    assert outcome.status == "manual_required"
    assert "shows no change yet (countries, daily_budget)" in (outcome.detail or "")

    site.platform.entities["adset/s1"]["daily_budget"] = "41.00"  # the user changed one field in the UI
    outcome = await site.approvals.verify_manual(action_id, session_id=SESSION)
    assert outcome.status == "manual_required"
    assert "daily_budget applied, countries not yet" in (outcome.detail or "")

    site.platform.entities["adset/s1"]["countries"] = "DE,FR"  # ... and then the other
    outcome = await site.approvals.verify_manual(action_id, session_id=SESSION)
    assert outcome.status == "applied"
    assert "applied manually in the platform UI" in (outcome.detail or "")
    assert status(site, action_id) == "applied"
    assert len(site.platform.sent) == sent  # verification never sends anything
    assert len(site.platform.reads) == reads + 3

    trail = events(site, action_id)
    notes = [e for e in trail if e[0] == e[1] == "manual_required"]
    assert len(notes) == 2
    assert all(e[2] == f"panel:{SESSION}" for e in notes)
    assert trail[-1][:3] == ("manual_required", "applied", f"panel:{SESSION}")
    # a repeat after a lost answer returns the same applied result; it reads and records nothing
    again = await site.approvals.verify_manual(action_id, session_id=OTHER_SESSION)
    assert again == outcome
    assert len(site.platform.reads) == reads + 3
    assert events(site, action_id) == trail
    with pytest.raises(ApprovalError, match="the action is applied; only a manual step"):
        site.approvals.dismiss_manual(action_id, session_id=SESSION)  # an applied step is not closed again


async def test_a_retry_overlapping_the_verification_that_applied_returns_its_result(
    site: Site,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # P17 review round 1 (P17F-r0-3): the retry's lookup of a stored result runs while the original
    # verification is still finishing (the step is open), and the original commits "applied" before the
    # retry checks the step. The retry returns the stored applied result instead of refusing the step.
    from mia.actions.manual import ManualSteps

    action_id = await manual(site, TWO_FIELDS_S1)
    site.platform.entities["adset/s1"].update({"daily_budget": "41.00", "countries": "DE,FR"})
    outcome = await site.approvals.verify_manual(action_id, session_id=SESSION)
    assert outcome.status == "applied"
    trail, reads = events(site, action_id), len(site.platform.reads)
    real = ManualSteps.verified
    calls: list[str] = []

    def before_the_commit(self: ManualSteps, action: str) -> object:
        calls.append(action)
        return None if len(calls) == 1 else real(self, action)  # the first lookup ran before the commit

    monkeypatch.setattr(ManualSteps, "verified", before_the_commit)
    again = await site.approvals.verify_manual(action_id, session_id=OTHER_SESSION)
    assert again == outcome
    assert len(site.platform.reads) == reads
    assert events(site, action_id) == trail


async def test_an_overlapping_verification_that_closes_second_returns_the_stored_result(
    site: Site,  # noqa: F811
) -> None:
    # P17 review round 2 (P17F-r1-P17-05): two verifications both see the step open and both read back a
    # match. The other one commits "applied" first; this one reaches the closing after that commit. It
    # returns the stored applied result (the same detail as a later retry), not "moved meanwhile".
    action_id = await manual(site, TWO_FIELDS_S1)
    site.platform.entities["adset/s1"].update({"daily_budget": "41.00", "countries": "DE,FR"})
    other: list[Any] = []
    reads = 0

    async def overlapped(connection_id: str, source: str, entity: str) -> Any:
        nonlocal reads
        reads += 1
        if reads == 1:  # the other verification runs to its commit while this one reads back
            other.append(await site.approvals.verify_manual(action_id, session_id=OTHER_SESSION))
        site.clock.now += timedelta(seconds=1)  # this read-back is later, so its detail would differ
        return await site.platform.live_read(connection_id, source, entity)

    site.approvals._live_read = overlapped
    outcome = await site.approvals.verify_manual(action_id, session_id=SESSION)
    site.approvals._live_read = site.platform.live_read
    (first,) = other
    assert first.status == "applied"
    assert outcome == first
    trail = events(site, action_id)
    assert [e[:3] for e in trail if e[1] == "applied"] == [
        ("manual_required", "applied", f"panel:{OTHER_SESSION}")
    ]
    assert await site.approvals.verify_manual(action_id, session_id=SESSION) == first  # a later retry agrees
    assert events(site, action_id) == trail


async def test_two_closings_that_overlap_in_the_database_both_return_the_stored_result(
    site: Site,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # P17F-r1-P17-05: two matching verifications enter the closing at the same time. One reads the open step
    # and waits; the other commits "applied" meanwhile. In a deferred transaction the first one's write then
    # fails on its stale WAL snapshot (SQLITE_BUSY_SNAPSHOT) instead of returning the stored result. Both
    # must return the same applied result, and the step is applied once.
    import threading

    from mia.actions.store import ProposalStore

    action_id = await manual(site, TWO_FIELDS_S1)
    steps = site.approvals._steps()
    real = ProposalStore.action
    read_open, other_done = threading.Event(), threading.Event()

    def action(self: ProposalStore, wanted: str, conn: Any = None) -> Any:
        found = real(self, wanted, conn)
        if conn is not None and threading.current_thread().name == "first":
            read_open.set()
            other_done.wait(1.0)  # the other closing commits now, unless it waits for this one
        return found

    monkeypatch.setattr(ProposalStore, "action", action)
    results: dict[str, Any] = {}

    def run(name: str) -> None:
        detail = f"applied manually in the platform UI; read-back by {name} matches every changed field"
        try:
            results[name] = steps._settle(steps.close, action_id, "applied", f"panel:{name}", detail)
        except Exception as exc:
            results[name] = exc
        if name == "second":
            other_done.set()

    first = threading.Thread(target=run, args=("first",), name="first")
    first.start()
    assert read_open.wait(10)
    second = threading.Thread(target=run, args=("second",), name="second")
    second.start()
    first.join(30)
    second.join(30)
    assert not isinstance(results["first"], Exception), results["first"]
    assert not isinstance(results["second"], Exception), results["second"]
    assert results["first"] == results["second"]
    assert results["first"].status == "applied"
    assert [e[:2] for e in events(site, action_id) if e[1] == "applied"] == [("manual_required", "applied")]


async def test_a_failed_live_read_keeps_the_step_open(site: Site) -> None:  # noqa: F811
    action_id = await manual(site)
    del site.platform.entities["campaign/c1"]
    outcome = await site.approvals.verify_manual(action_id, session_id=SESSION)
    assert outcome.status == "manual_required"
    assert "not verified" in (outcome.detail or "")
    assert status(site, action_id) == "manual_required"


async def test_a_step_can_be_dismissed_or_expires_and_then_reserves_nothing(site: Site) -> None:  # noqa: F811
    first = await manual(site)
    with pytest.raises(ApprovalError, match="panel session"):
        site.approvals.dismiss_manual(first, session_id="")
    closed = site.approvals.dismiss_manual(first, session_id=SESSION, reason="done differently")
    assert closed.status == "cancelled"
    assert events(site, first)[-1] == ("manual_required", "cancelled", f"panel:{SESSION}", "done differently")
    with pytest.raises(ApprovalError, match="only a manual step"):
        site.approvals.dismiss_manual(first, session_id=SESSION)
    with pytest.raises(ApprovalError, match="the action is cancelled; only a manual step"):
        await site.approvals.verify_manual(first, session_id=SESSION)  # a closed step is not verified

    second = await manual(site, TWO_FIELDS_S1)
    assert _reserved(site) == 1  # an open manual step holds its place in the daily action limit
    site.clock.now += timedelta(hours=23)
    site.store().expire_due(site.clock())
    assert status(site, second) == "manual_required"
    site.clock.now += timedelta(hours=1)
    with pytest.raises(ApprovalError, match="expired"):
        await site.approvals.verify_manual(second, session_id=SESSION)
    assert status(site, second) == "expired"
    assert events(site, second)[-1][:3] == ("manual_required", "expired", "system")
    assert _reserved(site) == 0


def _reserved(site: Site) -> int:  # noqa: F811
    with site.engine.connect() as conn:
        return reservation(conn, site.clock()).actions


async def test_only_a_manual_step_can_be_verified(site: Site) -> None:  # noqa: F811
    action_id, approval = await approved(site)
    with pytest.raises(ApprovalError, match="the action is approved"):
        await site.approvals.verify_manual(action_id, session_id=SESSION)
    assert (await site.approvals.execute(approval)).status == "applied"
    with pytest.raises(ApprovalError, match="the action is applied; only a manual step"):
        await site.approvals.verify_manual(action_id, session_id=SESSION)  # applied through the API
    with pytest.raises(ApprovalError, match="unknown action"):
        await site.approvals.verify_manual("act_none", session_id=SESSION)


# --- panel API ----------------------------------------------------------------------------------------------


@pytest.fixture
def manual_panel(panel: Panel) -> Panel:  # noqa: F811
    async def ui_link(connection_id: str, source: str, entity: str, campaign_id: str) -> str | None:
        return platform_link(source, "42", entity, campaign_id)

    panel.approvals._ui_link = ui_link
    return panel


async def test_the_panel_shows_the_link_and_verifies_or_dismisses(manual_panel: Panel) -> None:
    ui = manual_panel
    proposal = await ui.propose(PAUSE_C1, TWO_FIELDS_S1)
    first, second = (a["action_id"] for a in proposal["actions"])
    for action_id in (first, second):
        ui.platform.fault = "manual"
        answer = ui.post(f"/api/actions/{action_id}/approve", {})
        assert answer.json()["status"] == "manual_required"
    review = ui.client.get(f"/api/actions/proposals/{proposal['proposal_id']}").json()
    assert [a["manual_link"] for a in review["actions"]] == [
        LINK,
        "https://adsmanager.facebook.com/adsmanager/manage/adsets?act=42&selected_campaign_ids=c1"
        "&selected_adset_ids=s1",
    ]
    listed = ui.client.get("/api/actions").json()
    assert listed["proposals"][0]["proposal_id"] == proposal["proposal_id"]  # still open

    assert ui.client.post(f"/api/actions/{first}/verify-manual").status_code == 403  # no CSRF token
    not_yet = ui.post(f"/api/actions/{first}/verify-manual")
    assert not_yet.status_code == 200
    assert not_yet.json()["status"] == "manual_required"
    ui.platform.entities["campaign/c1"]["status"] = "PAUSED"  # applied in Ads Manager
    done = ui.post(f"/api/actions/{first}/verify-manual")
    assert done.json()["status"] == "applied"
    assert ui.status(first) == "applied"

    assert ui.post(f"/api/actions/{second}/dismiss-manual", {}).json()["status"] == "cancelled"
    assert ui.post(f"/api/actions/{second}/dismiss-manual", {}).status_code == 409
    repeat = ui.post(f"/api/actions/{first}/verify-manual")  # the answer was lost: the same result
    assert (repeat.status_code, repeat.json()) == (200, done.json())
    assert ui.post(f"/api/actions/{first}/dismiss-manual", {}).status_code == 409
    assert ui.post("/api/actions/act_none/verify-manual").status_code == 404
    review = ui.client.get(f"/api/actions/proposals/{proposal['proposal_id']}").json()
    assert [a["manual_link"] for a in review["actions"]] == [None, None]
    assert review["actions"][0]["undo_available"] is True


def test_sessions_are_required() -> None:
    with TestClient(create_app()) as c:
        assert c.post("/api/actions/act_x/verify-manual").status_code == 401
        assert c.post("/api/actions/act_x/dismiss-manual", json={}).status_code == 401


# --- platform links -----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("source", "entity", "expected"),
    [
        ("google_ads", "campaign/111", "https://ads.google.com/aw/campaigns?__e=123&campaignId=111"),
        (
            "google_ads",
            "ad_group/5001",
            "https://ads.google.com/aw/adgroups?__e=123&campaignId=111&adGroupId=5001",
        ),
        ("google_ads", "ad/7001", "https://ads.google.com/aw/ads?__e=123&campaignId=111"),
        (
            "meta_ads",
            "ad/9",
            "https://adsmanager.facebook.com/adsmanager/manage/ads?act=123&selected_campaign_ids=111"
            "&selected_ad_ids=9",
        ),
        ("apple_ads", "campaign/111", "https://app-ads.apple.com/cm/app/123/campaign/111"),
        ("apple_ads", "adgroup/22", "https://app-ads.apple.com/cm/app/123/campaign/111/adgroup/22"),
        ("apple_ads", "keyword/33", "https://app-ads.apple.com/cm/app/123/campaign/111"),
        ("tiktok_ads", "adgroup/22", "https://ads.tiktok.com/i18n/manage/adgroup?aadvid=123&keyword=22"),
        ("tiktok_ads", "unknown/22", HOMES["tiktok_ads"]),
        ("meta_ads", "campaign/1&act=2", HOMES["meta_ads"]),  # never a crafted query
        ("revenuecat", "campaign/1", None),
    ],
)
def test_platform_links(source: str, entity: str, expected: str | None) -> None:
    assert platform_link(source, "123", entity, "111") == expected


def test_each_ad_connector_links_with_its_own_account() -> None:
    links = [
        GoogleAdsConnector({"customer_id": "123-456-7890"}).ui_link("campaign/1", "1"),
        MetaAdsConnector({"ad_account_id": "act_555"}).ui_link("campaign/1", "1"),
        AppleAdsConnector({"ad_account_id": "777"}).ui_link("campaign/1", "1"),
        TikTokAdsConnector({"advertiser_id": "7012345678901234567"}).ui_link("campaign/1", "1"),
    ]
    assert links == [
        "https://ads.google.com/aw/campaigns?__e=1234567890&campaignId=1",
        "https://adsmanager.facebook.com/adsmanager/manage/campaigns?act=555&selected_campaign_ids=1",
        "https://app-ads.apple.com/cm/app/777/campaign/1",
        "https://ads.tiktok.com/i18n/manage/campaign?aadvid=7012345678901234567&keyword=1",
    ]
