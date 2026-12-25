# SPDX-License-Identifier: AGPL-3.0-only

"""C-08 Google Ads writes (P9.06): the write specs of the v1 action catalog and the mutate requests.

docs/writes/action-catalog.md, docs/connectors/google-ads.md. Only App campaigns, their ad groups and ads are
written (``live_get`` reads nothing else):

- ``set_status`` (campaign, ad group, ad): ``status`` ``paused`` → ``PAUSED``, ``active`` → ``ENABLED``.
  Ad group pausing in App campaigns follows SP-09: the API accepts the ad group status; if Google refuses it
  for the campaign type the action becomes ``manual_required`` (the user applies it in the Google Ads UI).
- ``set_daily_budget`` (campaign): the campaign budget's ``amount_micros``; a shared budget is refused (App
  campaigns cannot share one, and a change would move other campaigns). Google's budget is an average daily
  budget: daily spend can reach 2 times it.
- ``set_bid_target`` (campaign): the tCPA or tROAS **value** of the campaign's own strategy
  (``target_cpa``/``maximize_conversions`` → ``target_cpa``, ``target_roas``/``maximize_conversion_value``
  → ``target_roas``). The strategy type is locked: a field of another strategy, or a target the campaign
  does not have yet, is refused.
- ``targeting_countries`` (campaign): ``add``/``remove`` ISO countries as LOCATION ``CampaignCriterion``
  (create with ``geoTargetConstants/<id>``, remove ``campaignCriteria/<campaign>~<id>``: a location
  criterion's ID is its geo target constant's) in one atomic request. A change that leaves no positive
  location (Google would then target every country) is refused.
- **Legacy App campaigns** are managed only in the Google Ads UI: an ``APP_CAMPAIGN`` without a bidding
  strategy goal type is refused at proposal time, and Google's ``OPERATION_NOT_PERMITTED_FOR_CAMPAIGN_TYPE``
  answer at execution is ``manual_required``.

A mutate request is atomic (no ``partialFailure``): HTTP 400 means nothing was applied (refused, or
``manual_required``), 401/403/429 too; any other answer or a lost connection is an outcome that is not known
(``unknown``, reconciled by a live read). Google Ads has no idempotency key; the request is sent once.
"""

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, Final

from mia.actions.dispatch import DispatchRejectedError, DispatchRequest, ManualRequiredError
from mia.actions.spec import ActionRejectedError, Change, Impact, WriteSpec
from mia.connectors.base.errors import BadResponse, TransientError
from mia.connectors.base.http import Response
from mia.connectors.base.live import LiveEntity

SOURCE: Final = "google_ads"
STATUS: Final = {"paused": "PAUSED", "active": "ENABLED"}
_PARAM_STATUS: Final = {v: k for k, v in STATUS.items()}
LEGACY_GOAL_TYPES: Final = frozenset({"UNSPECIFIED", "UNKNOWN"})
BID_FIELDS: Final[Mapping[str, tuple[str, str]]] = {
    "TARGET_CPA": ("target_cpa", "target_cpa.target_cpa_micros"),
    "MAXIMIZE_CONVERSIONS": ("target_cpa", "maximize_conversions.target_cpa_micros"),
    "TARGET_ROAS": ("target_roas", "target_roas.target_roas"),
    "MAXIMIZE_CONVERSION_VALUE": ("target_roas", "maximize_conversion_value.target_roas"),
}
"""Bidding strategy type → (the value field MIA changes, the update mask that changes it)."""
ROAS_RANGE: Final = (Decimal("0.01"), Decimal("1000"))
MANUAL_CODES: Final = frozenset(
    {"OPERATION_NOT_PERMITTED_FOR_CAMPAIGN_TYPE", "OPERATION_NOT_PERMITTED_FOR_AD_GROUP_TYPE"}
)
"""Google error codes meaning "not over the API for this campaign": the user applies it in the UI."""
BUDGET_WARNING: Final = (
    "Google's budget is an average daily budget: daily spend can reach 2 times this amount."
)
SP09_WARNING: Final = (
    "SP-09: pausing or starting an ad group of an App campaign is not verified on a real account yet; if "
    "Google refuses it for this campaign the action becomes manual_required."
)
_NANO: Final = Decimal("0.000000001")
_MICRO: Final = Decimal(1_000_000)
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


def _micros(amount: Decimal, what: str, step: int = 1) -> int:
    micros = amount * _MICRO
    if micros != micros.to_integral_value() or int(micros) % step:
        unit = Decimal(step) / _MICRO
        raise ActionRejectedError(f"{what} must be a multiple of {unit.normalize():f}")
    return int(micros)


def _decimal(value: object) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value))
    except InvalidOperation:
        return None


def _status_param(params: Mapping[str, Any]) -> str:
    status = params.get("status")
    if status not in STATUS:
        raise ActionRejectedError("params.status must be paused or active")
    return STATUS[str(status)]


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


def _writable(live: LiveEntity) -> None:
    """Refuse a removed entity and every entity of a legacy App campaign (managed only in the UI)."""
    fields = live.fields
    goal = fields.get("bidding_strategy_goal_type")
    if fields.get("advertising_channel_sub_type") == "APP_CAMPAIGN" and (
        goal is None or goal in LEGACY_GOAL_TYPES
    ):
        raise ActionRejectedError(
            "this is a legacy App campaign (no bidding strategy goal type): Google manages it only in the "
            "Google Ads UI, so MIA does not write to it"
        )
    if fields.get("status") not in _PARAM_STATUS:
        raise ActionRejectedError(
            f"the entity's status is {fields.get('status')}; only an enabled or paused one changes"
        )


def _campaign(kind: str, action_type: str) -> None:
    if kind != "campaign":
        raise ActionRejectedError(f"{action_type} on google_ads applies to: campaign")


# --- specs -----------------------------------------------------------------------------------------------


class SetStatus:
    source = SOURCE
    action_type = "set_status"
    params = frozenset({"status"})

    def plan(self, kind: str, params: Mapping[str, Any], live: LiveEntity) -> Change:
        if kind not in ("campaign", "ad_group", "ad"):
            raise ActionRejectedError("set_status on google_ads applies to: campaign, ad_group, ad")
        target = _status_param(params)
        _writable(live)
        current = str(live.fields["status"])
        if current == target:
            raise ActionRejectedError(f"the {kind} is already {target}")
        inverse = {"status": _PARAM_STATUS[current]}
        starts = target == "ENABLED"
        if kind == "campaign":
            budget = _decimal(live.fields.get("daily_budget"))
            impact = Impact(
                currency=live.fields.get("currency"),
                starts_paused=starts,
                started_budget=budget if starts else None,
            )
            touched: tuple[str, ...] = ("status", "daily_budget", "currency") if starts else ("status",)
            return Change(touched, {"status": target}, "set_status", inverse, impact=impact)
        warnings = (SP09_WARNING,) if kind == "ad_group" else ()
        if kind == "ad":
            # the ad's resource name is adGroupAds/<ad group>~<ad>: the dispatcher reads the ad group here
            after = {"status": target, "ad_group_id": live.fields.get("ad_group_id")}
            return Change(
                ("status", "ad_group_id"),
                after,
                "set_status",
                inverse,
                warnings,
                Impact(starts_paused=starts),
            )
        return Change(
            ("status",), {"status": target}, "set_status", inverse, warnings, Impact(starts_paused=starts)
        )


class SetDailyBudget:
    source = SOURCE
    action_type = "set_daily_budget"
    params = frozenset({"amount", "currency"})

    def plan(self, kind: str, params: Mapping[str, Any], live: LiveEntity) -> Change:
        _campaign(kind, self.action_type)
        amount = _number(params.get("amount"), "params.amount")
        _micros(amount, "params.amount", 10_000)
        currency = live.fields.get("currency")
        if str(params.get("currency") or "").strip().upper() != currency:
            raise ActionRejectedError(f"params.currency must be the account currency {currency}")
        _writable(live)
        if live.fields.get("budget_explicitly_shared"):
            raise ActionRejectedError(
                "the campaign's budget is shared with other campaigns; MIA changes only a campaign's "
                "own budget"
            )
        resource, before = live.fields.get("budget_resource"), _decimal(live.fields.get("daily_budget"))
        if not resource or before is None:
            raise ActionRejectedError("the campaign has no budget to change")
        after = amount.quantize(_NANO)
        if after == before:
            raise ActionRejectedError(f"the daily budget is already {after.normalize():f} {currency}")
        return Change(
            ("daily_budget", "budget_resource", "budget_explicitly_shared", "currency"),
            {"daily_budget": after, "budget_resource": resource},
            "set_daily_budget",
            {"amount": f"{before.normalize():f}", "currency": currency},
            (BUDGET_WARNING,),
            Impact(currency=currency, budget_before=before, budget_after=after),
        )


class SetBidTarget:
    source = SOURCE
    action_type = "set_bid_target"
    params = frozenset({"currency", "field", "value"})

    def plan(self, kind: str, params: Mapping[str, Any], live: LiveEntity) -> Change:
        _campaign(kind, self.action_type)
        field = params.get("field")
        if field not in ("target_cpa", "target_roas"):
            raise ActionRejectedError("params.field must be target_cpa or target_roas")
        value = _number(params.get("value"), "params.value")
        _writable(live)
        strategy = str(live.fields.get("bidding_strategy_type") or "")
        own = BID_FIELDS.get(strategy)
        if own is None or own[0] != field:
            raise ActionRejectedError(
                f"the campaign bids with {strategy or 'an unknown strategy'}; only the value of its own "
                "target changes and the App campaign's strategy type is locked"
            )
        before = _decimal(live.fields.get(field))
        if before is None:
            raise ActionRejectedError(
                f"the campaign's {strategy} has no {field} yet; adding one changes how it bids"
            )
        currency = live.fields.get("currency") if field == "target_cpa" else None
        if field == "target_cpa":
            _micros(value, "params.value")
            # a target CPA is money in the account currency: an agent's other currency is refused, and the
            # source-reported currency is read with the target so the approval screen names it (P24 review r1)
            given = str(params.get("currency") or "").strip().upper()
            if given and given != currency:
                raise ActionRejectedError(f"params.currency must be the account currency {currency}")
        elif not ROAS_RANGE[0] <= value <= ROAS_RANGE[1] or value != value.quantize(Decimal("0.0001")):
            raise ActionRejectedError("a target_roas must be between 0.01 and 1000 with at most 4 decimals")
        after = value.quantize(_NANO)
        if after == before:
            raise ActionRejectedError(f"the {field} is already {after.normalize():f}")
        return Change(
            (field, "bidding_strategy_type", "currency") if currency else (field, "bidding_strategy_type"),
            {field: after, "bidding_strategy_type": strategy},
            "set_bid_target",
            {"field": field, "value": f"{before.normalize():f}"},
            impact=Impact(currency=currency, bid_before=before, bid_after=after),
            # proposals of the published version carry no currency in `before` (P24 review r2)
            read_only=("currency",) if currency else (),
        )


class TargetingCountries:
    source = SOURCE
    action_type = "targeting_countries"
    params = frozenset({"add", "remove"})

    def plan(self, kind: str, params: Mapping[str, Any], live: LiveEntity) -> Change:
        _campaign(kind, self.action_type)
        add, remove = _countries(params, "add"), _countries(params, "remove")
        if not add and not remove:
            raise ActionRejectedError("params.add or params.remove must name a country")
        if set(add) & set(remove):
            raise ActionRejectedError("a country cannot be added and removed at once")
        _writable(live)
        locations = list(live.fields.get("locations") or [])
        current = set(live.fields.get("countries") or [])
        excluded = sorted(
            {str(t.get("country")) for t in locations if t.get("negative") and t.get("country")}
        )
        clash = sorted(set(add) & set(excluded))
        if clash:
            raise ActionRejectedError(
                f"{', '.join(clash)} is excluded in this campaign; change the exclusion in the Google Ads UI"
            )
        already = sorted(set(add) & current)
        if already:
            raise ActionRejectedError(f"{', '.join(already)} is already targeted")
        missing = sorted(set(remove) - current)
        if missing:
            raise ActionRejectedError(f"{', '.join(missing)} is not targeted by this campaign")
        after = sorted((current - set(remove)) | set(add))
        other = [t for t in locations if not t.get("negative") and not t.get("country")]
        if not after and not other:
            raise ActionRejectedError(
                "the change leaves no targeted location, and Google would then target every country"
            )
        return Change(
            ("countries", "locations"),
            {"countries": after},
            "targeting_countries",
            {"add": remove, "remove": add},
            impact=Impact(countries_added=len(add)),
        )


SPECS: Final[Mapping[tuple[str, str], WriteSpec]] = {
    (SOURCE, s.action_type): s for s in (SetStatus(), SetDailyBudget(), SetBidTarget(), TargetingCountries())
}
"""The Google Ads write specs MIA ships (``mia.actions.platforms``)."""


# --- the mutate request ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Mutate:
    service: str
    """The REST resource of ``customers/<id>/<service>:mutate``."""
    operations: list[dict[str, Any]]


def _camel(path: str) -> list[str]:
    out = []
    for part in path.split("."):
        head, *rest = part.split("_")
        out.append(head + "".join(p[:1].upper() + p[1:] for p in rest))
    return out


def _nested(path: str, value: object) -> dict[str, Any]:
    node: Any = value
    for part in reversed(_camel(path)):
        node = {part: node}
    return dict(node)


def _update(resource: str, mask: str, value: object) -> dict[str, Any]:
    return {"update": {"resourceName": resource, **_nested(mask, value)}, "updateMask": mask}


def _id(entity: str) -> str:
    kind, _, entity_id = entity.partition("/")
    if not entity_id.isdigit():
        raise DispatchRejectedError(f"{entity} is not a Google Ads {kind} ID")
    return entity_id


def mutate_of(customer: str, request: DispatchRequest, geo: Mapping[str, str] | None = None) -> Mutate:
    """The one mutate request of ``request``; ``geo`` maps ISO countries to geo target constants
    (``targeting_countries``). ``DispatchRejectedError`` if it cannot be built (nothing is sent)."""
    entity_id, after, base = _id(request.entity), request.after, f"customers/{customer}"
    kind, action = request.entity_kind, request.action_type
    if action == "set_status":
        status = str(after.get("status"))
        if status not in _PARAM_STATUS:
            raise DispatchRejectedError(f"unexpected status {status}")
        if kind == "campaign":
            return Mutate("campaigns", [_update(f"{base}/campaigns/{entity_id}", "status", status)])
        if kind == "ad_group":
            return Mutate("adGroups", [_update(f"{base}/adGroups/{entity_id}", "status", status)])
        group = str(after.get("ad_group_id") or "")
        if kind != "ad" or not group.isdigit():
            raise DispatchRejectedError(f"set_status of {request.entity} cannot be built")
        return Mutate("adGroupAds", [_update(f"{base}/adGroupAds/{group}~{entity_id}", "status", status)])
    if action == "set_daily_budget":
        resource = str(after.get("budget_resource") or "")
        if not re.fullmatch(rf"{base}/campaignBudgets/\d+", resource):
            raise DispatchRejectedError(f"the budget {resource or '(none)'} is not one of account {customer}")
        micros = Decimal(str(after["daily_budget"])) * _MICRO
        return Mutate("campaignBudgets", [_update(resource, "amount_micros", str(int(micros)))])
    if action == "set_bid_target":
        strategy = str(after.get("bidding_strategy_type"))
        field, mask = BID_FIELDS.get(strategy, ("", ""))
        if not field or field not in after:
            raise DispatchRejectedError(f"no {strategy} target to change")
        value = Decimal(str(after[field]))
        sent: object = str(int(value * _MICRO)) if field == "target_cpa" else float(value)
        return Mutate("campaigns", [_update(f"{base}/campaigns/{entity_id}", mask, sent)])
    if action == "targeting_countries":
        add, remove = (
            sorted(str(c).strip().upper() for c in request.params.get(k, [])) for k in ("add", "remove")
        )
        geo = geo or {}
        unknown = [c for c in (*add, *remove) if c not in geo]
        if unknown:
            raise DispatchRejectedError(f"Google Ads has no country {', '.join(unknown)}")
        ops: list[dict[str, Any]] = [
            {
                "create": {
                    "campaign": f"{base}/campaigns/{entity_id}",
                    "location": {"geoTargetConstant": geo[c]},
                }
            }
            for c in add
        ]
        ops += [
            {"remove": f"{base}/campaignCriteria/{entity_id}~{geo[c].rsplit('/', 1)[-1]}"} for c in remove
        ]
        return Mutate("campaignCriteria", ops)
    raise DispatchRejectedError(f"{action} is not a Google Ads write")


def _failure(body: object) -> tuple[list[str], str]:
    """(error codes, message) of Google's ``GoogleAdsFailure`` answer."""
    try:
        data = json.loads(body) if isinstance(body, bytes | str) else body
    except (UnicodeDecodeError, json.JSONDecodeError):
        return [], ""
    error = data.get("error") if isinstance(data, Mapping) else None
    if not isinstance(error, Mapping):
        return [], ""
    codes: list[str] = []
    messages: list[str] = []
    for detail in error.get("details") or []:
        for item in (detail.get("errors") or []) if isinstance(detail, Mapping) else []:
            if not isinstance(item, Mapping):
                continue
            code = item.get("errorCode")
            if isinstance(code, Mapping):
                codes += [str(v) for v in code.values()]
            if item.get("message"):
                messages.append(str(item["message"]))
    return codes, "; ".join(messages) or str(error.get("message") or "")


def check_answer(response: Response, operations: int) -> None:
    """Map Google's answer to a mutate request to the executor's outcomes (``mia.actions.dispatch``)."""
    status = response.status
    if 200 <= status < 300:
        try:
            body = json.loads(response.body) if isinstance(response.body, bytes) else response.body
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise BadResponse("the mutate answer is not JSON") from None
        results = body.get("results") if isinstance(body, Mapping) else None
        if not isinstance(results, list) or len(results) != operations:
            raise BadResponse("the mutate answer does not list one result per operation")
        return
    codes, message = _failure(response.body)
    text = f"{', '.join(codes)}: {message}" if codes else (message or f"HTTP {status}")
    if status == 400 and MANUAL_CODES & set(codes):
        raise ManualRequiredError(f"Google Ads does not accept this change over the API ({text})")
    if status in (400, 401, 403, 429):
        raise DispatchRejectedError(f"Google Ads refused the change, nothing applied (HTTP {status}, {text})")
    raise TransientError(f"HTTP {status} from Google Ads after the request was sent ({text})")


def countries_by_code(constants: Mapping[str, str]) -> dict[str, str]:
    """ISO country → geo target constant, from ``countries()`` (resource → ISO)."""
    return {iso: resource for resource, iso in constants.items()}
