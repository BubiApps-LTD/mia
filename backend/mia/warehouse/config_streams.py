# SPDX-License-Identifier: AGPL-3.0-only

"""Declared configuration snapshot streams that no connector pulls yet (P7.05, owner decision KR4).

``hist.product_prices``, ``hist.offerings``, ``hist.paywall_config`` and ``hist.app_builds`` are SCD2
models over full configuration snapshots. The snapshots left here have no pull yet: each needs a new pull and
an extra credential permission (RevenueCat project configuration read; Superwall may have no public paywall
configuration API). The streams are
declared here so the raw layer stands in an empty view for each (``mia.warehouse.raw``) and the models build,
empty, until the follow-up connector task adds the pull (TODO P7.11 to P7.14). The task that adds a pull moves
the stream's schema into its connector's ``RAW_SCHEMAS`` (same columns) and removes it from here: P7.11 moved
``app_store_connect/price_schedules`` and ``app_store_connect/builds`` to
``mia.connectors.app_store_connect.config``; P7.12 moved ``google_play/base_plan_prices`` (with offer phase
and one-time purchase option columns) and ``google_play/releases`` to ``mia.connectors.google_play.config``.

Every stream is a full snapshot per account (the replacement unit is the whole account): a configuration
row missing from a newer snapshot has ended.
"""

from typing import Final

import pyarrow as pa


def _schema(*columns: tuple[str, pa.DataType]) -> pa.Schema:
    return pa.schema([pa.field(name, kind) for name, kind in columns])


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

PENDING_RAW_SCHEMAS: Final[dict[str, pa.Schema]] = {
    "revenuecat__offerings": REVENUECAT_OFFERINGS,
    "superwall__paywall_configs": PAYWALL_CONFIGS,
    "adapty__paywall_configs": PAYWALL_CONFIGS,
}
"""``<source>__<stream>`` → raw schema of every declared configuration stream without a pull yet."""
