# SPDX-License-Identifier: AGPL-3.0-only

"""App Store Connect product page metadata snapshots (P4.23, SP-16): custom product pages and Product Page
Optimization experiments.

Apple serves no Product Page Optimization results (impressions or conversion per treatment) in any API or
report (SP-16, P4.15), but it lists the pages and the experiments. MIA keeps a daily full snapshot of both so
an agent can see which page test ran when, next to ``core.store_installs_daily``; nothing is computed (U-01).

- **Custom product pages** (``custom_product_pages``): ``GET /v1/apps/{id}/appCustomProductPages``: one row
  per page with Apple's name, URL and ``visible`` flag.
- **Experiments** (``product_page_experiments``): ``GET /v1/apps/{id}/appStoreVersionExperimentsV2`` with
  ``include=appStoreVersionExperimentTreatments``: one row per experiment treatment with the experiment's
  name, platform, state, traffic proportion (the percentage of traffic the experiment shows its treatments
  to, as the developer set it) and start and end time, and the treatment's name and promotion time. An
  experiment without treatments yet keeps one row with the treatment columns ``NULL``.

Names are free text the account owner typed (untrusted data, S-08).
"""

from collections.abc import Mapping
from typing import Any, Final

import pyarrow as pa

from mia.connectors.app_store_connect.config import included, instant, related_many, resource
from mia.connectors.base import BadResponse

CUSTOM_PRODUCT_PAGES_STREAM: Final = "custom_product_pages"
PRODUCT_PAGE_EXPERIMENTS_STREAM: Final = "product_page_experiments"
PAGE_TYPE: Final = "appCustomProductPages"
EXPERIMENT_TYPE: Final = "appStoreVersionExperiments"
"""The JSON:API type of an ``appStoreVersionExperimentsV2`` resource."""
TREATMENT_TYPE: Final = "appStoreVersionExperimentTreatments"
TREATMENT_LIMIT: Final = 50
"""Apple's maximum of included treatments per experiment (an experiment has at most three)."""

_TS: Final = pa.timestamp("us", tz="UTC")


def _schema(*columns: tuple[str, pa.DataType]) -> pa.Schema:
    return pa.schema([pa.field(name, kind) for name, kind in columns])


CUSTOM_PRODUCT_PAGES_SCHEMA: Final = _schema(
    ("app_id", pa.string()),
    ("page_id", pa.string()),
    ("name", pa.string()),
    ("url", pa.string()),
    ("visible", pa.bool_()),
)
"""The raw ``custom_product_pages`` snapshot: one row per custom product page of an app."""

PRODUCT_PAGE_EXPERIMENTS_SCHEMA: Final = _schema(
    ("app_id", pa.string()),
    ("experiment_id", pa.string()),
    ("experiment_name", pa.string()),
    ("platform", pa.string()),
    ("state", pa.string()),
    ("traffic_proportion", pa.int32()),
    ("started_at", _TS),
    ("ended_at", _TS),
    ("treatment_id", pa.string()),
    ("treatment_name", pa.string()),
    ("promoted_at", _TS),
)
"""The raw ``product_page_experiments`` snapshot: one row per experiment treatment."""

Row = dict[str, Any]


def _text(attrs: Mapping[str, Any], key: str, where: str) -> str | None:
    value = attrs.get(key)
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise BadResponse(f"{where}: {key} is not text")
    return value


def page_rows(page: Mapping[str, Any], app_id: str) -> list[Row]:
    """The custom product pages of one page of ``appCustomProductPages``."""
    where = f"custom product pages of app {app_id}"
    rows = []
    for item in page["data"]:
        page_id, attrs = resource(item, PAGE_TYPE, where)
        visible = attrs.get("visible")
        if visible is not None and not isinstance(visible, bool):
            raise BadResponse(f"{where}: visible is not a boolean")
        rows.append(
            {
                "app_id": app_id,
                "page_id": page_id,
                "name": _text(attrs, "name", where),
                "url": _text(attrs, "url", where),
                "visible": visible,
            }
        )
    return rows


def page_key(row: Row) -> tuple[str, ...]:
    """The snapshot's deterministic row order (T-04)."""
    return (row["app_id"], row["page_id"])


def _proportion(attrs: Mapping[str, Any], where: str) -> int | None:
    value = attrs.get("trafficProportion")
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 100:
        raise BadResponse(f"{where}: trafficProportion is not a percentage")
    return value


def experiment_rows(page: Mapping[str, Any], app_id: str) -> list[Row]:
    """One row per treatment of every experiment of one page (treatments from ``included``)."""
    where = f"product page experiments of app {app_id}"
    known = included(page)
    rows = []
    for item in page["data"]:
        experiment_id, attrs = resource(item, EXPERIMENT_TYPE, where)
        base = {
            "app_id": app_id,
            "experiment_id": experiment_id,
            "experiment_name": _text(attrs, "name", where),
            "platform": _text(attrs, "platform", where),
            "state": _text(attrs, "state", where),
            "traffic_proportion": _proportion(attrs, where),
            "started_at": instant(attrs, "startDate", where),
            "ended_at": instant(attrs, "endDate", where),
        }
        links = [ref for ref in related_many(item, TREATMENT_TYPE, where) if ref[0] == TREATMENT_TYPE]
        if len(links) >= TREATMENT_LIMIT:
            raise BadResponse(
                f"{where}: experiment {experiment_id} lists more treatments than one page holds"
            )
        if not links:
            rows.append({**base, "treatment_id": None, "treatment_name": None, "promoted_at": None})
        for ref in links:
            treatment = known.get(ref)
            if treatment is None:
                raise BadResponse(
                    f"{where}: experiment {experiment_id} lacks its included treatment {ref[1]}"
                )
            rows.append(
                {
                    **base,
                    "treatment_id": ref[1],
                    "treatment_name": _text(treatment, "name", where),
                    "promoted_at": instant(treatment, "promotedDate", where),
                }
            )
    return rows


def experiment_key(row: Row) -> tuple[str, ...]:
    """The snapshot's deterministic row order (T-04)."""
    return (row["app_id"], row["experiment_id"], row["treatment_id"] or "")
