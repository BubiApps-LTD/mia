# SPDX-License-Identifier: AGPL-3.0-only

"""Adapty paywall configuration snapshot (P7.14, owner decision KR4): ``adapty/paywall_configs`` →
``hist.paywall_config``.

Adapty's server-side API (``https://api.adapty.io/api/v2/server-side-api/``, OpenAPI document
``https://adapty.io/docs/api-specs/adapty-api.yaml``, read 2026-11-02) lists an app's paywalls
(``GET .../paywalls/`` with ``page[number]`` and ``page[size]`` ≤ 100, ``meta.pagination.pages``) and returns
one paywall with its remote configs (``GET .../paywalls/{paywall_id}/``), authorized like the Analytics
Export API with the app's secret key (``Authorization: Api-Key``).

**Placements and A/B tests are not available.** The public server-side API has no placement or A/B test
endpoint; Adapty's CLI lists them through an undocumented, login-authenticated API that MIA does not
call. So an Adapty row is one paywall with ``placement_id``, ``experiment_id`` and ``variant_id`` NULL;
which placement and A/B test showed a paywall comes from the export's paywall visits
(``core.paywall_events``: placement, paywall name and revision, A/B test name).

One row per paywall that is not deleted (``is_deleted``; a deleted paywall leaves the snapshot, which ends
its version): ``paywall_name`` the title, ``product_ids_json`` Adapty's product ids (not store ids; the
products with their offers are in ``config_json``), ``paywall_revision`` NULL (the API reports none),
``config_json`` the state, builder flags, web purchase URL, products and remote configs as canonical JSON
(sorted keys, so an equal snapshot gives equal bytes, V-08). Nothing is computed (U-01).
"""

import json
from collections.abc import Mapping, Sequence
from typing import Any, Final

import pyarrow as pa

from mia.connectors.base import BadResponse

STREAM: Final = "paywall_configs"
SERVER_API_VERSION: Final = "v2"
"""Adapty server-side API version, the ``/api/v2/`` path segment (T-08, docs/deprecations.yaml)."""
SERVER_HOST: Final = "api.adapty.io"
PAYWALLS_URL: Final = f"https://{SERVER_HOST}/api/{SERVER_API_VERSION}/server-side-api/paywalls/"
PAGE_SIZE: Final = 100
PERMISSION_SERVER: Final = "secret API key: server-side API (paywalls)"

_COLUMNS: Final[list[tuple[str, pa.DataType]]] = [
    ("app_id", pa.string()),
    ("placement_id", pa.string()),
    ("paywall_id", pa.string()),
    ("paywall_name", pa.string()),
    ("paywall_revision", pa.string()),
    ("experiment_id", pa.string()),
    ("variant_id", pa.string()),
    ("product_ids_json", pa.string()),
    ("config_json", pa.string()),
]
PAYWALL_CONFIGS_SCHEMA: Final = pa.schema(_COLUMNS)
"""One row per placement, paywall and variant (the columns P7.05 declared in ``config_streams``)."""

_CONFIG: Final = (
    "state", "use_paywall_builder", "use_paywall_builder_legacy", "web_purchase_url", "products",
    "remote_configs",
)  # fmt: skip
"""The paywall fields kept in ``config_json`` (timestamps and the screenshot are left out)."""

Row = dict[str, Any]


def canonical(value: object) -> str:
    """JSON text with sorted keys and no spaces, so equal content gives equal bytes (V-08)."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def page_of(body: Mapping[str, Any]) -> tuple[list[object], int]:
    """The paywalls of one list page and the number of pages."""
    data = body.get("data")
    if not isinstance(data, list):
        raise BadResponse(f"answer from {SERVER_HOST}: paywall list has no data list")
    pagination = (body.get("meta") or {}).get("pagination") if isinstance(body.get("meta"), Mapping) else None
    pages = pagination.get("pages") if isinstance(pagination, Mapping) else None
    if isinstance(pages, bool) or not isinstance(pages, int) or pages < 0:
        raise BadResponse(f"answer from {SERVER_HOST}: paywall list has no meta.pagination.pages")
    return data, pages


def paywall_id(item: object) -> str:
    if not isinstance(item, Mapping):
        raise BadResponse("paywall: an item is not an object")
    value = item.get("paywall_id")
    if not isinstance(value, str) or not value:
        raise BadResponse("paywall: paywall_id is missing")
    return value


def is_deleted(item: object) -> bool:
    if not isinstance(item, Mapping):
        raise BadResponse("paywall: an item is not an object")
    flag = item.get("is_deleted", False)
    if not isinstance(flag, bool):
        raise BadResponse("paywall: is_deleted is not a boolean")
    return flag


def paywall_row(app: str, item: object) -> Row:
    """The row of one paywall (the detail answer, with its remote configs)."""
    pid = paywall_id(item)
    if not isinstance(item, Mapping):  # checked by paywall_id; narrows the type
        raise BadResponse("paywall: an item is not an object")
    title = item.get("title")
    if title is not None and not isinstance(title, str):
        raise BadResponse("paywall: title is not text")
    products = item.get("products") or []
    if not isinstance(products, list):
        raise BadResponse("paywall: products is not a list")
    ids = []
    for product in products:
        if not isinstance(product, Mapping) or not isinstance(product.get("product_id"), str):
            raise BadResponse("paywall: a product has no product_id")
        ids.append(product["product_id"])
    return {
        "app_id": app,
        "placement_id": None,
        "paywall_id": pid,
        "paywall_name": title,
        "paywall_revision": None,
        "experiment_id": None,
        "variant_id": None,
        "product_ids_json": canonical(ids),
        "config_json": canonical({k: item[k] for k in _CONFIG if k in item}),
    }


def sort_paywalls(rows: Sequence[Row]) -> list[Row]:
    """One row per paywall id, sorted, so an equal snapshot gives an equal pull (T-02, V-08)."""
    unique: dict[str, Row] = {}
    for row in rows:
        unique.setdefault(str(row["paywall_id"]), row)
    return [unique[k] for k in sorted(unique)]
