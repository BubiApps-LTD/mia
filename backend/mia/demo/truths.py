# SPDX-License-Identifier: AGPL-3.0-only

"""Known-truths file format for the demo generator (P0.14 format, filled by P1.13).

The known truths are the values the generator *seeded* into the synthetic data: actual spend,
installs and cohort revenue. MIA never computes them (U-01, ADR-0002); an external evaluator compares
agent answers against this file (``eval_agent_pack``). The file is JSON:

``{"format": "mia-demo-known-truths", "version": 2, "seed": <int>, "computed_by_mia": false,
"spend": [...], "installs": [...], "cohort_revenue": [...]}``

- Money is a decimal string with at most 9 fraction digits plus an ISO 4217 code; never a float (V-04).
- Dates are ``YYYY-MM-DD``; spend carries the account's ``source_tz`` (V-03).
- Spend, installs and cohort revenue carry their ISO 3166 alpha-2 ``country`` (version 2, P11.10), so an
  evaluator can check per-country breakdowns row by row, not only their sum.
- Every ID must exist in the demo identity the file belongs to.
"""

import json
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from mia.demo.identity import DemoIdentity

FORMAT = "mia-demo-known-truths"
VERSION = 2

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
class KnownTruths:
    seed: int
    spend: tuple[SpendTruth, ...]
    installs: tuple[InstallsTruth, ...]
    cohort_revenue: tuple[CohortRevenueTruth, ...]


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

    return KnownTruths(seed, tuple(spend), tuple(installs), tuple(cohort))
