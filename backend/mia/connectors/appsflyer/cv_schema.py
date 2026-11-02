# SPDX-License-Identifier: AGPL-3.0-only

"""C-14 AppsFlyer SKAN conversion value schema (P6.11): the request and the raw rows of ``cv_schema``.

AppsFlyer documents a CV schema API for advertisers (``CV_SCHEMA_API_VERSION``; the "SKAN CV Schema API for
Advertisers"): ``GET https://hq1.appsflyer.com/api/skan-pull-cs-api/v1/conversion-studio-schema/app/{app_id}``
with the V2 token answers the schema an app has **now** as CSV (AppsFlyer keeps no schema history, so MIA
takes one snapshot a day and ``hist.conversion_value_schemas`` dates versions by the snapshots). Only iOS
apps have one. 403 is the package or the user's role (plan detection), 404 an app without a schema.

**Columns are read by name.** The reference page lists no CSV columns (the answer is a string); until a real
answer pins them (P6.10, M17) the postback window, fine value, coarse value and event are found under the
names in ``SCHEMA_COLUMNS`` and every other column stays in ``extra_columns``. One raw row per CSV line;
nothing is computed (U-01).
"""

import json
from collections.abc import Mapping, Sequence
from typing import Any, Final
from urllib.parse import quote

import pyarrow as pa

from mia.connectors.appsflyer.reports import CV_SCHEMA_STREAM, HOST, Row, _count, _text, norm, read_csv

CV_SCHEMA_API_VERSION: Final = "v1"
"""The advertiser CV schema API version (``/api/skan-pull-cs-api/v1/``; T-08, deprecations.yaml)."""
CV_SCHEMA: Final = CV_SCHEMA_STREAM

SCHEMA_COLUMNS: Final[Mapping[str, tuple[str, ...]]] = {
    "postback_window": (
        "postback_window", "window", "postback", "postback_sequence_index", "measurement_window",
    ),
    "fine_value": ("fine_value", "fine_conversion_value", "conversion_value", "cv", "fine_cv"),
    "coarse_value": ("coarse_value", "coarse_conversion_value", "coarse_cv", "coarse"),
    "event_name": ("event_name", "event", "events", "in_app_event", "event_names"),
}  # fmt: skip
"""Raw column → the normalized CSV header names it is read from (the first present one wins)."""

_FIELDS: "Final[list[pa.Field[Any]]]" = [
    pa.field("app_id", pa.string(), nullable=False),
    pa.field("line_number", pa.int64(), nullable=False),
    pa.field("postback_window", pa.string()),
    pa.field("fine_value", pa.int64()),
    pa.field("coarse_value", pa.string()),
    pa.field("event_name", pa.string()),
    pa.field("extra_columns", pa.string()),
]
CV_SCHEMA_SCHEMA: Final[pa.Schema] = pa.schema(_FIELDS)
"""The raw row of ``cv_schema``: one line of the app's current conversion value schema."""


def cv_schema_url(app_id: str) -> str:
    """The current CV schema of ``app_id`` (an iOS AppsFlyer app ID)."""
    path = (
        f"/api/skan-pull-cs-api/{CV_SCHEMA_API_VERSION}/conversion-studio-schema/app/{quote(app_id, safe='')}"
    )
    return f"https://{HOST}{path}"


def cv_schema_rows(body: object, app_id: str) -> list[Row]:
    """The raw ``cv_schema`` rows of one CSV answer (an empty answer is an empty snapshot)."""
    where = f"AppsFlyer CV schema {app_id}"
    if body is None or body in (b"", ""):
        return []
    header, lines = read_csv(body, where)
    names = [norm(h) for h in header]
    found = {
        column: next((names.index(n) for n in aliases if n in names), None)
        for column, aliases in SCHEMA_COLUMNS.items()
    }
    pinned = {i for i in found.values() if i is not None}
    rows: list[Row] = []
    for number, line in enumerate(lines, start=1):

        def cell(column: str, line: Sequence[str] = line) -> str | None:
            index = found[column]
            return None if index is None else _text(line[index])

        extra = {header[i]: c for i, c in enumerate(line) if i not in pinned and c.strip()}
        rows.append(
            {
                "app_id": app_id,
                "line_number": number,
                "postback_window": cell("postback_window"),
                "fine_value": _count(cell("fine_value"), where, "fine value"),
                "coarse_value": (cell("coarse_value") or "").lower() or None,
                "event_name": cell("event_name"),
                "extra_columns": json.dumps(extra, sort_keys=True) if extra else None,
            }
        )
    return rows
