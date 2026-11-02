# SPDX-License-Identifier: AGPL-3.0-only

"""C-14 AppsFlyer SKAN aggregated performance report (P6.08, ADR-0030 SP-17): the request and the raw rows.

``GET https://hq1.appsflyer.com/api/skadnetworks/v3/data/app/{app_id}`` (``SKAN_API_VERSION``; SKAN 4,
the SKAN 4 fields are empty for SKAN 3 postbacks) with the V2 token answers CSV. MIA names every parameter
instead of relying on the defaults: ``start_date``/``end_date`` (at most 90 days per call; the stream asks
31), ``date_type`` ``install`` (kept per row as ``date_type``, the core table's ``date_basis``),
``view_type`` ``unified`` and ``modeled_conversion_values`` ``false`` (modeled values would be AppsFlyer's
model, not postbacks). Only iOS apps (``id`` + App Store ID) have SKAN data; Android apps are never asked.

**Columns are read by name.** The reference page lists no CSV columns; they are pinned from the first real
answer in P6.10 (M17). Until then each postback dimension is found under the names AppsFlyer uses for SKAN
fields (``skad_*`` in Data Locker, plain names in reports, ``POSTBACK_DIMENSIONS``); a header without a day
column is schema drift. Every other column whose cells are all numbers is a **measure** as AppsFlyer counted
it, stored one raw row per line and measure (``measure``, ``value``); id columns, money and AppsFlyer's
ratios are never measures and stay in ``extra_columns`` with every other text column (U-01).
"""

import json
from collections.abc import Mapping, Sequence
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any, Final
from urllib.parse import quote, urlencode

import pyarrow as pa

from mia.connectors.appsflyer.reports import (
    HOST,
    SKAN_REPORT,
    SOURCE_TZ,
    Row,
    _count,
    _day,
    _text,
    norm,
    read_csv,
)
from mia.connectors.base import BadResponse

SKAN_API_VERSION: Final = "v3"
"""The SKAN aggregated performance report version (``/api/skadnetworks/v3/``; T-08, deprecations.yaml)."""
DATE_TYPE: Final = "install"
VIEW_TYPE: Final = "unified"
IOS_APP: Final = "id"

POSTBACK_DIMENSIONS: Final[Mapping[str, tuple[str, ...]]] = {
    "source_date": ("date", "install_date", "arrival_date", "postback_date"),
    "media_source": ("media_source", "media_source_pid", "ad_network", "ad_network_name"),
    "campaign": ("campaign", "campaign_name", "campaign_c"),
    "campaign_id": ("campaign_id",),
    "country": ("country", "country_code"),
    "skan_version": ("skad_version", "skan_version", "version"),
    "postback_sequence": (
        "skad_postback_sequence_index", "postback_sequence_index", "postback_sequence", "postback_window",
    ),
    "fine_value": (
        "skad_fine_conversion_value", "fine_conversion_value", "skad_conversion_value", "conversion_value",
    ),
    "coarse_value": ("skad_coarse_conversion_value", "coarse_conversion_value"),
    "source_identifier": ("skad_source_identifier", "source_identifier", "skad_campaign_id"),
    "source_app_id": ("skad_source_app_id", "source_app_id"),
    "did_win": ("skad_did_win", "did_win"),
    "redownload": ("skad_redownload", "redownload"),
    "fidelity_type": ("skad_fidelity_type", "fidelity_type"),
}  # fmt: skip
"""Raw column → the normalized CSV header names it is read from (the first present one wins)."""

_NOT_MEASURE_WORDS: Final = frozenset(
    {"cost", "revenue", "usd", "roi", "arpu", "ecpi", "rate", "ctr", "cvr", "cpi", "ratio", "avg", "average"}
)
"""Header words that make a numeric column money or a ratio, never a measure (kept in extra_columns)."""

_DECIMAL: Final = pa.decimal128(38, 9)
_NANO: Final = Decimal("0.000000001")

_FIELDS: "Final[list[pa.Field[Any]]]" = [
    pa.field("source_date", pa.date32(), nullable=False),
    pa.field("source_tz", pa.string(), nullable=False),
    pa.field("app_id", pa.string(), nullable=False),
    pa.field("report", pa.string(), nullable=False),
    pa.field("date_type", pa.string(), nullable=False),
    pa.field("view_type", pa.string(), nullable=False),
    pa.field("line_number", pa.int64(), nullable=False),
    pa.field("media_source", pa.string()),
    pa.field("campaign", pa.string()),
    pa.field("campaign_id", pa.string()),
    pa.field("country", pa.string()),
    pa.field("skan_version", pa.string()),
    pa.field("postback_sequence", pa.int64()),
    pa.field("fine_value", pa.int64()),
    pa.field("coarse_value", pa.string()),
    pa.field("source_identifier", pa.string()),
    pa.field("source_app_id", pa.string()),
    pa.field("did_win", pa.bool_()),
    pa.field("redownload", pa.bool_()),
    pa.field("fidelity_type", pa.string()),
    pa.field("measure", pa.string(), nullable=False),
    pa.field("value", _DECIMAL, nullable=False),
    pa.field("extra_columns", pa.string()),
]
SKAN_SCHEMA: Final[pa.Schema] = pa.schema(_FIELDS)
"""The raw row of ``skan_daily``: one measure of one line of the SKAN aggregated performance report."""


def is_ios_app(app_id: str) -> bool:
    """SKAN exists only for iOS apps: AppsFlyer app ids ``id`` + App Store ID."""
    return app_id.startswith(IOS_APP) and app_id[len(IOS_APP) :].isdigit()


def skan_url(app_id: str, first: date, last: date) -> str:
    """One SKAN aggregated performance report request of the days ``[first, last]``."""
    path = f"/api/skadnetworks/{SKAN_API_VERSION}/data/app/{quote(app_id, safe='')}"
    params = {
        "start_date": first.isoformat(),
        "end_date": last.isoformat(),
        "date_type": DATE_TYPE,
        "view_type": VIEW_TYPE,
        "modeled_conversion_values": "false",
    }
    return f"https://{HOST}{path}?{urlencode(params)}"


_TRUE: Final = frozenset({"true", "1", "yes", "t", "y"})
_FALSE: Final = frozenset({"false", "0", "no", "f", "n"})


def _flag(value: object, where: str, name: str) -> bool | None:
    text = _text(value)
    if text is None:
        return None
    if text.lower() in _TRUE:
        return True
    if text.lower() in _FALSE:
        return False
    raise BadResponse(f"{where}: {name} {text!r} is not true or false")


def _number(text: str) -> Decimal | None:
    try:
        amount = Decimal(text.replace(",", ""))
    except InvalidOperation:
        return None
    return amount.quantize(_NANO) if amount.is_finite() else None


def _is_measure(name: str, cells: Sequence[str]) -> bool:
    words = set(name.split("_"))
    if name == "id" or name.endswith("_id") or words & _NOT_MEASURE_WORDS:
        return False
    filled = [c for c in cells if _text(c) is not None]
    return bool(filled) and all(_number(c.strip()) is not None for c in filled)


def skan_rows(body: object, app_id: str) -> list[Row]:
    """The raw ``skan_daily`` rows of one SKAN report CSV: one row per line and reported measure."""
    where = f"AppsFlyer {SKAN_REPORT} {app_id}"
    header, lines = read_csv(body, where)
    if not header:
        return []
    names = [norm(h) for h in header]
    found = {
        column: next((names.index(n) for n in aliases if n in names), None)
        for column, aliases in POSTBACK_DIMENSIONS.items()
    }
    if found["source_date"] is None:
        raise BadResponse(f"{where}: no date column (schema drift)")
    dimension_at = {i for i in found.values() if i is not None}
    measures = [
        i
        for i, n in enumerate(names)
        if i not in dimension_at and _is_measure(n, [line[i] for line in lines])
    ]
    pinned = dimension_at | set(measures)
    rows: list[Row] = []
    for number, line in enumerate(lines, start=1):

        def cell(column: str, line: Sequence[str] = line) -> str | None:
            index = found[column]
            return None if index is None else line[index]

        extra = {header[i]: c for i, c in enumerate(line) if i not in pinned and c.strip()}
        base = {
            "source_date": _day(cell("source_date"), where),
            "source_tz": SOURCE_TZ,
            "app_id": app_id,
            "report": SKAN_REPORT,
            "date_type": DATE_TYPE,
            "view_type": VIEW_TYPE,
            "line_number": number,
            "media_source": _text(cell("media_source")),
            "campaign": _text(cell("campaign")),
            "campaign_id": _text(cell("campaign_id")),
            "country": (_text(cell("country")) or "").upper() or None,
            "skan_version": _text(cell("skan_version")),
            "postback_sequence": _count(cell("postback_sequence"), where, "postback sequence"),
            "fine_value": _count(cell("fine_value"), where, "fine conversion value"),
            "coarse_value": (_text(cell("coarse_value")) or "").lower() or None,
            "source_identifier": _text(cell("source_identifier")),
            "source_app_id": _text(cell("source_app_id")),
            "did_win": _flag(cell("did_win"), where, "did win"),
            "redownload": _flag(cell("redownload"), where, "redownload"),
            "fidelity_type": _text(cell("fidelity_type")),
            "extra_columns": json.dumps(extra, sort_keys=True) if extra else None,
        }
        for i in measures:
            text = _text(line[i])
            if text is None:
                continue
            rows.append({**base, "measure": names[i], "value": _number(text)})
    return sorted(rows, key=lambda r: (r["source_date"], r["line_number"], r["measure"]))
