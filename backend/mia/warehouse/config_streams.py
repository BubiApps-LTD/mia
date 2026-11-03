# SPDX-License-Identifier: AGPL-3.0-only

"""Declared configuration snapshot streams that no connector pulls yet (P7.05, owner decision KR4).

``hist.product_prices``, ``hist.offerings``, ``hist.paywall_config`` and ``hist.app_builds`` are SCD2
models over full configuration snapshots. P7.05 declared their streams here so the raw layer stood in an
empty view for each (``mia.warehouse.raw``) and the models built, empty, until a follow-up connector task
added the pull and moved the stream's schema into its connector's ``RAW_SCHEMAS`` (same columns): P7.11
moved ``app_store_connect/price_schedules`` and ``app_store_connect/builds`` to
``mia.connectors.app_store_connect.config``; P7.12 moved ``google_play/base_plan_prices`` (with offer phase
and one-time purchase option columns) and ``google_play/releases`` to ``mia.connectors.google_play.config``;
P7.13 moved ``revenuecat/offerings`` to ``mia.connectors.revenuecat.offerings``; P7.14 moved
``superwall/paywall_configs`` to ``mia.connectors.superwall.paywalls`` and ``adapty/paywall_configs`` to
``mia.connectors.adapty.paywalls``. No stream is left; the mapping stays as the place a future
configuration stream is declared before its pull exists.

Every stream is a full snapshot per account (the replacement unit is the whole account): a configuration
row missing from a newer snapshot has ended.
"""

from typing import Final

import pyarrow as pa

PENDING_RAW_SCHEMAS: Final[dict[str, pa.Schema]] = {}
"""``<source>__<stream>`` → raw schema of every declared configuration stream without a pull yet."""
