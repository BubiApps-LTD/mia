# SPDX-License-Identifier: AGPL-3.0-only

"""C-01 RevenueCat Scheduled Data Exports: a read-only reader of the user's export bucket.

RevenueCat writes the **Transactions** feed as daily ``.csv.gz`` (or ``.parquet``) files into the user's
own S3, GCS or Azure bucket (docs/connectors/revenuecat.md). MIA only lists and downloads those files:

- **S3:** ListObjectsV2 and GetObject, signed with AWS Signature Version 4 (``S3_API_VERSION``), on
  ``<bucket>.s3.<region>.amazonaws.com`` (path style on ``s3.<region>.amazonaws.com`` for a bucket name
  with dots, which a wildcard certificate does not cover).
- **GCS:** the same S3-compatible XML API on ``storage.googleapis.com`` with an HMAC key (region ``auto``).
- **Azure Blob Storage:** List Blobs and Get Blob on ``<account>.blob.core.windows.net`` with a read and
  list SAS token and the pinned ``x-ms-version`` (``AZURE_BLOB_API_VERSION``).

Every request is a GET through the connector's allowlisted base client (T-07, U-05). Listings are XML;
a document with a DTD or an entity is refused before parsing.

A file becomes one pull of the ``transactions`` stream (one row per transaction revision in that file).
The stream's rule is ``keyed_upsert`` on the store transaction id: the export is incremental ("new and
updated"), so the same transaction can come back in a later file with a newer ``updated_at`` (a refund);
the row's ``source_revision`` is its ``updated_at`` and ``core.transactions`` keeps the newest revision.
"""

import csv
import gzip
import hashlib
import hmac
import io
import json
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Final
from urllib.parse import quote, unquote, urlencode, urlsplit
from xml.etree import ElementTree

import pyarrow as pa
import pyarrow.parquet as pq

from mia.connectors.base import AuthError, BadResponse, HttpClient

S3_API_VERSION: Final = "2006-03-01"
"""Amazon S3 REST API (ListObjectsV2, GetObject) with Signature Version 4; GCS speaks it too (T-08)."""
AZURE_BLOB_API_VERSION: Final = "2021-08-06"
"""Azure Blob Storage REST API version sent as ``x-ms-version`` (T-08)."""

PROVIDERS: Final = ("s3", "gcs", "azure")
GCS_HOST: Final = "storage.googleapis.com"
EXPORT_SUFFIXES: Final = (".csv.gz", ".csv", ".parquet")
MAX_FILE_BYTES: Final = 512 * 1024 * 1024
"""A larger object is refused rather than held in memory."""
SOURCE_TZ: Final = "UTC"
_EMPTY_SHA256: Final = hashlib.sha256(b"").hexdigest()
_REGION: Final = re.compile(r"^[a-z]{2}(-[a-z]+)+-[0-9]$")
_BUCKET: Final = re.compile(r"^[a-z0-9][a-z0-9._-]{1,220}[a-z0-9]$")
_ACCOUNT: Final = re.compile(r"^[a-z0-9]{3,24}$")
_SCALE: Final = Decimal("0.000000001")

TS: Final = pa.timestamp("us", tz="UTC")
MONEY: Final = pa.decimal128(38, 9)

_TRANSACTIONS_SCHEMA_FIELDS: list["pa.Field[Any]"] = [
    pa.field("source_date", pa.date32(), nullable=False),
    pa.field("source_tz", pa.string(), nullable=False),
    pa.field("store_transaction_id", pa.string(), nullable=False),
    pa.field("original_store_transaction_id", pa.string()),
    pa.field("rc_original_app_user_id", pa.string()),
    pa.field("rc_last_seen_app_user_id_alias", pa.string()),
    pa.field("product_identifier", pa.string()),
    pa.field("product_duration", pa.string()),
    pa.field("store", pa.string()),
    pa.field("platform", pa.string()),
    pa.field("country", pa.string()),
    pa.field("ownership_type", pa.string()),
    pa.field("presented_offering", pa.string()),
    pa.field("offer", pa.string()),
    pa.field("offer_type", pa.string()),
    pa.field("entitlement_identifiers", pa.string()),
    pa.field("start_time", TS),
    pa.field("end_time", TS),
    pa.field("refunded_at", TS),
    pa.field("unsubscribe_detected_at", TS),
    pa.field("billing_issues_detected_at", TS),
    pa.field("grace_period_end_time", TS),
    pa.field("updated_at", TS),
    pa.field("is_auto_renewable", pa.bool_()),
    pa.field("is_trial_period", pa.bool_()),
    pa.field("is_in_intro_offer_period", pa.bool_()),
    pa.field("is_sandbox", pa.bool_()),
    pa.field("is_trial_conversion", pa.bool_()),
    pa.field("renewal_number", pa.int64()),
    pa.field("purchased_currency", pa.string()),
    pa.field("price_in_purchased_currency", MONEY),
    pa.field("purchase_price_in_purchased_currency", MONEY),
    pa.field("price_in_usd", MONEY),
    pa.field("purchase_price_in_usd", MONEY),
    pa.field("takehome_percentage", MONEY),
    pa.field("tax_percentage", MONEY),
    pa.field("commission_percentage", MONEY),
    pa.field("reserved_subscriber_attributes", pa.string()),
    pa.field("custom_subscriber_attributes", pa.string()),
    # P4.20 (ADR-0032): columns RevenueCat added later or selects only on request; NULL in older files
    pa.field("country_source", pa.string()),
    pa.field("product_display_name", pa.string()),
    pa.field("effective_end_time", TS),
    pa.field("first_seen_time", TS),
    pa.field("first_seen_or_purchased_time", TS),
    pa.field("auto_resume_time", TS),
    pa.field("cancel_survey_reason", pa.string()),
    pa.field("enrolled_experiments_by_layer", pa.string()),
    pa.field("payment_objects", pa.string()),
    pa.field("export_file", pa.string(), nullable=False),
    pa.field("source_revision", pa.string()),
]
TRANSACTIONS_SCHEMA: Final = pa.schema(_TRANSACTIONS_SCHEMA_FIELDS)
"""The raw ``transactions`` pull (the lake adds the provenance columns, V-02)."""

_TEXT: Final = (
    "original_store_transaction_id",
    "rc_original_app_user_id",
    "rc_last_seen_app_user_id_alias",
    "product_identifier",
    "product_duration",
    "store",
    "platform",
    "country",
    "ownership_type",
    "presented_offering",
    "offer",
    "offer_type",
    "entitlement_identifiers",
    "purchased_currency",
    "reserved_subscriber_attributes",
    "custom_subscriber_attributes",
    "country_source",
    "product_display_name",
    "cancel_survey_reason",  # the Play cancel survey's free text: untrusted data, raw only (S-08)
)
_JSON: Final = ("enrolled_experiments_by_layer", "payment_objects")
_TIMES: Final = (
    "start_time",
    "end_time",
    "refunded_at",
    "unsubscribe_detected_at",
    "billing_issues_detected_at",
    "grace_period_end_time",
    "updated_at",
    "effective_end_time",
    "first_seen_time",
    "first_seen_or_purchased_time",
    "auto_resume_time",
)
_FLAGS: Final = (
    "is_auto_renewable",
    "is_trial_period",
    "is_in_intro_offer_period",
    "is_sandbox",
    "is_trial_conversion",
)
_AMOUNTS: Final = (
    "price_in_purchased_currency",
    "purchase_price_in_purchased_currency",
    "price_in_usd",
    "purchase_price_in_usd",
    "takehome_percentage",
    "tax_percentage",
    "commission_percentage",
)

Row = dict[str, Any]


# --- the bucket --------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class ExportObject:
    """One export file of the bucket listing."""

    key: str
    etag: str
    size: int

    @property
    def file_id(self) -> str:
        """The identity of this version of the file: a re-written file has a new etag."""
        return f"{self.key}@{self.etag}"


@dataclass(frozen=True)
class BucketLocation:
    """Where the export files are and the read-only credential that reaches them."""

    provider: str
    bucket: str
    prefix: str
    region: str
    access_id: str
    secret: str

    @classmethod
    def from_credential(cls, credential: Mapping[str, str]) -> "BucketLocation | None":
        """The export bucket of a RevenueCat credential; None when no export provider is set."""
        provider = str(credential.get("export_provider") or "").strip().lower()
        if not provider:
            return None
        if provider not in PROVIDERS:
            raise AuthError(f"export_provider must be one of {', '.join(PROVIDERS)}")
        bucket = str(credential.get("export_bucket") or "").strip()
        access_id = str(credential.get("export_access_id") or "").strip()
        secret = str(credential.get("export_secret") or "").strip()
        region = str(credential.get("export_region") or "").strip().lower()
        if provider == "gcs":
            region = "auto"
        elif provider == "s3" and not _REGION.match(region):
            raise AuthError("export_region must name an AWS region such as us-east-1")
        if not _BUCKET.match(bucket):
            raise AuthError("export_bucket is not a bucket or container name")
        if provider == "azure" and not _ACCOUNT.match(access_id):
            raise AuthError("export_access_id must be the Azure storage account name")
        if not access_id or not secret:
            raise AuthError("the export bucket needs export_access_id and export_secret")
        prefix = str(credential.get("export_prefix") or "").strip().lstrip("/")
        return cls(provider, bucket, prefix, region, access_id, secret)

    @property
    def host(self) -> str:
        if self.provider == "gcs":
            return GCS_HOST
        if self.provider == "azure":
            return f"{self.access_id}.blob.core.windows.net"
        if "." in self.bucket:
            return f"s3.{self.region}.amazonaws.com"
        return f"{self.bucket}.s3.{self.region}.amazonaws.com"

    def _base_path(self) -> str:
        """The path of the bucket root on ``host``."""
        if self.provider == "s3" and "." not in self.bucket:
            return "/"
        return f"/{quote(self.bucket, safe='')}/" if self.provider != "azure" else f"/{self.bucket}"


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _hmac(key: bytes, text: str) -> bytes:
    return hmac.new(key, text.encode(), hashlib.sha256).digest()


def sigv4_headers(
    method: str,
    url: str,
    *,
    access_key: str,
    secret_key: str,
    region: str,
    now: datetime,
    service: str = "s3",
    headers: Mapping[str, str] | None = None,
    payload_sha256: str = _EMPTY_SHA256,
) -> dict[str, str]:
    """The request headers of an AWS Signature Version 4 request (header-based authorization).

    Every given header, ``host``, ``x-amz-date`` and ``x-amz-content-sha256`` are signed.
    """
    parts = urlsplit(url)
    stamp = now.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
    day = stamp[:8]
    signed: dict[str, str] = {k.lower(): " ".join(str(v).split()) for k, v in (headers or {}).items()}
    signed.update({"host": parts.netloc, "x-amz-date": stamp, "x-amz-content-sha256": payload_sha256})
    names = sorted(signed)
    query = sorted(
        (quote(unquote(k), safe="-_.~"), quote(unquote(v), safe="-_.~"))
        for k, _, v in (pair.partition("=") for pair in parts.query.split("&") if pair)
    )
    canonical = "\n".join(
        [
            method.upper(),
            parts.path or "/",
            "&".join(f"{k}={v}" for k, v in query),
            "".join(f"{n}:{signed[n]}\n" for n in names),
            ";".join(names),
            payload_sha256,
        ]
    )
    scope = f"{day}/{region}/{service}/aws4_request"
    to_sign = "\n".join(["AWS4-HMAC-SHA256", stamp, scope, _sha256(canonical.encode())])
    key = _hmac(_hmac(_hmac(_hmac(f"AWS4{secret_key}".encode(), day), region), service), "aws4_request")
    signature = hmac.new(key, to_sign.encode(), hashlib.sha256).hexdigest()
    out = {k: v for k, v in (headers or {}).items()}
    out.update({"x-amz-date": stamp, "x-amz-content-sha256": payload_sha256})
    out["Authorization"] = (
        f"AWS4-HMAC-SHA256 Credential={access_key}/{scope}, SignedHeaders={';'.join(names)}, "
        f"Signature={signature}"
    )
    return out


def _xml(body: object, where: str) -> ElementTree.Element:
    data = body if isinstance(body, bytes) else str(body).encode()
    head = data[:4096].upper()
    if b"<!DOCTYPE" in head or b"<!ENTITY" in data.upper():
        raise BadResponse(f"{where}: XML with a DTD or entity is refused")
    try:
        return ElementTree.fromstring(data)  # noqa: S314 - no DTD or entity (checked above)
    except ElementTree.ParseError as exc:
        raise BadResponse(f"{where}: not XML") from exc


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _child_text(element: ElementTree.Element, name: str) -> str | None:
    for child in element:
        if _local(child.tag) == name:
            return child.text or ""
    return None


def _children(element: ElementTree.Element, name: str) -> list[ElementTree.Element]:
    return [c for c in element if _local(c.tag) == name]


class ExportBucket:
    """Lists and downloads the export files of one bucket through the base client (read only)."""

    def __init__(self, location: BucketLocation, now: Callable[[], datetime] | None = None) -> None:
        self.location = location
        self._now = now or (lambda: datetime.now(UTC))

    def _url(self, path: str, params: Mapping[str, str] | None = None) -> str:
        loc = self.location
        query = dict(params or {})
        if loc.provider == "azure":
            sas = loc.secret.lstrip("?")
            text = "&".join(q for q in (urlencode(query), sas) if q)
        else:
            text = urlencode(sorted(query.items()), quote_via=quote)
        return f"https://{loc.host}{path}" + (f"?{text}" if text else "")

    def _headers(self, url: str) -> dict[str, str]:
        loc = self.location
        if loc.provider == "azure":
            return {"x-ms-version": AZURE_BLOB_API_VERSION}
        return sigv4_headers(
            "GET", url, access_key=loc.access_id, secret_key=loc.secret, region=loc.region, now=self._now()
        )

    async def _get(self, client: HttpClient, url: str) -> bytes:
        response = await client.request("GET", url, headers=self._headers(url))
        body = response.body
        if not isinstance(body, bytes):
            raise BadResponse(f"{self.location.host}: the answer is not a file")
        if len(body) > MAX_FILE_BYTES:
            raise BadResponse(f"{self.location.host}: an object larger than {MAX_FILE_BYTES} bytes")
        return body

    async def list_exports(self, client: HttpClient, *, limit: int | None = None) -> list[ExportObject]:
        """Every export file under the prefix, in key order (``limit`` stops after that many keys)."""
        loc = self.location
        found: list[ExportObject] = []
        token: str | None = None
        while True:
            if loc.provider == "azure":
                params = {"restype": "container", "comp": "list"}
                if loc.prefix:
                    params["prefix"] = loc.prefix
                if limit is not None:
                    params["maxresults"] = str(limit)
                if token:
                    params["marker"] = token
                root = _xml(await self._get(client, self._url(loc._base_path(), params)), loc.host)
                blobs = next(iter(_children(root, "Blobs")), None)
                for blob in _children(blobs, "Blob") if blobs is not None else []:
                    props = next(iter(_children(blob, "Properties")), None)
                    name = _child_text(blob, "Name") or ""
                    etag = (_child_text(props, "Etag") if props is not None else None) or ""
                    size = (_child_text(props, "Content-Length") if props is not None else None) or "0"
                    found.append(ExportObject(name, etag.strip('"'), int(size)))
                token = _child_text(root, "NextMarker") or None
            else:
                params = {"list-type": "2"}
                if loc.prefix:
                    params["prefix"] = loc.prefix
                if limit is not None:
                    params["max-keys"] = str(limit)
                if token:
                    params["continuation-token"] = token
                root = _xml(await self._get(client, self._url(loc._base_path(), params)), loc.host)
                for item in _children(root, "Contents"):
                    key = _child_text(item, "Key") or ""
                    etag = (_child_text(item, "ETag") or "").strip('"')
                    found.append(ExportObject(key, etag, int(_child_text(item, "Size") or "0")))
                truncated = (_child_text(root, "IsTruncated") or "false").lower() == "true"
                token = _child_text(root, "NextContinuationToken") if truncated else None
                if truncated and not token:
                    raise BadResponse(f"{loc.host}: a truncated listing without a continuation token")
            if not token or (limit is not None and len(found) >= limit):
                break
        exports = [o for o in found if o.key.lower().endswith(EXPORT_SUFFIXES) and o.size <= MAX_FILE_BYTES]
        return sorted(exports, key=lambda o: o.key)

    async def download(self, client: HttpClient, obj: ExportObject) -> bytes:
        loc = self.location
        if loc.provider == "azure":
            path = f"{loc._base_path()}/{quote(obj.key, safe='/')}"
        else:
            path = f"{loc._base_path()}{quote(obj.key, safe='/')}"
        return await self._get(client, self._url(path))


# --- the file ----------------------------------------------------------------------------------------------


def _clean(value: object) -> object:
    if isinstance(value, str):
        value = value.strip()
        return None if value == "" or value.lower() in ("null", "none", "nan") else value
    return value


def _text(value: object) -> str | None:
    value = _clean(value)
    if value is None:
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _json(value: object) -> str | None:
    """A JSON column as text: a CSV cell as written, a Parquet list or struct as canonical JSON."""
    if isinstance(value, (dict, list)):
        return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)
    return _text(value)


def _time(value: object, where: str) -> datetime | None:
    value = _clean(value)
    if value is None:
        return None
    if isinstance(value, datetime):
        moment = value
    elif isinstance(value, date):
        moment = datetime(value.year, value.month, value.day, tzinfo=UTC)
    else:
        text = str(value).replace(" ", "T", 1).replace("Z", "+00:00")
        try:
            moment = datetime.fromisoformat(text)
        except ValueError:
            raise BadResponse(f"{where} is not a timestamp") from None
    return moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment.astimezone(UTC)


def _flag(value: object, where: str) -> bool | None:
    value = _clean(value)
    if value is None or isinstance(value, bool):
        return value
    text = str(value).lower()
    if text in ("true", "t", "1", "yes"):
        return True
    if text in ("false", "f", "0", "no"):
        return False
    raise BadResponse(f"{where} is not a boolean")


def _number(value: object, where: str) -> Decimal | None:
    value = _clean(value)
    if value is None:
        return None
    if isinstance(value, bool):
        raise BadResponse(f"{where} is not a number")
    try:
        exact = Decimal(str(value))
    except InvalidOperation:
        raise BadResponse(f"{where} is not a number") from None
    if not exact.is_finite():
        raise BadResponse(f"{where} is not a finite number")
    return exact.quantize(_SCALE)


def _integer(value: object, where: str) -> int | None:
    exact = _number(value, where)
    if exact is None:
        return None
    if exact != exact.to_integral_value():
        raise BadResponse(f"{where} is not an integer")
    return int(exact)


def parse_export_row(record: Mapping[str, object], export_file: str) -> Row:
    """One Transactions row of an export file as a raw row (unknown columns are not kept)."""
    where = f"{export_file}: transaction"
    transaction = _text(record.get("store_transaction_id"))
    if transaction is None:
        raise BadResponse(f"{where}: store_transaction_id is missing")
    row: Row = {"store_transaction_id": transaction, "export_file": export_file, "source_tz": SOURCE_TZ}
    for name in _TEXT:
        row[name] = _text(record.get(name))
    for name in _JSON:
        row[name] = _json(record.get(name))
    for name in _TIMES:
        row[name] = _time(record.get(name), f"{where} {transaction}: {name}")
    for name in _FLAGS:
        row[name] = _flag(record.get(name), f"{where} {transaction}: {name}")
    for name in _AMOUNTS:
        row[name] = _number(record.get(name), f"{where} {transaction}: {name}")
    row["renewal_number"] = _integer(record.get("renewal_number"), f"{where} {transaction}: renewal_number")
    started = row["start_time"]
    if started is None:
        raise BadResponse(f"{where} {transaction}: start_time is missing")
    row["source_date"] = started.date()
    updated = row["updated_at"]
    row["source_revision"] = updated.strftime("%Y-%m-%dT%H:%M:%S.%fZ") if updated is not None else None
    return row


def read_export_file(name: str, data: bytes) -> list[Row]:
    """The raw rows of one export file (``.csv.gz``, ``.csv`` or ``.parquet``), sorted for a stable pull."""
    lowered = name.lower()
    records: Sequence[Mapping[str, object]]
    if lowered.endswith(".parquet"):
        try:
            records = pq.read_table(io.BytesIO(data)).to_pylist()
        except (pa.ArrowInvalid, OSError) as exc:
            raise BadResponse(f"{name}: not a Parquet file") from exc
    else:
        if lowered.endswith(".gz"):
            try:
                data = gzip.decompress(data)
            except (OSError, EOFError) as exc:
                raise BadResponse(f"{name}: not a gzip file") from exc
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise BadResponse(f"{name}: not UTF-8 text") from exc
        records = list(csv.DictReader(io.StringIO(text, newline="")))
    rows = [parse_export_row(r, name) for r in records]
    return sorted(rows, key=lambda r: (r["store_transaction_id"], r["source_revision"] or ""))


def window_of(rows: Sequence[Row]) -> tuple[date, date] | None:
    """The first and last ``source_date`` of the rows."""
    days = [r["source_date"] for r in rows]
    return (min(days), max(days)) if days else None
