# SPDX-License-Identifier: AGPL-3.0-only

"""Superwall paywall configuration snapshot (P7.14, owner decision KR4): ``superwall/paywall_configs`` →
``hist.paywall_config``.

Superwall publishes a REST API V2 next to the Query API (OpenAPI document at
``https://api.superwall.com/openapi.json``, read 2026-11-02) with the same organization API keys:
``GET /v2/campaigns?application_id=`` (scope ``campaigns:read``) lists the campaigns of an application
with their placements (the trigger event names), audiences (targeting rule, rank, variant optimization)
and each audience's variants (treatment or holdout, the paywall it shows and the traffic percentage the
user set); ``GET /v2/paywalls?application_id=`` (scope ``paywalls:read``) lists the paywalls with their
published version and store products. Both page with ``limit`` / ``starting_after`` / ``has_more``.

One row per campaign by placement by audience variant: ``placement_id`` is the placement's event name (what
``core.paywall_events.placement_id`` carries for Superwall), ``experiment_id`` the campaign, ``variant_id``
the variant (a holdout has ``paywall_id`` NULL), the paywall's name, version (``paywall_revision``) and
product identifiers come from the paywall list. A paywall that no live campaign shows keeps one row with
placement, experiment and variant NULL, so its products have a history too. Archived campaigns and
paywalls are not asked (they are not in effect); a paywall a variant names but the list lacks is read by
id. ``config_json`` keeps the rest of the configuration as canonical JSON (sorted keys, so an equal
snapshot gives equal bytes, V-08). The percentage is the user's allocation setting, not a measurement;
nothing is computed (U-01).
"""

import json
from collections.abc import Iterable, Mapping, Sequence
from typing import Any, Final

import pyarrow as pa

from mia.connectors.base import BadResponse
from mia.connectors.superwall.query import HOST

STREAM: Final = "paywall_configs"
REST_API_VERSION: Final = "v2"
"""Superwall REST API V2 (paywalls, campaigns), the ``/v2/`` path segment (T-08, docs/deprecations.yaml)."""
REST_BASE: Final = f"https://{HOST}/{REST_API_VERSION}"
SCOPE_PAYWALLS: Final = "paywalls:read"
SCOPE_CAMPAIGNS: Final = "campaigns:read"
PAGE_LIMIT: Final = 100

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

_PAYWALL_CONFIG: Final = (
    "identifier", "status", "presentation_style", "feature_gating", "headless", "archived", "products",
    "metadata", "published_at", "application_platform", "legacy_editor",
)  # fmt: skip
"""The paywall fields kept in ``config_json`` (URLs, preview images and edit timestamps are left out)."""

Row = dict[str, Any]


def canonical(value: object) -> str:
    """JSON text with sorted keys and no spaces, so equal content gives equal bytes (V-08)."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _object(item: object, kind: str) -> Mapping[str, Any]:
    if not isinstance(item, Mapping):
        raise BadResponse(f"{kind}: an item is not an object")
    if item.get("object", kind) != kind:
        raise BadResponse(f"{kind}: expected {kind} items, got {str(item.get('object'))[:30]!r}")
    return item


def _id(obj: Mapping[str, Any], key: str, where: str, *, required: bool = True) -> str | None:
    value = obj.get(key)
    if value is None or value == "":
        if required:
            raise BadResponse(f"{where}: {key} is missing")
        return None
    if isinstance(value, bool) or not isinstance(value, str | int):
        raise BadResponse(f"{where}: {key} is not text")
    return str(value)


def _list(obj: Mapping[str, Any], key: str, where: str) -> list[Any]:
    value = obj.get(key)
    if value is None:
        return []
    if not isinstance(value, list):
        raise BadResponse(f"{where}: {key} is not a list")
    return value


def list_items(body: Mapping[str, Any], where: str) -> tuple[list[object], bool]:
    """The ``data`` items of one list page and its ``has_more`` flag."""
    data = body.get("data")
    if body.get("object") != "list" or not isinstance(data, list):
        raise BadResponse(f"answer from {HOST}{where} is not a list object")
    has_more = body.get("has_more", False)
    if not isinstance(has_more, bool):
        raise BadResponse(f"answer from {HOST}{where} has a malformed has_more")
    return data, has_more


def _version(value: object) -> str | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise BadResponse("paywall: version is not a number")
    return str(int(value)) if float(value).is_integer() else str(value)


def parse_paywall(item: object) -> Row:
    """A paywall's id, name, version, product identifiers and the configuration kept in ``config_json``."""
    obj = _object(item, "paywall")
    where = "paywall"
    products = _list(obj, "products", where)
    identifiers = []
    for product in products:
        if not isinstance(product, Mapping):
            raise BadResponse(f"{where}: a product is not an object")
        identifiers.append(_id(product, "identifier", "paywall product"))
    name = obj.get("name")
    if name is not None and not isinstance(name, str):
        raise BadResponse(f"{where}: name is not text")
    return {
        "paywall_id": _id(obj, "id", where),
        "paywall_name": name,
        "paywall_revision": _version(obj.get("version")),
        "product_ids_json": canonical(identifiers),
        "paywall": {k: obj[k] for k in _PAYWALL_CONFIG if k in obj},
    }


def _row(
    app: str,
    placement: str | None,
    paywall_id: str | None,
    paywall: Row | None,
    experiment: str | None,
    variant: str | None,
    config: Mapping[str, Any],
) -> Row:
    return {
        "app_id": app,
        "placement_id": placement,
        "paywall_id": paywall_id,
        "paywall_name": paywall["paywall_name"] if paywall else None,
        "paywall_revision": paywall["paywall_revision"] if paywall else None,
        "experiment_id": experiment,
        "variant_id": variant,
        "product_ids_json": paywall["product_ids_json"] if paywall else None,
        "config_json": canonical({**config, "paywall": paywall["paywall"] if paywall else None}),
    }


def variant_paywalls(campaign: object) -> set[str]:
    """The ids of the paywalls a campaign's variants show."""
    found = set()
    for audience in _list(_object(campaign, "campaign"), "audiences", "campaign"):
        for variant in _list(_object(audience, "audience"), "variants", "audience"):
            paywall = _id(_object(variant, "variant"), "paywall", "variant", required=False)
            if paywall is not None:
                found.add(paywall)
    return found


def campaign_rows(app: str, campaign: object, paywalls: Mapping[str, Row]) -> list[Row]:
    """One row per placement by audience variant of one campaign (NULL placement or variant when the
    campaign has none)."""
    obj = _object(campaign, "campaign")
    campaign_id = _id(obj, "id", "campaign")
    head = {k: obj.get(k) for k in ("description", "archived", "is_prioritized")}
    placements: list[tuple[str | None, Mapping[str, Any]]] = []
    for item in _list(obj, "placements", "campaign"):
        p = _object(item, "placement")
        placements.append(
            (
                _id(p, "event_name", "placement"),
                {"id": _id(p, "id", "placement"), "enabled": p.get("enabled"),
                 "delivery_mode": p.get("delivery_mode")},
            )
        )  # fmt: skip
    if not placements:
        placements = [(None, {})]
    arms: list[tuple[str | None, str | None, Mapping[str, Any]]] = []
    for item in _list(obj, "audiences", "campaign"):
        a = _object(item, "audience")
        audience = {
            k: a.get(k)
            for k in ("id", "enabled", "rank", "description", "expression", "expression_cel",
                      "rule_conditions", "variant_optimization", "frequency_limit")
        }  # fmt: skip
        variants = _list(a, "variants", "audience")
        if not variants:
            arms.append((None, None, {"audience": audience}))
        for v in variants:
            variant = _object(v, "variant")
            arms.append(
                (
                    _id(variant, "id", "variant"),
                    _id(variant, "paywall", "variant", required=False),
                    {"audience": audience,
                     "variant": {"type": variant.get("type"), "percentage": variant.get("percentage")}},
                )
            )  # fmt: skip
    if not arms:
        arms = [(None, None, {})]
    return [
        _row(
            app,
            event,
            paywall_id,
            paywalls.get(paywall_id) if paywall_id else None,
            campaign_id,
            variant_id,
            {"campaign": head, "placement": placement or None, **arm},
        )
        for event, placement in placements
        for variant_id, paywall_id, arm in arms
    ]


def unshown_rows(app: str, paywalls: Mapping[str, Row], shown: Iterable[str]) -> list[Row]:
    """One row for every paywall no live campaign shows (placement, experiment and variant NULL)."""
    used = set(shown)
    return [
        _row(app, None, pid, paywall, None, None, {"campaign": None, "placement": None})
        for pid, paywall in paywalls.items()
        if pid not in used
    ]


def config_key(row: Row) -> tuple[str, str, str, str, str]:
    """The sort key of a row, so an equal snapshot gives an equal pull (T-02, V-08)."""
    return (
        str(row["app_id"]),
        row["placement_id"] or "",
        row["experiment_id"] or "",
        row["variant_id"] or "",
        row["paywall_id"] or "",
    )


def sort_rows(rows: Sequence[Row]) -> list[Row]:
    unique: dict[tuple[str, str, str, str, str], Row] = {}
    for row in rows:
        unique.setdefault(config_key(row), row)
    return [unique[k] for k in sorted(unique)]
