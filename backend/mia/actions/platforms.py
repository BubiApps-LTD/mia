# SPDX-License-Identifier: AGPL-3.0-only

"""The write specs MIA ships: one per (platform, action type) of the action catalog
(docs/writes/action-catalog.md).

The connectors define their specs next to their write code (``mia.connectors.<source>.writes``); this module
only collects them, so ``mia.actions.spec`` stays free of connector imports. An action type of a platform
without a spec here is refused as not supported yet; since P9.09 every platform of the catalog has its specs.
"""

from typing import Final

from mia.actions.spec import WriteSpec
from mia.connectors.apple_ads.writes import SPECS as APPLE_ADS
from mia.connectors.google_ads.writes import SPECS as GOOGLE_ADS
from mia.connectors.meta_ads.writes import SPECS as META_ADS
from mia.connectors.tiktok_ads.writes import SPECS as TIKTOK_ADS

WRITE_SPECS: Final[dict[tuple[str, str], WriteSpec]] = {**GOOGLE_ADS, **META_ADS, **APPLE_ADS, **TIKTOK_ADS}
"""(source, action type) -> spec; the default of ``ProposalService`` and ``ApprovalService``."""
