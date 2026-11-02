# SPDX-License-Identifier: AGPL-3.0-only

"""C-06 GA4 SKAN conversion value schemas (P6.08): the Admin API requests and the raw rows.

The Admin API keeps one ``SKAdNetworkConversionValueSchema`` per iOS app data stream, only in ``v1alpha``
(``SKAN_API_VERSION``; T-08, docs/deprecations.yaml):

- ``GET /v1alpha/properties/{p}/dataStreams?pageSize=200`` lists the data streams; only
  ``IOS_APP_DATA_STREAM`` streams (with ``iosAppStreamData.bundleId``) have a schema;
- ``GET /v1alpha/properties/{p}/dataStreams/{d}/sKAdNetworkConversionValueSchema`` answers
  ``skadnetworkConversionValueSchemas`` (at most one): ``postbackWindowOne``/``Two``/``Three``, each with
  ``conversionValues`` (``displayName``, ``fineValue`` 0-63 in window one, ``coarseValue``
  ``COARSE_VALUE_LOW``/``MEDIUM``/``HIGH``, ``eventMappings``, ``lockEnabled``) and
  ``postbackWindowSettingsEnabled``, and ``applyConversionValues``.

One ``skan_cv_schemas`` pull per property is a full snapshot: one raw row per conversion value entry, in
the API's order (``value_index``). The rows hold no clock, so an unchanged schema writes no file (V-08) and
``hist.conversion_value_schemas`` derives each schema version's validity interval from the pulls.
"""

import json
from collections.abc import Mapping, Sequence
from typing import Any, Final
from urllib.parse import quote

import pyarrow as pa

from mia.connectors.base import BadResponse

Row = dict[str, Any]

SKAN_API_VERSION: Final = "v1alpha"
"""Admin API version of the data stream list and the SKAN conversion value schema (alpha only)."""
SKAN_SCHEMA_STREAM: Final = "skan_cv_schemas"
IOS_STREAM: Final = "IOS_APP_DATA_STREAM"
STREAMS_PAGE: Final = 200
WINDOWS: Final = (("postbackWindowOne", 1), ("postbackWindowTwo", 2), ("postbackWindowThree", 3))
COARSE: Final[Mapping[str, str]] = {
    "COARSE_VALUE_LOW": "low",
    "COARSE_VALUE_MEDIUM": "medium",
    "COARSE_VALUE_HIGH": "high",
}

_FIELDS: "Final[list[pa.Field[Any]]]" = [
    pa.field("property_id", pa.string(), nullable=False),
    pa.field("data_stream_id", pa.string(), nullable=False),
    pa.field("bundle_id", pa.string()),
    pa.field("schema_name", pa.string(), nullable=False),
    pa.field("apply_conversion_values", pa.bool_()),
    pa.field("postback_window", pa.int32(), nullable=False),
    pa.field("window_settings_enabled", pa.bool_()),
    pa.field("value_index", pa.int32(), nullable=False),
    pa.field("display_name", pa.string()),
    pa.field("fine_value", pa.int64()),
    pa.field("coarse_value", pa.string()),
    pa.field("lock_enabled", pa.bool_()),
    pa.field("event_mappings", pa.string()),
]
SCHEMA_ROWS: Final[pa.Schema] = pa.schema(_FIELDS)
"""The raw row of ``skan_cv_schemas``: one conversion value entry of one data stream's schema."""


def streams_path(property_id: str) -> str:
    return f"/{SKAN_API_VERSION}/properties/{quote(property_id, safe='')}/dataStreams"


def schema_path(property_id: str, data_stream_id: str) -> str:
    return f"{streams_path(property_id)}/{quote(data_stream_id, safe='')}/sKAdNetworkConversionValueSchema"


def ios_streams(body: Mapping[str, Any], where: str) -> list[tuple[str, str | None]]:
    """``(data stream id, bundle id)`` of the iOS app streams of one list page."""
    streams = body.get("dataStreams") or []
    if not isinstance(streams, list):
        raise BadResponse(f"{where}: dataStreams is not a list")
    out = []
    for stream in streams:
        if not isinstance(stream, Mapping) or not isinstance(stream.get("name"), str):
            raise BadResponse(f"{where}: a data stream without its name")
        if stream.get("type") != IOS_STREAM:
            continue
        ios = stream.get("iosAppStreamData")
        bundle = ios.get("bundleId") if isinstance(ios, Mapping) else None
        out.append((str(stream["name"]).rsplit("/", 1)[-1], str(bundle) if bundle else None))
    return out


def _flag(value: object, where: str, name: str) -> bool | None:
    if value is None:
        return None
    if not isinstance(value, bool):
        raise BadResponse(f"{where}: {name} is not true or false")
    return value


def _fine(value: object, where: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int | str) or not str(value).isdigit():
        raise BadResponse(f"{where}: fineValue {value!r} is not a whole number")
    return int(value)


def _coarse(value: object, where: str) -> str | None:
    if value is None or value == "COARSE_VALUE_UNSPECIFIED":
        return None
    if value not in COARSE:
        raise BadResponse(f"{where}: coarseValue {value!r} is not a documented coarse value")
    return COARSE[str(value)]


def schema_rows(
    body: Mapping[str, Any], property_id: str, data_stream_id: str, bundle_id: str | None
) -> list[Row]:
    """The raw rows of one data stream's schema answer (no row when the stream has no schema)."""
    where = f"GA4 SKAN schema of properties/{property_id}/dataStreams/{data_stream_id}"
    schemas = body.get("skadnetworkConversionValueSchemas") or []
    if not isinstance(schemas, list) or not all(isinstance(s, Mapping) for s in schemas):
        raise BadResponse(f"{where}: skadnetworkConversionValueSchemas is not a list of objects")
    rows: list[Row] = []
    for schema in schemas:
        name = schema.get("name")
        if not isinstance(name, str) or not name:
            raise BadResponse(f"{where}: a schema without its name")
        apply = _flag(schema.get("applyConversionValues"), where, "applyConversionValues")
        for key, window in WINDOWS:
            settings = schema.get(key)
            if settings is None:
                continue
            if not isinstance(settings, Mapping):
                raise BadResponse(f"{where}: {key} is not an object")
            enabled = _flag(settings.get("postbackWindowSettingsEnabled"), where, key)
            values = settings.get("conversionValues") or []
            if not isinstance(values, list) or not all(isinstance(v, Mapping) for v in values):
                raise BadResponse(f"{where}: {key}.conversionValues is not a list of objects")
            for index, value in enumerate(values):
                mappings = value.get("eventMappings") or []
                if not isinstance(mappings, list):
                    raise BadResponse(f"{where}: eventMappings is not a list")
                rows.append(
                    {
                        "property_id": property_id,
                        "data_stream_id": data_stream_id,
                        "bundle_id": bundle_id,
                        "schema_name": name,
                        "apply_conversion_values": apply,
                        "postback_window": window,
                        "window_settings_enabled": enabled,
                        "value_index": index,
                        "display_name": str(value["displayName"]) if value.get("displayName") else None,
                        "fine_value": _fine(value.get("fineValue"), where),
                        "coarse_value": _coarse(value.get("coarseValue"), where),
                        "lock_enabled": _flag(value.get("lockEnabled"), where, "lockEnabled"),
                        "event_mappings": json.dumps(mappings, sort_keys=True) if mappings else None,
                    }
                )
    return rows


def to_schema_batch(rows: Sequence[Row]) -> pa.RecordBatch:
    return pa.RecordBatch.from_pylist(list(rows), schema=SCHEMA_ROWS)
