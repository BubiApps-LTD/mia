# SPDX-License-Identifier: AGPL-3.0-only

"""P9.02 acceptance: write guardrails (S-05, docs/writes/guardrails.md).

Against a real ``state.sqlite`` and a fake Meta account whose write specs declare their guardrail impact:

- defaults: the write master switch is off and every platform and action type disabled; a proposal is then
  refused before any live read; enabling one action type enables only that one; every setting change is an
  append-only audit event and bad values are refused;
- per action: budget increase at most 30% (and only with the entity's daily budget ceiling and the
  account's daily increase limit set, never above the ceiling), decrease at most 50%, bid/target change at
  most 25%, at most 5 added countries and 50 added keywords;
- re-authentication is required for a budget increase, adding countries and starting a paused campaign;
- starting a paused entity counts its daily budget as a budget increase;
- **reservation:** the account's daily increase limit and the daily action limit count pending (not
  expired), approved, dispatching, unknown and manual-required actions plus those applied in the last 24
  hours, and the plan's own earlier actions; cancelled and expired ones free their share;
- the guardrail results are stored with the action and are as fixed as its payload; refusals name no other
  project's amounts.
"""

import sqlite3
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, update
from sqlalchemy.exc import IntegrityError

from mia.actions.guardrails import (
    LIMIT_DEFAULTS,
    REAUTH_RULES,
    BudgetLimit,
    GuardrailError,
    GuardrailSettings,
    GuardrailStore,
    GuardrailViolation,
    Planned,
    Reservation,
    Verdict,
    evaluate,
    reauthentication_sentence,
)
from mia.actions.proposals import ActionInput, ProposalError, ProposalService, Proposer
from mia.actions.spec import ActionRejectedError, Change, Impact, WriteSpec
from mia.actions.store import ProposalStore
from mia.connectors.base.live import EntityNotFoundError, LiveEntity
from mia.manage.guardrails import SwitchChange, switch_history, write_settings
from mia.state import open_state, state_path
from mia.state.demo import mark_demo_connections
from mia.state.projects import ProjectStore
from mia.state.schema import proposal_actions
from tests.unit.test_action_proposals import enable_writes

T0 = datetime(2026, 10, 31, 9, 0, tzinfo=UTC)
CONN = "conn-meta"
ALL = Proposer("tok-all", None)


class Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> datetime:
        return self.now


@dataclass
class FakeMeta:
    entities: dict[str, dict[str, Any]] = field(
        default_factory=lambda: {
            "campaign/c1": {"campaign_id": "c1", "status": "ACTIVE", "daily_budget": "100.00", "bid": "2.00"},
            "campaign/c5": {"campaign_id": "c5", "status": "PAUSED", "daily_budget": "40.00", "bid": "1.00"},
            "campaign/c6": {"campaign_id": "c6", "status": "PAUSED", "daily_budget": "30.00", "bid": None},
            "adset/s1": {
                "campaign_id": "c1",
                "status": "ACTIVE",
                "daily_budget": "50.00",
                "countries": ["US"],
            },
            "campaign/c2": {"campaign_id": "c2", "status": "PAUSED", "daily_budget": "500.00", "bid": "9"},
            # Meta bids live on the ad set (P9.07): set_bid_target applies to adsets only
            "adset/s2": {"campaign_id": "c1", "status": "ACTIVE", "bid": "2.00"},
            "adset/s6": {"campaign_id": "c1", "status": "ACTIVE", "bid": None},
        }
    )
    reads: list[str] = field(default_factory=list)

    async def live_read(self, connection_id: str, source: str, entity: str) -> LiveEntity:
        self.reads.append(entity)
        if connection_id != CONN or entity not in self.entities:
            raise EntityNotFoundError(entity)
        return LiveEntity(entity, dict(self.entities[entity]), T0)


def _money(value: object) -> Decimal:
    try:
        return Decimal(str(value))
    except ArithmeticError:
        raise ActionRejectedError("amount must be a number") from None


class Status:
    source, action_type = "meta_ads", "set_status"
    params = frozenset({"status"})

    def plan(self, kind: str, params: Mapping[str, Any], live: LiveEntity) -> Change:
        wanted = {"paused": "PAUSED", "active": "ACTIVE"}[str(params["status"])]
        start = live.fields["status"] == "PAUSED" and wanted == "ACTIVE"
        budget = live.fields.get("daily_budget")
        impact = Impact(
            currency="USD",
            starts_paused=start,
            started_budget=Decimal(budget) if start and budget else None,
        )
        back = "paused" if live.fields["status"] == "PAUSED" else "active"
        return Change(("status",), {"status": wanted}, "set_status", {"status": back}, impact=impact)


class Budget:
    source, action_type = "meta_ads", "set_daily_budget"
    params = frozenset({"amount", "currency"})

    def plan(self, kind: str, params: Mapping[str, Any], live: LiveEntity) -> Change:
        before, after = _money(live.fields["daily_budget"]), _money(params["amount"])
        impact = Impact(currency="USD", budget_before=before, budget_after=after)
        return Change(
            ("daily_budget",),
            {"daily_budget": str(after)},
            "set_daily_budget",
            {"amount": str(before)},
            impact=impact,
        )


class Bid:
    source, action_type = "meta_ads", "set_bid_target"
    params = frozenset({"field", "value"})

    def plan(self, kind: str, params: Mapping[str, Any], live: LiveEntity) -> Change:
        current = live.fields.get("bid")
        before = None if current is None else _money(current)
        after = _money(params["value"])
        impact = Impact(currency="USD", bid_before=before, bid_after=after)
        return Change(("bid",), {"bid": str(after)}, "set_bid_target", {"value": current}, impact=impact)


class Countries:
    source, action_type = "meta_ads", "targeting_countries"
    params = frozenset({"add", "remove"})

    def plan(self, kind: str, params: Mapping[str, Any], live: LiveEntity) -> Change:
        current = list(live.fields["countries"])
        added = [c for c in params.get("add", []) if c not in current]
        impact = Impact(countries_added=len(added))
        return Change(
            ("countries",),
            {"countries": current + added},
            "targeting_countries",
            {"remove": added},
            impact=impact,
        )


SPECS: dict[tuple[str, str], WriteSpec] = {
    (s.source, s.action_type): s for s in (Status(), Budget(), Bid(), Countries())
}


@dataclass
class Site:
    engine: Engine
    service: ProposalService
    platform: FakeMeta
    clock: Clock

    @property
    def rules(self) -> GuardrailStore:
        return self.service.guardrails()

    def store(self) -> ProposalStore:
        return ProposalStore(self.engine)

    def writes_on(self, *action_types: str) -> None:
        self.rules.set_master_switch(True, actor="panel:s1")
        for action_type in action_types or ("set_status", "set_daily_budget", "set_bid_target"):
            self.rules.set_enabled("meta_ads", action_type, True, actor="panel:s1")

    def budgets(self, ceiling: str | None = "500", account: str | None = "100") -> None:
        for entity in ("campaign/c1", "adset/s1", "campaign/c5"):
            self.rules.set_budget_ceiling(CONN, entity, ceiling, "USD", actor="panel:s1")
        self.rules.set_account_limit(CONN, account, "USD", actor="panel:s1")


@pytest.fixture
def site(tmp_path: Path) -> Iterator[Site]:
    engine = open_state(state_path(tmp_path))
    projects = ProjectStore(engine)
    projects.create_project("Alpha", project_id="p1")
    projects.create_project("Bravo", project_id="p2")
    projects.add_connection(CONN, source="meta_ads", level="account", display_name="Shared Meta")
    for campaign in ("c1", "c5", "c6"):
        projects.bind("p1", CONN, "campaign", campaign)
    projects.bind("p2", CONN, "campaign", "c2")
    enable_writes(engine)
    clock = Clock()
    platform = FakeMeta()
    service = ProposalService(lambda: engine, platform.live_read, lambda s, c: None, specs=SPECS, clock=clock)
    yield Site(engine, service, platform, clock)
    engine.dispose()


def act(entity: str, action_type: str, **params: Any) -> ActionInput:
    return ActionInput("meta_ads", entity, action_type, params)


async def ok(site: Site, *actions: ActionInput, project: str = "p1") -> dict[str, Any]:
    return await site.service.propose(ALL, project, list(actions), "guardrail test")


async def refused(site: Site, *actions: ActionInput, project: str = "p1") -> str:
    with pytest.raises(ProposalError) as info:
        await site.service.propose(ALL, project, list(actions), "guardrail test")
    message = str(info.value)
    assert "nothing recorded" in message
    return message


def raise_to(site: Site, action_id: str, *statuses: str) -> None:
    for status in statuses:
        site.store().transition(action_id, status, actor="panel:s1", now=site.clock())


# --- defaults, enablement and the settings audit ------------------------------------------------------------


async def test_writes_are_off_by_default_and_refused_before_any_live_read(site: Site) -> None:
    rules = site.rules.settings()
    assert rules.master_switch is False
    assert rules.enabled == frozenset()
    assert (
        dict(rules.limits)
        == LIMIT_DEFAULTS
        == {
            "budget_increase_per_action": 30,
            "budget_decrease_per_action": 50,
            "bid_target_change_per_action": 25,
            "countries_added_per_action": 5,
            "keywords_added_per_action": 50,
            "actions_applied_per_day": 50,
        }
    )
    assert rules.ceilings == {}
    assert rules.account_limits == {}
    assert "master switch is off" in await refused(site, act("campaign/c1", "set_status", status="paused"))
    site.rules.set_master_switch(True, actor="panel:s1")
    message = await refused(site, act("campaign/c1", "set_status", status="paused"))
    assert "set_status on meta_ads is not enabled" in message
    assert site.platform.reads == []  # no API call while writes are off or the action is disabled
    site.rules.set_enabled("meta_ads", "set_status", True, actor="panel:s1")
    await ok(site, act("campaign/c1", "set_status", status="paused"))
    assert "set_daily_budget on meta_ads is not enabled" in await refused(
        site, act("campaign/c1", "set_daily_budget", amount="90")
    )
    caps = site.service.capabilities(ALL, "p1")
    meta = {
        a["action_type"]: a for p in caps["platforms"] if p["platform"] == "meta_ads" for a in p["actions"]
    }
    assert meta["set_status"]["enabled"] is True
    assert meta["set_daily_budget"]["enabled"] is False
    assert "not enabled" in meta["set_daily_budget"]["why_not_enabled"]
    site.rules.set_master_switch(False, actor="panel:s1")  # the kill switch disables everything at once
    assert "master switch is off" in await refused(site, act("campaign/c1", "set_status", status="active"))


def test_every_setting_change_is_audited_and_validated(site: Site) -> None:
    rules = site.rules
    rules.set_master_switch(True, actor="panel:s1")
    rules.set_enabled("meta_ads", "set_status", True, actor="panel:s1")
    rules.set_limit("budget_increase_per_action", 20, actor="panel:s1")
    rules.set_budget_ceiling(CONN, "campaign/c1", "250.50", "usd", actor="panel:s1")
    rules.set_account_limit(CONN, 80, "USD", actor="panel:s1")
    rules.set_account_limit(CONN, None, actor="panel:s2")
    settings = rules.settings()
    assert settings.is_enabled("meta_ads", "set_status")
    assert not settings.is_enabled("meta_ads", "set_daily_budget")
    assert settings.limits["budget_increase_per_action"] == 20
    assert settings.ceilings[(CONN, "campaign/c1")].show() == "250.50 USD"
    assert settings.account_limits == {}
    assert [(e["actor"], e["setting"], e["value"]) for e in rules.events()] == [
        ("panel:s1", "writes.master_switch", True),
        ("panel:s1", "writes.enabled:meta_ads:set_status", True),
        ("panel:s1", "writes.limits:budget_increase_per_action", 20),
        ("panel:s1", f"entity_budget_limit:{CONN}:campaign/c1", {"amount": "250.50", "currency": "USD"}),
        ("panel:s1", f"account_budget_limit:{CONN}", {"amount": "80", "currency": "USD"}),
        ("panel:s2", f"account_budget_limit:{CONN}", None),
    ]
    bad_changes: tuple[Callable[[], None], ...] = (
        lambda: rules.set_master_switch("yes", actor="x"),  # type: ignore[arg-type]
        lambda: rules.set_enabled("meta_ads", "keywords_add", True, actor="x"),  # not in the catalog
        lambda: rules.set_enabled("myspace_ads", "set_status", True, actor="x"),
        lambda: rules.set_limit("budget_increase_per_action", 0, actor="x"),
        lambda: rules.set_limit("budget_decrease_per_action", 101, actor="x"),
        lambda: rules.set_limit("roas_floor", 5, actor="x"),
        lambda: rules.set_budget_ceiling(CONN, "campaign/c1", "-5", "USD", actor="x"),
        lambda: rules.set_budget_ceiling(CONN, "campaign/c1", "NaN", "USD", actor="x"),
        lambda: rules.set_budget_ceiling(CONN, "c1", "5", "USD", actor="x"),
        lambda: rules.set_account_limit(CONN, "5", "dollars", actor="x"),
        lambda: rules.set_account_limit("conn-missing", "5", "USD", actor="x"),
        lambda: rules.set_master_switch(False, actor=" "),
    )
    for bad in bad_changes:
        with pytest.raises(GuardrailError):
            bad()
    assert len(rules.events()) == 6  # refused changes leave no trace and change nothing
    with sqlite3.connect(site.engine.url.database) as raw:  # type: ignore[arg-type]
        for sql in ("UPDATE write_setting_events SET actor = 'x'", "DELETE FROM write_setting_events"):
            with pytest.raises(sqlite3.IntegrityError, match="append-only"):
                raw.execute(sql)


def test_the_master_switch_history_lists_every_switch_change_newest_first(site: Site) -> None:
    """P24.09: the System & security page and ``guardrails_get`` show the switch history (time, from, to,
    actor); other setting changes are not in it, and no change yet is an empty list."""
    assert switch_history(site.rules.events()) == []
    assert write_settings(site.service, None).switch_history == []
    site.rules.set_enabled("meta_ads", "set_status", True, actor="panel:s1")  # not a switch change
    site.rules.set_master_switch(True, actor="panel:s1")
    site.clock.now = T0 + timedelta(hours=1)
    site.rules.set_limit("budget_increase_per_action", 20, actor="panel:s1")
    site.clock.now = T0 + timedelta(hours=2)
    site.rules.set_master_switch(False, actor="mcp:tok-1")  # the agent may only turn it off (S-05)
    site.clock.now = T0 + timedelta(days=1)
    site.rules.set_master_switch(True, actor="panel:s2")
    expected = [
        SwitchChange(at="2026-11-01T09:00:00Z", from_on=False, to_on=True, actor="panel:s2"),
        SwitchChange(at="2026-10-31T11:00:00Z", from_on=True, to_on=False, actor="mcp:tok-1"),
        SwitchChange(at="2026-10-31T09:00:00Z", from_on=False, to_on=True, actor="panel:s1"),
    ]
    assert switch_history(site.rules.events()) == expected
    assert write_settings(site.service, None).switch_history == expected


def test_the_settings_say_which_platforms_this_version_connects_and_which_run_on_the_demo(
    site: Site, tmp_path: Path
) -> None:
    """P24.43 (GROWTH-07): Google Ads and Apple Ads can be connected and written to; Meta Ads and TikTok Ads
    cannot in this version. ``demo`` is true only when every account of the platform is a ``mia demo``
    connection, whose approved changes go to the in-process demo sandbox."""
    empty = open_state(state_path(tmp_path / "empty"))
    try:
        fresh = ProposalService(lambda: empty, site.platform.live_read, lambda s, c: None, specs=SPECS)
        platforms = {p.platform: p for p in write_settings(fresh, None).platforms}
        assert {name: (p.connectable, p.demo, p.accounts) for name, p in platforms.items()} == {
            "google_ads": (True, False, []),
            "meta_ads": (False, False, []),
            "apple_ads": (True, False, []),
            "tiktok_ads": (False, False, []),
        }
    finally:
        empty.dispose()

    def meta() -> tuple[bool, bool, list[str]]:
        found = next(p for p in write_settings(site.service, None).platforms if p.platform == "meta_ads")
        return found.connectable, found.demo, [a.connection_id for a in found.accounts]

    assert meta() == (False, False, [CONN])  # a real connection is never called a demo
    mark_demo_connections(site.engine, [CONN])
    assert meta() == (False, True, [CONN])
    projects = ProjectStore(site.engine)
    projects.add_connection("conn-meta-2", source="meta_ads", level="account", display_name="Z")
    assert meta() == (False, False, [CONN, "conn-meta-2"])  # one real account: not every change is a demo


# --- per-action limits --------------------------------------------------------------------------------------


async def test_a_budget_increase_needs_the_ceiling_and_the_account_limit_and_stays_within_30_percent(
    site: Site,
) -> None:
    site.writes_on()
    up30 = act("campaign/c1", "set_daily_budget", amount="130")
    assert "no daily budget ceiling is set" in await refused(site, up30)
    site.rules.set_budget_ceiling(CONN, "campaign/c1", "500", "USD", actor="panel:s1")
    missing = await refused(site, up30)
    assert "no daily budget increase limit is set for this account" in missing
    # P24.96: the refusal names the limit as the panel labels it, the account and the Guardrails page
    assert f'"Daily budget increase limit" for {CONN}' in missing, missing
    assert "Guardrails page /actions/guardrails (human_step_link step=guardrails)" in missing, missing
    site.rules.set_account_limit(CONN, "100", "USD", actor="panel:s1")
    result = await ok(site, up30)
    (action,) = result["actions"]
    assert action["reauthentication_required"] is True
    assert [(c["rule"], c["limit"], c["value"]) for c in action["guardrails"]] == [
        ("budget_increase_per_action", "30%", "30.0%"),
        ("daily_budget_ceiling_per_entity", "500 USD", "130 USD"),
        ("daily_budget_increase_per_account", "100 USD", "within the limit"),
        ("actions_applied_per_day", "50", "within the limit"),
        ("budget_changes_per_hour", "4", "1"),  # Meta's fixed platform rule (P9.07)
    ]
    assert all(c["result"] == "pass" for c in action["guardrails"])
    assert "increase of 30.1% exceeds the limit of 30%" in await refused(
        site, act("campaign/c1", "set_daily_budget", amount="130.10")
    )
    site.rules.set_budget_ceiling(CONN, "campaign/c1", "120", "USD", actor="panel:s1")
    assert "exceeds the entity's ceiling of 120 USD" in await refused(site, up30)
    site.rules.set_budget_ceiling(CONN, "campaign/c1", "500", "EUR", actor="panel:s1")
    assert "ceiling is in EUR" in await refused(site, up30)
    site.rules.set_limit("budget_increase_per_action", 50, actor="panel:s1")
    site.rules.set_budget_ceiling(CONN, "campaign/c1", "500", "USD", actor="panel:s1")
    await ok(site, act("campaign/c1", "set_daily_budget", amount="140"))  # the user's own limit applies


async def test_a_budget_decrease_stays_within_50_percent_and_needs_no_limit_or_reauthentication(
    site: Site,
) -> None:
    site.writes_on()
    result = await ok(site, act("campaign/c1", "set_daily_budget", amount="50"))
    (action,) = result["actions"]
    assert action["reauthentication_required"] is False
    assert action["guardrails"][0] == {
        "rule": "budget_decrease_per_action",
        "limit": "50%",
        "value": "50.0%",
        "result": "pass",
    }
    assert "decrease of 50.1% exceeds the limit of 50%" in await refused(
        site, act("campaign/c1", "set_daily_budget", amount="49.90")
    )


async def test_a_bid_or_target_change_stays_within_25_percent(site: Site) -> None:
    site.writes_on()
    for value in ("2.50", "1.50"):
        (action,) = (await ok(site, act("adset/s2", "set_bid_target", value=value)))["actions"]
        assert action["guardrails"][0]["value"] == "25.0%"
        assert action["reauthentication_required"] is False
    assert "change of 25.5% exceeds the limit of 25%" in await refused(
        site, act("adset/s2", "set_bid_target", value="2.51")
    )
    assert "no current value" in await refused(site, act("adset/s6", "set_bid_target", value="1"))


async def test_adding_countries_is_limited_to_5_and_needs_reauthentication(site: Site) -> None:
    site.writes_on("targeting_countries")
    five = ["DE", "FR", "GB", "IT", "ES"]
    (action,) = (await ok(site, act("adset/s1", "targeting_countries", add=five)))["actions"]
    assert action["reauthentication_required"] is True
    assert action["guardrails"][0]["value"] == "5"
    assert "6 countries added exceed the limit of 5" in await refused(
        site, act("adset/s1", "targeting_countries", add=[*five, "NL"])
    )
    (kept,) = (await ok(site, act("adset/s1", "targeting_countries", add=[*five, "US"])))["actions"]
    assert kept["guardrails"][0]["value"] == "5"  # a country already targeted is not added


def test_adding_keywords_is_limited_to_50() -> None:
    rules = GuardrailSettings(master_switch=True, enabled=frozenset({("apple_ads", "keywords_add")}))

    def keywords(n: int) -> Verdict | GuardrailViolation:
        plan = Planned(
            "conn-apple", "apple_ads", "keywords_add", "adgroup/g1", "adgroup", Impact(keywords_added=n)
        )
        return evaluate(rules, [plan], Reservation())[0]

    fifty = keywords(50)
    assert isinstance(fifty, Verdict)
    assert fifty.reauth_required is False
    assert fifty.checks[0]["rule"] == "keywords_added_per_action"
    assert "51 keywords added exceed the limit of 50" in str(keywords(51))


async def test_starting_a_paused_campaign_counts_as_a_budget_increase_and_needs_reauthentication(
    site: Site,
) -> None:
    site.writes_on()
    start = act("campaign/c5", "set_status", status="active")
    restart = await refused(site, start)
    assert "no daily budget increase limit is set" in restart
    assert "Guardrails page /actions/guardrails (human_step_link step=guardrails)" in restart, (
        restart
    )  # P24.96
    site.budgets(account="40")
    (action,) = (await ok(site, start))["actions"]
    assert action["reauthentication_required"] is True
    assert ("start_paused_entity", "40.00 USD") in {(c["rule"], c["value"]) for c in action["guardrails"]}
    pause = act("campaign/c1", "set_status", status="paused")
    (paused,) = (await ok(site, pause))["actions"]
    assert paused["reauthentication_required"] is False
    assert [c["rule"] for c in paused["guardrails"]] == ["actions_applied_per_day"]
    # the pending start holds the account's whole 40 USD: a second one is refused until it is released
    assert "daily budget increase limit of 40 USD would be exceeded" in await refused(site, start)


# --- reservation --------------------------------------------------------------------------------------------


async def test_the_account_limit_reserves_pending_in_flight_unknown_and_recently_applied_actions(
    site: Site,
) -> None:
    site.writes_on()
    site.budgets(account="30")
    up = act("campaign/c1", "set_daily_budget", amount="120")  # +20 USD
    small = act("adset/s1", "set_daily_budget", amount="60")  # +10 USD
    first = await ok(site, up)
    await ok(site, small)  # 20 + 10 = 30: exactly the limit
    full = "daily budget increase limit of 30 USD would be exceeded"
    assert full in await refused(site, act("adset/s1", "set_daily_budget", amount="51"))
    # cancelling the pending +20 frees its share
    site.service.cancel(ALL, "p1", first["proposal_id"])
    second = await ok(site, up)
    (action_id,) = [a["action_id"] for a in second["actions"]]
    for statuses in (("approved",), ("dispatching",), ("unknown",)):
        raise_to(site, action_id, *statuses)
        assert full in await refused(site, act("adset/s1", "set_daily_budget", amount="51"))
    raise_to(site, action_id, "reconciled_applied")
    assert full in await refused(site, act("adset/s1", "set_daily_budget", amount="51"))
    site.clock.now += timedelta(hours=23, minutes=59)
    assert full in await refused(site, act("adset/s1", "set_daily_budget", amount="51"))
    site.clock.now = T0 + timedelta(hours=24, minutes=1)  # applied 24 h ago, and the pending +10 expired
    await ok(
        site,
        act("adset/s1", "set_daily_budget", amount="65"),
        act("campaign/c5", "set_status", status="paused"),
    )


async def test_the_actions_of_one_plan_count_together(site: Site) -> None:
    site.writes_on()
    site.budgets(account="25")
    both = (
        act("campaign/c1", "set_daily_budget", amount="120"),  # +20
        act("adset/s1", "set_daily_budget", amount="60"),  # +10
    )
    message = await refused(site, *both)
    assert "action 2: guardrail: the account's daily budget increase limit of 25 USD" in message
    assert "action 1" not in message
    assert site.store().recent(None, None, 10) == []  # all or nothing


async def test_the_daily_action_limit_counts_pending_and_applied_actions_across_projects(site: Site) -> None:
    site.writes_on()
    site.rules.set_limit("actions_applied_per_day", 2, actor="panel:s1")
    a = await ok(site, act("campaign/c1", "set_status", status="paused"))
    await ok(site, act("campaign/c2", "set_status", status="paused"), project="p2")
    message = await refused(site, act("campaign/c1", "set_status", status="active"))
    assert "the limit of 2 actions per day is reached" in message
    assert "c2" not in message
    assert "p2" not in message
    (action_id,) = [x["action_id"] for x in a["actions"]]
    raise_to(site, action_id, "approved", "dispatching", "applied")
    assert "limit of 2 actions per day" in await refused(
        site, act("campaign/c6", "set_status", status="paused")
    )
    site.clock.now += timedelta(hours=25)  # applied a day ago; the p2 pending action expired
    await ok(
        site,
        act("campaign/c6", "set_status", status="paused"),
        act("campaign/c1", "set_status", status="active"),
    )


# --- stored results -----------------------------------------------------------------------------------------


async def test_guardrail_results_are_stored_with_the_action_and_fixed(site: Site) -> None:
    site.writes_on()
    site.budgets()
    result = await ok(site, act("campaign/c1", "set_daily_budget", amount="125.50"))
    (action,) = site.store().get(result["proposal_id"]).actions  # type: ignore[union-attr]
    assert action.budget_increase == "25.50"
    assert action.budget_currency == "USD"
    assert action.reauth_required is True
    assert action.guardrails[0]["rule"] == "budget_increase_per_action"
    assert site.service.get(ALL, "p1", result["proposal_id"])["actions"][0]["guardrails"] == action.guardrails
    for column, value in (
        ("guardrails", "[]"),
        ("budget_increase", "0"),
        ("budget_currency", "EUR"),
        ("reauth_required", 0),
    ):
        with (
            pytest.raises(IntegrityError, match="payload of a proposed action never changes"),
            site.engine.begin() as conn,
        ):
            conn.execute(update(proposal_actions).values({column: value}))


# --- one re-authentication rule (P24.51) ---------------------------------------------------------------

_REAUTH_ENABLED = frozenset(
    {
        ("meta_ads", "set_daily_budget"),
        ("meta_ads", "targeting_countries"),
        ("meta_ads", "set_status"),
        ("meta_ads", "set_bid_target"),
    }
)
_REAUTH_SETTINGS = GuardrailSettings(
    master_switch=True,
    enabled=_REAUTH_ENABLED,
    ceilings={(CONN, "campaign/c1"): BudgetLimit(Decimal("200"), "USD")},
    account_limits={CONN: BudgetLimit(Decimal("100"), "USD")},
)


@pytest.mark.parametrize(
    ("action_type", "entity", "kind", "impact", "rule"),
    [
        (
            "set_daily_budget",
            "campaign/c1",
            "campaign",
            Impact(currency="USD", budget_before=Decimal("100"), budget_after=Decimal("120")),
            "budget_increase",
        ),
        ("targeting_countries", "adset/s1", "adset", Impact(countries_added=2), "countries_added"),
        (
            "set_status",
            "campaign/c5",
            "campaign",
            Impact(currency="USD", starts_paused=True, started_budget=Decimal("40")),
            "start_paused_campaign",
        ),
        ("set_status", "campaign/c1", "campaign", Impact(currency="USD"), None),
        (
            "set_daily_budget",
            "campaign/c1",
            "campaign",
            Impact(currency="USD", budget_before=Decimal("100"), budget_after=Decimal("80")),
            None,
        ),
        (
            "set_bid_target",
            "adset/s2",
            "adset",
            Impact(bid_before=Decimal("2.00"), bid_after=Decimal("2.20")),
            None,
        ),
    ],
    ids=["budget_increase", "countries_added", "start_paused", "pause", "budget_decrease", "bid_change"],
)
def test_re_authentication_is_set_only_by_naming_one_rule(
    action_type: str, entity: str, kind: str, impact: Impact, rule: str | None
) -> None:
    plan = Planned(CONN, "meta_ads", action_type, entity, kind, impact)
    (verdict,) = evaluate(_REAUTH_SETTINGS, [plan], Reservation())
    assert isinstance(verdict, Verdict), verdict
    assert verdict.reauth_required is (rule is not None)
    assert verdict.reauth_rules == (() if rule is None else (rule,))
    assert set(verdict.reauth_rules) <= {key for key, _ in REAUTH_RULES}


def test_the_re_authentication_sentence_names_exactly_the_rules() -> None:
    assert [key for key, _ in REAUTH_RULES] == ["budget_increase", "countries_added", "start_paused_campaign"]
    sentence = reauthentication_sentence()
    assert sentence == (
        "MIA asks for your password again, and your authenticator code when two-factor sign-in is on, "
        "before a budget increase, adding countries or starting a paused campaign, and before any change you "
        "approve from a link your agent sends."
    )
    for _, words in REAUTH_RULES:
        assert words in sentence


def test_the_write_settings_serve_the_re_authentication_sentence(site: Site) -> None:
    settings = write_settings(site.service, None)
    assert settings.reauthentication == reauthentication_sentence()
