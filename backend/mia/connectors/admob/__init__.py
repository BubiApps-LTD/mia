# SPDX-License-Identifier: AGPL-3.0-only

"""C-12 AdMob: the network and mediation reports (``networkReport``/``mediationReport:generate``) with the
user's own OAuth client → ``raw.admob__network_daily``, ``raw.admob__mediation_daily`` →
``core.ad_revenue_daily``; 30-day restatement; no campaign-level ad revenue (``CAPABILITIES``)."""

from mia.connectors.admob.connector import API_VERSION, RAW_SCHEMAS, AdMobConnector, publisher_of
from mia.connectors.admob.reports import CAPABILITIES, MEDIATION_DAILY, NETWORK_DAILY, REPORTS

__all__ = [
    "API_VERSION",
    "CAPABILITIES",
    "MEDIATION_DAILY",
    "NETWORK_DAILY",
    "RAW_SCHEMAS",
    "REPORTS",
    "AdMobConnector",
    "publisher_of",
]
