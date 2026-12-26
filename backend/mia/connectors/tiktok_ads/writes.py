# SPDX-License-Identifier: AGPL-3.0-only

"""C-11 TikTok Ads writes (P9.09): the write specs of the v1 action catalog and the API for Business update
requests.

docs/writes/action-catalog.md, docs/connectors/tiktok-ads.md. One approved action is one ``POST`` with a JSON
body, sent once:

- ``set_status`` (campaign, ad group, ad): ``<kind>/status/update/`` with ``operation_status`` ``paused`` →
  ``DISABLE``, ``active`` → ``ENABLE``; an entity in another status (deleted) is refused.
- ``set_daily_budget`` (campaign or ad group) follows TikTok's **CBO rule**: when campaign budget
  optimization is on (``budget_optimize_on``) the budget is the campaign's (``campaign/update/``) and the ad
  groups' budget cannot be changed; when it is off the budget is the ad group's
  (``adgroup/budget/update/``). A proposal on the other level, or on a lifetime or unlimited budget, is
  refused and names the right entity. The CBO flag is a touched field: switching it after the proposal is
  stale.
- ``set_bid_target`` (ad group): one of ``bid_price``, ``conversion_bid_price``, ``deep_cpa_bid`` or
  ``roas_bid`` (``adgroup/update/``), only one the ad group already has (its bid strategy uses it; the bid
  type never changes). ``roas_bid`` must be between 0.01 and 10.
- ``targeting_countries`` (ad group): ISO ``add``/``remove`` mapped to TikTok ``location_ids`` through
  ``tool/region/`` (the ad group's live state lists the countries TikTok offers it); the whole
  ``location_ids`` list is written back (``adgroup/update/``) with only those countries changed, other
  locations (provinces, cities) kept. At most 3,000 locations, never none.

Answers: HTTP 200 with ``code`` 0 → read-back; a known refusal (validation, permission, token, throttling)
→ ``failed``, nothing applied; TikTok's 5xxxx codes, an HTTP error, an answer that is not TikTok's envelope or
a lost connection → ``unknown`` (reconciled by a live read, never resent). TikTok has no idempotency key for
updates.
"""

import json
import re
from collections.abc import Mapping
from decimal import Decimal, InvalidOperation
from typing import Any, Final

from mia.actions.dispatch import DispatchRejectedError, DispatchRequest
from mia.actions.spec import ActionRejectedError, Change, Impact, WriteSpec
from mia.connectors.base.errors import BadResponse, TransientError
from mia.connectors.base.http import Response
from mia.connectors.base.live import LiveEntity

SOURCE: Final = "tiktok_ads"
STATUS: Final = {"paused": "DISABLE", "active": "ENABLE"}
_PARAM_STATUS: Final = {v: k for k, v in STATUS.items()}
DAILY_MODES: Final = frozenset({"BUDGET_MODE_DAY", "BUDGET_MODE_DYNAMIC_DAILY_BUDGET"})
MONEY_BIDS: Final = ("bid_price", "conversion_bid_price", "deep_cpa_bid")
BID_FIELDS: Final = (*MONEY_BIDS, "roas_bid")
ROAS_RANGE: Final = (Decimal("0.01"), Decimal("10"))
MAX_LOCATIONS: Final = 3000
MONEY_DECIMALS: Final = 2
ROAS_DECIMALS: Final = 4
BID_WARNING: Final = "Changing an ad group's bid can send it back into TikTok's learning phase."
COUNTRIES_WARNING: Final = (
    "MIA writes the ad group's entire location_ids list back with only these countries changed."
)
OK: Final = 0
RATE_LIMITED: Final = 40100
NO_PERMISSION: Final = 40001
_NANO: Final = Decimal("0.000000001")
_COUNTRY: Final = re.compile(r"\A[A-Z]{2}\Z")


# --- params ---------------------------------------------------------------------------------------------


def _number(value: object, what: str, decimals: int) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, str | int | float | Decimal):
        raise ActionRejectedError(f"{what} must be a positive number")
    try:
        number = Decimal(str(value).strip())
    except InvalidOperation:
        raise ActionRejectedError(f"{what} must be a positive number") from None
    if not number.is_finite() or number <= 0:
        raise ActionRejectedError(f"{what} must be a positive number")
    if number != number.quantize(Decimal(1).scaleb(-decimals)):
        raise ActionRejectedError(f"{what} has at most {decimals} decimals")
    return number.quantize(_NANO)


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


def _text(value: Decimal) -> str:
    return f"{value.normalize():f}"


# --- platform rules --------------------------------------------------------------------------------------


def _only(kind: str, action_type: str, kinds: tuple[str, ...]) -> None:
    if kind not in kinds:
        raise ActionRejectedError(f"{action_type} on tiktok_ads applies to: {', '.join(kinds)}")


def _writable(kind: str, live: Mapping[str, Any]) -> None:
    status = live.get("status")
    if status not in _PARAM_STATUS:
        raise ActionRejectedError(f"the {kind}'s status is {status}; only an enabled or disabled one changes")


def _cbo(kind: str, live: Mapping[str, Any]) -> bool:
    """Whether campaign budget optimization is on for the entity's campaign."""
    flag = live.get("budget_optimize_on" if kind == "campaign" else "campaign_budget_optimize_on")
    return flag is True


def _cbo_field(kind: str) -> str:
    return "budget_optimize_on" if kind == "campaign" else "campaign_budget_optimize_on"


def _daily(live: Mapping[str, Any]) -> Any:
    return live.get("daily_budget") if live.get("budget_mode") in DAILY_MODES else None


# --- specs -----------------------------------------------------------------------------------------------


class SetStatus:
    source = SOURCE
    action_type = "set_status"
    params = frozenset({"status"})

    def plan(self, kind: str, params: Mapping[str, Any], live: LiveEntity) -> Change:
        _only(kind, self.action_type, ("campaign", "adgroup", "ad"))
        status = params.get("status")
        if status not in STATUS:
            raise ActionRejectedError("params.status must be paused or active")
        target, fields = STATUS[str(status)], live.fields
        _writable(kind, fields)
        current = str(fields["status"])
        if current == target:
            raise ActionRejectedError(f"the {kind} is already {target}")
        starts = target == "ENABLE"
        budget = None
        if kind == "campaign" or (kind == "adgroup" and not _cbo(kind, fields)):
            budget = _daily(fields)
        touched: tuple[str, ...] = ("status",)
        if starts and budget is not None:
            touched += ("daily_budget", "budget_mode", "currency")
        return Change(
            touched,
            {"status": target},
            "set_status",
            {"status": _PARAM_STATUS[current]},
            (),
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
        _only(kind, self.action_type, ("campaign", "adgroup"))
        fields = live.fields
        amount = _number(params.get("amount"), "params.amount", MONEY_DECIMALS)
        currency = fields.get("currency")
        if str(params.get("currency") or "").strip().upper() != currency:
            raise ActionRejectedError(f"params.currency must be the advertiser currency {currency}")
        _writable(kind, fields)
        cbo = _cbo(kind, fields)
        if kind == "campaign" and not cbo:
            raise ActionRejectedError(
                "campaign budget optimization (CBO) is off for this campaign: the budget is on its ad "
                "groups, so propose set_daily_budget on adgroup/<id>"
            )
        if kind == "adgroup" and cbo:
            raise ActionRejectedError(
                "campaign budget optimization (CBO) is on: TikTok does not change an ad group budget under "
                f"CBO, so propose set_daily_budget on campaign/{fields.get('campaign_id')}"
            )
        mode = fields.get("budget_mode")
        if mode not in DAILY_MODES:
            what = "a lifetime budget" if fields.get("lifetime_budget") is not None else "no daily budget"
            raise ActionRejectedError(f"the {kind} has {what} ({mode}); MIA changes only a daily budget")
        before = fields.get("daily_budget")
        if not isinstance(before, Decimal):
            raise ActionRejectedError(f"the {kind} has no daily budget amount")
        if amount == before:
            raise ActionRejectedError(f"the daily budget is already {_text(amount)} {currency}")
        return Change(
            ("daily_budget", "budget_mode", "currency", _cbo_field(kind)),
            {"daily_budget": amount},
            "set_daily_budget",
            {"amount": _text(before), "currency": currency},
            (),
            Impact(currency=currency, budget_before=before, budget_after=amount),
        )


class SetBidTarget:
    source = SOURCE
    action_type = "set_bid_target"
    params = frozenset({"field", "value"})

    def plan(self, kind: str, params: Mapping[str, Any], live: LiveEntity) -> Change:
        _only(kind, self.action_type, ("adgroup",))
        fields = live.fields
        field = params.get("field")
        if field not in BID_FIELDS:
            raise ActionRejectedError(f"params.field must be one of {', '.join(BID_FIELDS)}")
        roas = field == "roas_bid"
        value = _number(params.get("value"), "params.value", ROAS_DECIMALS if roas else MONEY_DECIMALS)
        if roas and not ROAS_RANGE[0] <= value <= ROAS_RANGE[1]:
            raise ActionRejectedError("a roas_bid must be between 0.01 and 10")
        _writable(kind, fields)
        before = fields.get(str(field))
        if not isinstance(before, Decimal) or before <= 0:
            raise ActionRejectedError(
                f"the ad group bids with {fields.get('bid_type') or 'no bid type'} and has no {field}; only "
                "a value its own bid strategy uses changes and the bid type is never changed"
            )
        if value == before:
            raise ActionRejectedError(f"the {field} is already {_text(value)}")
        currency = None if roas else fields.get("currency")
        touched: tuple[str, ...] = (str(field), "bid_type") + (() if roas else ("currency",))
        return Change(
            touched,
            {str(field): value},
            "set_bid_target",
            {"field": field, "value": _text(before)},
            (BID_WARNING,),
            Impact(currency=currency, bid_before=before, bid_after=value),
        )


class TargetingCountries:
    source = SOURCE
    action_type = "targeting_countries"
    params = frozenset({"add", "remove"})

    def plan(self, kind: str, params: Mapping[str, Any], live: LiveEntity) -> Change:
        _only(kind, self.action_type, ("adgroup",))
        fields = live.fields
        add, remove = _countries(params, "add"), _countries(params, "remove")
        if not add and not remove:
            raise ActionRejectedError("params.add or params.remove must name a country")
        if set(add) & set(remove):
            raise ActionRejectedError("a country cannot be added and removed at once")
        _writable(kind, fields)
        offered = fields.get("country_locations")
        offered = dict(offered) if isinstance(offered, Mapping) else {}
        unknown = [c for c in add if c not in offered]
        if unknown:
            raise ActionRejectedError(
                f"TikTok does not offer {', '.join(unknown)} as a location for this ad group's objective"
            )
        current = set(fields.get("countries") or [])
        already = sorted(set(add) & current)
        if already:
            raise ActionRejectedError(f"{', '.join(already)} is already targeted")
        missing = sorted(set(remove) - current)
        if missing:
            raise ActionRejectedError(f"{', '.join(missing)} is not targeted by this ad group")
        dropped = {str(offered[c]) for c in remove}
        locations = sorted(
            ({str(i) for i in fields.get("location_ids") or []} - dropped) | {str(offered[c]) for c in add}
        )
        if not locations:
            raise ActionRejectedError(
                "the change leaves the ad group without a location, which TikTok requires"
            )
        if len(locations) > MAX_LOCATIONS:
            raise ActionRejectedError(f"TikTok takes at most {MAX_LOCATIONS} locations per ad group")
        after = sorted((current - set(remove)) | set(add))
        return Change(
            ("location_ids", "countries"),
            {"location_ids": locations, "countries": after},
            "targeting_countries",
            {"add": remove, "remove": add},
            (COUNTRIES_WARNING,),
            Impact(countries_added=len(add)),
        )


SPECS: Final[Mapping[tuple[str, str], WriteSpec]] = {
    (SOURCE, s.action_type): s for s in (SetStatus(), SetDailyBudget(), SetBidTarget(), TargetingCountries())
}
"""The TikTok write specs MIA ships (``mia.actions.platforms``)."""


# --- the update request ----------------------------------------------------------------------------------


def _amount(value: object, what: str) -> float:
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        raise DispatchRejectedError(f"no {what} to send") from None
    if not number.is_finite() or number <= 0:
        raise DispatchRejectedError(f"no {what} to send")
    return float(number)


def update_of(request: DispatchRequest, advertiser_id: str, entity_id: str) -> tuple[str, dict[str, Any]]:
    """(path, JSON body) of the update request; ``DispatchRejectedError`` if it cannot be built (nothing is
    sent)."""
    after, action, kind = request.after, request.action_type, request.entity_kind
    if action == "set_status":
        status = str(after.get("status"))
        if status not in _PARAM_STATUS:
            raise DispatchRejectedError(f"unexpected status {status}")
        return f"{kind}/status/update/", {
            "advertiser_id": advertiser_id,
            f"{kind}_ids": [entity_id],
            "operation_status": status,
        }
    if action == "set_daily_budget":
        budget = _amount(after.get("daily_budget"), "daily budget")
        if kind == "campaign":
            return "campaign/update/", {
                "advertiser_id": advertiser_id,
                "campaign_id": entity_id,
                "budget": budget,
            }
        return "adgroup/budget/update/", {
            "advertiser_id": advertiser_id,
            "budget": [{"adgroup_id": entity_id, "budget": budget}],
        }
    if action == "set_bid_target":
        sent = [f for f in BID_FIELDS if f in after]
        if len(sent) != 1:
            raise DispatchRejectedError("no bid field to send")
        return "adgroup/update/", {
            "advertiser_id": advertiser_id,
            "adgroup_id": entity_id,
            sent[0]: _amount(after[sent[0]], sent[0]),
        }
    if action == "targeting_countries":
        locations = after.get("location_ids")
        if not isinstance(locations, list) or not locations:
            raise DispatchRejectedError("no location_ids to send")
        return "adgroup/update/", {
            "advertiser_id": advertiser_id,
            "adgroup_id": entity_id,
            "location_ids": [str(i) for i in locations],
        }
    raise DispatchRejectedError(f"{action} is not a TikTok write")


def check_answer(response: Response) -> None:
    """Map TikTok's answer to an update to the executor's outcomes (``mia.actions.dispatch``)."""
    status = response.status
    body: object = response.body
    if isinstance(body, bytes | bytearray):
        try:
            body = json.loads(body)
        except (UnicodeDecodeError, ValueError):
            body = None
    code = body.get("code") if isinstance(body, Mapping) else None
    if not isinstance(code, int) or isinstance(code, bool):
        if 200 <= status < 300:
            raise BadResponse("the update answer is not TikTok's code envelope")
        raise TransientError(f"HTTP {status} from TikTok after the request was sent")
    message = str(body.get("message") or "")[:300] if isinstance(body, Mapping) else ""
    text = f"TikTok code {code}: {message}"
    if status >= 500 or 50000 <= code < 60000:
        raise TransientError(f"HTTP {status} from TikTok after the request was sent ({text})")
    if code == OK and 200 <= status < 300:
        return
    if code == RATE_LIMITED:
        raise DispatchRejectedError(f"TikTok throttled the request, nothing applied ({text})")
    if code == NO_PERMISSION:
        raise DispatchRejectedError(
            f"the write token lacks the Campaign, Ad Group or Ad management scope for this advertiser, "
            f"nothing applied ({text})"
        )
    if 40100 < code < 40200:
        raise DispatchRejectedError(f"TikTok rejected the write token, nothing applied ({text})")
    if code == OK or not 200 <= status < 500:
        raise TransientError(f"HTTP {status} from TikTok after the request was sent ({text})")
    raise DispatchRejectedError(f"TikTok refused the change, nothing applied ({text})")
