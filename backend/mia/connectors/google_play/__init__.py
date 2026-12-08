# SPDX-License-Identifier: AGPL-3.0-only

"""C-05 Google Play: the report bucket, vitals, voided purchases and reviews → ``raw.google_play__*`` →
``core.store_installs_daily``, ``core.play_stats_daily``, ``core.store_ratings_daily``,
``core.store_reviews``, ``core.store_vitals_daily``; base plan prices and track releases →
``hist.product_prices``, ``hist.app_builds`` (P7.12)."""

from mia.connectors.google_play.bucket import BUCKET_FAMILIES, REVIEW_FILES, STATS_INSTALLS
from mia.connectors.google_play.connector import (
    API_VERSION,
    RAW_SCHEMAS,
    BucketResult,
    GooglePlayConnector,
)

__all__ = [
    "API_VERSION",
    "BUCKET_FAMILIES",
    "RAW_SCHEMAS",
    "REVIEW_FILES",
    "STATS_INSTALLS",
    "BucketResult",
    "GooglePlayConnector",
]
