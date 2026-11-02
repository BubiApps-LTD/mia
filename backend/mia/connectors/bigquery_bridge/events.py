# SPDX-License-Identifier: AGPL-3.0-only

"""The GA4 BigQuery export schema in the raw layer (docs/connectors/bigquery-bridge.md).

- **Raw schema** (``EVENTS_SCHEMA``): the export's own columns under their own names and nesting
  (``event_params`` and ``user_properties`` as lists of ``key``/``value`` structs, ``device``, ``geo``,
  ``app_info``, ``traffic_source``…), plus ``source_date`` (the export table's day, ``events_YYYYMMDD``) and
  ``source_tz`` (the property's reporting time zone the day is in). Nothing is renamed, typed differently or
  computed (U-01, V-01).
- **Pinned columns:** Google adds export fields over time and older tables lack newer ones. Every batch is
  conformed to the pinned schema by field name, recursively: a pinned field the table lacks is NULL, a field
  the pin does not know is not stored, a type is cast only where Arrow casts it losslessly. A raw file's
  schema therefore never depends on the table's age (T-04: the core model rebuilds from any mix of files).
- **Arrow decoding:** the Storage Read API answers a read session with the serialized Arrow schema and
  ``ReadRows`` with serialized record batches; the extract fallback writes Parquet files. Both become batches
  of ``EVENTS_SCHEMA`` here.
"""

import base64
import binascii
import io
from collections.abc import Iterable, Sequence
from datetime import date
from typing import Any, Final

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from mia.connectors.base import BadResponse

TABLE_PREFIX: Final = "events_"
"""The daily export tables: ``events_YYYYMMDD`` (``events_intraday_*`` is the streaming export; not read)."""


def _string_fields(*names: str) -> "list[pa.Field[Any]]":
    return [pa.field(n, pa.string()) for n in names]


PARAM_VALUE: Final = pa.struct(
    [
        pa.field("string_value", pa.string()),
        pa.field("int_value", pa.int64()),
        pa.field("float_value", pa.float64()),
        pa.field("double_value", pa.float64()),
    ]
)
USER_PROPERTY_VALUE: Final = pa.struct([*PARAM_VALUE, pa.field("set_timestamp_micros", pa.int64())])
EXPORT_COLUMNS: "Final[Sequence[pa.Field[Any]]]" = (
    pa.field("event_date", pa.string()),
    pa.field("event_timestamp", pa.int64()),
    pa.field("event_name", pa.string()),
    pa.field(
        "event_params",
        pa.list_(pa.struct([pa.field("key", pa.string()), pa.field("value", PARAM_VALUE)])),
    ),
    pa.field("event_previous_timestamp", pa.int64()),
    pa.field("event_value_in_usd", pa.float64()),
    pa.field("event_bundle_sequence_id", pa.int64()),
    pa.field("event_server_timestamp_offset", pa.int64()),
    pa.field("user_id", pa.string()),
    pa.field("user_pseudo_id", pa.string()),
    pa.field(
        "privacy_info",
        pa.struct(_string_fields("analytics_storage", "ads_storage", "uses_transient_token")),
    ),
    pa.field(
        "user_properties",
        pa.list_(pa.struct([pa.field("key", pa.string()), pa.field("value", USER_PROPERTY_VALUE)])),
    ),
    pa.field("user_first_touch_timestamp", pa.int64()),
    pa.field("user_ltv", pa.struct([pa.field("revenue", pa.float64()), pa.field("currency", pa.string())])),
    pa.field(
        "device",
        pa.struct(
            [
                *_string_fields(
                    "category",
                    "mobile_brand_name",
                    "mobile_model_name",
                    "mobile_marketing_name",
                    "mobile_os_hardware_model",
                    "operating_system",
                    "operating_system_version",
                    "vendor_id",
                    "advertising_id",
                    "language",
                    "is_limited_ad_tracking",
                ),
                pa.field("time_zone_offset_seconds", pa.int64()),
                *_string_fields("browser", "browser_version"),
            ]
        ),
    ),
    pa.field(
        "geo", pa.struct(_string_fields("city", "country", "continent", "region", "sub_continent", "metro"))
    ),
    pa.field(
        "app_info",
        pa.struct(_string_fields("id", "version", "install_store", "firebase_app_id", "install_source")),
    ),
    pa.field("traffic_source", pa.struct(_string_fields("name", "medium", "source"))),
    pa.field("stream_id", pa.string()),
    pa.field("platform", pa.string()),
    pa.field(
        "collected_traffic_source",
        pa.struct(
            _string_fields(
                "manual_campaign_id",
                "manual_campaign_name",
                "manual_source",
                "manual_medium",
                "manual_term",
                "manual_content",
                "manual_source_platform",
                "manual_creative_format",
                "manual_marketing_tactic",
                "gclid",
                "dclid",
                "srsltid",
            )
        ),
    ),
    pa.field("is_active_user", pa.bool_()),
    pa.field("batch_event_index", pa.int64()),
    pa.field("batch_page_id", pa.int64()),
    pa.field("batch_ordering_id", pa.int64()),
    pa.field(
        "publisher",
        pa.struct(
            [
                pa.field("ad_revenue_in_usd", pa.float64()),
                *_string_fields("ad_format", "ad_source_name", "ad_unit_id"),
            ]
        ),
    ),
)
"""The GA4 export columns MIA keeps, in the export's own names, types and nesting."""

_DAY_COLUMNS: "Final[list[pa.Field[Any]]]" = [
    pa.field("source_date", pa.date32(), nullable=False),
    pa.field("source_tz", pa.string(), nullable=False),
]
EVENTS_SCHEMA: Final[pa.Schema] = pa.schema([*_DAY_COLUMNS, *EXPORT_COLUMNS])
"""The raw pull of the ``events`` stream: one row per exported event of one ``events_YYYYMMDD`` table."""

PROBE_FIELDS: Final = ("event_date", "event_timestamp", "event_name")
"""The columns ``pull`` (``connector:contract``, ``mia dev record``) reads: none of them is personal."""


def table_id(day: date) -> str:
    """The daily export table of ``day``: ``events_YYYYMMDD``."""
    return f"{TABLE_PREFIX}{day:%Y%m%d}"


def b64(text: object, where: str) -> bytes:
    """A protobuf ``bytes`` field of a JSON answer (standard or URL-safe base64)."""
    if not isinstance(text, str):
        raise BadResponse(f"{where}: not a base64 string")
    try:
        return base64.b64decode(
            text.replace("-", "+").replace("_", "/") + "=" * (-len(text) % 4), validate=True
        )
    except (binascii.Error, ValueError):
        raise BadResponse(f"{where}: not base64") from None


def read_schema(serialized: bytes, where: str) -> pa.Schema:
    """The Arrow schema of a read session (``arrowSchema.serializedSchema``)."""
    try:
        return pa.ipc.read_schema(pa.py_buffer(serialized))
    except (pa.ArrowInvalid, OSError):
        raise BadResponse(f"{where}: the Arrow schema is not readable") from None


def read_batch(serialized: bytes, schema: pa.Schema, where: str) -> pa.RecordBatch:
    """One ``arrowRecordBatch.serializedRecordBatch`` of ``ReadRows``."""
    try:
        return pa.ipc.read_record_batch(pa.py_buffer(serialized), schema)
    except (pa.ArrowInvalid, OSError):
        raise BadResponse(f"{where}: an Arrow record batch is not readable") from None


def read_parquet(data: bytes, where: str) -> pa.Table:
    """One Parquet file of an extract job."""
    try:
        return pq.read_table(io.BytesIO(data))
    except (pa.ArrowInvalid, OSError):
        raise BadResponse(f"{where}: not a readable Parquet file") from None


def _conform(array: Any, target: Any, where: str) -> Any:
    """``array`` as ``target``: struct fields by name (missing → NULL, unknown → dropped), lists element-wise,
    scalars cast safely."""
    if isinstance(array, pa.ChunkedArray):
        array = array.combine_chunks()
    source = array.type
    if pa.types.is_null(source):
        return pa.nulls(len(array), target)
    if pa.types.is_struct(target):
        if not pa.types.is_struct(source):
            raise BadResponse(f"{where}: expected a record, got {source}")
        children = []
        for child in target:
            index = source.get_field_index(child.name)
            if index < 0:
                children.append(pa.nulls(len(array), child.type))
            else:
                children.append(_conform(array.field(index), child.type, f"{where}.{child.name}"))
        valid = None if array.null_count == 0 else pc.is_valid(array)
        mask = None if valid is None else pc.invert(valid)
        return pa.StructArray.from_arrays(children, fields=list(target), mask=mask)
    if pa.types.is_list(target):
        if not (pa.types.is_list(source) or pa.types.is_large_list(source)):
            raise BadResponse(f"{where}: expected a repeated field, got {source}")
        flat = array.cast(pa.list_(source.value_type)) if pa.types.is_large_list(source) else array
        values = _conform(flat.flatten(), target.value_type, f"{where}[]")
        offsets = pc.subtract(flat.offsets, flat.offsets[0])
        mask = None if flat.null_count == 0 else pc.is_null(flat)
        return pa.ListArray.from_arrays(offsets, values, type=target, mask=mask)
    if source.equals(target):
        return array
    try:
        return array.cast(target, safe=True)
    except (pa.ArrowInvalid, pa.ArrowNotImplementedError):
        raise BadResponse(f"{where}: {source} is not {target}") from None


def conform(
    batches: Iterable[pa.RecordBatch | pa.Table], day: date, time_zone: str, where: str
) -> pa.RecordBatch:
    """Export rows of one table as one batch of ``EVENTS_SCHEMA`` (``source_date`` = the table's day)."""
    parts = [pa.Table.from_batches([b]) if isinstance(b, pa.RecordBatch) else b for b in batches]
    parts = [p for p in parts if p.num_rows]
    columns: list[Any] = []
    rows = sum(p.num_rows for p in parts)
    columns.append(pa.array([day] * rows, pa.date32()))
    columns.append(pa.array([time_zone] * rows, pa.string()))
    for column in EXPORT_COLUMNS:
        chunks = []
        for part in parts:
            if column.name in part.column_names:
                chunks.append(_conform(part.column(column.name), column.type, f"{where} {column.name}"))
            else:
                chunks.append(pa.nulls(part.num_rows, column.type))
        columns.append(pa.concat_arrays(chunks) if chunks else pa.array([], column.type))
    return pa.RecordBatch.from_arrays(columns, schema=EVENTS_SCHEMA)


def sort_events(batch: pa.RecordBatch) -> pa.RecordBatch:
    """The rows in a stable order (event time, name, pseudo id, bundle sequence, batch indexes), so the same
    table read through several streams or files gives the same pull content (V-08)."""
    if batch.num_rows == 0:
        return batch
    keys: Any = [
        ("event_timestamp", "ascending", "at_start"),
        ("event_name", "ascending", "at_start"),
        ("user_pseudo_id", "ascending", "at_start"),
        ("event_bundle_sequence_id", "ascending", "at_start"),
        ("batch_ordering_id", "ascending", "at_start"),
        ("batch_page_id", "ascending", "at_start"),
        ("batch_event_index", "ascending", "at_start"),
        ("stream_id", "ascending", "at_start"),
    ]
    order = pc.sort_indices(batch, sort_keys=keys)
    return batch.take(order)
