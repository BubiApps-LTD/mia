# SPDX-License-Identifier: AGPL-3.0-only

"""Known-truths file format for the demo generator (P0.14 format, filled by P1.13).

The known truths are the values the generator *seeded* into the synthetic data: actual spend,
installs, cohort revenue, the networks' install claims and the paying users. MIA never computes them
(U-01, ADR-0002); an external evaluator compares agent answers against this file (``eval_agent_pack``).
The file is JSON:

``{"format": "mia-demo-known-truths", "version": 4, "seed": <int>, "computed_by_mia": false,
"spend": [...], "installs": [...], "cohort_revenue": [...], "paying_users": [...], "stories": {...}}``

- Money is a decimal string with at most 9 fraction digits plus an ISO 4217 code; never a float (V-04).
- Dates are ``YYYY-MM-DD``; spend carries the account's ``source_tz`` (V-03).
- Spend, installs and cohort revenue carry their ISO 3166 alpha-2 ``country`` (version 2, P11.10), so an
  evaluator can check per-country breakdowns row by row, not only their sum.
- Spend rows carry the network's final ``installs_claimed`` (an integer, or ``null`` where the network
  suppressed a small count for privacy), and ``paying_users`` gives per project the users with revenue
  events and how many of them carry seeded attribution attributes (version 3, P11.11), so an evaluator can
  check the attribution-health figures (Q-08) against independent expectations.
- ``window`` (``{"start", "end"}``, P20.06) records the dates the demo covers; a file without it (written
  before P20.06) still reads.
- ``stories`` (version 4, P22.02) holds the demo story's **seeded parameters** and the event counts the
  generator drew, so an evaluator never replays randomness: ``stories.recipe`` (the version schedule, the
  product identifiers per store, the trial and conversion rates, the prices, the offering and the realised
  counts per install day, platform and version) and ``stories.refunds`` (the offering change date, the annual
  share and refund rates, the realised counts per purchase day); P22.03 adds ``stories.recipe.ga4`` (the GA4
  property and the seeded per-user ratios) and ``stories.releases`` (every demo app's versions with build or
  version code, commit and live dates); P22.04 adds ``stories.ads`` (the spend model's seeded costs and target
  returns, the story periods and the paid installs per campaign, country and period, the weekly pulls and the
  restatement). Later tasks add keys, never a new version.
  ``{}`` when the window is shorter than the story. Within ``stories`` a key ending in ``_rate`` or
  ``_share`` is a decimal string in ``[0, 1]``, a key ending in ``_date`` a ``YYYY-MM-DD`` date, ``price``
  a non-negative decimal string, a key ending in ``_id`` or ``_identifier`` a non-empty string, an integer
  never negative, and no value is a JSON float.
- Every ID must exist in the demo identity the file belongs to.
"""

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from mia.demo.identity import DemoIdentity

FORMAT = "mia-demo-known-truths"
VERSION = 4

_DECIMAL = re.compile(r"^-?\d+(\.\d+)?$")
_CURRENCY = re.compile(r"^[A-Z]{3}$")
_COUNTRY = re.compile(r"^[A-Z]{2}$")


class KnownTruthsError(ValueError):
    """The known-truths document does not match the format."""


@dataclass(frozen=True, slots=True)
class SpendTruth:
    source_date: date
    source_tz: str
    source: str
    account_id: str
    campaign_id: str
    country: str
    currency: str
    amount: Decimal
    installs_claimed: int | None
    """The network's install claim as finally reported; ``None`` where it suppressed a small count."""


@dataclass(frozen=True, slots=True)
class InstallsTruth:
    install_date: date
    app_id: str
    country: str
    count: int


@dataclass(frozen=True, slots=True)
class CohortRevenueTruth:
    cohort_date: date
    app_id: str
    day_offset: int
    country: str
    currency: str
    amount: Decimal
    """May be negative: late refunds are part of the seeded truth."""


@dataclass(frozen=True, slots=True)
class PayingUsersTruth:
    project_id: str
    users: int
    """Distinct users (with a user id) that have revenue events in the project."""
    users_with_attribution: int
    """How many of them carry seeded attribution attributes (the source's attribution claim)."""


@dataclass(frozen=True, slots=True)
class KnownTruths:
    seed: int
    spend: tuple[SpendTruth, ...]
    installs: tuple[InstallsTruth, ...]
    cohort_revenue: tuple[CohortRevenueTruth, ...]
    paying_users: tuple[PayingUsersTruth, ...]
    window: tuple[date, date] | None = None
    """The first and last day the demo covers (P20.06)."""
    stories: Mapping[str, Any] = field(default_factory=dict)
    """The story's seeded parameters and realised counts (version 4, P22.02); ``{}`` without a story."""


def _money(amount: Decimal) -> str:
    if amount != amount.quantize(Decimal("1e-9")):
        raise KnownTruthsError(f"amount {amount} has more than 9 fraction digits")
    return f"{amount:.9f}"


def _to_doc(truths: KnownTruths) -> dict[str, Any]:
    return {
        "format": FORMAT,
        "version": VERSION,
        "seed": truths.seed,
        "computed_by_mia": False,
        "spend": [
            {
                "source_date": s.source_date.isoformat(),
                "source_tz": s.source_tz,
                "source": s.source,
                "account_id": s.account_id,
                "campaign_id": s.campaign_id,
                "country": s.country,
                "currency": s.currency,
                "amount": _money(s.amount),
                "installs_claimed": s.installs_claimed,
            }
            for s in truths.spend
        ],
        "installs": [
            {
                "install_date": i.install_date.isoformat(),
                "app_id": i.app_id,
                "country": i.country,
                "count": i.count,
            }
            for i in truths.installs
        ],
        "cohort_revenue": [
            {
                "cohort_date": c.cohort_date.isoformat(),
                "app_id": c.app_id,
                "day_offset": c.day_offset,
                "country": c.country,
                "currency": c.currency,
                "amount": _money(c.amount),
            }
            for c in truths.cohort_revenue
        ],
        "paying_users": [
            {
                "project_id": u.project_id,
                "users": u.users,
                "users_with_attribution": u.users_with_attribution,
            }
            for u in truths.paying_users
        ],
        "stories": truths.stories,
        **(
            {"window": {"start": truths.window[0].isoformat(), "end": truths.window[1].isoformat()}}
            if truths.window is not None
            else {}
        ),
    }


def dumps_known_truths(truths: KnownTruths, identity: DemoIdentity) -> str:
    text = json.dumps(_to_doc(truths), indent=2, sort_keys=True) + "\n"
    loads_known_truths(text, identity)  # never write a file the reader would reject
    return text


def _get(obj: dict[str, Any], key: str, kind: type, where: str) -> Any:
    value = obj.get(key)
    if type(value) is not kind:  # bool is not int, float is not str
        raise KnownTruthsError(f"{where}.{key}: expected {kind.__name__}")
    return value


def _date(obj: dict[str, Any], key: str, where: str) -> date:
    try:
        return date.fromisoformat(_get(obj, key, str, where))
    except ValueError as exc:
        raise KnownTruthsError(f"{where}.{key}: not a YYYY-MM-DD date") from exc


def _amount(obj: dict[str, Any], where: str, *, signed: bool) -> Decimal:
    raw = obj.get("amount")
    if not isinstance(raw, str) or not _DECIMAL.match(raw):
        raise KnownTruthsError(f"{where}.amount: expected a decimal string")
    if "." in raw and len(raw.split(".", 1)[1]) > 9:
        raise KnownTruthsError(f"{where}.amount: more than 9 fraction digits")
    value = Decimal(raw)
    if not signed and value < 0:
        raise KnownTruthsError(f"{where}.amount: must be non-negative")
    return value


def _currency(obj: dict[str, Any], where: str) -> str:
    code = _get(obj, "currency", str, where)
    if not _CURRENCY.match(code):
        raise KnownTruthsError(f"{where}.currency: expected an ISO 4217 code")
    return str(code)


def _country(obj: dict[str, Any], where: str) -> str:
    country = _get(obj, "country", str, where)
    if not _COUNTRY.match(country):
        raise KnownTruthsError(f"{where}.country: expected an ISO 3166 alpha-2 code")
    return str(country)


def _non_negative(obj: dict[str, Any], key: str, where: str) -> int:
    value = _get(obj, key, int, where)
    if value < 0:
        raise KnownTruthsError(f"{where}.{key}: must be non-negative")
    return int(value)


def _claim(obj: dict[str, Any], where: str) -> int | None:
    """An install count, or ``null`` (present, not missing) for a privacy-suppressed claim."""
    if "installs_claimed" in obj and obj["installs_claimed"] is None:
        return None
    return _non_negative(obj, "installs_claimed", where)


def loads_known_truths(text: str, identity: DemoIdentity) -> KnownTruths:
    doc = json.loads(text)
    if not isinstance(doc, dict) or doc.get("format") != FORMAT:
        raise KnownTruthsError(f"format: expected {FORMAT}")
    if doc.get("version") != VERSION:
        raise KnownTruthsError(f"version: expected {VERSION}")
    if doc.get("computed_by_mia") is not False:
        raise KnownTruthsError("computed_by_mia: must be false; MIA never computes the known truths")
    seed = _get(doc, "seed", int, "doc")
    if seed != identity.seed:
        raise KnownTruthsError("seed: does not match the identity seed")
    campaigns = {(c.source, c.campaign_id): c for c in identity.campaigns}
    app_ids = {a.app_id for a in identity.apps}

    spend: list[SpendTruth] = []
    for n, row in enumerate(_get(doc, "spend", list, "doc")):
        where = f"spend[{n}]"
        source = _get(row, "source", str, where)
        campaign_id = _get(row, "campaign_id", str, where)
        campaign = campaigns.get((source, campaign_id))
        if campaign is None:
            raise KnownTruthsError(f"{where}: unknown campaign {source}/{campaign_id}")
        account_id = _get(row, "account_id", str, where)
        if account_id != campaign.account_id:
            raise KnownTruthsError(f"{where}: campaign does not belong to account {account_id}")
        tz = _get(row, "source_tz", str, where)
        try:
            ZoneInfo(tz)
        except (ValueError, KeyError) as exc:
            raise KnownTruthsError(f"{where}.source_tz: unknown time zone") from exc
        spend.append(
            SpendTruth(
                _date(row, "source_date", where),
                tz,
                source,
                account_id,
                campaign_id,
                _country(row, where),
                _currency(row, where),
                _amount(row, where, signed=False),
                _claim(row, where),
            )
        )

    installs: list[InstallsTruth] = []
    for n, row in enumerate(_get(doc, "installs", list, "doc")):
        where = f"installs[{n}]"
        app_id = _get(row, "app_id", str, where)
        if app_id not in app_ids:
            raise KnownTruthsError(f"{where}: unknown app {app_id}")
        installs.append(
            InstallsTruth(
                _date(row, "install_date", where),
                app_id,
                _country(row, where),
                _non_negative(row, "count", where),
            )
        )

    cohort: list[CohortRevenueTruth] = []
    for n, row in enumerate(_get(doc, "cohort_revenue", list, "doc")):
        where = f"cohort_revenue[{n}]"
        app_id = _get(row, "app_id", str, where)
        if app_id not in app_ids:
            raise KnownTruthsError(f"{where}: unknown app {app_id}")
        cohort.append(
            CohortRevenueTruth(
                _date(row, "cohort_date", where),
                app_id,
                _non_negative(row, "day_offset", where),
                _country(row, where),
                _currency(row, where),
                _amount(row, where, signed=True),
            )
        )

    project_ids = {p.project_id for p in identity.projects}
    paying: list[PayingUsersTruth] = []
    for n, row in enumerate(_get(doc, "paying_users", list, "doc")):
        where = f"paying_users[{n}]"
        project_id = _get(row, "project_id", str, where)
        if project_id not in project_ids:
            raise KnownTruthsError(f"{where}: unknown project {project_id}")
        users = _non_negative(row, "users", where)
        attributed = _non_negative(row, "users_with_attribution", where)
        if attributed > users:
            raise KnownTruthsError(f"{where}.users_with_attribution: more than users")
        paying.append(PayingUsersTruth(project_id, users, attributed))
    if len({u.project_id for u in paying}) != len(paying):
        raise KnownTruthsError("paying_users: a project appears twice")

    window = None
    if "window" in doc:
        span = _get(doc, "window", dict, "doc")
        window = (_date(span, "start", "window"), _date(span, "end", "window"))
        if window[0] > window[1]:
            raise KnownTruthsError("window: start is after end")
    stories = _get(doc, "stories", dict, "doc")
    _check_story(stories, "stories", "")
    return KnownTruths(seed, tuple(spend), tuple(installs), tuple(cohort), tuple(paying), window, stories)


_RATE_SUFFIXES = ("_rate", "_share")
_ID_SUFFIXES = ("_id", "_identifier")


def _check_story(node: object, where: str, key: str) -> None:
    """Validate the ``stories`` section by its key conventions; the error names the field."""
    if isinstance(node, dict):
        for k, v in node.items():
            if not isinstance(k, str) or not k:
                raise KnownTruthsError(f"{where}: keys must be non-empty text")
            _check_story(v, f"{where}.{k}", k)
        return
    if isinstance(node, list):
        for n, v in enumerate(node):
            _check_story(v, f"{where}[{n}]", key)
        return
    if isinstance(node, float):
        raise KnownTruthsError(f"{where}: expected a decimal string, not a JSON float")
    if key.endswith(_RATE_SUFFIXES) or key == "price":
        if not isinstance(node, str) or not _DECIMAL.match(node):
            raise KnownTruthsError(f"{where}: expected a decimal string")
        value = Decimal(node)
        if key == "price":
            if value < 0:
                raise KnownTruthsError(f"{where}: must be non-negative")
        elif not 0 <= value <= 1:
            raise KnownTruthsError(f"{where}: a rate must lie in [0, 1]")
    elif key.endswith("_date"):
        if not isinstance(node, str):
            raise KnownTruthsError(f"{where}: not a YYYY-MM-DD date")
        try:
            date.fromisoformat(node)
        except ValueError as exc:
            raise KnownTruthsError(f"{where}: not a YYYY-MM-DD date") from exc
    elif key.endswith(_ID_SUFFIXES):
        if not isinstance(node, str) or not node.strip():
            raise KnownTruthsError(f"{where}: must not be empty")
    elif isinstance(node, int) and not isinstance(node, bool) and node < 0:
        raise KnownTruthsError(f"{where}: must be non-negative")
