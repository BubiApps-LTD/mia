# SPDX-License-Identifier: AGPL-3.0-only

"""C-09 Meta Ads writes (P9.07): the write specs of the v1 action catalog and the Graph API update request.

docs/writes/action-catalog.md, docs/connectors/meta-ads.md. One approved action is one ``POST /<object id>``
(form fields), sent once:

- ``set_status`` (campaign, ad set, ad): ``status`` ``paused`` → ``PAUSED``, ``active`` → ``ACTIVE``; a
  deleted or archived object is refused.
- ``set_daily_budget`` (campaign or ad set): the ``daily_budget`` of the level that holds it: the campaign
  when Advantage campaign budget is on (``budget_level`` campaign), else the ad set. A proposal on the other
  level, or on a lifetime budget, is refused and names the right entity. The amount is sent as Meta's
  integer in the currency's smallest unit. Meta accepts at most 4 budget changes per ad set per hour; the
  guardrails count them (``mia.actions.guardrails``), and Meta's own refusal (613/1487632) is ``failed``.
- ``set_bid_target`` (ad set): ``bid_amount`` (bid cap and cost cap strategies) or ``roas_average_floor``
  (minimum ROAS, Meta's value times 10000 in ``bid_constraints``), always within the ad set's bid strategy: a
  field of another strategy, or a value the ad set does not have yet, is refused.
- ``targeting_countries`` (ad set): ``add``/``remove`` ISO countries in ``targeting.geo_locations.countries``.
  Meta replaces the whole targeting object on update, so the dispatcher reads the entire live object and
  writes it back with only the country list changed; the whole object is a touched field, so any other
  targeting change after the proposal is stale.
- **Advantage+:** Meta closed API updates of legacy Advantage+ shopping and app campaigns (ASC/AAC,
  ``smart_promotion_type`` ``AUTOMATED_SHOPPING_ADS``/``SMART_APP_PROMOTION``) in v26.0. An action on such a
  campaign or its ad sets and ads is proposed with a warning and becomes ``manual_required`` at execution
  without a request (the user applies it in Ads Manager); a refusal by Meta that names Advantage+ is
  ``manual_required`` too.

Answers: 2xx ``{"success": true}`` → read-back; a Graph error of a known kind (validation, permission, token,
throttling) → ``failed``, nothing applied; Meta's transient errors (codes 1, 2, ``is_transient``), any other
answer or a lost connection → ``unknown`` (reconciled by a live read, never resent). Meta has no
idempotency key for updates.
"""

import json
import re
from collections.abc import Mapping
from decimal import Decimal, InvalidOperation
from typing import Any, Final
from urllib.parse import urlencode

from mia.actions.dispatch import DispatchRejectedError, DispatchRequest, ManualRequiredError
from mia.actions.spec import ActionRejectedError, Change, Impact, WriteSpec
from mia.connectors.base.errors import BadResponse, TransientError
from mia.connectors.base.http import Response
from mia.connectors.base.live import LiveEntity
from mia.connectors.meta_ads.entities import offset
from mia.connectors.meta_ads.throttle import AUTH_CODES, PERMISSION_CODES, RATE_LIMIT_CODES, graph_error

SOURCE: Final = "meta_ads"
STATUS: Final = {"paused": "PAUSED", "active": "ACTIVE"}
_PARAM_STATUS: Final = {v: k for k, v in STATUS.items()}
LEGACY_ADVANTAGE: Final = frozenset({"AUTOMATED_SHOPPING_ADS", "SMART_APP_PROMOTION"})
"""``smart_promotion_type`` of the legacy Advantage+ campaigns whose API updates Meta closed in v26.0."""
BID_FIELDS: Final[Mapping[str, frozenset[str]]] = {
    "bid_amount": frozenset({"LOWEST_COST_WITH_BID_CAP", "COST_CAP"}),
    "roas_average_floor": frozenset({"LOWEST_COST_WITH_MIN_ROAS"}),
}
"""The bid field MIA changes → the ad set bid strategies that use it."""
ROAS_SCALE: Final = Decimal(10_000)
"""Meta's ``roas_average_floor`` is the minimum ROAS times 10000 (1.5 → 15000)."""
ROAS_RANGE: Final = (Decimal("0.01"), Decimal("1000"))
BUDGET_CHANGES_PER_HOUR: Final = 4
"""Meta's limit of budget changes per ad set per hour (error 613, subcode 1487632)."""
BUDGET_LIMIT_SUBCODE: Final = 1487632
TRANSIENT_CODES: Final = frozenset({1, 2})
"""Meta's "unknown error" and "service temporarily unavailable": the update may have happened."""
OTHER_LOCATIONS: Final = (
    "regions", "cities", "zips", "places", "geo_markets", "custom_locations", "country_groups",
    "electoral_districts", "medium_geo_areas", "large_geo_areas", "metro_areas", "neighborhoods",
    "subcities", "subneighborhoods",
)  # fmt: skip
"""``geo_locations`` keys other than ``countries``: a targeting with one of them still has a location."""
LOCKED_WARNING: Final = (
    "This is a legacy Advantage+ campaign: Meta closed its updates through the Marketing API in v26.0, so "
    "the action becomes manual_required at execution and is applied in Ads Manager."
)
BID_WARNING: Final = (
    "In iOS 14.5+ campaigns Meta asks that a bid or ROAS limit run for at least 3 days; changing it sooner "
    "can restart learning."
)
COUNTRIES_WARNING: Final = (
    "MIA writes the ad set's entire targeting object back with only the country list changed."
)
_NANO: Final = Decimal("0.000000001")
_COUNTRY: Final = re.compile(r"\A[A-Z]{2}\Z")


# --- params ---------------------------------------------------------------------------------------------


def _number(value: object, what: str) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, str | int | float | Decimal):
        raise ActionRejectedError(f"{what} must be a positive number")
    try:
        number = Decimal(str(value).strip())
    except InvalidOperation:
        raise ActionRejectedError(f"{what} must be a positive number") from None
    if not number.is_finite() or number <= 0:
        raise ActionRejectedError(f"{what} must be a positive number")
    return number


def _decimal(value: object) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value))
    except InvalidOperation:
        return None


def _minor(amount: Decimal, currency: str | None, what: str) -> int:
    """``amount`` in Meta's integer of the currency's smallest unit; refused if it does not fit."""
    scale = offset(currency)
    minor = amount * scale
    if minor != minor.to_integral_value():
        unit = (Decimal(1) / scale).normalize()
        raise ActionRejectedError(f"{what} must be a multiple of {unit:f} {currency}")
    return int(minor)


def _countries(params: Mapping[str, Any], key: str) -> list[str]:
    raw = params.get(key, [])
    if not isinstance(raw, list) or not all(isinstance(c, str) for c in raw):
        raise ActionRejectedError(f"params.{key} must be a list of ISO country codes")
    codes = [c.strip().upper() for c in raw]
    bad = [c for c in codes if not _COUNTRY.match(c)]
    if bad:
        raise ActionRejectedError(f"params.{key}: {', '.join(bad)} is not a two-letter ISO country code")
    if len(set(codes)) != len(codes):
        raise ActionRejectedError(f"params.{key} names a country twice")
    return sorted(codes)


# --- platform rules --------------------------------------------------------------------------------------


def _writable(kind: str, live: Mapping[str, Any]) -> None:
    status = live.get("status")
    if status not in _PARAM_STATUS:
        raise ActionRejectedError(f"the {kind}'s status is {status}; only an active or paused one changes")


def _locked(live: Mapping[str, Any]) -> tuple[tuple[str, ...], dict[str, Any], tuple[str, ...]]:
    """(touched, expected, warnings) of the campaign's Advantage+ type. Every Meta action touches it (a change
    after the proposal is stale); only a legacy Advantage+ campaign puts it in the expected values, where the
    dispatcher reads it. The expected values otherwise hold only the fields the action changes, so a change
    that did not happen reads back as ``failed``, not ``partially_applied``."""
    kind = live.get("smart_promotion_type")
    if kind in LEGACY_ADVANTAGE:
        return ("smart_promotion_type",), {"smart_promotion_type": kind}, (LOCKED_WARNING,)
    return ("smart_promotion_type",), {}, ()


def _only(kind: str, action_type: str, kinds: tuple[str, ...]) -> None:
    if kind not in kinds:
        raise ActionRejectedError(f"{action_type} on meta_ads applies to: {', '.join(kinds)}")


# --- specs -----------------------------------------------------------------------------------------------


class SetStatus:
    source = SOURCE
    action_type = "set_status"
    params = frozenset({"status"})

    def plan(self, kind: str, params: Mapping[str, Any], live: LiveEntity) -> Change:
        _only(kind, self.action_type, ("campaign", "adset", "ad"))
        status = params.get("status")
        if status not in STATUS:
            raise ActionRejectedError("params.status must be paused or active")
        target, fields = STATUS[str(status)], live.fields
        _writable(kind, fields)
        current = str(fields["status"])
        if current == target:
            raise ActionRejectedError(f"the {kind} is already {target}")
        lock_touched, lock_after, warnings = _locked(fields)
        starts = target == "ACTIVE"
        budget = _decimal(fields.get("daily_budget")) if kind != "ad" else None
        touched: tuple[str, ...] = ("status", *lock_touched)
        if starts and budget is not None:
            touched += ("daily_budget", "currency")
        return Change(
            touched,
            {"status": target, **lock_after},
            "set_status",
            {"status": _PARAM_STATUS[current]},
            warnings,
            Impact(
                currency=fields.get("currency") if starts and budget is not None else None,
                starts_paused=starts,
                started_budget=budget if starts else None,
            ),
        )


class SetDailyBudget:
    source = SOURCE
    action_type = "set_daily_budget"
    params = frozenset({"amount", "currency"})

    def plan(self, kind: str, params: Mapping[str, Any], live: LiveEntity) -> Change:
        _only(kind, self.action_type, ("campaign", "adset"))
        fields = live.fields
        amount = _number(params.get("amount"), "params.amount")
        currency = fields.get("currency")
        if str(params.get("currency") or "").strip().upper() != currency:
            raise ActionRejectedError(f"params.currency must be the account currency {currency}")
        minor = _minor(amount, currency, "params.amount")
        _writable(kind, fields)
        before = _decimal(fields.get("daily_budget"))
        if kind == "campaign" and fields.get("budget_level") != "campaign":
            raise ActionRejectedError(
                "Advantage campaign budget is off for this campaign: the budget is on its ad sets, so "
                "propose set_daily_budget on adset/<id>"
            )
        if before is None:
            if fields.get("lifetime_budget") is not None:
                raise ActionRejectedError(
                    f"the {kind} has a lifetime budget; MIA changes only a daily budget"
                )
            raise ActionRejectedError(
                "the budget is on the campaign (Advantage campaign budget): propose set_daily_budget on "
                f"campaign/{fields.get('campaign_id')}"
            )
        after = amount.quantize(_NANO)
        if after == before:
            raise ActionRejectedError(f"the daily budget is already {after.normalize():f} {currency}")
        lock_touched, lock_after, warnings = _locked(fields)
        touched = ("daily_budget", "daily_budget_minor", "currency", *lock_touched)
        if kind == "campaign":
            touched += ("budget_level",)
        return Change(
            touched,
            {"daily_budget": after, "daily_budget_minor": str(minor), **lock_after},
            "set_daily_budget",
            {"amount": f"{before.normalize():f}", "currency": currency},
            warnings,
            Impact(currency=currency, budget_before=before, budget_after=after),
        )


class SetBidTarget:
    source = SOURCE
    action_type = "set_bid_target"
    params = frozenset({"field", "value"})

    def plan(self, kind: str, params: Mapping[str, Any], live: LiveEntity) -> Change:
        _only(kind, self.action_type, ("adset",))
        fields = live.fields
        field = params.get("field")
        if field not in BID_FIELDS:
            raise ActionRejectedError("params.field must be bid_amount or roas_average_floor")
        value = _number(params.get("value"), "params.value")
        _writable(kind, fields)
        strategy = str(fields.get("bid_strategy") or "")
        if strategy not in BID_FIELDS[str(field)]:
            raise ActionRejectedError(
                f"the ad set bids with {strategy or 'no bid strategy'}; only the value its own strategy uses "
                "changes and the bid strategy type is never changed"
            )
        lock_touched, lock_after, warnings = _locked(fields)
        currency = fields.get("currency")
        if field == "bid_amount":
            before = _decimal(fields.get("bid_amount"))
            if before is None:
                raise ActionRejectedError(f"the ad set's {strategy} has no bid_amount yet")
            minor = _minor(value, currency, "params.value")
            after_value = value.quantize(_NANO)
            expected: dict[str, Any] = {"bid_amount": after_value, "bid_amount_minor": str(minor)}
            touched: tuple[str, ...] = ("bid_amount", "bid_amount_minor", "currency")
            impact = Impact(currency=currency, bid_before=before, bid_after=after_value)
        else:
            raw = _decimal(fields.get("roas_average_floor"))
            if raw is None:
                raise ActionRejectedError(f"the ad set's {strategy} has no roas_average_floor yet")
            before = raw / ROAS_SCALE
            scaled = value * ROAS_SCALE
            if not ROAS_RANGE[0] <= value <= ROAS_RANGE[1] or scaled != scaled.to_integral_value():
                raise ActionRejectedError(
                    "a roas_average_floor must be between 0.01 and 1000 with at most 4 decimals"
                )
            after_value = value
            expected = {"roas_average_floor": str(int(scaled))}
            touched = ("roas_average_floor",)
            impact = Impact(bid_before=before, bid_after=value)
        if after_value == before:
            raise ActionRejectedError(f"the {field} is already {after_value.normalize():f}")
        return Change(
            (*touched, "bid_strategy", *lock_touched),
            {**expected, **lock_after},
            "set_bid_target",
            {"field": field, "value": f"{before.normalize():f}"},
            (BID_WARNING, *warnings),
            impact,
        )


class TargetingCountries:
    source = SOURCE
    action_type = "targeting_countries"
    params = frozenset({"add", "remove"})

    def plan(self, kind: str, params: Mapping[str, Any], live: LiveEntity) -> Change:
        _only(kind, self.action_type, ("adset",))
        fields = live.fields
        add, remove = _countries(params, "add"), _countries(params, "remove")
        if not add and not remove:
            raise ActionRejectedError("params.add or params.remove must name a country")
        if set(add) & set(remove):
            raise ActionRejectedError("a country cannot be added and removed at once")
        _writable(kind, fields)
        targeting = fields.get("targeting")
        targeting = targeting if isinstance(targeting, Mapping) else {}
        excluded_geo = targeting.get("excluded_geo_locations")
        excluded = {
            str(c).upper()
            for c in ((excluded_geo.get("countries") or []) if isinstance(excluded_geo, Mapping) else [])
        }
        clash = sorted(set(add) & excluded)
        if clash:
            raise ActionRejectedError(
                f"{', '.join(clash)} is excluded in this ad set; change the exclusion in Ads Manager"
            )
        current = set(fields.get("countries") or [])
        already = sorted(set(add) & current)
        if already:
            raise ActionRejectedError(f"{', '.join(already)} is already targeted")
        missing = sorted(set(remove) - current)
        if missing:
            raise ActionRejectedError(f"{', '.join(missing)} is not targeted by this ad set")
        after = sorted((current - set(remove)) | set(add))
        geo = targeting.get("geo_locations")
        other = isinstance(geo, Mapping) and any(geo.get(k) for k in OTHER_LOCATIONS)
        if not after and not other:
            raise ActionRejectedError("the change leaves the ad set without a location, which Meta requires")
        lock_touched, lock_after, warnings = _locked(fields)
        return Change(
            ("countries", "targeting", *lock_touched),
            {"countries": after, **lock_after},
            "targeting_countries",
            {"add": remove, "remove": add},
            (COUNTRIES_WARNING, *warnings),
            Impact(countries_added=len(add)),
        )


SPECS: Final[Mapping[tuple[str, str], WriteSpec]] = {
    (SOURCE, s.action_type): s for s in (SetStatus(), SetDailyBudget(), SetBidTarget(), TargetingCountries())
}
"""The Meta write specs MIA ships (``mia.actions.platforms``)."""


# --- the update request ----------------------------------------------------------------------------------


def check_locked(request: DispatchRequest) -> None:
    """``ManualRequiredError`` before any request when the campaign is a legacy Advantage+ campaign."""
    if request.after.get("smart_promotion_type") in LEGACY_ADVANTAGE:
        raise ManualRequiredError(
            "Meta closed Marketing API updates of legacy Advantage+ campaigns "
            f"({request.after['smart_promotion_type']}); apply the change in Ads Manager"
        )


def with_countries(targeting: Mapping[str, Any], countries: list[str]) -> dict[str, Any]:
    """The entire targeting object with only ``geo_locations.countries`` replaced."""
    out = json.loads(json.dumps(targeting))
    geo = out.get("geo_locations")
    geo = dict(geo) if isinstance(geo, Mapping) else {}
    if countries:
        geo["countries"] = countries
    else:
        geo.pop("countries", None)
    out["geo_locations"] = geo
    return dict(out)


def update_of(request: DispatchRequest, live: Mapping[str, Any]) -> dict[str, str]:
    """The form fields of the ``POST /<id>`` update; ``live`` is the object as read just before (its whole
    targeting for a country change). ``DispatchRejectedError`` if it cannot be built (nothing is sent)."""
    after, action = request.after, request.action_type
    if action == "set_status":
        status = str(after.get("status"))
        if status not in _PARAM_STATUS:
            raise DispatchRejectedError(f"unexpected status {status}")
        return {"status": status}
    if action == "set_daily_budget":
        minor = str(after.get("daily_budget_minor") or "")
        if not minor.isdigit():
            raise DispatchRejectedError("no daily budget to send")
        return {"daily_budget": minor}
    if action == "set_bid_target":
        if "bid_amount_minor" in after:
            minor = str(after["bid_amount_minor"])
            if not minor.isdigit():
                raise DispatchRejectedError("no bid amount to send")
            return {"bid_amount": minor}
        floor = str(after.get("roas_average_floor") or "")
        if not floor.isdigit():
            raise DispatchRejectedError("no ROAS floor to send")
        return {"bid_constraints": json.dumps({"roas_average_floor": int(floor)})}
    if action == "targeting_countries":
        countries = after.get("countries")
        targeting = live.get("targeting")
        if not isinstance(countries, list) or not isinstance(targeting, Mapping):
            raise DispatchRejectedError("the ad set's targeting cannot be read")
        return {"targeting": json.dumps(with_countries(targeting, [str(c) for c in countries]))}
    raise DispatchRejectedError(f"{action} is not a Meta write")


def form(fields: Mapping[str, str]) -> bytes:
    return urlencode(dict(fields)).encode("utf-8")


def check_answer(response: Response) -> None:
    """Map Meta's answer to an update to the executor's outcomes (``mia.actions.dispatch``)."""
    status = response.status
    body: object = response.body
    if isinstance(body, bytes | bytearray):
        try:
            body = json.loads(body)
        except (UnicodeDecodeError, ValueError):
            body = None
    if 200 <= status < 300:
        if isinstance(body, Mapping) and body.get("success") is True:
            return
        raise BadResponse('the update answer is not {"success": true}')
    error = graph_error(body) if body is not None else None
    if error is None:
        raise TransientError(f"HTTP {status} from Meta after the request was sent")
    what = f"Meta error {error.code}" + (f"/{error.subcode}" if error.subcode else "")
    text = f"{what}: {error.message[:300]}"
    transient = (
        isinstance(body, Mapping)
        and isinstance(body.get("error"), Mapping)
        and (body["error"].get("is_transient") is True)
    )
    if status >= 500 or error.code in TRANSIENT_CODES or transient:
        raise TransientError(f"HTTP {status} from Meta after the request was sent ({text})")
    if "advantage+" in error.message.lower():
        raise ManualRequiredError(f"Meta does not accept this change over the API ({text})")
    if error.code in RATE_LIMIT_CODES:
        if error.subcode == BUDGET_LIMIT_SUBCODE:
            raise DispatchRejectedError(
                f"Meta allows {BUDGET_CHANGES_PER_HOUR} budget changes per ad set per hour; nothing applied "
                f"({text})"
            )
        raise DispatchRejectedError(f"Meta throttled the request, nothing applied ({text})")
    if error.code in AUTH_CODES:
        raise DispatchRejectedError(f"Meta rejected the write token, nothing applied ({text})")
    if error.code in PERMISSION_CODES:
        raise DispatchRejectedError(
            f"the write token lacks ads_management on this ad account, nothing applied ({text})"
        )
    if 400 <= status < 500:
        raise DispatchRejectedError(f"Meta refused the change, nothing applied (HTTP {status}, {text})")
    raise TransientError(f"HTTP {status} from Meta after the request was sent ({text})")
