# SPDX-License-Identifier: AGPL-3.0-only

"""App Store Connect configuration snapshots (P7.11, owner decision KR4): price schedules and builds.

- **Price schedules** (``price_schedules``): the price entries of every in-app purchase
  (``/v1/apps/{id}/inAppPurchasesV2`` → ``/v1/inAppPurchasePriceSchedules/{id}/manualPrices`` and
  ``/automaticPrices``) and every auto-renewable subscription (``/v1/apps/{id}/subscriptionGroups`` →
  ``/v1/subscriptionGroups/{id}/subscriptions`` → ``/v1/subscriptions/{id}/prices``). A price entry names its
  price point (customer price and proceeds, as Apple states them) and its territory (whose currency the
  amounts are in) through ``included`` resources. One row per price entry; nothing is converted or computed.
  Each subscription's introductory offers (``/v1/subscriptions/{id}/introductoryOffers``, P14.28: free trials,
  pay-as-you-go and pay-up-front offers) are rows of the same snapshot with ``offer_id`` set: Apple's offer
  mode, duration enum and number of periods as stated, the territory, and the price point's customer price
  and proceeds when the offer has one (a free trial names none). Promotional offers, offer codes and
  win-back offers are not read.
- **Builds** (``builds``): ``/v1/builds?filter[app]=…`` with the build's pre-release version (version string,
  platform) and app store version (version string, state). ``repo_commit`` is the source commit of the Xcode
  Cloud run that made the build (``/v1/apps/{id}/ciProduct`` → ``/v1/ciProducts/{id}/buildRuns``), the run's
  branch or tag resolved by Xcode Cloud itself; a build uploaded from elsewhere names no commit and keeps
  ``NULL``. MIA never matches a build to a commit by version or date (V-07).

Both are full snapshots of the account (all apps of the team in one pull) and land in the streams the
``hist.product_prices`` and ``hist.app_builds`` models read (columns as declared in P7.05).
"""

import re
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Final

import pyarrow as pa

from mia.connectors.base import BadResponse

PRICE_SCHEDULES_STREAM: Final = "price_schedules"
BUILDS_STREAM: Final = "builds"
AUTO_RENEWABLE: Final = "AUTO_RENEWABLE_SUBSCRIPTION"
"""``product_kind`` of a subscription-group subscription (Apple's in-app purchase types name the others)."""

_TS: Final = pa.timestamp("us", tz="UTC")
_DECIMAL: Final = pa.decimal128(38, 9)
_SCALE: Final = Decimal("0.000000001")
_DAY: Final = re.compile(r"\A\d{4}-\d{2}-\d{2}\Z")
_CURRENCY: Final = re.compile(r"\A[A-Z]{3}\Z")
_SHA: Final = re.compile(r"\A[0-9a-f]{7,64}\Z")


def _schema(*columns: tuple[str, pa.DataType]) -> pa.Schema:
    return pa.schema([pa.field(name, kind) for name, kind in columns])


PRICE_SCHEDULES_SCHEMA: Final = _schema(
    ("app_id", pa.string()),
    ("product_id", pa.string()),
    ("product_kind", pa.string()),
    ("territory", pa.string()),
    ("price_point_id", pa.string()),
    ("customer_price", _DECIMAL),
    ("proceeds", _DECIMAL),
    ("currency", pa.string()),
    ("start_date", pa.date32()),
    ("end_date", pa.date32()),
    ("manual", pa.bool_()),
    ("offer_id", pa.string()),
    ("offer_mode", pa.string()),
    ("offer_duration", pa.string()),
    ("offer_periods", pa.int64()),
)
"""The raw ``price_schedules`` snapshot: one row per price entry of an in-app purchase or subscription and
per introductory offer of a subscription (``offer_id`` set, P14.28; the offer columns are additive)."""
INTRO_OFFER_TYPE: Final = "subscriptionIntroductoryOffers"

BUILDS_SCHEMA: Final = _schema(
    ("app_id", pa.string()),
    ("platform", pa.string()),
    ("version_string", pa.string()),
    ("build_number", pa.string()),
    ("uploaded_at", _TS),
    ("processing_state", pa.string()),
    ("release_state", pa.string()),
    ("released_at", _TS),
    ("repo_commit", pa.string()),
)
"""The raw ``builds`` snapshot: one row per build of an app."""

Row = dict[str, Any]
Ref = tuple[str, str]
"""A JSON:API resource reference: ``(type, id)``."""


# --- JSON:API helpers --------------------------------------------------------------------------------------


def _text(obj: Mapping[str, Any], key: str, where: str, *, required: bool = False) -> str | None:
    value = obj.get(key)
    if value is None or value == "":
        if required:
            raise BadResponse(f"{where}: {key} is missing")
        return None
    if isinstance(value, bool) or not isinstance(value, str | int):
        raise BadResponse(f"{where}: {key} is not text")
    return str(value)


def resource(item: object, kind: str, where: str) -> tuple[str, Mapping[str, Any]]:
    """The id and attributes of a resource of type ``kind``."""
    if not isinstance(item, Mapping) or item.get("type") != kind:
        raise BadResponse(f"{where}: expected {kind} resources")
    attributes = item.get("attributes") or {}
    if not isinstance(attributes, Mapping):
        raise BadResponse(f"{where}: attributes is not an object")
    return str(_text(item, "id", where, required=True)), attributes


def related(item: Mapping[str, Any], name: str, where: str) -> Ref | None:
    """The single resource a to-one relationship points at, if the answer names it."""
    relationships = item.get("relationships")
    if not isinstance(relationships, Mapping) or not isinstance(relationships.get(name), Mapping):
        return None
    data = relationships[name].get("data")
    if data is None:
        return None
    if not isinstance(data, Mapping):
        raise BadResponse(f"{where}: relationship {name} is not a to-one link")
    return str(_text(data, "type", where, required=True)), str(_text(data, "id", where, required=True))


def related_many(item: Mapping[str, Any], name: str, where: str) -> list[Ref]:
    """The resources a to-many relationship points at (only those the answer names)."""
    relationships = item.get("relationships")
    if not isinstance(relationships, Mapping) or not isinstance(relationships.get(name), Mapping):
        return []
    data = relationships[name].get("data")
    if data is None:
        return []
    if not isinstance(data, list):
        raise BadResponse(f"{where}: relationship {name} is not a to-many link")
    out = []
    for link in data:
        if not isinstance(link, Mapping):
            raise BadResponse(f"{where}: relationship {name} has a malformed link")
        out.append(
            (str(_text(link, "type", where, required=True)), str(_text(link, "id", where, required=True)))
        )
    return out


def included(body: Mapping[str, Any]) -> dict[Ref, Mapping[str, Any]]:
    """The ``included`` resources of a page by ``(type, id)``."""
    out: dict[Ref, Mapping[str, Any]] = {}
    for item in body.get("included") or ():
        if isinstance(item, Mapping) and isinstance(item.get("type"), str):
            rid, attrs = resource(item, str(item["type"]), "included resource")
            out[(str(item["type"]), rid)] = attrs
    return out


def _amount(attrs: Mapping[str, Any], key: str, where: str) -> Decimal | None:
    text = _text(attrs, key, where)
    if text is None:
        return None
    try:
        value = Decimal(text)
    except InvalidOperation:
        raise BadResponse(f"{where}: {key} {text[:20]!r} is not a number") from None
    if not value.is_finite() or value.quantize(_SCALE) != value:
        raise BadResponse(f"{where}: {key} {text[:20]!r} is not an exact amount")
    return value


def _day(attrs: Mapping[str, Any], key: str, where: str) -> date | None:
    text = _text(attrs, key, where)
    if text is None:
        return None
    try:
        if not _DAY.match(text):
            raise ValueError(text)
        return date.fromisoformat(text)
    except ValueError:
        raise BadResponse(f"{where}: {key} {text[:20]!r} is not a YYYY-MM-DD day") from None


def instant(attrs: Mapping[str, Any], key: str, where: str) -> datetime | None:
    """An ISO 8601 timestamp with an offset as an aware UTC datetime (V-03)."""
    text = _text(attrs, key, where)
    if text is None:
        return None
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        raise BadResponse(f"{where}: {key} is not an ISO 8601 timestamp") from None
    if moment.tzinfo is None:
        raise BadResponse(f"{where}: {key} has no time zone")
    return moment.astimezone(UTC)


# --- price schedules ---------------------------------------------------------------------------------------


def price_rows(
    page: Mapping[str, Any],
    *,
    app_id: str,
    product_id: str,
    product_kind: str,
    price_type: str,
    point_relationship: str,
    manual: bool | None,
) -> list[Row]:
    """The price entries of one page: each with its price point and territory from ``included``."""
    where = f"{price_type} of {product_id}"
    known = included(page)
    rows = []
    for item in page["data"]:
        price_id, attrs = resource(item, price_type, where)
        point = related(item, point_relationship, where)
        territory = related(item, "territory", where)
        if point is None or territory is None:
            raise BadResponse(f"{where}: price {price_id} names no price point or territory")
        point_attrs = known.get(point)
        territory_attrs = known.get(territory)
        if point_attrs is None or territory_attrs is None:
            raise BadResponse(f"{where}: price {price_id} lacks its included price point or territory")
        currency = _text(territory_attrs, "currency", where, required=True)
        if not _CURRENCY.match(str(currency)):
            raise BadResponse(f"{where}: currency {str(currency)[:10]!r} is not an ISO 4217 code")
        listed_manual = attrs.get("manual")
        if listed_manual is not None and not isinstance(listed_manual, bool):
            raise BadResponse(f"{where}: manual is not a boolean")
        rows.append(
            {
                "app_id": app_id,
                "product_id": product_id,
                "product_kind": product_kind,
                "territory": territory[1],
                "price_point_id": point[1],
                "customer_price": _amount(point_attrs, "customerPrice", where),
                "proceeds": _amount(point_attrs, "proceeds", where),
                "currency": currency,
                "start_date": _day(attrs, "startDate", where),
                "end_date": _day(attrs, "endDate", where),
                "manual": listed_manual if listed_manual is not None else manual,
                "offer_id": None,
                "offer_mode": None,
                "offer_duration": None,
                "offer_periods": None,
            }
        )
    return rows


def intro_offer_rows(page: Mapping[str, Any], *, app_id: str, product_id: str) -> list[Row]:
    """The introductory offers of one page of a subscription (P14.28), as Apple states them.

    The territory and, for a paid offer, the price point come from ``included``; a free trial names no price
    point, so its price, proceeds and currency stay ``NULL``. Duration and mode stay Apple's enum values."""
    where = f"introductory offers of {product_id}"
    known = included(page)
    rows = []
    for item in page["data"]:
        offer_id, attrs = resource(item, INTRO_OFFER_TYPE, where)
        territory = related(item, "territory", where)
        point = related(item, "subscriptionPricePoint", where)
        point_attrs = known.get(point) if point else None
        if point is not None and point_attrs is None:
            raise BadResponse(f"{where}: offer {offer_id} lacks its included price point")
        currency = None
        if point is not None and territory is not None:
            territory_attrs = known.get(territory)
            if territory_attrs is None:
                raise BadResponse(f"{where}: offer {offer_id} lacks its included territory")
            currency = _text(territory_attrs, "currency", where, required=True)
            if not _CURRENCY.match(str(currency)):
                raise BadResponse(f"{where}: currency {str(currency)[:10]!r} is not an ISO 4217 code")
        periods = attrs.get("numberOfPeriods")
        if periods is not None and (isinstance(periods, bool) or not isinstance(periods, int)):
            raise BadResponse(f"{where}: numberOfPeriods is not a whole number")
        rows.append(
            {
                "app_id": app_id,
                "product_id": product_id,
                "product_kind": AUTO_RENEWABLE,
                "territory": territory[1] if territory else None,
                "price_point_id": point[1] if point else None,
                "customer_price": _amount(point_attrs, "customerPrice", where) if point_attrs else None,
                "proceeds": _amount(point_attrs, "proceeds", where) if point_attrs else None,
                "currency": currency,
                "start_date": _day(attrs, "startDate", where),
                "end_date": _day(attrs, "endDate", where),
                "manual": None,
                "offer_id": offer_id,
                "offer_mode": _text(attrs, "offerMode", where, required=True),
                "offer_duration": _text(attrs, "duration", where, required=True),
                "offer_periods": periods,
            }
        )
    return rows


def price_key(row: Row) -> tuple[str, ...]:
    """The snapshot's deterministic row order (T-04)."""
    start = row["start_date"].isoformat() if row["start_date"] else ""
    return (
        row["app_id"], row["product_id"], row.get("offer_id") or "", row["territory"] or "", start,
        row["price_point_id"] or "",
    )  # fmt: skip


# --- builds ------------------------------------------------------------------------------------------------


def ci_commits(page: Mapping[str, Any]) -> dict[str, str]:
    """Build id → the source commit of the Xcode Cloud run that made it (one page of build runs)."""
    out: dict[str, str] = {}
    for item in page["data"]:
        run_id, attrs = resource(item, "ciBuildRuns", "Xcode Cloud build run")
        source = attrs.get("sourceCommit")
        if source is None:
            continue
        if not isinstance(source, Mapping):
            raise BadResponse(f"Xcode Cloud build run {run_id}: sourceCommit is not an object")
        sha = _text(source, "commitSha", f"Xcode Cloud build run {run_id}")
        if sha is None:
            continue
        if not _SHA.match(sha.lower()):
            raise BadResponse(f"Xcode Cloud build run {run_id}: commitSha is not a git object id")
        for kind, build_id in related_many(item, "builds", f"Xcode Cloud build run {run_id}"):
            if kind == "builds":
                out.setdefault(build_id, sha.lower())
    return out


def build_rows(page: Mapping[str, Any], app_id: str, commits: Mapping[str, str]) -> list[Row]:
    """The builds of one page with their pre-release and app store version from ``included``."""
    where = f"builds of app {app_id}"
    known = included(page)
    rows = []
    for item in page["data"]:
        build_id, attrs = resource(item, "builds", where)
        pre = related(item, "preReleaseVersion", where)
        store = related(item, "appStoreVersion", where)
        pre_attrs = known.get(pre, {}) if pre else {}
        store_attrs = known.get(store, {}) if store else {}
        version = _text(store_attrs, "versionString", where) or _text(pre_attrs, "version", where)
        state = _text(store_attrs, "appVersionState", where) or _text(store_attrs, "appStoreState", where)
        rows.append(
            {
                "app_id": app_id,
                "platform": _text(pre_attrs, "platform", where) or _text(store_attrs, "platform", where),
                "version_string": version,
                "build_number": _text(attrs, "version", where, required=True),
                "uploaded_at": instant(attrs, "uploadedDate", where),
                "processing_state": _text(attrs, "processingState", where),
                "release_state": state,
                "released_at": None,  # Apple's API does not state when a version went live
                "repo_commit": commits.get(build_id),
            }
        )
    return rows


def build_key(row: Row) -> tuple[str, ...]:
    """The snapshot's deterministic row order (T-04)."""
    return (row["app_id"], row["platform"] or "", row["build_number"], row["version_string"] or "")


def to_batch(rows: Sequence[Row], schema: pa.Schema) -> pa.RecordBatch:
    return pa.RecordBatch.from_pylist(list(rows), schema=schema)
