# SPDX-License-Identifier: AGPL-3.0-only

"""The Actions > Guardrails page's shared logic (P9.04, P17.24, R-MCP): one code path for the panel and MCP.

- ``write_settings`` is the body of ``GET /api/actions/settings`` (``getWriteSettings``) and of every ``PUT
  /api/actions/settings/*`` answer: the master switch, per platform the action types with their enablement
  and the accounts with their daily increase limit, the numeric limits with defaults and ranges, the entity
  budget ceilings, the newest setting changes (``write_setting_events``) and the master switch history
  (``switch_history``, P24.09: time, from, to, actor; the System & security page and ``guardrails_get``).
- ``synced_campaigns`` reads the accounts' synced campaigns through the query worker (T-01).
- ``tighten`` is ``guardrails_set``: ``GuardrailStore.tighten`` applies only what makes writes stricter
  (S-05).
- ``project_connections`` and ``shared_connections`` give the connections a project uses and those another
  project uses too, so the MCP view and changes stay inside the project (U-09).

This module imports neither ``mia.actions.approval`` nor the executor (``writes:guard``). The models keep
their names (``panel/openapi.json``); P24.09 added ``WriteSettings.switch_history``.
"""

import json
from collections.abc import Mapping
from typing import Any, Final

from pydantic import BaseModel, ConfigDict

from mia.actions import catalog
from mia.actions.guardrails import (
    LIMIT_DEFAULTS,
    LIMIT_RANGES,
    MASTER_KEY,
    PERCENT_LIMITS,
    GuardrailChange,
    GuardrailStore,
    Tightening,
    reauthentication_sentence,
)
from mia.actions.proposals import ProposalService
from mia.connectors.base.card import syncs_on_schedule
from mia.connectors.registry import connector_by_id
from mia.state.demo import demo_connections
from mia.state.part_names import PartName, PartNameStore
from mia.state.projects import ProjectSnapshot, ProjectStore
from mia.supervisor import NoGeneration, QueryError

__all__ = [
    "CAMPAIGNS_PAGE",
    "EVENTS_SHOWN",
    "AccountInfo",
    "ActionToggle",
    "BudgetAmount",
    "CampaignChoice",
    "CeilingInfo",
    "LimitInfo",
    "PlatformSettings",
    "SettingEvent",
    "SwitchChange",
    "WriteSettings",
    "campaigns_sql",
    "project_connections",
    "shared_connections",
    "switch_history",
    "synced_campaigns",
    "tighten",
    "write_settings",
]

EVENTS_SHOWN: Final = 50


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class BudgetAmount(_Body):
    amount: str
    currency: str


class ActionToggle(_Body):
    action_type: str
    entity_kinds: list[str]
    description: str
    supported: bool
    """A write spec for this platform exists in this version."""
    enabled: bool


class CampaignChoice(_Body):
    campaign_id: str
    name: str | None
    """The campaign name the network reported (untrusted text, S-08); ``None`` when it reports none."""


class AccountInfo(_Body):
    connection_id: str
    display_name: str
    daily_budget_increase_limit: BudgetAmount | None
    account_id: str | None = None
    """The ad account this connection reads (its discovered or assigned ``ad_account``), if known (P13.26)."""
    account_name: str | None = None
    """The account name the source reported at the last discovery (untrusted text, S-08)."""
    campaigns: list[CampaignChoice] = []
    """The account's synced campaigns from the published generation (empty before the first sync)."""


class PlatformSettings(_Body):
    platform: str
    constraints: list[str]
    actions: list[ActionToggle]
    accounts: list[AccountInfo]
    connectable: bool
    """MIA can connect this platform in this version (its connector syncs on a schedule, P14.08); when
    false the platform has no real account to write to (P24.43)."""
    demo: bool
    """Every account of the platform is a ``mia demo`` connection: approved changes go to MIA's in-process
    demo sandbox, never to a real account (P24.43); false with no accounts."""


class LimitInfo(_Body):
    name: str
    value: int
    default: int
    min: int
    max: int
    percent: bool


class CeilingInfo(_Body):
    connection_id: str
    entity: str
    amount: str
    currency: str


class SettingEvent(_Body):
    at: str
    actor: str
    setting: str
    value: str
    """The new value as JSON text."""


class SwitchChange(_Body):
    """One change of the write master switch (P24.09): when, from which state to which, and who."""

    at: str
    from_on: bool
    to_on: bool
    actor: str
    """``panel:<session>``, ``mcp:<token>``, ``cli`` or ``system`` (as ``write_setting_events.actor``)."""


class WriteSettings(_Body):
    master_switch: bool
    platforms: list[PlatformSettings]
    limits: list[LimitInfo]
    ceilings: list[CeilingInfo]
    events: list[SettingEvent]
    """The newest changes first."""
    switch_history: list[SwitchChange]
    """Every master switch change, newest first (at most ``EVENTS_SHOWN``); ``[]`` before the first."""
    reauthentication: str
    notice: str


def switch_history(events: list[dict[str, Any]]) -> list[SwitchChange]:
    """The master switch changes of ``events`` (``GuardrailStore.events``, oldest first), newest first.

    ``from_on`` is the state before the change: off before the first one (S-05, off by default)."""
    changes: list[SwitchChange] = []
    current = False
    for event in events:
        if event["setting"] != MASTER_KEY or not isinstance(event["value"], bool):
            continue
        to_on = event["value"]
        at, actor = str(event["at"]), str(event["actor"])
        changes.append(SwitchChange(at=at, from_on=current, to_on=to_on, actor=actor))
        current = to_on
    return list(reversed(changes))[:EVENTS_SHOWN]


# --- the page ------------------------------------------------------------------------------------------


CAMPAIGNS_PAGE: Final = 5_000
"""Rows per page of the campaign read; a full page reads the next one."""
CAMPAIGN_PAGES: Final = 20
"""Pages read per platform at most (100,000 campaigns), so one huge account cannot stall the settings page."""


def campaigns_sql(platform: str, offset: int) -> str:
    """One page of one platform's synced campaigns (P13.30): fixed SQL, the platform from the catalog and an
    integer offset, never user text; read through the query worker on the published generation (T-01).

    Paged per platform so a platform with a full page (5,000 Apple Ads campaigns) never hides another
    platform's campaigns, and a full page reads the next one so a later account of the same platform is
    listed too. ``LIMIT`` is one past the page so the worker's ``truncated`` says whether a next page exists.
    """
    if platform not in catalog.PLATFORMS or offset < 0:
        raise ValueError(f"no campaign read for {platform!r} at {offset}")
    return (
        "SELECT platform, account_id, campaign_id, name FROM core.ad_campaigns "  # noqa: S608 - catalog name
        f"WHERE platform = '{platform}' ORDER BY platform, account_id, name, campaign_id "
        f"LIMIT {CAMPAIGNS_PAGE + 1} OFFSET {int(offset)}"
    )


def synced_campaigns(worker: Any) -> dict[tuple[str, str], list[CampaignChoice]]:
    """``(platform, account_id) -> campaigns`` of the published generation; empty before the first sync.

    Every platform is read page by page until a page is not full (at most ``CAMPAIGN_PAGES``). When a new
    generation is published between two pages the read starts over once, so one answer never mixes two
    generations; if it moves again the platform lists the pages read before the move.
    """
    if worker is None:
        return {}
    found: dict[tuple[str, str], list[CampaignChoice]] = {}
    for platform in catalog.PLATFORMS:
        try:
            rows = _platform_campaigns(worker, platform)
        except (NoGeneration, QueryError):
            return {}  # no generation yet, or the table is not built: the panel says campaigns appear later
        for account, campaign, name in rows:
            found.setdefault((platform, account), []).append(CampaignChoice(campaign_id=campaign, name=name))
    return found


def _platform_campaigns(worker: Any, platform: str) -> list[tuple[str, str, str | None]]:
    """``(account_id, campaign_id, name)`` of one platform, read page by page (see ``_synced_campaigns``)."""
    for _attempt in range(2):
        rows: list[tuple[str, str, str | None]] = []
        generation = None
        moved = False
        for page in range(CAMPAIGN_PAGES):
            result = worker.query(
                campaigns_sql(platform, page * CAMPAIGNS_PAGE),
                timeout=30.0,
                max_rows=CAMPAIGNS_PAGE,
                interrupt_after=15.0,
            )
            if generation is None:
                generation = result.generation
            elif result.generation != generation:
                moved = True
                break
            for _platform, account, campaign, name in result.rows:
                if account is None or campaign is None:
                    continue
                rows.append((str(account), str(campaign), None if name is None else str(name)))
            if not result.truncated:
                break
        if not moved:
            return rows
    return rows


def _account_of(
    snapshot: ProjectSnapshot,
    names: Mapping[tuple[str, str, str], PartName],
    campaigns: Mapping[tuple[str, str], list[CampaignChoice]],
    source: str,
    connection_id: str,
) -> str | None:
    """The ad account a connection reads now (P13 review r1), in this order:

    1. an assigned ``ad_account`` (the newest discovered first when several are assigned);
    2. the synced account of the campaigns assigned through this connection;
    3. the newest discovered ``ad_account`` (an old discovery after a credential change stays behind);
    4. the platform's only synced account when this is the platform's only connection.
    """

    def discovered_at(value: str) -> str:
        named = names.get((connection_id, "ad_account", value))
        return named.updated_at if named is not None else ""

    mine = [b for b in snapshot.bindings if b.connection_id == connection_id]
    bound = {b.selector_value for b in mine if b.selector_type == "ad_account"}
    if bound:
        return max(sorted(bound), key=discovered_at)  # the first ID among equally new ones
    bound_campaigns = {b.selector_value for b in mine if b.selector_type == "campaign"}
    holding = sorted(
        account
        for (platform, account), listed in campaigns.items()
        if platform == source and any(c.campaign_id in bound_campaigns for c in listed)
    )
    if holding:
        return holding[0]
    discovered = [v for (c, t, v) in names if c == connection_id and t == "ad_account"]
    if discovered:
        return max(sorted(discovered), key=discovered_at)
    synced = [account for (platform, account) in campaigns if platform == source]
    alone = sum(1 for c in snapshot.connections if c.source == source) == 1
    return synced[0] if alone and len(synced) == 1 else None


def connectable(source: str) -> bool:
    """Whether MIA can connect the ad platform ``source`` in this version: its shipped connector syncs on a
    schedule (``syncs_on_schedule``, P14.08), the same rule the source catalog's card follows (P24.43)."""
    try:
        return syncs_on_schedule(connector_by_id(source))
    except KeyError:
        return False


def write_settings(service: ProposalService, worker: Any) -> WriteSettings:
    """The body of ``GET /api/actions/settings`` (``getWriteSettings``) and every ``PUT`` answer."""
    engine = service.guardrails().engine
    rules = service.guardrails().settings()
    snapshot = ProjectStore(engine).snapshot()
    names = PartNameStore(engine).all()
    campaigns = synced_campaigns(worker)
    demo = demo_connections(engine)
    platforms = []
    for source in catalog.PLATFORMS:
        actions = [
            ActionToggle(
                action_type=t,
                entity_kinds=list(catalog.entity_kinds(t, source)),
                description=catalog.ACTION_DESCRIPTIONS[t],
                supported=service.supports(source, t),
                enabled=(source, t) in rules.enabled,
            )
            for t in catalog.ACTION_TYPES
            if catalog.entity_kinds(t, source)
        ]
        accounts = [
            AccountInfo(
                connection_id=c.connection_id,
                display_name=c.display_name,
                daily_budget_increase_limit=(
                    BudgetAmount(
                        amount=str(rules.account_limits[c.connection_id].amount),
                        currency=rules.account_limits[c.connection_id].currency,
                    )
                    if c.connection_id in rules.account_limits
                    else None
                ),
                account_id=account,
                account_name=(
                    named.name
                    if account is not None and (named := names.get((c.connection_id, "ad_account", account)))
                    else None
                ),
                campaigns=campaigns.get((source, account), []) if account is not None else [],
            )
            for c in sorted(snapshot.connections, key=lambda c: (c.display_name, c.connection_id))
            if c.source == source
            for account in (_account_of(snapshot, names, campaigns, source, c.connection_id),)
        ]
        platforms.append(
            PlatformSettings(
                platform=source,
                constraints=list(catalog.PLATFORM_CONSTRAINTS[source]),
                actions=actions,
                accounts=accounts,
                connectable=connectable(source),
                demo=bool(accounts) and all(a.connection_id in demo for a in accounts),
            )
        )
    every = GuardrailStore(engine).events()
    events = every[-EVENTS_SHOWN:]
    return WriteSettings(
        master_switch=rules.master_switch,
        platforms=platforms,
        limits=[
            LimitInfo(
                name=name,
                value=rules.limits[name],
                default=default,
                min=LIMIT_RANGES[name][0],
                max=LIMIT_RANGES[name][1],
                percent=name in PERCENT_LIMITS,
            )
            for name, default in LIMIT_DEFAULTS.items()
        ],
        ceilings=[
            CeilingInfo(connection_id=c, entity=e, amount=str(limit.amount), currency=limit.currency)
            for (c, e), limit in sorted(rules.ceilings.items())
        ],
        events=[
            SettingEvent(
                at=e["at"],
                actor=e["actor"],
                setting=e["setting"],
                value=json.dumps(e["value"], sort_keys=True),
            )
            for e in reversed(events)
        ],
        switch_history=switch_history(every),
        reauthentication=reauthentication_sentence(),
        notice=catalog.UNDO_NOTICE,
    )


def project_connections(snapshot: ProjectSnapshot, project: str) -> set[str]:
    """The connections ``project`` owns or has a binding on (as ``actions_capabilities``)."""
    bound = {b.connection_id for b in snapshot.bindings if b.project_id == project}
    return bound | {c.connection_id for c in snapshot.connections if c.owner_project_id == project}


def shared_connections(snapshot: ProjectSnapshot, project: str) -> set[str]:
    """The connections of ``project`` another project owns or has a binding on too."""
    others = {b.connection_id for b in snapshot.bindings if b.project_id != project}
    others |= {
        c.connection_id
        for c in snapshot.connections
        if c.owner_project_id is not None and c.owner_project_id != project
    }
    return project_connections(snapshot, project) & others


def tighten(store: GuardrailStore, change: GuardrailChange, *, actor: str) -> Tightening:
    """Apply ``change`` only when it makes writes stricter (``GuardrailStore.tighten``, S-05)."""
    return store.tighten(change, actor=actor)
