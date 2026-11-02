# SPDX-License-Identifier: AGPL-3.0-only

"""Declared configuration snapshot streams that no connector pulls yet (P7.05, owner decision KR4).

``hist.product_prices``, ``hist.offerings``, ``hist.paywall_config`` and ``hist.app_builds`` are SCD2
models over full configuration snapshots. MIA pulls none of these snapshots today: each needs a new pull and
an extra credential permission (App Store Connect App Manager role, Play monetization read, RevenueCat
project configuration read; Superwall may have no public paywall configuration API). The streams are
declared here so the raw layer stands in an empty view for each (``mia.warehouse.raw``) and the models build,
empty, until the follow-up connector task adds the pull (TODO P7.11 to P7.14). The task that adds a pull moves
the stream's schema into its connector's ``RAW_SCHEMAS`` (same columns) and removes it from here.

Every stream is a full snapshot per account (the replacement unit is the whole account): a configuration
row missing from a newer snapshot has ended.
"""

from typing import Final

import pyarrow as pa

_TS: Final = pa.timestamp("us", tz="UTC")
_DECIMAL: Final = pa.decimal128(38, 9)


def _schema(*columns: tuple[str, pa.DataType]) -> pa.Schema:
    return pa.schema([pa.field(name, kind) for name, kind in columns])


ASC_PRICE_SCHEDULES: Final = _schema(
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
)
"""App Store Connect price schedules of in-app purchases and subscriptions, one row per price entry."""

PLAY_BASE_PLAN_PRICES: Final = _schema(
    ("package_name", pa.string()),
    ("product_id", pa.string()),
    ("base_plan_id", pa.string()),
    ("offer_id", pa.string()),
    ("region_code", pa.string()),
    ("price", _DECIMAL),
    ("currency", pa.string()),
    ("state", pa.string()),
)
"""Google Play subscription base plan (and offer) regional prices and one-time product prices."""

REVENUECAT_OFFERINGS: Final = _schema(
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
)
"""RevenueCat offerings with their packages, products and targeting, one row per offering package product."""

PAYWALL_CONFIGS: Final = _schema(
    ("app_id", pa.string()),
    ("placement_id", pa.string()),
    ("paywall_id", pa.string()),
    ("paywall_name", pa.string()),
    ("paywall_revision", pa.string()),
    ("experiment_id", pa.string()),
    ("variant_id", pa.string()),
    ("product_ids_json", pa.string()),
    ("config_json", pa.string()),
)
"""Superwall or Adapty paywall and placement configuration, one row per placement, paywall and variant."""

ASC_BUILDS: Final = _schema(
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
"""App Store Connect builds and their app store versions, one row per build."""

PLAY_RELEASES: Final = _schema(
    ("package_name", pa.string()),
    ("track", pa.string()),
    ("version_name", pa.string()),
    ("version_code", pa.string()),
    ("release_status", pa.string()),
    ("user_fraction", _DECIMAL),
    ("repo_commit", pa.string()),
)
"""Google Play track releases with their version codes, one row per track release and version code."""

PENDING_RAW_SCHEMAS: Final[dict[str, pa.Schema]] = {
    "app_store_connect__price_schedules": ASC_PRICE_SCHEDULES,
    "app_store_connect__builds": ASC_BUILDS,
    "google_play__base_plan_prices": PLAY_BASE_PLAN_PRICES,
    "google_play__releases": PLAY_RELEASES,
    "revenuecat__offerings": REVENUECAT_OFFERINGS,
    "superwall__paywall_configs": PAYWALL_CONFIGS,
    "adapty__paywall_configs": PAYWALL_CONFIGS,
}
"""``<source>__<stream>`` → raw schema of every declared configuration stream without a pull yet."""
