# SPDX-License-Identifier: AGPL-3.0-only

"""Write guardrails (P9.02, S-05, docs/writes/guardrails.md): safety limits, not business metrics (U-01).

Settings (the panel sets them, P9.04; the defaults are on the safe side):

- **master switch** (``settings`` key ``writes.master_switch``): off until the user turns it on;
- **enablement** (``writes.enabled``): every (platform, action type) off until the user enables it;
- **numeric limits** (``writes.limits``): per action at most +30% / -50% daily budget, 25% bid or target
  change, 5 added countries and 50 added keywords; at most 50 actions per 24 hours;
- **budget limits** (table ``write_budget_limits``): the absolute daily budget ceiling of an entity (no
  budget increase until it is set) and the daily budget increase limit of an account (no budget increase
  and no start of a paused entity with a budget until it is set).

Every change is one row of the append-only ``write_setting_events``. ``GuardrailStore.tighten`` (P17.24,
``guardrails_set`` over MCP) applies a change only when it makes writes stricter; every loosening is left to
the human in the panel (S-05).

:func:`evaluate` checks a plan against the settings and the **reservation**: the budget increase and the
action count already held by pending (not expired), approved, dispatching, unknown and manual-required
actions plus the actions applied in the last 24 hours. A plan whose actions together exceed the account's
daily increase limit or the daily action limit is refused, so pending and unknown-outcome actions count as
used. A deleted project's actions keep counting for the same windows through ``write_usage`` (KARAR
review r1): deleting a project's history never frees room under these installation-wide limits. The
approval engine (P9.03) runs the same checks again before dispatch. What each action measures
(budget before/after, bid before/after, added countries/keywords, starting a paused entity) comes from its
platform write spec as :class:`mia.actions.spec.Impact`.

A refusal message names the rule and the user's limit, never another project's actions or amounts (U-09).
"""

import json
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, Final

from sqlalchemy import Connection as SAConnection
from sqlalchemy import Engine, and_, delete, func, insert, literal, or_, select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from mia.actions import catalog
from mia.actions.spec import Impact
from mia.state.schema import (
    action_events,
    action_proposals,
    connections,
    proposal_actions,
    settings,
    write_budget_limits,
    write_setting_events,
    write_usage,
)

MASTER_KEY: Final = "writes.master_switch"
ENABLED_KEY: Final = "writes.enabled"
LIMITS_KEY: Final = "writes.limits"
WINDOW: Final = timedelta(hours=24)
"""Applied actions count against the daily limits for 24 hours after they were applied."""
HOUR: Final = timedelta(hours=1)
BUDGET_CHANGES_PER_HOUR: Final[Mapping[str, int]] = {"meta_ads": 4}
"""Fixed platform rules, not settings: Meta accepts at most 4 budget changes per ad set per hour (error
613/1487632). MIA counts every ``set_daily_budget`` on the entity that is pending (not expired), in flight or
applied in the last hour, plus the plan's earlier ones; changes made outside MIA are not seen, Meta's own
refusal of them is a failed action."""

LIMIT_DEFAULTS: Final[dict[str, int]] = {
    "budget_increase_per_action": 30,
    "budget_decrease_per_action": 50,
    "bid_target_change_per_action": 25,
    "countries_added_per_action": 5,
    "keywords_added_per_action": 50,
    "actions_applied_per_day": 50,
}
"""Percent limits (the first three) and counts; docs/writes/guardrails.md."""

LIMIT_RANGES: Final[dict[str, tuple[int, int]]] = {
    "budget_increase_per_action": (1, 1000),
    "budget_decrease_per_action": (1, 100),
    "bid_target_change_per_action": (1, 1000),
    "countries_added_per_action": (1, 250),
    "keywords_added_per_action": (1, 1000),
    "actions_applied_per_day": (1, 1000),
}
PERCENT_LIMITS: Final = frozenset(
    {"budget_increase_per_action", "budget_decrease_per_action", "bid_target_change_per_action"}
)

PENDING: Final = "pending_approval"
IN_FLIGHT: Final = frozenset({"approved", "dispatching", "unknown", "manual_required"})
APPLIED: Final = frozenset(
    {"applied", "partially_applied", "reconciled_applied", "reconciled_partially_applied"}
)
"""Statuses whose budget increase and action slot stay reserved (applied ones for 24 hours)."""


class GuardrailError(ValueError):
    """A guardrail setting the panel refused (bad value, unknown platform or action type)."""


class GuardrailViolation(ValueError):  # noqa: N818 - a refusal, not a program error
    """The action breaks a guardrail; the message is safe to show the agent."""


@dataclass(frozen=True)
class BudgetLimit:
    amount: Decimal
    currency: str

    def show(self) -> str:
        return f"{self.amount} {self.currency}"


@dataclass(frozen=True)
class GuardrailSettings:
    master_switch: bool = False
    enabled: frozenset[tuple[str, str]] = frozenset()
    limits: Mapping[str, int] = field(default_factory=lambda: dict(LIMIT_DEFAULTS))
    ceilings: Mapping[tuple[str, str], BudgetLimit] = field(default_factory=dict)
    """(connection, entity) -> the entity's absolute daily budget ceiling."""
    account_limits: Mapping[str, BudgetLimit] = field(default_factory=dict)
    """connection -> the account's daily budget increase limit."""

    def is_enabled(self, source: str, action_type: str) -> bool:
        return self.master_switch and (source, action_type) in self.enabled

    def check_enabled(self, source: str, action_type: str) -> None:
        """Refuse unless the master switch is on and the action type is enabled for the platform."""
        if not self.master_switch:
            raise GuardrailViolation(
                "writes are off: the write master switch is off (the user turns it on in the panel)"
            )
        if (source, action_type) not in self.enabled:
            raise GuardrailViolation(
                f"{action_type} on {source} is not enabled (the user enables it in the panel)"
            )


@dataclass(frozen=True)
class Reservation:
    increase: Mapping[tuple[str, str], Decimal] = field(default_factory=dict)
    """(connection, currency) -> the daily budget increase held by reserving actions."""
    actions: int = 0
    """Reserving actions across the installation."""
    budget_changes: Mapping[tuple[str, str, str], int] = field(default_factory=dict)
    """(source, connection, entity) -> ``set_daily_budget`` actions pending, in flight or applied in the last
    hour, for platforms with an hourly budget change limit (``BUDGET_CHANGES_PER_HOUR``)."""


@dataclass(frozen=True)
class Planned:
    """One action of a plan as the guardrails see it."""

    connection_id: str
    source: str
    action_type: str
    entity: str
    entity_kind: str
    impact: Impact


REAUTH_RULES: Final = (
    ("budget_increase", "a budget increase"),
    ("countries_added", "adding countries"),
    ("start_paused_campaign", "starting a paused campaign"),
)
"""(key, words): the only changes that ask for re-authentication in the panel (P24.51). ``_per_action``
sets ``reauth_required`` only by naming one of these keys; ``reauthentication_sentence`` names their words."""


def reauthentication_sentence() -> str:
    """The one sentence every screen shows for when MIA asks again (``WriteSettings.reauthentication``)."""
    words = [w for _, w in REAUTH_RULES]
    listed = ", ".join(words[:-1]) + f" or {words[-1]}" if len(words) > 1 else words[0]
    return (
        "MIA asks for your password again, and your authenticator code when two-factor sign-in is on, "
        f"before {listed}, and before any change you approve from a link your agent sends."
    )


@dataclass(frozen=True)
class Verdict:
    checks: tuple[Mapping[str, str], ...]
    """{rule, limit, value, result: pass} per guardrail the action touched."""
    budget_increase: Decimal | None
    currency: str | None
    reauth_required: bool
    reauth_rules: tuple[str, ...] = ()
    """The ``REAUTH_RULES`` keys that made ``reauth_required`` true."""


@dataclass(frozen=True)
class GuardrailChange:
    """One guardrail change asked over MCP (``guardrails_set``); only the fields of ``setting`` are read."""

    setting: str
    """``master_switch``, ``enablement``, ``limit``, ``budget_ceiling`` or ``account_limit``."""
    on: bool | None = None
    platform: str | None = None
    action_type: str | None = None
    name: str | None = None
    value: int | None = None
    connection_id: str | None = None
    entity: str | None = None
    amount: object = None
    currency: object = None


@dataclass(frozen=True)
class Tightening:
    outcome: str
    """``applied``, ``unchanged`` or ``human`` (nothing changed; the human makes it in the panel)."""
    reason: str


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _pct(part: Decimal, whole: Decimal) -> Decimal:
    return part * 100 / whole


def _show_pct(value: Decimal) -> str:
    return f"{value.quantize(Decimal('0.1'))}%"


def _amount(value: object) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, int | str | Decimal):
        raise GuardrailError("the amount must be a positive number")
    try:
        amount = Decimal(str(value).strip())
    except InvalidOperation:
        raise GuardrailError("the amount must be a positive number") from None
    if not amount.is_finite() or amount <= 0:
        raise GuardrailError("the amount must be a positive number")
    return amount


def _currency(value: object) -> str:
    if not isinstance(value, str) or len(value) != 3 or not value.isalpha():
        raise GuardrailError("the currency must be an ISO 4217 code such as USD")
    return value.upper()


# --- settings --------------------------------------------------------------------------------------------


class GuardrailStore:
    """Guardrail settings in ``state.sqlite``; every change is audited in ``write_setting_events``."""

    def __init__(self, engine: Engine, clock: Callable[[], datetime] | None = None) -> None:
        self._engine = engine
        self._clock = clock or (lambda: datetime.now(UTC))

    @property
    def engine(self) -> Engine:
        return self._engine

    def settings(self, conn: SAConnection | None = None) -> GuardrailSettings:
        if conn is None:
            with self._engine.connect() as own:
                return self.settings(own)
        stored = {
            k: json.loads(v)
            for k, v in conn.execute(
                select(settings.c.key, settings.c.value).where(
                    settings.c.key.in_((MASTER_KEY, ENABLED_KEY, LIMITS_KEY))
                )
            ).all()
        }
        limits = dict(LIMIT_DEFAULTS)
        for name, value in (stored.get(LIMITS_KEY) or {}).items():
            if name in limits and isinstance(value, int) and not isinstance(value, bool):
                limits[name] = value
        enabled = frozenset(
            (str(source), str(action_type))
            for source, action_type in (e.split(":", 1) for e in stored.get(ENABLED_KEY) or [] if ":" in e)
        )
        ceilings: dict[tuple[str, str], BudgetLimit] = {}
        accounts: dict[str, BudgetLimit] = {}
        for row in conn.execute(select(write_budget_limits)).all():
            m = row._mapping
            limit = BudgetLimit(Decimal(m["amount"]), m["currency"])
            if m["scope"] == "account":
                accounts[m["connection_id"]] = limit
            else:
                ceilings[(m["connection_id"], m["entity"])] = limit
        return GuardrailSettings(
            master_switch=stored.get(MASTER_KEY) is True,
            enabled=enabled,
            limits=limits,
            ceilings=ceilings,
            account_limits=accounts,
        )

    def _audit(self, conn: SAConnection, actor: str, setting: str, value: object) -> None:
        if not isinstance(actor, str) or not actor.strip():
            raise GuardrailError("a guardrail change needs an actor")
        conn.execute(
            insert(write_setting_events).values(
                at=_iso(self._clock()), actor=actor, setting=setting, value=json.dumps(value, sort_keys=True)
            )
        )

    def _put(self, conn: SAConnection, key: str, value: object) -> None:
        stmt = sqlite_insert(settings).values(
            key=key, value=json.dumps(value, sort_keys=True), updated_at=_iso(self._clock())
        )
        conn.execute(
            stmt.on_conflict_do_update(
                index_elements=[settings.c.key],
                set_={"value": stmt.excluded.value, "updated_at": stmt.excluded.updated_at},
            )
        )

    def set_master_switch(self, on: bool, *, actor: str) -> None:
        with self._engine.begin() as conn:
            self._write_master(conn, on, actor)

    def _write_master(self, conn: SAConnection, on: bool, actor: str) -> None:
        if not isinstance(on, bool):
            raise GuardrailError("the master switch is on or off")
        self._put(conn, MASTER_KEY, on)
        self._audit(conn, actor, MASTER_KEY, on)

    @staticmethod
    def _check_enablement(source: str, action_type: str, on: object) -> None:
        if not catalog.entity_kinds(action_type, source):
            raise GuardrailError(f"{action_type} on {source} is not in the action catalog")
        if not isinstance(on, bool):
            raise GuardrailError("enablement is on or off")

    def set_enabled(self, source: str, action_type: str, on: bool, *, actor: str) -> None:
        self._check_enablement(source, action_type, on)
        with self._engine.begin() as conn:
            self._write_enabled(conn, source, action_type, on, actor)

    def _write_enabled(self, conn: SAConnection, source: str, action_type: str, on: bool, actor: str) -> None:
        current = set(self.settings(conn).enabled)
        if on:
            current.add((source, action_type))
        else:
            current.discard((source, action_type))
        self._put(conn, ENABLED_KEY, sorted(f"{s}:{a}" for s, a in current))
        self._audit(conn, actor, f"{ENABLED_KEY}:{source}:{action_type}", on)

    @staticmethod
    def _check_limit(name: str, value: object) -> int:
        if name not in LIMIT_RANGES:
            raise GuardrailError(f"unknown guardrail limit {name!r}")
        low, high = LIMIT_RANGES[name]
        if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
            raise GuardrailError(f"{name} must be a whole number from {low} to {high}")
        return value

    def set_limit(self, name: str, value: int, *, actor: str) -> None:
        value = self._check_limit(name, value)
        with self._engine.begin() as conn:
            self._write_limit(conn, name, value, actor)

    def _write_limit(self, conn: SAConnection, name: str, value: int, actor: str) -> None:
        limits = {**self.settings(conn).limits, name: value}
        self._put(conn, LIMITS_KEY, {k: v for k, v in limits.items() if v != LIMIT_DEFAULTS[k]})
        self._audit(conn, actor, f"{LIMITS_KEY}:{name}", value)

    @staticmethod
    def _budget_key(scope: str, connection_id: str, entity: str) -> Any:
        return and_(
            write_budget_limits.c.connection_id == connection_id,
            write_budget_limits.c.scope == scope,
            write_budget_limits.c.entity == entity,
        )

    @staticmethod
    def _known_connection(conn: SAConnection, connection_id: str) -> None:
        known = conn.execute(
            select(connections.c.connection_id).where(connections.c.connection_id == connection_id)
        ).scalar_one_or_none()
        if known is None:
            raise GuardrailError("unknown connection")

    def _set_budget(
        self, scope: str, connection_id: str, entity: str, amount: object, currency: object, actor: str
    ) -> None:
        with self._engine.begin() as conn:
            self._known_connection(conn, connection_id)
            value = None if amount is None else (_amount(amount), _currency(currency))
            self._write_budget(conn, scope, connection_id, entity, value, actor)

    def _write_budget(
        self,
        conn: SAConnection,
        scope: str,
        connection_id: str,
        entity: str,
        value: tuple[Decimal, str] | None,
        actor: str,
    ) -> None:
        key = self._budget_key(scope, connection_id, entity)
        setting = f"{scope}_budget_limit:{connection_id}:{entity}".rstrip(":")
        if value is None:
            conn.execute(delete(write_budget_limits).where(key))
            self._audit(conn, actor, setting, None)
            return
        amount, code = value
        stmt = sqlite_insert(write_budget_limits).values(
            connection_id=connection_id,
            scope=scope,
            entity=entity,
            amount=str(amount),
            currency=code,
            updated_at=_iso(self._clock()),
        )
        conn.execute(
            stmt.on_conflict_do_update(
                index_elements=[
                    write_budget_limits.c.connection_id,
                    write_budget_limits.c.scope,
                    write_budget_limits.c.entity,
                ],
                set_={
                    "amount": stmt.excluded.amount,
                    "currency": stmt.excluded.currency,
                    "updated_at": stmt.excluded.updated_at,
                },
            )
        )
        self._audit(conn, actor, setting, {"amount": str(amount), "currency": code})

    @staticmethod
    def _check_entity(entity: str) -> None:
        kind, sep, entity_id = entity.partition("/")
        if not sep or not kind or not entity_id:
            raise GuardrailError("entity must be <kind>/<id>")

    def set_budget_ceiling(
        self, connection_id: str, entity: str, amount: object, currency: object = None, *, actor: str
    ) -> None:
        """The absolute daily budget ceiling of ``entity`` (``<kind>/<id>``); ``amount=None`` clears it."""
        self._check_entity(entity)
        self._set_budget("entity", connection_id, entity, amount, currency, actor)

    def set_account_limit(
        self, connection_id: str, amount: object, currency: object = None, *, actor: str
    ) -> None:
        """The daily budget increase limit of the account behind ``connection_id``; ``None`` clears it."""
        self._set_budget("account", connection_id, "", amount, currency, actor)

    # --- tighten-only (P17.24: guardrails_set over MCP) ----------------------------------------------------

    def tighten(self, change: GuardrailChange, *, actor: str) -> Tightening:
        """Apply ``change`` only when it makes writes stricter; otherwise change nothing (S-05).

        Applied: the master switch off, an action type disabled, a lower numeric limit, a lower entity budget
        ceiling or account increase limit in the same currency. Left to the human (``outcome="human"``):
        the switch on, enabling, raising, a first or removed ceiling or account limit, a currency change.
        The current value is read in the same transaction as the write, so a concurrent change by the panel
        can never turn a lowering into a raise. A malformed value raises :class:`GuardrailError` with the
        panel's text; a value already in place is ``unchanged`` and records no event.
        """
        kind = change.setting
        wanted: tuple[Decimal, str] | None = None
        if kind == "enablement":
            self._check_enablement(change.platform or "", change.action_type or "", change.on)
        elif kind == "limit":
            self._check_limit(change.name or "", change.value)
        elif kind in ("budget_ceiling", "account_limit"):
            if kind == "budget_ceiling":
                self._check_entity(change.entity or "")
            wanted = None if change.amount is None else (_amount(change.amount), _currency(change.currency))
        elif kind == "master_switch":
            if not isinstance(change.on, bool):
                raise GuardrailError("the master switch is on or off")
        else:
            raise GuardrailError(f"unknown guardrail setting {kind!r}")
        with self._engine.begin() as conn:
            current = self.settings(conn)
            if kind == "master_switch":
                on = bool(change.on)
                if on == current.master_switch:
                    return Tightening("unchanged", "the master switch already has this value")
                if on:
                    return Tightening("human", "turning writes on is the human's step (off by default, S-05)")
                self._write_master(conn, False, actor)
                return Tightening("applied", "writes are off: every new proposal is refused")
            if kind == "enablement":
                pair = (str(change.platform), str(change.action_type))
                if bool(change.on) == (pair in current.enabled):
                    return Tightening("unchanged", "the action type already has this enablement")
                if change.on:
                    return Tightening("human", "enabling an action type is the human's step (S-05)")
                self._write_enabled(conn, pair[0], pair[1], False, actor)
                return Tightening("applied", "the action type is disabled")
            if kind == "limit":
                name, value = str(change.name), int(change.value or 0)
                now = current.limits[name]
                if value == now:
                    return Tightening("unchanged", "the limit already has this value")
                if value > now:
                    return Tightening("human", "raising a limit is the human's step (S-05)")
                self._write_limit(conn, name, value, actor)
                return Tightening("applied", "the limit is lowered")
            connection_id = str(change.connection_id or "")
            self._known_connection(conn, connection_id)
            if kind == "budget_ceiling":
                scope, entity = "entity", str(change.entity)
                existing = current.ceilings.get((connection_id, entity))
                label = "budget ceiling"
            else:
                scope, entity = "account", ""
                existing = current.account_limits.get(connection_id)
                label = "account increase limit"
            if wanted is None:
                if existing is None:
                    return Tightening("unchanged", f"no {label} is set")
                return Tightening("human", f"removing a {label} is the human's step (S-05)")
            amount, code = wanted
            if existing is None:
                return Tightening(
                    "human", f"setting a first {label} allows budget increases: the human's step (S-05)"
                )
            if existing.currency != code:
                return Tightening("human", f"changing the {label}'s currency is the human's step (S-05)")
            if amount == existing.amount:
                return Tightening("unchanged", f"the {label} already has this amount")
            if amount > existing.amount:
                return Tightening("human", f"raising a {label} is the human's step (S-05)")
            self._write_budget(conn, scope, connection_id, entity, (amount, code), actor)
            return Tightening("applied", f"the {label} is lowered")

    def events(self) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(select(write_setting_events).order_by(write_setting_events.c.event_id)).all()
        return [{**r._mapping, "value": json.loads(r._mapping["value"])} for r in rows]


# --- reservation and evaluation ----------------------------------------------------------------------------


def reservation(conn: SAConnection, now: datetime, exclude: Collection[str] = ()) -> Reservation:
    """What reserving actions hold now: pending (not expired), in-flight and applied in the last 24 h, plus
    the usage deleted projects left behind (``write_usage``)."""
    at, since, hour = _iso(now), _iso(now - WINDOW), _iso(now - HOUR)
    applied_at = (
        select(action_events.c.action_id, func.max(action_events.c.at).label("applied_at"))
        .where(action_events.c.to_status.in_(sorted(APPLIED)))
        .group_by(action_events.c.action_id)
        .subquery()
    )
    query = (
        select(
            proposal_actions.c.action_id,
            proposal_actions.c.connection_id,
            proposal_actions.c.budget_increase,
            proposal_actions.c.budget_currency,
            proposal_actions.c.source,
            proposal_actions.c.entity,
            proposal_actions.c.action_type,
            proposal_actions.c.status,
            applied_at.c.applied_at,
        )
        .join(action_proposals, action_proposals.c.proposal_id == proposal_actions.c.proposal_id)
        .outerjoin(applied_at, applied_at.c.action_id == proposal_actions.c.action_id)
        .where(
            or_(
                and_(proposal_actions.c.status == PENDING, action_proposals.c.expires_at > at),
                proposal_actions.c.status.in_(sorted(IN_FLIGHT)),
                and_(proposal_actions.c.status.in_(sorted(APPLIED)), applied_at.c.applied_at >= since),
            )
        )
    )
    u = write_usage.c
    left_behind = select(
        u.action_id,
        u.connection_id,
        u.budget_increase,
        u.budget_currency,
        u.source,
        u.entity,
        u.action_type,
        literal("applied").label("status"),
        u.counted_from,
    ).where(u.counted_from >= since)
    increase: dict[tuple[str, str], Decimal] = {}
    count = 0
    changes: dict[tuple[str, str, str], int] = {}
    # the deleted projects' usage (write_usage) counts like applied actions from ``counted_from``
    for row in [*conn.execute(query).all(), *conn.execute(left_behind).all()]:
        action_id, connection_id, amount, currency, source, entity, action_type, status, applied = row
        if action_id in exclude:
            continue
        count += 1
        if (
            action_type == "set_daily_budget"
            and source in BUDGET_CHANGES_PER_HOUR
            and (status not in APPLIED or (applied is not None and applied >= hour))
        ):
            key3 = (source, connection_id, entity)
            changes[key3] = changes.get(key3, 0) + 1
        if amount is not None and currency is not None:
            key = (connection_id, currency)
            increase[key] = increase.get(key, Decimal(0)) + Decimal(amount)
    return Reservation(increase, count, changes)


def _check(rule: str, limit: str, value: str) -> dict[str, str]:
    return {"rule": rule, "limit": limit, "value": value, "result": "pass"}


def _per_action(s: GuardrailSettings, p: Planned) -> Verdict:
    """The per-action limits; raises :class:`GuardrailViolation` on the first one broken."""
    i, limits = p.impact, s.limits
    checks: list[dict[str, str]] = []
    increase = Decimal(0)
    reauth: list[str] = []
    if i.budget_before is not None and i.budget_after is not None and i.budget_after != i.budget_before:
        before, after = i.budget_before, i.budget_after
        if i.currency is None:
            raise GuardrailViolation("the budget change names no currency")
        if after > before:
            cap = limits["budget_increase_per_action"]
            if before <= 0:
                raise GuardrailViolation(
                    "a budget increase from zero cannot be measured against the per-action limit"
                )
            pct = _pct(after - before, before)
            if pct > cap:
                raise GuardrailViolation(
                    f"the budget increase of {_show_pct(pct)} exceeds the limit of {cap}% per action"
                )
            checks.append(_check("budget_increase_per_action", f"{cap}%", _show_pct(pct)))
            ceiling = s.ceilings.get((p.connection_id, p.entity))
            if ceiling is None:
                raise GuardrailViolation(
                    "no daily budget ceiling is set for this entity; no budget increase can be proposed "
                    "until the user enters it in the panel"
                )
            if ceiling.currency != i.currency:
                raise GuardrailViolation(
                    f"the entity's daily budget ceiling is in {ceiling.currency}, the budget in {i.currency}"
                )
            if after > ceiling.amount:
                raise GuardrailViolation(
                    f"the new daily budget {after} {i.currency} exceeds the entity's ceiling of "
                    f"{ceiling.show()}"
                )
            checks.append(_check("daily_budget_ceiling_per_entity", ceiling.show(), f"{after} {i.currency}"))
            increase += after - before
            reauth.append("budget_increase")
        else:
            cap = limits["budget_decrease_per_action"]
            pct = _pct(before - after, before) if before > 0 else Decimal(0)
            if pct > cap:
                raise GuardrailViolation(
                    f"the budget decrease of {_show_pct(pct)} exceeds the limit of {cap}% per action"
                )
            checks.append(_check("budget_decrease_per_action", f"{cap}%", _show_pct(pct)))
    if i.bid_after is not None and i.bid_after != i.bid_before:
        cap = limits["bid_target_change_per_action"]
        if i.bid_before is None or i.bid_before <= 0:
            raise GuardrailViolation(
                "the bid or target has no current value to measure the change against the per-action limit"
            )
        pct = _pct(abs(i.bid_after - i.bid_before), i.bid_before)
        if pct > cap:
            raise GuardrailViolation(
                f"the bid or target change of {_show_pct(pct)} exceeds the limit of {cap}% per action"
            )
        checks.append(_check("bid_target_change_per_action", f"{cap}%", _show_pct(pct)))
    if i.countries_added:
        cap = limits["countries_added_per_action"]
        if i.countries_added > cap:
            raise GuardrailViolation(
                f"{i.countries_added} countries added exceed the limit of {cap} per action"
            )
        checks.append(_check("countries_added_per_action", str(cap), str(i.countries_added)))
        reauth.append("countries_added")
    if i.keywords_added:
        cap = limits["keywords_added_per_action"]
        if i.keywords_added > cap:
            raise GuardrailViolation(
                f"{i.keywords_added} keywords added exceed the limit of {cap} per action"
            )
        checks.append(_check("keywords_added_per_action", str(cap), str(i.keywords_added)))
    if i.starts_paused:
        if i.started_budget is not None and i.started_budget > 0:
            if i.currency is None:
                raise GuardrailViolation("the started entity's budget names no currency")
            increase += i.started_budget
            checks.append(
                _check(
                    "start_paused_entity", "counts as a budget increase", f"{i.started_budget} {i.currency}"
                )
            )
        if p.entity_kind == "campaign":
            reauth.append("start_paused_campaign")
    rules = tuple(reauth)
    if increase > 0:
        return Verdict(tuple(checks), increase, i.currency, bool(rules), rules)
    return Verdict(tuple(checks), None, None, bool(rules), rules)


def evaluate(
    s: GuardrailSettings, plan: Sequence[Planned], reserved: Reservation
) -> list[Verdict | GuardrailViolation]:
    """Per action of ``plan``: its verdict, or the guardrail it breaks. Account and daily limits count the
    reservation plus the plan's earlier actions."""
    out: list[Verdict | GuardrailViolation] = []
    increase = dict(reserved.increase)
    count = reserved.actions
    changes = dict(reserved.budget_changes)
    per_day = s.limits["actions_applied_per_day"]
    for p in plan:
        try:
            s.check_enabled(p.source, p.action_type)
            verdict = _per_action(s, p)
            checks = list(verdict.checks)
            if verdict.budget_increase is not None and verdict.currency is not None:
                limit = s.account_limits.get(p.connection_id)
                if limit is None:
                    raise GuardrailViolation(  # P24.96: the limit as the panel labels it, and its page
                        "no daily budget increase limit is set for this account; no budget increase or start "
                        "of a paused entity (a restart) can be proposed until the human enters "
                        f'"Daily budget increase limit" for {p.connection_id} on MIA\'s Guardrails page '
                        "/actions/guardrails (human_step_link step=guardrails)"
                    )
                if limit.currency != verdict.currency:
                    raise GuardrailViolation(
                        f"the account's daily increase limit is in {limit.currency}, the budget in "
                        f"{verdict.currency}"
                    )
                key = (p.connection_id, verdict.currency)
                total = increase.get(key, Decimal(0)) + verdict.budget_increase
                if total > limit.amount:
                    raise GuardrailViolation(
                        f"the account's daily budget increase limit of {limit.show()} would be exceeded "
                        "(pending, in-flight and recently applied actions count)"
                    )
                checks.append(_check("daily_budget_increase_per_account", limit.show(), "within the limit"))
            if count + 1 > per_day:
                raise GuardrailViolation(
                    f"the limit of {per_day} actions per day is reached (pending, in-flight and recently "
                    "applied actions count)"
                )
            checks.append(_check("actions_applied_per_day", str(per_day), "within the limit"))
            hourly = BUDGET_CHANGES_PER_HOUR.get(p.source) if p.action_type == "set_daily_budget" else None
            if hourly is not None:
                done = changes.get((p.source, p.connection_id, p.entity), 0)
                if done + 1 > hourly:
                    raise GuardrailViolation(
                        f"{p.source} allows at most {hourly} budget changes per ad set per hour; {done} on "
                        f"{p.entity} are pending, in flight or applied in the last hour"
                    )
                checks.append(_check("budget_changes_per_hour", str(hourly), str(done + 1)))
        except GuardrailViolation as exc:
            out.append(exc)
            continue
        if verdict.budget_increase is not None and verdict.currency is not None:
            key = (p.connection_id, verdict.currency)
            increase[key] = increase.get(key, Decimal(0)) + verdict.budget_increase
        count += 1
        if p.action_type == "set_daily_budget" and p.source in BUDGET_CHANGES_PER_HOUR:
            key3 = (p.source, p.connection_id, p.entity)
            changes[key3] = changes.get(key3, 0) + 1
        out.append(
            Verdict(
                tuple(checks),
                verdict.budget_increase,
                verdict.currency,
                verdict.reauth_required,
                verdict.reauth_rules,
            )
        )
    return out
