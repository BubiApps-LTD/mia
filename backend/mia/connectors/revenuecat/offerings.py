# SPDX-License-Identifier: AGPL-3.0-only

"""RevenueCat offerings snapshot (P7.13, owner decision KR4): ``revenuecat/offerings`` → ``hist.offerings``.

Per project the connector lists the offerings (``GET /v2/projects/{id}/offerings``), each offering's
packages (``.../offerings/{offering_id}/packages``) and each package's products
(``.../packages/{package_id}/products``) with the project configuration read permissions of the v2 key.
One row per offering, package and product, as RevenueCat returns them: an offering without packages keeps
one row with ``package_id`` NULL, a package without products one row with ``product_id`` NULL, so nothing
is dropped. ``metadata_json`` and ``targeting_json`` are RevenueCat's JSON as returned (keys sorted, so
equal content gives equal bytes, V-08); RevenueCat's API v2 documents no targeting rules on an offering, so
``targeting_json`` is the offering's ``targeting`` object when the answer carries one and NULL otherwise.
Nothing is computed (U-01).
"""

import json
from collections.abc import Mapping
from typing import Any, Final

import pyarrow as pa

from mia.connectors.base import BadResponse

STREAM: Final = "offerings"
PERMISSION_OFFERINGS: Final = "project_configuration:offerings:read"
PERMISSION_PACKAGES: Final = "project_configuration:packages:read"

_COLUMNS: Final[list[tuple[str, pa.DataType]]] = [
    ("offering_id", pa.string()),
    ("offering_lookup_key", pa.string()),
    ("offering_display_name", pa.string()),
    ("is_current", pa.bool_()),
    ("package_id", pa.string()),
    ("package_lookup_key", pa.string()),
    ("package_position", pa.int64()),
    ("product_id", pa.string()),
    ("metadata_json", pa.string()),
    ("targeting_json", pa.string()),
]
OFFERINGS_SCHEMA: Final = pa.schema(_COLUMNS)
"""One row per offering, package and product (the columns P7.05 declared in ``config_streams``)."""

Row = dict[str, Any]


def _object(item: object, kind: str) -> Mapping[str, Any]:
    if not isinstance(item, Mapping):
        raise BadResponse(f"{kind}: an item is not an object")
    if item.get("object", kind) != kind:
        raise BadResponse(f"{kind}: expected {kind} items, got {str(item.get('object'))[:30]!r}")
    return item


def _text(obj: Mapping[str, Any], key: str, where: str, *, required: bool = False) -> str | None:
    value = obj.get(key)
    if value is None or value == "":
        if required:
            raise BadResponse(f"{where}: {key} is missing")
        return None
    if isinstance(value, bool) or not isinstance(value, str | int):
        raise BadResponse(f"{where}: {key} is not text")
    return str(value)


def _json(obj: Mapping[str, Any], key: str, where: str) -> str | None:
    """A JSON object of the answer as canonical text (sorted keys), or None when absent."""
    value = obj.get(key)
    if value is None:
        return None
    if not isinstance(value, Mapping):
        raise BadResponse(f"{where}: {key} is not an object")
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def parse_offering(item: object) -> Row:
    """The offering columns of a row (no package, no product yet)."""
    obj = _object(item, "offering")
    where = "offering"
    is_current = obj.get("is_current")
    if is_current is not None and not isinstance(is_current, bool):
        raise BadResponse(f"{where}: is_current is not a boolean")
    return {
        "offering_id": _text(obj, "id", where, required=True),
        "offering_lookup_key": _text(obj, "lookup_key", where),
        "offering_display_name": _text(obj, "display_name", where),
        "is_current": is_current,
        "package_id": None,
        "package_lookup_key": None,
        "package_position": None,
        "product_id": None,
        "metadata_json": _json(obj, "metadata", where),
        "targeting_json": _json(obj, "targeting", where),
    }


def parse_package(item: object) -> Row:
    """The package columns of a row."""
    obj = _object(item, "package")
    where = "package"
    position = obj.get("position")
    if position is not None and (isinstance(position, bool) or not isinstance(position, int)):
        raise BadResponse(f"{where}: position is not an integer")
    return {
        "package_id": _text(obj, "id", where, required=True),
        "package_lookup_key": _text(obj, "lookup_key", where),
        "package_position": position,
    }


def attached_product_id(item: object) -> str:
    """The product id of one item of a package's product list: ``{"product": {...}, ...}`` or a product."""
    if not isinstance(item, Mapping):
        raise BadResponse("package product: an item is not an object")
    product = item.get("product", item)
    obj = _object(product, "product")
    return str(_text(obj, "id", "package product", required=True))


def offering_key(row: Row) -> tuple[str, str, str]:
    """The sort key of a row, so an equal snapshot gives an equal pull (T-02, V-08)."""
    return (str(row["offering_id"]), row["package_id"] or "", row["product_id"] or "")
