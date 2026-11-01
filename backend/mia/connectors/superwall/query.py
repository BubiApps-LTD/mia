# SPDX-License-Identifier: AGPL-3.0-only

"""C-03 Superwall Query API: the read-only ClickHouse SQL MIA sends and the raw rows it keeps.

Superwall answers ``POST https://api.superwall.com/v2/organizations/{org}/query`` with the raw ClickHouse
HTTP answer of the SQL in the body (docs/connectors/superwall.md). MIA only sends the statements built here
from fixed table names, a validated application id and UTC day bounds; nothing user-typed reaches the SQL.

- **Schema check (ADR-0030):** ``DESCRIBE TABLE`` runs before each pull. Each stream pins the columns the
  Superwall guide shows (``ts`` of the revenue and hourly tables is not named by the guide: the check makes
  that assumption visible). A missing pinned column or one whose type left its family stops the stream with
  ``SchemaDrift``; a new column is read too and kept in ``extra_columns`` (or as a dimension of an hourly
  summary).
- **Statements:** the select list comes from the described columns: time columns as UTC text
  (``utc__<name>``), aggregate states finalized by ClickHouse (``fin__<name>``), the rest as they are.
  ``FINAL`` follows the table (deduplicated ``_rep`` revenue table, aggregating hourly table). One UTC day per
  statement keeps a read far under the 20 GB per-query ceiling; pages of ``LIMIT``/``OFFSET`` under a fixed
  order. ``FORMAT JSON`` gives one JSON object, so the recorder can redact personal keys.
- **History start:** the oldest row of a table for one application (``ORDER BY ts LIMIT 1``), because
  Superwall publishes no retention period.
- **Rows:** events keep a deterministic ``event_key`` (a hash of application, user, name, time and
  properties: the guide names no event id column) the models deduplicate on; the hourly summary is kept long,
  one row per hour, dimension set and value column, labelled vendor computed by the catalog (U-01).
"""

import hashlib
import json
import logging
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, Final

import pyarrow as pa

from mia.connectors.base import BadResponse, RequestRejected

log = logging.getLogger(__name__)

HOST: Final = "api.superwall.com"
API_VERSION: Final = "v2"
SOURCE_TZ: Final = "UTC"
EVENTS: Final = "events"
TRANSACTIONS: Final = "transactions"
HOURLY_SUMMARY: Final = "hourly_summary"
HISTORY_START: Final = "history_start"
UTC_PREFIX: Final = "utc__"
FINAL_PREFIX: Final = "fin__"
_SCALE: Final = Decimal("0.000000001")
_COLUMN: Final = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,127}")
APPLICATION_ID: Final = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
ORGANIZATION_ID: Final = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}")

TS: Final = pa.timestamp("us", tz="UTC")
MONEY: Final = pa.decimal128(38, 9)


def query_url(organization_id: str) -> str:
    """The Query API endpoint of one organization (the API version is in the path, T-08)."""
    return f"https://{HOST}/{API_VERSION}/organizations/{organization_id}/query"


class SchemaDrift(RequestRejected):
    """A pinned column is missing or retyped: the stream stops instead of filling NULLs (ADR-0030)."""

    def __init__(self, message: str) -> None:
        super().__init__(message, 200)


# --- column types ------------------------------------------------------------------------------------------

STRING: Final = "string"
INT: Final = "int"
BOOL: Final = "bool"
NUMBER: Final = "number"
TIME: Final = "time"
AGGREGATE: Final = "aggregate"
STRUCTURED: Final = "structured"
OTHER: Final = "other"


def type_family(ch_type: str) -> str:
    """The family of a ClickHouse type, wrappers (``Nullable``, ``LowCardinality``) removed."""
    t = ch_type.strip()
    while True:
        m = re.fullmatch(r"(Nullable|LowCardinality)\((.*)\)", t)
        if m is None:
            break
        t = m.group(2).strip()
    if t.startswith(("AggregateFunction", "SimpleAggregateFunction")):
        return AGGREGATE
    if t.startswith("DateTime"):
        return TIME
    if t == "Bool":
        return BOOL
    if re.fullmatch(r"U?Int\d+", t):
        return INT
    if t.startswith(("Float", "Decimal")):
        return NUMBER
    if t.startswith(("String", "FixedString", "UUID", "Enum")):
        return STRING
    if t.startswith(("Map", "JSON", "Object", "Tuple", "Array")):
        return STRUCTURED
    return OTHER


@dataclass(frozen=True)
class TableSpec:
    """One stream's table: its name, whether it needs ``FINAL`` and the pinned columns' allowed families."""

    stream: str
    table: str
    final: bool
    pinned: Mapping[str, frozenset[str]]
    order: tuple[str, ...]
    """Columns of the paging order after the time column (a fixed order makes ``OFFSET`` stable)."""
    time_column: str = "ts"
    app_column: str = "applicationId"


_APP: Final = frozenset({STRING, INT})
TABLES: Final[Mapping[str, TableSpec]] = {
    EVENTS: TableSpec(
        stream=EVENTS,
        table="sw.events_rep",
        final=False,
        pinned={
            "applicationId": _APP,
            "name": frozenset({STRING}),
            "ts": frozenset({TIME}),
            "appUserId": frozenset({STRING}),
            "isSandbox": frozenset({BOOL, INT}),
            "props": frozenset({STRING, STRUCTURED}),
        },
        order=("name", "appUserId"),
    ),
    TRANSACTIONS: TableSpec(
        stream=TRANSACTIONS,
        table="open_revenue.attributed_events_by_ts_rep",
        final=True,
        pinned={
            "applicationId": _APP,
            "ts": frozenset({TIME}),
            "price": frozenset({NUMBER, INT}),
            "store": frozenset({STRING}),
            "source": frozenset({STRING}),
            "integration": frozenset({STRING}),
            "isSandbox": frozenset({BOOL, INT}),
        },
        order=("store", "source", "integration", "price"),
    ),
    HOURLY_SUMMARY: TableSpec(
        stream=HOURLY_SUMMARY,
        table="sw.events_hr_agg",
        final=True,
        pinned={"applicationId": _APP, "ts": frozenset({TIME})},
        order=(),
    ),
}
"""The tables MIA reads. Not read: ``sw.demand_score_events_rep`` (a vendor score) and
``open_revenue.attributed_events_by_experiment_rep_next`` (named unstable), see ADR-0030."""

Described = tuple[tuple[str, str], ...]
"""``(column, ClickHouse type)`` in table order, as ``DESCRIBE TABLE`` returns them."""


def describe_sql(spec: TableSpec) -> str:
    return f"DESCRIBE TABLE {spec.table} FORMAT JSON"


def parse_describe(body: Mapping[str, Any], spec: TableSpec) -> Described:
    out: list[tuple[str, str]] = []
    for item in _data(body, f"DESCRIBE {spec.table}"):
        name, ch_type = item.get("name"), item.get("type")
        if not isinstance(name, str) or not isinstance(ch_type, str):
            raise BadResponse(f"DESCRIBE {spec.table} answered a column without name and type")
        out.append((name, ch_type))
    return tuple(out)


def check_schema(spec: TableSpec, described: Described) -> tuple[str, ...]:
    """Raise ``SchemaDrift`` for a missing or retyped pinned column; return the new (unpinned) columns."""
    types = dict(described)
    problems = []
    for column, families in spec.pinned.items():
        if column not in types:
            problems.append(f"{column} is missing")
        elif type_family(types[column]) not in families:
            problems.append(f"{column} is {types[column]}, expected {'/'.join(sorted(families))}")
    if problems:
        raise SchemaDrift(
            f"Superwall {spec.table} schema drift: {'; '.join(problems)} (stream {spec.stream})"
        )
    new = tuple(c for c, _ in described if c not in spec.pinned)
    if new:
        log.info("superwall %s has columns MIA does not pin (kept in raw): %s", spec.table, ", ".join(new))
    return new


def app_literal(application_id: str, described: Described, spec: TableSpec) -> str:
    """The application id as a SQL literal of the column's type (validated, never free text)."""
    if not APPLICATION_ID.fullmatch(application_id):
        raise BadResponse(f"{application_id!r} is not a Superwall application id")
    if type_family(dict(described)[spec.app_column]) == INT:
        if not application_id.isdigit():
            raise BadResponse(f"Superwall application ids are numbers; {application_id!r} is not")
        return application_id
    return f"'{application_id}'"


def _select_list(described: Described) -> str:
    parts = []
    for column, ch_type in described:
        if not _COLUMN.fullmatch(column):
            log.info("superwall column %r is not a plain identifier and is not read", column)
            continue
        family = type_family(ch_type)
        if family == TIME:
            parts.append(f"toString(toDateTime64(`{column}`, 6), 'UTC') AS `{UTC_PREFIX}{column}`")
        elif family == AGGREGATE and "SimpleAggregateFunction" not in ch_type:
            parts.append(f"finalizeAggregation(`{column}`) AS `{FINAL_PREFIX}{column}`")
        else:
            parts.append(f"`{column}`")
    return ", ".join(parts)


def _bound(day: date) -> str:
    return f"toDateTime('{day.isoformat()} 00:00:00', 'UTC')"


def select_sql(
    spec: TableSpec, described: Described, app: str, first: date, last: date, limit: int, offset: int
) -> str:
    """One page of the rows of ``[first, last]`` (UTC days) of one application."""
    final = " FINAL" if spec.final else ""
    order = ", ".join(f"`{c}`" for c in (spec.time_column, *spec.order))
    tc = spec.time_column
    # fixed table names, a validated id and date bounds; no free text reaches the SQL
    return (
        f"SELECT {_select_list(described)} FROM {spec.table}{final} "  # noqa: S608
        f"WHERE `{spec.app_column}` = {app_literal(app, described, spec)} "
        f"AND `{tc}` >= {_bound(first)} AND `{tc}` < {_bound(last + timedelta(1))} "
        f"ORDER BY {order} LIMIT {int(limit)} OFFSET {int(offset)} FORMAT JSON"
    )


def earliest_sql(spec: TableSpec, described: Described, app: str) -> str:
    """The oldest row's time of one application (no aggregate: one ordered row)."""
    final = " FINAL" if spec.final else ""
    tc = spec.time_column
    # fixed table names and a validated id; no free text reaches the SQL
    return (
        f"SELECT toString(toDateTime64(`{tc}`, 6), 'UTC') AS earliest FROM {spec.table}{final} "  # noqa: S608
        f"WHERE `{spec.app_column}` = {app_literal(app, described, spec)} ORDER BY `{tc}` LIMIT 1 FORMAT JSON"
    )


# --- answers -----------------------------------------------------------------------------------------------


def decode(body: object) -> Mapping[str, Any]:
    """The JSON object of a ``FORMAT JSON`` answer (numbers exact)."""
    if isinstance(body, Mapping):
        return body
    try:
        decoded = json.loads(body, parse_float=Decimal)  # type: ignore[arg-type]
    except (TypeError, UnicodeDecodeError, ValueError) as exc:
        raise BadResponse(f"answer from {HOST} is not JSON (FORMAT JSON expected)") from exc
    if not isinstance(decoded, Mapping):
        raise BadResponse(f"answer from {HOST} is not a JSON object")
    return decoded


def _data(body: Mapping[str, Any], where: str) -> list[Mapping[str, Any]]:
    data = body.get("data")
    if not isinstance(data, list) or not all(isinstance(r, Mapping) for r in data):
        raise BadResponse(f"{where}: the answer has no data rows")
    return data


def rows_of(body: Mapping[str, Any], where: str) -> list[dict[str, Any]]:
    """The rows of an answer with the column names restored (``utc__``/``fin__`` aliases removed)."""
    out = []
    for item in _data(body, where):
        row: dict[str, Any] = {}
        for key, value in item.items():
            if key.startswith(UTC_PREFIX):
                row[key.removeprefix(UTC_PREFIX)] = _time(value, f"{where}: {key}")
            elif key.startswith(FINAL_PREFIX):
                row[key.removeprefix(FINAL_PREFIX)] = value
            else:
                row[key] = value
        out.append(row)
    return out


def earliest_of(body: Mapping[str, Any], where: str) -> datetime | None:
    data = _data(body, where)
    return _time(data[0].get("earliest"), f"{where}: earliest") if data else None


# --- values ------------------------------------------------------------------------------------------------


def _time(value: object, where: str) -> datetime | None:
    if value is None or str(value).strip() == "":
        return None
    text = str(value).strip().replace(" ", "T", 1).replace("Z", "+00:00")
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        raise BadResponse(f"{where} is not a timestamp") from None
    return moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment.astimezone(UTC)


def _text(value: object) -> str | None:
    if value is None:
        return None
    if isinstance(value, Mapping | list):
        return json.dumps(value, sort_keys=True, default=str)
    return str(value)


def _bool(value: object, where: str) -> bool | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in ("1", "true"):
        return True
    if text in ("0", "false"):
        return False
    raise BadResponse(f"{where} is not a boolean")


def _number(value: object) -> Decimal | None:
    """An exact number, or None for a value that is not one (kept as text by the caller)."""
    if value is None or isinstance(value, bool):
        return None
    try:
        exact = Decimal(str(value))
    except InvalidOperation:
        return None
    if not exact.is_finite() or exact.adjusted() >= 29:
        return None
    return exact.quantize(_SCALE)


def _digest(*parts: str | None) -> str:
    joined = "\x1f".join("" if p is None else p for p in parts)
    return "h:" + hashlib.sha256(joined.encode()).hexdigest()[:32]


def _extra(row: Mapping[str, Any], known: Sequence[str]) -> str | None:
    extra = {k: (v.isoformat() if isinstance(v, datetime) else v) for k, v in row.items() if k not in known}
    return json.dumps(extra, sort_keys=True, default=str) if extra else None


def _required_time(row: Mapping[str, Any], where: str) -> datetime:
    moment = row.get("ts")
    if not isinstance(moment, datetime):
        raise BadResponse(f"{where}: a row has no ts")
    return moment


def _stamp(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


# --- raw rows ----------------------------------------------------------------------------------------------

Row = dict[str, Any]

_EVENTS_FIELDS: list["pa.Field[Any]"] = [
    pa.field("source_date", pa.date32(), nullable=False),
    pa.field("source_tz", pa.string(), nullable=False),
    pa.field("event_key", pa.string(), nullable=False),
    pa.field("application_id", pa.string(), nullable=False),
    pa.field("name", pa.string(), nullable=False),
    pa.field("ts", TS, nullable=False),
    pa.field("app_user_id", pa.string()),
    pa.field("is_sandbox", pa.bool_()),
    pa.field("props", pa.string()),
    pa.field("extra_columns", pa.string()),
]
EVENTS_SCHEMA: Final = pa.schema(_EVENTS_FIELDS)
"""The raw ``events`` pull of ``sw.events_rep`` (the lake adds the provenance columns, V-02)."""

_TRANSACTIONS_FIELDS: list["pa.Field[Any]"] = [
    pa.field("source_date", pa.date32(), nullable=False),
    pa.field("source_tz", pa.string(), nullable=False),
    pa.field("row_key", pa.string(), nullable=False),
    pa.field("application_id", pa.string(), nullable=False),
    pa.field("ts", TS, nullable=False),
    pa.field("price", MONEY),
    pa.field("store", pa.string()),
    pa.field("revenue_source", pa.string()),
    pa.field("integration", pa.string()),
    pa.field("is_sandbox", pa.bool_()),
    pa.field("extra_columns", pa.string()),
]
TRANSACTIONS_SCHEMA: Final = pa.schema(_TRANSACTIONS_FIELDS)
"""The raw ``transactions`` pull of ``open_revenue.attributed_events_by_ts_rep FINAL``."""

_HOURLY_FIELDS: list["pa.Field[Any]"] = [
    pa.field("source_date", pa.date32(), nullable=False),
    pa.field("source_tz", pa.string(), nullable=False),
    pa.field("application_id", pa.string(), nullable=False),
    pa.field("hour_at", TS, nullable=False),
    pa.field("dimensions", pa.string(), nullable=False),
    pa.field("measure_index", pa.int32(), nullable=False),
    pa.field("measure_name", pa.string(), nullable=False),
    pa.field("value_text", pa.string()),
    pa.field("value", MONEY),
]
HOURLY_SCHEMA: Final = pa.schema(_HOURLY_FIELDS)
"""The raw ``hourly_summary`` pull of ``sw.events_hr_agg FINAL``: one row per hour, dimension set and value
column."""

_HISTORY_FIELDS: list["pa.Field[Any]"] = [
    pa.field("table_stream", pa.string(), nullable=False),
    pa.field("table_name", pa.string(), nullable=False),
    pa.field("earliest_at", TS),
    pa.field("caveat", pa.string(), nullable=False),
]
HISTORY_SCHEMA: Final = pa.schema(_HISTORY_FIELDS)
"""The raw ``history_start`` pull: the oldest row each table serves for one application."""

SCHEMAS: Final[Mapping[str, pa.Schema]] = {
    EVENTS: EVENTS_SCHEMA,
    TRANSACTIONS: TRANSACTIONS_SCHEMA,
    HOURLY_SUMMARY: HOURLY_SCHEMA,
    HISTORY_START: HISTORY_SCHEMA,
}


def event_row(row: Mapping[str, Any], app: str) -> Row:
    where = "sw.events_rep"
    ts = _required_time(row, where)
    name = row.get("name")
    if not isinstance(name, str) or not name:
        raise BadResponse(f"{where}: a row has no name")
    user, props = _text(row.get("appUserId")), _text(row.get("props"))
    return {
        "source_date": ts.date(),
        "source_tz": SOURCE_TZ,
        "event_key": _digest(app, user, name, _stamp(ts), props),
        "application_id": app,
        "name": name,
        "ts": ts,
        "app_user_id": user,
        "is_sandbox": _bool(row.get("isSandbox"), f"{where}: isSandbox"),
        "props": props,
        "extra_columns": _extra(row, tuple(TABLES[EVENTS].pinned)),
    }


def transaction_row(row: Mapping[str, Any], app: str) -> Row:
    where = "open_revenue.attributed_events_by_ts_rep"
    ts = _required_time(row, where)
    every = json.dumps(
        {k: (v.isoformat() if isinstance(v, datetime) else v) for k, v in row.items()},
        sort_keys=True,
        default=str,
    )
    return {
        "source_date": ts.date(),
        "source_tz": SOURCE_TZ,
        "row_key": _digest(app, every),
        "application_id": app,
        "ts": ts,
        "price": _number(row.get("price")),
        "store": _text(row.get("store")),
        "revenue_source": _text(row.get("source")),
        "integration": _text(row.get("integration")),
        "is_sandbox": _bool(row.get("isSandbox"), f"{where}: isSandbox"),
        "extra_columns": _extra(row, tuple(TABLES[TRANSACTIONS].pinned)),
    }


def hourly_rows(row: Mapping[str, Any], app: str, described: Described) -> list[Row]:
    """The long rows of one hourly summary row: aggregate and numeric columns are values, the rest
    (except application and hour) are its dimensions."""
    spec = TABLES[HOURLY_SUMMARY]
    hour = _required_time(row, spec.table)
    values = [
        c
        for c, t in described
        if c not in spec.pinned and type_family(t) in (AGGREGATE, NUMBER, INT) and c in row
    ]
    dimensions = {
        c: (v.isoformat() if isinstance(v, datetime) else v)
        for c, v in row.items()
        if c not in spec.pinned and c not in values
    }
    dims = json.dumps(dimensions, sort_keys=True, default=str)
    return [
        {
            "source_date": hour.date(),
            "source_tz": SOURCE_TZ,
            "application_id": app,
            "hour_at": hour,
            "dimensions": dims,
            "measure_index": i,
            "measure_name": column,
            "value_text": _text(row[column]),
            "value": _number(row[column]),
        }
        for i, column in enumerate(values)
    ]


def history_row(spec: TableSpec, earliest: datetime | None) -> Row:
    found = (
        earliest.isoformat() if earliest is not None else "none (the table holds no row of the application)"
    )
    return {
        "table_stream": spec.stream,
        "table_name": spec.table,
        "earliest_at": earliest,
        "caveat": (
            f"Superwall publishes no retention period; the earliest available row of {spec.table} is {found}."
        ),
    }


def to_batch(rows: Sequence[Row], schema: pa.Schema) -> pa.RecordBatch:
    return pa.RecordBatch.from_pylist(list(rows), schema=schema)
