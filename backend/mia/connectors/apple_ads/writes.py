# SPDX-License-Identifier: AGPL-3.0-only

"""C-10 Apple Ads writes (P9.08, Platform API shape P11.23): the write specs of the v1 action catalog and the
request.

docs/writes/action-catalog.md, docs/connectors/apple-ads.md. One approved action is one request, sent once
with the connection's write credential (the "API Read & Write" role). An update is ``PUT /v1/<type>/<id>``
with the changed fields themselves (no ``campaign`` wrapper); keywords and negative keywords are created and
changed in bulk on their own collection, ``POST /v1/keywords|negative-keywords/bulk-create|bulk-update`` with
``{"items": [{"correlationId", "data"}]}`` (the parent ``campaignId``/``adGroupId`` in ``data``):

- ``set_status``: a campaign or ad group (``paused`` → ``PAUSED``, ``active`` → ``ENABLED``; ``PUT
  /campaigns/<id>``, ``PUT /adgroups/<id>``) or a keyword (``ACTIVE``/``PAUSED``; ``PUT /keywords/<id>``).
  With ``params.keywords`` (an ad group) or ``params.negative_keywords`` (a campaign or ad group) it changes
  the status of those keywords of the entity instead, in one ``bulk-update`` of ``{id, status}``; this is
  also the undo of an add (MIA's catalog has no keyword delete, so an added keyword is paused).
- ``set_daily_budget`` (campaign): ``dailyBudget: {value: {amount, currency}}`` in the campaign currency, at
  most 2 decimals.
- ``set_bid_target``: ``field`` ``bid``; on an ad group ``bidStrategy: {bidStrategyType: MANUAL_CPT, bid}``,
  only under ``MANUAL_CPT`` (the strategy is never changed); on a keyword its own ``bid``. A keyword bid under
  an ad group on ``MAX_CONVERSIONS`` is proposed with a warning: Apple ignores it while that strategy is on.
- ``targeting_countries`` (campaign): ``add``/``remove`` in ``targeting: {countryOrRegion: {include}}``; a
  change that leaves none
  is refused. MIA sends no geo clearing flag (the Platform API refuses fields it does not know), so Apple
  refuses the change when an ad group's location targeting needs a removed country, and nothing is cleared.
- ``keywords_add`` (ad group): ``keywords`` ``[{text, match_type, bid?}]`` created ``ACTIVE`` in one
  ``keywords/bulk-create``; a keyword the ad group already has (in any status) is refused.
- ``negative_keywords_add`` (campaign or ad group): ``keywords`` ``[{text, match_type}]`` in one
  ``negative-keywords/bulk-create`` (a campaign-level one names no ``adGroupId``).

Answers: 2xx with the Platform API's ``result`` → read-back (a bulk call where Apple refused some items reads
back ``partially_applied``); HTTP 400/401/403/404/409/422/429 → ``failed``, nothing applied; any other answer
or a lost connection → ``unknown`` (reconciled by a live read, never resent). Apple has no idempotency key.
"""

import json
from collections.abc import Collection, Mapping, Sequence
from decimal import Decimal, InvalidOperation
from typing import Any, Final

from mia.actions.dispatch import DispatchRejectedError, DispatchRequest
from mia.actions.spec import ActionRejectedError, Change, Impact, WriteSpec
from mia.connectors.apple_ads.entities import bid_strategy, daily_budget, default_bid, keyword_bid
from mia.connectors.apple_ads.live import (
    ENTITY_PATHS,
    MAX_CONVERSIONS,
    LiveObject,
    keyword_key,
    negative_key,
)
from mia.connectors.base.errors import BadResponse, TransientError
from mia.connectors.base.http import Response
from mia.connectors.base.live import LiveEntity

SOURCE: Final = "apple_ads"
KEYWORDS: Final = "keywords"
NEGATIVES: Final = "negative-keywords"
BULK_CREATE: Final = "bulk-create"
BULK_UPDATE: Final = "bulk-update"
ENTITY_STATUS: Final = {"paused": "PAUSED", "active": "ENABLED"}
"""Campaign and ad group status."""
KEYWORD_STATUS: Final = {"paused": "PAUSED", "active": "ACTIVE"}
"""Keyword and negative keyword status."""
MANUAL_CPT: Final = "MANUAL_CPT"
MATCH_TYPES: Final = ("EXACT", "BROAD")
MAX_TEXT: Final = 80
"""Apple's longest keyword text."""
MAX_KEYWORDS: Final = 1000
"""Keywords in one action at most (the guardrail ``keywords_added_per_action`` is 50 by default)."""
DECIMALS: Final = 2
MAX_CONVERSIONS_WARNING: Final = (
    "The ad group bids with MAX_CONVERSIONS: Apple ignores keyword bids while that strategy is on, so this "
    "bid has no effect until the ad group bids with MANUAL_CPT."
)
UNDO_ADD_WARNING: Final = (
    "Undo pauses the added keywords: MIA's action catalog has no keyword delete; remove them in Apple Ads if "
    "needed."
)
COUNTRIES_WARNING: Final = (
    "Apple refuses a country removal while an ad group's location targeting needs it; MIA never clears ad "
    "group location targeting."
)
_NANO: Final = Decimal("0.000000001")
_PARAM_OF: Final = {v: k for m in (ENTITY_STATUS, KEYWORD_STATUS) for k, v in m.items()}


# --- params ---------------------------------------------------------------------------------------------


def _amount(value: object, what: str) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, str | int | float | Decimal):
        raise ActionRejectedError(f"{what} must be a positive number")
    try:
        number = Decimal(str(value).strip())
    except InvalidOperation:
        raise ActionRejectedError(f"{what} must be a positive number") from None
    if not number.is_finite() or number <= 0:
        raise ActionRejectedError(f"{what} must be a positive number")
    if number != number.quantize(Decimal(1).scaleb(-DECIMALS)):
        raise ActionRejectedError(f"{what} has at most {DECIMALS} decimals")
    return number.quantize(_NANO)


def _decimal(value: object) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value))
    except InvalidOperation:
        return None


def _countries(params: Mapping[str, Any], key: str) -> list[str]:
    raw = params.get(key, [])
    if not isinstance(raw, list) or not all(isinstance(c, str) for c in raw):
        raise ActionRejectedError(f"params.{key} must be a list of ISO country codes")
    codes = [c.strip().upper() for c in raw]
    bad = [c for c in codes if len(c) != 2 or not c.isascii() or not c.isalpha()]
    if bad:
        raise ActionRejectedError(f"params.{key}: {', '.join(bad)} is not a two-letter ISO country code")
    if len(set(codes)) != len(codes):
        raise ActionRejectedError(f"params.{key} names a country twice")
    return sorted(codes)


Keyword = tuple[str, str, Decimal | None]
"""(match type, text as given, bid or None)."""


def keywords_of(params: Mapping[str, Any], key: str, *, bids: bool) -> list[Keyword]:
    """``params[key]`` as keywords: ``[{text, match_type, bid?}]``, 1..1000, no keyword twice."""
    raw = params.get(key)
    if not isinstance(raw, list) or not raw:
        raise ActionRejectedError(f"params.{key} must be a non-empty list of {{text, match_type}}")
    if len(raw) > MAX_KEYWORDS:
        raise ActionRejectedError(f"params.{key} holds at most {MAX_KEYWORDS} keywords")
    out: list[Keyword] = []
    seen: set[str] = set()
    allowed = {"text", "match_type", "bid"} if bids else {"text", "match_type"}
    for n, item in enumerate(raw, start=1):
        if not isinstance(item, Mapping) or set(item) - allowed:
            raise ActionRejectedError(f"params.{key}[{n}] must be {{{', '.join(sorted(allowed))}}}")
        text, match = item.get("text"), item.get("match_type")
        if not isinstance(text, str) or not text.strip() or len(text.strip()) > MAX_TEXT:
            raise ActionRejectedError(f"params.{key}[{n}].text must be 1 to {MAX_TEXT} characters")
        if not isinstance(match, str) or match.strip().upper() not in MATCH_TYPES:
            raise ActionRejectedError(f"params.{key}[{n}].match_type must be exact or broad")
        match = match.strip().upper()
        normal = keyword_key(match, text)
        if normal in seen:
            raise ActionRejectedError(f"params.{key} names {match} {text.strip()!r} twice")
        seen.add(normal)
        bid = item.get("bid")
        out.append((match, " ".join(text.split()), None if bid is None else _amount(bid, f"{key}[{n}].bid")))
    return out


def _plain(keywords: Sequence[Keyword]) -> list[dict[str, str]]:
    return [{"text": text, "match_type": match} for match, text, _ in keywords]


def _applied_only(
    inverse_params: Mapping[str, Any], which: str, key_of: Any, applied: Collection[str]
) -> dict[str, Any]:
    """The inverse of a bulk add narrowed to the keywords in ``applied`` (their live field names)."""
    items = inverse_params.get(which)
    kept = [
        k
        for k in (items if isinstance(items, list) else [])
        if isinstance(k, Mapping)
        and key_of(str(k.get("match_type") or ""), str(k.get("text") or "")) in applied
    ]
    return {**inverse_params, which: kept}


# --- platform rules --------------------------------------------------------------------------------------


def _only(kind: str, action_type: str, kinds: tuple[str, ...]) -> None:
    if kind not in kinds:
        raise ActionRejectedError(f"{action_type} on apple_ads applies to: {', '.join(kinds)}")


def _statuses(kind: str) -> Mapping[str, str]:
    return KEYWORD_STATUS if kind == "keyword" else ENTITY_STATUS


def _writable(kind: str, live: Mapping[str, Any]) -> str:
    status = str(live.get("status") or "")
    if status not in _statuses(kind).values():
        raise ActionRejectedError(
            f"the {kind}'s status is {status or 'unknown'}; only an active or paused one changes"
        )
    return status


def _currency(params: Mapping[str, Any], live: Mapping[str, Any]) -> str:
    currency = live.get("currency")
    if str(params.get("currency") or "").strip().upper() != currency:
        raise ActionRejectedError(f"params.currency must be the campaign currency {currency}")
    return str(currency)


# --- specs -----------------------------------------------------------------------------------------------


class SetStatus:
    source = SOURCE
    action_type = "set_status"
    params = frozenset({"keywords", "negative_keywords", "status"})

    def plan(self, kind: str, params: Mapping[str, Any], live: LiveEntity) -> Change:
        _only(kind, self.action_type, ("campaign", "adgroup", "keyword"))
        status = params.get("status")
        if status not in ENTITY_STATUS:
            raise ActionRejectedError("params.status must be paused or active")
        if "keywords" in params or "negative_keywords" in params:
            return self._keywords(kind, str(status), params, live.fields)
        fields = live.fields
        target = _statuses(kind)[str(status)]
        current = _writable(kind, fields)
        if current == target:
            raise ActionRejectedError(f"the {kind} is already {target}")
        starts = status == "active"
        budget = _decimal(fields.get("daily_budget")) if kind == "campaign" and starts else None
        touched: tuple[str, ...] = ("status",)
        if budget is not None:
            touched += ("daily_budget", "currency")
        return Change(
            touched,
            {"status": target},
            "set_status",
            {"status": _PARAM_OF[current]},
            (),
            Impact(
                currency=fields.get("currency") if budget is not None else None,
                starts_paused=starts,
                started_budget=budget,
            ),
        )

    def _keywords(
        self, kind: str, status: str, params: Mapping[str, Any], fields: Mapping[str, Any]
    ) -> Change:
        if "keywords" in params and "negative_keywords" in params:
            raise ActionRejectedError(
                "params.keywords and params.negative_keywords cannot be changed at once"
            )
        which = "keywords" if "keywords" in params else "negative_keywords"
        if which == "keywords" and kind != "adgroup":
            raise ActionRejectedError(
                "params.keywords applies to an adgroup; a single keyword is keyword/<id>"
            )
        if kind == "keyword":
            raise ActionRejectedError("params.negative_keywords applies to a campaign or adgroup")
        keywords = keywords_of(params, which, bids=False)
        target = KEYWORD_STATUS[status]
        after: dict[str, Any] = {}
        for match, text, _ in keywords:
            key = keyword_key(match, text) if which == "keywords" else negative_key(match, text)
            current = fields.get(key)
            if current is None:
                raise ActionRejectedError(
                    f"{match} {text!r} is not a {which[:-1].replace('_', ' ')} of this {kind}"
                )
            now = current.get("status") if isinstance(current, Mapping) else current
            if now not in KEYWORD_STATUS.values():
                raise ActionRejectedError(f"{match} {text!r} is {now}; only an active or paused one changes")
            if now == target:
                raise ActionRejectedError(f"{match} {text!r} is already {target}")
            after[key] = {**current, "status": target} if isinstance(current, Mapping) else target
        back = "active" if status == "paused" else "paused"
        return Change(
            tuple(after),
            after,
            "set_status",
            {"status": back, which: _plain(keywords)},
            (),
            Impact(starts_paused=status == "active" and which == "keywords"),
        )


class SetDailyBudget:
    source = SOURCE
    action_type = "set_daily_budget"
    params = frozenset({"amount", "currency"})

    def plan(self, kind: str, params: Mapping[str, Any], live: LiveEntity) -> Change:
        _only(kind, self.action_type, ("campaign",))
        fields = live.fields
        amount = _amount(params.get("amount"), "params.amount")
        currency = _currency(params, fields)
        _writable(kind, fields)
        before = _decimal(fields.get("daily_budget"))
        if before is None:
            raise ActionRejectedError("the campaign has no daily budget; MIA changes only a daily budget")
        if amount == before:
            raise ActionRejectedError(f"the daily budget is already {amount.normalize():f} {currency}")
        return Change(
            ("daily_budget", "currency"),
            {"daily_budget": amount},
            "set_daily_budget",
            {"amount": f"{before.normalize():f}", "currency": currency},
            (),
            Impact(currency=currency, budget_before=before, budget_after=amount),
        )


class SetBidTarget:
    source = SOURCE
    action_type = "set_bid_target"
    params = frozenset({"field", "value"})

    def plan(self, kind: str, params: Mapping[str, Any], live: LiveEntity) -> Change:
        _only(kind, self.action_type, ("adgroup", "keyword"))
        fields = live.fields
        if params.get("field") != "bid":
            raise ActionRejectedError(
                "params.field must be bid (the ad group's default bid or the keyword's bid)"
            )
        value = _amount(params.get("value"), "params.value")
        _writable(kind, fields)
        currency = fields.get("currency")
        warnings: tuple[str, ...] = ()
        if kind == "adgroup":
            strategy = str(fields.get("bid_strategy") or "")
            if strategy != MANUAL_CPT:
                raise ActionRejectedError(
                    f"the ad group bids with {strategy or 'no bid strategy'}; MIA changes the default bid "
                    "of a MANUAL_CPT ad group only and never changes the bid strategy"
                )
            name, touched = "default_bid", ("default_bid", "currency", "bid_strategy")
        else:
            if fields.get("adgroup_bid_strategy") == MAX_CONVERSIONS:
                warnings = (MAX_CONVERSIONS_WARNING,)
            name, touched = "bid", ("bid", "currency", "adgroup_bid_strategy")
        before = _decimal(fields.get(name))
        if before is None:
            raise ActionRejectedError(
                f"the {kind} has no {name.replace('_', ' ')} of its own yet"
                + ("; it bids with its ad group's default bid" if kind == "keyword" else "")
            )
        if value == before:
            raise ActionRejectedError(f"the {kind}'s bid is already {value.normalize():f} {currency}")
        return Change(
            touched,
            {name: value},
            "set_bid_target",
            {"field": "bid", "value": f"{before.normalize():f}"},
            warnings,
            Impact(currency=currency, bid_before=before, bid_after=value),
        )


class TargetingCountries:
    source = SOURCE
    action_type = "targeting_countries"
    params = frozenset({"add", "remove"})

    def plan(self, kind: str, params: Mapping[str, Any], live: LiveEntity) -> Change:
        _only(kind, self.action_type, ("campaign",))
        fields = live.fields
        add, remove = _countries(params, "add"), _countries(params, "remove")
        if not add and not remove:
            raise ActionRejectedError("params.add or params.remove must name a country")
        if set(add) & set(remove):
            raise ActionRejectedError("a country cannot be added and removed at once")
        _writable(kind, fields)
        current = set(fields.get("countries") or [])
        already = sorted(set(add) & current)
        if already:
            raise ActionRejectedError(f"{', '.join(already)} is already targeted")
        missing = sorted(set(remove) - current)
        if missing:
            raise ActionRejectedError(f"{', '.join(missing)} is not targeted by this campaign")
        after = sorted((current - set(remove)) | set(add))
        if not after:
            raise ActionRejectedError("the change leaves the campaign without a country or region")
        return Change(
            ("countries",),
            {"countries": after},
            "targeting_countries",
            {"add": remove, "remove": add},
            (COUNTRIES_WARNING,) if remove else (),
            Impact(countries_added=len(add)),
        )


class KeywordsAdd:
    source = SOURCE
    action_type = "keywords_add"
    params = frozenset({"keywords"})

    def plan(self, kind: str, params: Mapping[str, Any], live: LiveEntity) -> Change:
        _only(kind, self.action_type, ("adgroup",))
        fields = live.fields
        keywords = keywords_of(params, "keywords", bids=True)
        _writable(kind, fields)
        after: dict[str, Any] = {}
        for match, text, bid in keywords:
            key = keyword_key(match, text)
            found = fields.get(key)
            if found is not None:
                status = found.get("status") if isinstance(found, Mapping) else found
                raise ActionRejectedError(
                    f"the ad group already has {match} {text!r} ({status}); change it with set_status or "
                    "set_bid_target on its keyword/<id>"
                )
            after[key] = {"status": "ACTIVE", "bid": bid}
        warnings: tuple[str, ...] = (UNDO_ADD_WARNING,)
        if fields.get("bid_strategy") == MAX_CONVERSIONS and any(b is not None for *_, b in keywords):
            warnings += (MAX_CONVERSIONS_WARNING,)
        return Change(
            tuple(after),
            after,
            "set_status",
            {"status": "paused", "keywords": _plain(keywords)},
            warnings,
            Impact(keywords_added=len(keywords)),
        )

    def applied_inverse(self, inverse_params: Mapping[str, Any], applied: Collection[str]) -> dict[str, Any]:
        return _applied_only(inverse_params, "keywords", keyword_key, applied)


class NegativeKeywordsAdd:
    source = SOURCE
    action_type = "negative_keywords_add"
    params = frozenset({"keywords"})

    def plan(self, kind: str, params: Mapping[str, Any], live: LiveEntity) -> Change:
        _only(kind, self.action_type, ("campaign", "adgroup"))
        fields = live.fields
        keywords = keywords_of(params, "keywords", bids=False)
        _writable(kind, fields)
        after: dict[str, Any] = {}
        for match, text, _ in keywords:
            key = negative_key(match, text)
            if fields.get(key) is not None:
                raise ActionRejectedError(
                    f"the {kind} already has the negative keyword {match} {text!r} ({fields[key]}); change "
                    "its status with set_status and params.negative_keywords"
                )
            after[key] = "ACTIVE"
        return Change(
            tuple(after),
            after,
            "set_status",
            {"status": "paused", "negative_keywords": _plain(keywords)},
            (UNDO_ADD_WARNING,),
            Impact(keywords_added=len(keywords)),
        )

    def applied_inverse(self, inverse_params: Mapping[str, Any], applied: Collection[str]) -> dict[str, Any]:
        return _applied_only(inverse_params, "negative_keywords", negative_key, applied)


SPECS: Final[Mapping[tuple[str, str], WriteSpec]] = {
    (SOURCE, s.action_type): s
    for s in (
        SetStatus(),
        SetDailyBudget(),
        SetBidTarget(),
        TargetingCountries(),
        KeywordsAdd(),
        NegativeKeywordsAdd(),
    )
}
"""The Apple Ads write specs MIA ships (``mia.actions.platforms``)."""


# --- the request -----------------------------------------------------------------------------------------


def _money(value: object, currency: object) -> dict[str, str]:
    amount = _decimal(value)
    if amount is None or amount <= 0 or not isinstance(currency, str) or not currency:
        raise DispatchRejectedError("no amount to send")
    return {"amount": f"{amount.normalize():f}", "currency": currency}


def _ids(rows: Sequence[Mapping[str, Any]], key_of: Any, wanted: Mapping[str, Any]) -> list[dict[str, Any]]:
    """``[{id, status}]`` of the rows whose live field is in ``wanted`` (their expected values)."""
    out: list[dict[str, Any]] = []
    for row in rows:
        if row.get("deleted") is True:
            continue
        key = key_of(str(row.get("matchType") or ""), str(row.get("text") or ""))
        if key in wanted:
            expected = wanted[key]
            status = expected.get("status") if isinstance(expected, Mapping) else expected
            out.append({"id": row.get("id"), "status": str(status)})
    if len(out) != len(wanted):
        raise DispatchRejectedError("a keyword of the action is no longer in the account")
    return out


def _bulk(data: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """A Platform API bulk body: ``{"items": [{"correlationId", "data"}]}``, numbered from 1 in order."""
    return {"items": [{"correlationId": str(n), "data": dict(d)} for n, d in enumerate(data, start=1)]}


def _parent(kind: str, live: LiveObject) -> dict[str, Any]:
    """The ``campaignId`` (and for an ad group ``adGroupId``) a created keyword names, as Apple read them."""
    own = live.result.get("id")
    if own is None:
        raise DispatchRejectedError("the object read has no id")
    if kind == "campaign":
        return {"campaignId": own}
    campaign = live.result.get("campaignId")
    if campaign is None:
        raise DispatchRejectedError("the ad group read names no campaign")
    return {"campaignId": campaign, "adGroupId": own}


def request_of(
    request: DispatchRequest, kind: str, entity_id: str, live: LiveObject
) -> tuple[str, str, dict[str, Any]]:
    """(method, path under ``/v1/``, JSON body) of the action; ``live`` is the object as read just before.
    ``DispatchRejectedError`` if it cannot be built (nothing is sent).

    The Platform API shape (P11.23): an update is ``PUT /<type>/<id>`` with the changed fields themselves (no
    ``campaign`` wrapper) under the names the reads use (P11.26: ``dailyBudget.value``,
    ``targeting.countryOrRegion.include``, ``bidStrategy`` with ``bid``, a keyword's ``bid``); keywords and
    negative keywords are created and changed in bulk on their own collection (``POST
    /keywords|negative-keywords/bulk-create|bulk-update``) with ``items`` of ``{correlationId, data}``, the
    parent named in ``data``."""
    after, params, action = request.after, request.params, request.action_type
    if action == "set_status":
        if "keywords" in params:
            return "POST", f"{KEYWORDS}/{BULK_UPDATE}", _bulk(_ids(live.keywords, keyword_key, after))
        if "negative_keywords" in params:
            return "POST", f"{NEGATIVES}/{BULK_UPDATE}", _bulk(_ids(live.negatives, negative_key, after))
        status = str(after.get("status"))
        if status not in _statuses(kind).values():
            raise DispatchRejectedError(f"unexpected status {status}")
        return "PUT", f"{ENTITY_PATHS[kind]}/{entity_id}", {"status": status}
    if action == "set_daily_budget":
        budget = _money(after.get("daily_budget"), str(params.get("currency") or "").upper() or None)
        _, own = daily_budget(live.result)
        if own is not None and str(own).upper() != budget["currency"]:
            raise DispatchRejectedError("the campaign currency changed")
        return "PUT", f"campaigns/{entity_id}", {"dailyBudget": {"value": budget}}
    if action == "set_bid_target":
        if kind == "adgroup":
            if bid_strategy(live.result) != MANUAL_CPT:
                raise DispatchRejectedError("the ad group no longer bids with MANUAL_CPT")
            _, own = default_bid(live.result)
            strategy = {"bidStrategyType": MANUAL_CPT, "bid": _money(after.get("default_bid"), own)}
            return "PUT", f"{ENTITY_PATHS[kind]}/{entity_id}", {"bidStrategy": strategy}
        _, own = keyword_bid(live.result)
        return "PUT", f"{ENTITY_PATHS[kind]}/{entity_id}", {"bid": _money(after.get("bid"), own)}
    if action == "targeting_countries":
        countries = after.get("countries")
        if not isinstance(countries, list) or not countries:
            raise DispatchRejectedError("no countries to send")
        include = [str(c) for c in countries]
        return "PUT", f"campaigns/{entity_id}", {"targeting": {"countryOrRegion": {"include": include}}}
    if action == "keywords_add":
        _, own = default_bid(live.result)
        parent = _parent(kind, live)
        items: list[dict[str, Any]] = []
        for match, text, bid in keywords_of(params, "keywords", bids=True):
            item: dict[str, Any] = {**parent, "text": text, "matchType": match, "status": "ACTIVE"}
            if bid is not None:
                item["bid"] = _money(bid, own)
            items.append(item)
        return "POST", f"{KEYWORDS}/{BULK_CREATE}", _bulk(items)
    if action == "negative_keywords_add":
        parent = _parent(kind, live)
        items = [
            {**parent, "text": text, "matchType": match, "status": "ACTIVE"}
            for match, text, _ in keywords_of(params, "keywords", bids=False)
        ]
        return "POST", f"{NEGATIVES}/{BULK_CREATE}", _bulk(items)
    raise DispatchRejectedError(f"{action} is not an Apple Ads write")


def _reason(body: object) -> str:
    error = body.get("error") if isinstance(body, Mapping) else None
    errors = error.get("errors") if isinstance(error, Mapping) else None
    if isinstance(errors, list) and errors and isinstance(errors[0], Mapping):
        first = errors[0]
        return f"{first.get('messageCode') or '?'}: {str(first.get('message') or '')[:300]}"
    return "no error detail"


def check_answer(response: Response) -> None:
    """Map Apple's answer to a write to the executor's outcomes (``mia.actions.dispatch``)."""
    status = response.status
    body: object = response.body
    if isinstance(body, bytes | bytearray):
        try:
            body = json.loads(body)
        except (UnicodeDecodeError, ValueError):
            body = None
    if 200 <= status < 300:
        if isinstance(body, Mapping) and "result" in body:
            return
        raise BadResponse("the write answer is not a JSON object with result")
    reason = _reason(body)
    if status == 401:
        raise DispatchRejectedError(f"Apple Ads refused the write access token, nothing applied ({reason})")
    if status == 403:
        raise DispatchRejectedError(
            f"the API user lacks the API Read & Write role on this ad account, nothing applied ({reason})"
        )
    if status == 429:
        raise DispatchRejectedError(f"Apple Ads throttled the request, nothing applied ({reason})")
    if status in (400, 404, 409, 422):
        raise DispatchRejectedError(
            f"Apple Ads refused the change, nothing applied (HTTP {status}, {reason})"
        )
    raise TransientError(f"HTTP {status} from Apple Ads after the request was sent ({reason})")
