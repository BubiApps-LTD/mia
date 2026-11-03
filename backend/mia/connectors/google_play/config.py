# SPDX-License-Identifier: AGPL-3.0-only

"""Google Play configuration snapshots (P7.12, owner decision KR4): base plan prices and track releases.

- **Prices** (``base_plan_prices``, Android Publisher monetization API ``v3``):
  ``GET /applications/{pkg}/subscriptions`` (every subscription with its base plans and their regional
  prices), ``GET /applications/{pkg}/subscriptions/-/basePlans/-/offers`` (every offer of the app with its
  phases and each phase's regional pricing) and ``GET /applications/{pkg}/oneTimeProducts`` (every one-time
  product with its purchase options and their regional prices). One row per base plan region, offer phase
  region and purchase option region. Prices are Google's ``Money`` (``units`` + ``nanos``) as exact
  decimals in the region's currency. An offer phase states either an absolute price, an absolute discount,
  a relative discount or that it is free; MIA keeps which one Google stated and never derives a price from a
  discount (U-01).
- **Releases** (``releases``, Android Publisher edits API ``v3``): the tracks can only be read inside an
  edit, so MIA opens one (``POST /applications/{pkg}/edits``), lists ``.../edits/{id}/tracks`` and deletes the
  edit again; it never commits an edit, so nothing on the app changes. One row per track, release and
  version code. Play names no commit for a release: ``repo_commit`` is always ``NULL`` and MIA never matches
  a version code to a commit or tag (V-07).

Both are full snapshots of the developer account (all apps in one pull) and land in the streams the
``hist.product_prices`` and ``hist.app_builds`` models read.
"""

import re
from collections.abc import Mapping
from decimal import Decimal, InvalidOperation
from typing import Any, Final

import pyarrow as pa

from mia.connectors.base import BadResponse

BASE_PLAN_PRICES_STREAM: Final = "base_plan_prices"
RELEASES_STREAM: Final = "releases"
SUBSCRIPTION: Final = "subscription"
ONE_TIME: Final = "one_time"
PHASE_PRICINGS: Final = ("price", "absolute_discount", "relative_discount", "free")
"""How an offer phase states its price: exactly one per ``RegionalSubscriptionOfferPhaseConfig``."""

_DECIMAL: Final = pa.decimal128(38, 9)
_NANOS: Final = Decimal("0.000000001")
_CURRENCY: Final = re.compile(r"\A[A-Z]{3}\Z")
_INTEGER: Final = re.compile(r"\A-?\d+\Z")


def _schema(*columns: tuple[str, pa.DataType]) -> pa.Schema:
    return pa.schema([pa.field(name, kind) for name, kind in columns])


BASE_PLAN_PRICES_SCHEMA: Final = _schema(
    ("package_name", pa.string()),
    ("product_id", pa.string()),
    ("product_kind", pa.string()),
    ("base_plan_id", pa.string()),
    ("purchase_option_id", pa.string()),
    ("offer_id", pa.string()),
    ("offer_phase", pa.int64()),
    ("phase_duration", pa.string()),
    ("phase_recurrence_count", pa.int64()),
    ("phase_pricing", pa.string()),
    ("region_code", pa.string()),
    ("price", _DECIMAL),
    ("absolute_discount", _DECIMAL),
    ("relative_discount", _DECIMAL),
    ("currency", pa.string()),
    ("state", pa.string()),
)
"""The raw ``base_plan_prices`` snapshot: one row per base plan, offer phase or purchase option region."""

RELEASES_SCHEMA: Final = _schema(
    ("package_name", pa.string()),
    ("track", pa.string()),
    ("version_name", pa.string()),
    ("version_code", pa.string()),
    ("release_status", pa.string()),
    ("user_fraction", _DECIMAL),
    ("repo_commit", pa.string()),
)
"""The raw ``releases`` snapshot: one row per track, release and version code."""

Row = dict[str, Any]


# --- helpers -----------------------------------------------------------------------------------------------


def _text(obj: Mapping[str, Any], key: str, where: str, *, required: bool = False) -> str | None:
    value = obj.get(key)
    if value is None or value == "":
        if required:
            raise BadResponse(f"{where}: {key} is missing")
        return None
    if isinstance(value, bool) or not isinstance(value, str | int):
        raise BadResponse(f"{where}: {key} is not text")
    return str(value)


def _list(obj: Mapping[str, Any], key: str, where: str) -> list[Mapping[str, Any]]:
    value = obj.get(key) or []
    if not isinstance(value, list) or not all(isinstance(v, Mapping) for v in value):
        raise BadResponse(f"{where}: {key} is not a list of objects")
    return value


def _object(obj: Mapping[str, Any], key: str, where: str) -> Mapping[str, Any] | None:
    value = obj.get(key)
    if value is None:
        return None
    if not isinstance(value, Mapping):
        raise BadResponse(f"{where}: {key} is not an object")
    return value


def money(value: Mapping[str, Any], where: str) -> tuple[Decimal, str]:
    """Google's ``Money`` (``currencyCode``, ``units``, ``nanos``) as an exact decimal and its currency."""
    currency = _text(value, "currencyCode", where, required=True)
    if not _CURRENCY.match(str(currency)):
        raise BadResponse(f"{where}: currency {str(currency)[:10]!r} is not an ISO 4217 code")
    units = str(value.get("units", "0") or "0")
    nanos = value.get("nanos", 0) or 0
    if not _INTEGER.match(units) or isinstance(nanos, bool) or not isinstance(nanos, int):
        raise BadResponse(f"{where}: the amount is not units and nanos")
    if not -999_999_999 <= nanos <= 999_999_999 or (int(units) > 0 > nanos) or (int(units) < 0 < nanos):
        raise BadResponse(f"{where}: nanos {nanos} does not fit units {units}")
    return Decimal(units) + Decimal(nanos) * _NANOS, str(currency)


def _fraction(value: object, where: str) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, int | float | str):
        raise BadResponse(f"{where}: not a number")
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        raise BadResponse(f"{where}: {str(value)[:20]!r} is not a number") from None
    if not number.is_finite() or not 0 <= number <= 1 or number.quantize(_NANOS) != number:
        raise BadResponse(f"{where}: {str(value)[:20]!r} is not a fraction between 0 and 1")
    return number


def _count(obj: Mapping[str, Any], key: str, where: str) -> int | None:
    value = obj.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not _INTEGER.match(str(value)):
        raise BadResponse(f"{where}: {key} is not an integer")
    return int(str(value))


def _row(package: str, product_id: str, kind: str, region: str, **values: Any) -> Row:
    row: Row = dict.fromkeys(BASE_PLAN_PRICES_SCHEMA.names)
    row.update(package_name=package, product_id=product_id, product_kind=kind, region_code=region, **values)
    return row


# --- prices ------------------------------------------------------------------------------------------------


def subscription_rows(item: object, package: str) -> list[Row]:
    """The regional prices of every base plan of one subscription."""
    if not isinstance(item, Mapping):
        raise BadResponse("subscription: an item is not an object")
    product = str(_text(item, "productId", "subscription", required=True))
    where = f"subscription {product}"
    rows = []
    for plan in _list(item, "basePlans", where):
        plan_id = str(_text(plan, "basePlanId", where, required=True))
        state = _text(plan, "state", where)
        for config in _list(plan, "regionalConfigs", f"{where} base plan {plan_id}"):
            region = str(_text(config, "regionCode", where, required=True))
            price = _object(config, "price", where)
            if price is None:
                raise BadResponse(f"{where} base plan {plan_id}: region {region} has no price")
            amount, currency = money(price, f"{where} base plan {plan_id} {region}")
            rows.append(
                _row(package, product, SUBSCRIPTION, region, base_plan_id=plan_id, price=amount,
                     currency=currency, state=state)
            )  # fmt: skip
    return rows


def offer_rows(item: object, package: str) -> list[Row]:
    """The regional pricing of every phase of one subscription offer, as Google states it."""
    if not isinstance(item, Mapping):
        raise BadResponse("offer: an item is not an object")
    product = str(_text(item, "productId", "offer", required=True))
    plan_id = str(_text(item, "basePlanId", "offer", required=True))
    offer_id = str(_text(item, "offerId", "offer", required=True))
    where = f"offer {offer_id} of {product}/{plan_id}"
    state = _text(item, "state", where)
    rows = []
    for index, phase in enumerate(_list(item, "phases", where)):
        duration = _text(phase, "duration", where)
        recurrence = _count(phase, "recurrenceCount", where)
        for config in _list(phase, "regionalConfigs", where):
            region = str(_text(config, "regionCode", where, required=True))
            at = f"{where} phase {index} {region}"
            stated = [k for k in ("price", "absoluteDiscount", "relativeDiscount", "free") if k in config]
            if len(stated) != 1:
                raise BadResponse(
                    f"{at}: needs exactly one of price, absoluteDiscount, relativeDiscount, free"
                )
            values: Row = {
                "price": None,
                "absolute_discount": None,
                "relative_discount": None,
                "currency": None,
            }
            kind = stated[0]
            if kind == "price":
                values["price"], values["currency"] = money(_object(config, kind, at) or {}, at)
                pricing = "price"
            elif kind == "absoluteDiscount":
                values["absolute_discount"], values["currency"] = money(_object(config, kind, at) or {}, at)
                pricing = "absolute_discount"
            elif kind == "relativeDiscount":
                values["relative_discount"] = _fraction(config[kind], at)
                pricing = "relative_discount"
            else:
                pricing = "free"
            rows.append(
                _row(package, product, SUBSCRIPTION, region, base_plan_id=plan_id, offer_id=offer_id,
                     offer_phase=index, phase_duration=duration, phase_recurrence_count=recurrence,
                     phase_pricing=pricing, state=state, **values)
            )  # fmt: skip
    return rows


def one_time_rows(item: object, package: str) -> list[Row]:
    """The regional prices of every purchase option of one one-time product."""
    if not isinstance(item, Mapping):
        raise BadResponse("one-time product: an item is not an object")
    product = str(_text(item, "productId", "one-time product", required=True))
    where = f"one-time product {product}"
    rows = []
    for option in _list(item, "purchaseOptions", where):
        option_id = str(_text(option, "purchaseOptionId", where, required=True))
        state = _text(option, "state", where)
        for config in _list(option, "regionalPricingAndAvailabilityConfigs", f"{where}/{option_id}"):
            region = str(_text(config, "regionCode", where, required=True))
            price = _object(config, "price", where)
            if price is None:
                continue  # a region the option is not offered in names no price
            amount, currency = money(price, f"{where}/{option_id} {region}")
            rows.append(
                _row(package, product, ONE_TIME, region, purchase_option_id=option_id, price=amount,
                     currency=currency, state=state)
            )  # fmt: skip
    return rows


def price_key(row: Row) -> tuple[str, ...]:
    """The snapshot's deterministic row order (T-04)."""
    return tuple(
        "" if row[k] is None else str(row[k])
        for k in ("package_name", "product_id", "base_plan_id", "purchase_option_id", "offer_id",
                  "offer_phase", "region_code")
    )  # fmt: skip


# --- releases ----------------------------------------------------------------------------------------------


def release_rows(body: Mapping[str, Any], package: str) -> list[Row]:
    """One row per track, release and version code of an edit's track list; ``repo_commit`` stays NULL."""
    where = f"tracks of {package}"
    rows = []
    for track in _list(body, "tracks", where):
        name = str(_text(track, "track", where, required=True))
        for release in _list(track, "releases", f"{where} {name}"):
            codes = release.get("versionCodes") or []
            if not isinstance(codes, list):
                raise BadResponse(f"{where} {name}: versionCodes is not a list")
            fraction = release.get("userFraction")
            for code in codes:
                if isinstance(code, bool) or not _INTEGER.match(str(code)):
                    raise BadResponse(f"{where} {name}: version code {str(code)[:20]!r} is not an integer")
                rows.append(
                    {
                        "package_name": package,
                        "track": name,
                        "version_name": _text(release, "name", where),
                        "version_code": str(code),
                        "release_status": _text(release, "status", where),
                        "user_fraction": None if fraction is None else _fraction(fraction, where),
                        "repo_commit": None,  # Play names no commit; MIA never guesses one (V-07)
                    }
                )
    return rows


def release_key(row: Row) -> tuple[str, ...]:
    return (row["package_name"], row["track"], row["version_code"].rjust(20, "0"))
