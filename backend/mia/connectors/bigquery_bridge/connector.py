# SPDX-License-Identifier: AGPL-3.0-only

"""C-07 Firebase / BigQuery bridge, deep mode (docs/connectors/bigquery-bridge.md, ADR-0008, ADR-0029).

- **Credential:** a service account JSON key. Read path: one-hour access tokens for the ``bigquery`` and
  ``analytics.readonly`` scopes (the Google service-account token of ``google_play.token``). ``bigquery`` is
  the narrowest scope the Storage Read API accepts (its service configuration takes ``bigquery`` or
  ``cloud-platform``, not ``bigquery.readonly``); what the key may do stays bounded by its read-only IAM
  roles. The extract fallback asks ``bigquery`` (to start the extract job) and ``devstorage.read_only``
  only when it runs.
- **Datasets:** the GA4 export writes one dataset ``analytics_<property id>`` per property. Discovery lists
  the ``analytics_*`` datasets of every project the key sees; each is a ``bq_dataset`` binding
  ``<project>.analytics_<property>``, the account of its pulls.
- **Read path** (Storage Read API ``v1``, ``API_VERSION``): one read session per daily table
  ``events_YYYYMMDD`` in Arrow format, read over the API's REST mapping through the allowlisted base client
  (ADR-0029: no gRPC SDK). ``ReadRows`` answers serialized record batches; a stream is read again from its
  row offset until its progress reaches the end. The batches become the raw ``events`` pull of that day.
- **Fallback** (extract → GCS): when the Storage Read API is refused (403: API not enabled, no read
  session role) and the credential names a Cloud Storage bucket, an extract job (BigQuery ``v2``) writes the
  table as Parquet into ``gs://<bucket>/mia-bigquery-bridge/…`` and MIA downloads the files (Cloud Storage
  JSON API ``v1``). MIA never deletes them; the panel recommends a lifecycle rule.
- **One pull per table** (``max_window_days`` = 1): it replaces its dataset day in full (V-02); the table's
  ``lastModifiedTime`` is the pull's ``source_revision``. The daily table keeps changing for 3 days (late
  events), so D-1…D-3 are read again (``restatement_days`` = 3). A table that does not exist yet is
  ``NotPublished``; an older missing day (never exported, or expired in the sandbox) is ``RequestRejected``.
- **Days:** the export table's day is in the GA4 property's reporting time zone (``source_tz``), read from the
  Admin API (``properties/<id>``) unless the credential names it.
- **Warnings** (connection test, ``meta.caveats``): a sandbox or expiring dataset deletes tables after its
  expiration (60 days in the sandbox); a standard property's daily export stops above 1M events a day.
- **T-08:** ``API_VERSION`` pins the Storage Read API; BigQuery, Cloud Storage and the Admin API have their
  own constants. All are in ``docs/deprecations.yaml``.
- **Fake API** (``fake.py``): the contract suite and the fixture scenario drive the connector through it.
"""

import asyncio
import json
import os
import re
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Final
from urllib.parse import quote
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import pyarrow as pa

from mia.connectors.base import (
    AuthError,
    BadResponse,
    ConnectorSpec,
    HttpClient,
    NotPublished,
    PermissionMissing,
    RequestRejected,
    Transport,
    load_spec,
    make_client,
    split_window,
)
from mia.connectors.base.card import ConnectionCheck, DiscoveredPart
from mia.connectors.base.spec import RateLimitSpec
from mia.connectors.bigquery_bridge.events import (
    EVENTS_SCHEMA,
    PROBE_FIELDS,
    TABLE_PREFIX,
    b64,
    conform,
    read_batch,
    read_parquet,
    read_schema,
    sort_events,
    table_id,
)
from mia.connectors.google_play.token import AccessTokens, load_service_account
from mia.lake.manifest import PullRecord
from mia.lake.writer import LakeWriter, PullMeta

API_VERSION: Final = "v1"
"""BigQuery Storage Read API version (read sessions, ReadRows; T-08, docs/deprecations.yaml)."""
BIGQUERY_API_VERSION: Final = "v2"
"""BigQuery REST API version (projects, datasets, tables, extract jobs)."""
STORAGE_JSON_API_VERSION: Final = "v1"
"""Cloud Storage JSON API version (the extract fallback's files)."""
ADMIN_API_VERSION: Final = "v1beta"
"""Google Analytics Admin API version (the property's time zone)."""

SOURCE: Final = "bigquery_bridge"
STREAM: Final = "events"
SELECTOR: Final = "bq_dataset"
BIGQUERY_HOST: Final = "bigquery.googleapis.com"
READ_HOST: Final = "bigquerystorage.googleapis.com"
GCS_HOST: Final = "storage.googleapis.com"
ADMIN_HOST: Final = "analyticsadmin.googleapis.com"
BIGQUERY_URL: Final = f"https://{BIGQUERY_HOST}/bigquery/{BIGQUERY_API_VERSION}"
READ_URL: Final = f"https://{READ_HOST}/{API_VERSION}"
GCS_URL: Final = f"https://{GCS_HOST}/storage/{STORAGE_JSON_API_VERSION}"
ADMIN_URL: Final = f"https://{ADMIN_HOST}/{ADMIN_API_VERSION}"
READ_SCOPES: Final = (
    "https://www.googleapis.com/auth/bigquery",
    "https://www.googleapis.com/auth/analytics.readonly",
)
"""Scopes of the read path: BigQuery (metadata and the Storage Read API) and the GA4 property's settings.

The Storage Read API accepts only ``bigquery`` or ``cloud-platform`` (``bigquerystorage_v1.yaml``), so the
narrower ``bigquery.readonly`` would make every read session fail; ``bigquery`` is the narrowest that works,
and the key's IAM roles (Data Viewer, Read Session User) keep the read path read-only (D-13)."""
EXTRACT_SCOPES: Final = (
    "https://www.googleapis.com/auth/bigquery",
    "https://www.googleapis.com/auth/devstorage.read_only",
)
"""The extract fallback: starting an extract job needs the ``bigquery`` scope; the files are only read."""
MAX_STREAMS: Final = 4
"""Read streams asked per session; BigQuery may give fewer (a small table has one)."""
LIST_PAGE: Final = 1000
POLL_FIRST: Final = 1.0
POLL_MAX: Final = 30.0
POLL_TIMEOUT: Final = 1800.0
STILL_RUNNING_WAIT: Final = timedelta(minutes=15)
NOT_EXPORTED_YET_DAYS: Final = 3
"""A missing table of the last days is not exported yet (``NotPublished``), not lost."""
SANDBOX_EXPIRATION: Final = timedelta(days=60)
EXPORT_LIMIT_EVENTS: Final = 1_000_000
"""A standard property's daily export stops above this many events a day."""
EXTRACT_PREFIX: Final = "mia-bigquery-bridge"

PERMISSION_READ: Final = (
    "BigQuery Data Viewer on the export dataset and BigQuery Read Session User on its project"
)
PERMISSION_EXTRACT: Final = (
    "BigQuery Job User on the project and Storage Object Creator and Viewer on the extract bucket"
)
PERMISSION_PROPERTY: Final = (
    "Viewer role on the GA4 property (or the property's time zone in the connection settings)"
)
ENV_KEY_FILE: Final = "MIA_BIGQUERY_SERVICE_ACCOUNT_FILE"
ENV_DATASET: Final = "MIA_BIGQUERY_DATASET"
"""Where ``mia dev record bigquery_bridge`` (no connection) reads the key and the dataset."""
DOCS_TOKEN: Final = "mia-docs-token"  # noqa: S105 - a placeholder only a fake API accepts
NO_DATASET: Final = "mia-docs-project.analytics_100000000"
DOCS_TIME_ZONE: Final = "UTC"
"""The time zone of the keyless contract pull (no Admin API call)."""

_PROJECT: Final = re.compile(r"\A[a-z][a-z0-9-]{4,28}[a-z0-9]\Z")
_DATASET: Final = re.compile(r"\Aanalytics_([0-9]{1,20})\Z")
_BUCKET: Final = re.compile(r"\A(?:gs://)?([a-z0-9][a-z0-9._-]{1,220}[a-z0-9])/?\Z")

RAW_SCHEMAS: Final[Mapping[str, pa.Schema]] = {STREAM: EVENTS_SCHEMA}
"""Every declared stream's raw schema; the warehouse stands in an empty view for a stream without pulls."""

Sleep = Callable[[float], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class Dataset:
    """A GA4 export dataset: ``<project>.analytics_<property id>``."""

    project: str
    dataset: str

    @property
    def property_id(self) -> str:
        return self.dataset.removeprefix("analytics_")

    @property
    def account(self) -> str:
        return f"{self.project}.{self.dataset}"

    def table_ref(self, table: str) -> str:
        return f"projects/{self.project}/datasets/{self.dataset}/tables/{table}"


@dataclass(frozen=True, slots=True)
class TableInfo:
    """What ``tables.get`` says about one export table."""

    table: str
    rows: int
    last_modified_ms: int
    expires_ms: int | None


def dataset_of(text: str) -> Dataset:
    """``<project>.analytics_<id>`` (or ``<project>:analytics_<id>``); ``AuthError`` otherwise."""
    project, sep, dataset = text.strip().replace(":", ".").partition(".")
    if not sep or _PROJECT.match(project) is None or _DATASET.match(dataset) is None:
        raise AuthError(f"{text!r} is not a GA4 export dataset (<project>.analytics_<property id>)")
    return Dataset(project, dataset)


def bucket_of(text: str) -> str | None:
    """The extract bucket's name from ``gs://name`` or ``name``; ``None`` when empty."""
    if not text.strip():
        return None
    match = _BUCKET.match(text.strip())
    if match is None:
        raise AuthError(f"{text!r} is not a Cloud Storage bucket (gs://<bucket name>)")
    return match.group(1)


def _json(body: object, where: str) -> Any:
    if isinstance(body, Mapping):
        return body
    try:
        return json.loads(body) if isinstance(body, bytes | bytearray | str) else None
    except (UnicodeDecodeError, ValueError):
        raise BadResponse(f"{where}: the answer is not JSON") from None


def _object(body: object, where: str) -> Mapping[str, Any]:
    decoded = _json(body, where)
    if not isinstance(decoded, Mapping):
        raise BadResponse(f"{where}: the answer is not a JSON object")
    return decoded


def _int(value: object, where: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int | str):
        raise BadResponse(f"{where}: not a number")
    try:
        return int(value)
    except ValueError:
        raise BadResponse(f"{where}: not a number") from None


CAPABILITIES: Final[Sequence[Mapping[str, str]]] = (
    {
        "question_type": "user_level_join",
        "status": "available",
        "reason": (
            "Deep mode: the GA4 BigQuery export holds every event with user_pseudo_id and, when the app sets "
            "it, user_id, so events can be joined to other sources per user."
        ),
        "evidence": "https://support.google.com/analytics/answer/7029846",
    },
    {
        "question_type": "campaign_cohort_ad_revenue",
        "status": "observed",
        "reason": (
            "Deep mode: ad revenue per user exists only when the app logs ad_impression events with a value "
            "(AdMob logs them automatically, other networks need the app to log them); joined with the "
            "export's first-touch traffic source it gives ad revenue by campaign or install cohort."
        ),
        "evidence": "https://support.google.com/analytics/answer/7029846",
    },
)
"""The capability entries of C-07 for ``meta.capabilities`` (deep mode, ADR-0008)."""


class BigQueryBridgeConnector:
    """The C-07 connector: the GA4 export's daily event tables of the datasets a service account sees."""

    id: str = SOURCE
    schedulable: bool = False
    """No ``pull_stream_to_lake`` yet: the card says "Not syncing in this version" (P14.08)."""
    API_VERSION: str = API_VERSION
    RAW_SCHEMAS: Mapping[str, pa.Schema] = RAW_SCHEMAS
    CAPABILITIES: Sequence[Mapping[str, str]] = CAPABILITIES

    def __init__(
        self,
        credential: Mapping[str, str] | None = None,
        *,
        transport: Transport | None = None,
        spec_path: Path | None = None,
        now: Callable[[], datetime] | None = None,
        dataset: str | None = None,
        max_streams: int = MAX_STREAMS,
        sleep: Sleep | None = None,
        poll_timeout: float = POLL_TIMEOUT,
    ) -> None:
        self.spec: ConnectorSpec = load_spec(
            spec_path or Path(__file__).with_name("connector.yaml"), API_VERSION
        )
        self.egress_domains: frozenset[str] = self.spec.egress_domains
        self.rate_limit: RateLimitSpec = self.spec.rate_limit
        self.max_window_days: int = self.spec.stream(STREAM).max_window_days
        self._credential = dict(credential) if credential is not None else None
        self._transport = transport
        self._now = now or (lambda: datetime.now(UTC))
        self._sleep: Sleep = sleep or asyncio.sleep
        self.poll_timeout = poll_timeout
        self.max_streams = max_streams
        self._tokens: dict[bool, AccessTokens] = {}
        self._time_zones: dict[str, str] = {}
        self.dataset = dataset_of(dataset or os.environ.get(ENV_DATASET, "").strip() or NO_DATASET)
        """The dataset ``pull`` (contract suite, ``mia dev record``) reads."""
        self.read_paths: list[tuple[str, str]] = []
        """``(table, "storage" | "extract")`` of every table this connector read, in order."""

    @staticmethod
    def contract_api(host: str, status: int = 200, next_host: str | None = None) -> object:
        """The fake BigQuery APIs ``connector:contract`` drives this connector with."""
        from mia.connectors.bigquery_bridge.fake import FakeBigQueryApi

        return FakeBigQueryApi(status=status, redirect_host=next_host)

    # --- credential --------------------------------------------------------------------------------------

    def _settings(self, credential: Mapping[str, str] | None) -> Mapping[str, str]:
        chosen = credential if credential is not None else self._credential
        return chosen or {}

    def _tokens_for(self, credential: Mapping[str, str] | None, *, extract: bool = False) -> AccessTokens:
        scopes = EXTRACT_SCOPES if extract else READ_SCOPES
        if credential is not None:
            return self._from_credential(credential, scopes)
        if extract not in self._tokens:
            self._tokens[extract] = self._default_tokens(scopes)
        return self._tokens[extract]

    def _from_credential(self, credential: Mapping[str, str], scopes: tuple[str, ...]) -> AccessTokens:
        text = str(credential.get("service_account_json") or "")
        if not text.strip():
            raise AuthError("the credential needs the service account JSON key")
        return AccessTokens(load_service_account(text), self._now, scopes=scopes)

    def _default_tokens(self, scopes: tuple[str, ...]) -> AccessTokens:
        if self._credential is not None:
            return self._from_credential(self._credential, scopes)
        key_file = os.environ.get(ENV_KEY_FILE, "").strip()
        if key_file:
            account = load_service_account(Path(key_file).read_text(encoding="utf-8"))
            return AccessTokens(account, self._now, scopes=scopes)
        return AccessTokens(None, self._now, static=DOCS_TOKEN, scopes=scopes)

    def bucket(self, credential: Mapping[str, str] | None = None) -> str | None:
        """The extract fallback's bucket, when the credential names one."""
        return bucket_of(str(self._settings(credential).get("extract_bucket") or ""))

    def client(self) -> HttpClient:
        """The connection's client: paced by the declared rate limit on the network (T-03)."""
        if self._transport is None:
            return make_client(self.egress_domains, rate_limit=self.rate_limit)
        return make_client(self.egress_domains, self._transport)

    @staticmethod
    @asynccontextmanager
    async def _needs(permission: str) -> AsyncIterator[None]:
        """Re-raise a 403 as ``PermissionMissing`` naming the permission the call needs."""
        try:
            yield
        except PermissionMissing as exc:
            if exc.permission is not None:
                raise
            raise PermissionMissing(f"{exc} (needs the {permission})", permission=permission) from None

    async def _call(
        self,
        client: HttpClient,
        tokens: AccessTokens,
        method: str,
        url: str,
        permission: str,
        *,
        params: Mapping[str, str] | None = None,
        body: Mapping[str, Any] | None = None,
    ) -> Any:
        headers = {"Authorization": await tokens.bearer(client), "Accept": "application/json"}
        content = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            content = json.dumps(body, separators=(",", ":"), sort_keys=True).encode()
        async with self._needs(permission):
            response = await client.request(method, url, params=params, headers=headers, content=content)
        return _json(response.body, url.split("?", 1)[0])

    # --- metadata ----------------------------------------------------------------------------------------

    async def time_zone(self, client: HttpClient, tokens: AccessTokens, dataset: Dataset) -> str:
        """The GA4 property's reporting time zone: the credential's setting, else the Admin API's answer."""
        configured = str(self._settings(None).get("property_time_zone") or "").strip()
        if tokens.static is not None and not configured:
            return DOCS_TIME_ZONE
        if configured:
            return _zone(configured)
        prop = dataset.property_id
        if prop not in self._time_zones:
            url = f"{ADMIN_URL}/properties/{quote(prop, safe='')}"
            body = _object(await self._call(client, tokens, "GET", url, PERMISSION_PROPERTY), "GA4 property")
            zone = body.get("timeZone")
            if not isinstance(zone, str) or not zone:
                raise BadResponse(f"GA4 property {prop}: no time zone")
            self._time_zones[prop] = _zone(zone)
        return self._time_zones[prop]

    async def table_info(
        self, client: HttpClient, tokens: AccessTokens, dataset: Dataset, table: str
    ) -> TableInfo | None:
        """``tables.get`` of one export table; ``None`` when it does not exist."""
        url = (
            f"{BIGQUERY_URL}/projects/{quote(dataset.project, safe='')}/datasets/"
            f"{quote(dataset.dataset, safe='')}/tables/{quote(table, safe='')}"
        )
        try:
            body = _object(await self._call(client, tokens, "GET", url, PERMISSION_READ), f"table {table}")
        except RequestRejected as exc:
            if exc.status == 404:
                return None
            raise
        expires = body.get("expirationTime")
        return TableInfo(
            table=table,
            rows=_int(body.get("numRows", "0"), f"table {table} numRows"),
            last_modified_ms=_int(body.get("lastModifiedTime"), f"table {table} lastModifiedTime"),
            expires_ms=None if expires in (None, "") else _int(expires, f"table {table} expirationTime"),
        )

    async def dataset_expiration(
        self, client: HttpClient, tokens: AccessTokens, dataset: Dataset
    ) -> timedelta | None:
        """The dataset's default table expiration (the sandbox sets 60 days), ``None`` when tables stay."""
        url = (
            f"{BIGQUERY_URL}/projects/{quote(dataset.project, safe='')}/datasets/"
            f"{quote(dataset.dataset, safe='')}"
        )
        body = _object(await self._call(client, tokens, "GET", url, PERMISSION_READ), dataset.account)
        value = body.get("defaultTableExpirationMs")
        return (
            None if value in (None, "") else timedelta(milliseconds=_int(value, "defaultTableExpirationMs"))
        )

    # --- read path: Storage Read API ---------------------------------------------------------------------

    async def read_session(
        self,
        client: HttpClient,
        tokens: AccessTokens,
        dataset: Dataset,
        table: str,
        fields: Sequence[str] = (),
    ) -> tuple[pa.Schema | None, list[str]]:
        """A read session of ``table`` in Arrow format: its schema and stream names (none: no rows)."""
        ref = dataset.table_ref(table)
        options: dict[str, Any] = {"selectedFields": list(fields)} if fields else {}
        body = {
            "parent": f"projects/{dataset.project}",
            "readSession": {"table": ref, "dataFormat": "ARROW", "readOptions": options},
            "maxStreamCount": self.max_streams,
        }
        url = f"{READ_URL}/{'/'.join(quote(p, safe='') for p in ref.split('/'))}"
        session = _object(await self._call(client, tokens, "POST", url, PERMISSION_READ, body=body), table)
        streams = session.get("streams") or []
        if not isinstance(streams, list) or not all(
            isinstance(s, Mapping) and isinstance(s.get("name"), str) for s in streams
        ):
            raise BadResponse(f"read session of {table}: streams without names")
        names = [str(s["name"]) for s in streams]
        if not names:
            return None, []
        arrow = session.get("arrowSchema")
        if not isinstance(arrow, Mapping):
            raise BadResponse(f"read session of {table}: no Arrow schema")
        schema = read_schema(b64(arrow.get("serializedSchema"), f"{table} schema"), f"{table} schema")
        prefix = f"projects/{dataset.project}/locations/"
        if any(not n.startswith(prefix) or "/sessions/" not in n or "/streams/" not in n for n in names):
            raise BadResponse(f"read session of {table}: a stream outside the session's project")
        return schema, names

    async def read_stream(
        self, client: HttpClient, tokens: AccessTokens, stream: str, schema: pa.Schema
    ) -> list[pa.RecordBatch]:
        """Every record batch of one read stream, read again from its row offset until progress reaches 1."""
        url = f"{READ_URL}/{'/'.join(quote(p, safe='') for p in stream.split('/'))}"
        batches: list[pa.RecordBatch] = []
        offset = 0
        while True:
            answer = await self._call(
                client, tokens, "GET", url, PERMISSION_READ, params={"offset": str(offset)}
            )
            responses = answer if isinstance(answer, list) else [answer]
            done = not responses
            for item in responses:
                if not isinstance(item, Mapping):
                    raise BadResponse(f"ReadRows of {stream}: an answer is not an object")
                record = item.get("arrowRecordBatch")
                if isinstance(record, Mapping):
                    batch = read_batch(
                        b64(record.get("serializedRecordBatch"), "ReadRows"), schema, f"ReadRows of {stream}"
                    )
                    batches.append(batch)
                    offset += batch.num_rows
                progress = (item.get("stats") or {}).get("progress") or {}
                end = progress.get("atResponseEnd") if isinstance(progress, Mapping) else None
                done = end is None or float(end) >= 1.0
            if done:
                return batches

    async def read_table(
        self,
        client: HttpClient,
        tokens: AccessTokens,
        dataset: Dataset,
        table: str,
        fields: Sequence[str] = (),
    ) -> list[pa.RecordBatch]:
        """Every row of ``table`` through the Storage Read API (all streams of one session)."""
        schema, streams = await self.read_session(client, tokens, dataset, table, fields)
        batches: list[pa.RecordBatch] = []
        if schema is None:
            return batches
        for stream in streams:
            batches += await self.read_stream(client, tokens, stream, schema)
        return batches

    # --- fallback: extract job → Cloud Storage -----------------------------------------------------------

    async def extract_table(
        self,
        client: HttpClient,
        dataset: Dataset,
        table: str,
        bucket: str,
        *,
        tokens: AccessTokens | None = None,
        files: int | None = None,
    ) -> list[pa.Table]:
        """Every row of ``table`` through an extract job to Parquet files in ``bucket``, then downloaded.

        ``tokens`` default to the connector's own extract tokens; ``files`` caps the downloads (the
        connection test reads one file to prove the fallback works)."""
        tokens = tokens or self._tokens_for(None, extract=True)
        job_id = f"mia_{dataset.dataset}_{table}_{self._now().astimezone(UTC):%Y%m%dT%H%M%S%f}"
        prefix = f"{EXTRACT_PREFIX}/{dataset.project}/{dataset.dataset}/{table}/{job_id}/"
        body = {
            "jobReference": {"projectId": dataset.project, "jobId": job_id},
            "configuration": {
                "extract": {
                    "sourceTable": {
                        "projectId": dataset.project, "datasetId": dataset.dataset, "tableId": table,
                    },
                    "destinationUris": [f"gs://{bucket}/{prefix}part-*.parquet"],
                    "destinationFormat": "PARQUET",
                    "compression": "ZSTD",
                }
            },
        }  # fmt: skip
        jobs = f"{BIGQUERY_URL}/projects/{quote(dataset.project, safe='')}/jobs"
        job = _object(await self._call(client, tokens, "POST", jobs, PERMISSION_EXTRACT, body=body), job_id)
        location = str((job.get("jobReference") or {}).get("location") or "")
        waited, pause = 0.0, POLL_FIRST
        while True:
            status = job.get("status") or {}
            if not isinstance(status, Mapping):
                raise BadResponse(f"extract job {job_id}: no status")
            if status.get("state") == "DONE":
                error = status.get("errorResult")
                if isinstance(error, Mapping):
                    raise RequestRejected(
                        f"extract job {job_id} failed: {error.get('reason')}: {error.get('message')}", 400
                    )
                break
            if waited >= self.poll_timeout:
                raise NotPublished(
                    f"extract job {job_id} still running after {int(waited)} s",
                    retry_after=STILL_RUNNING_WAIT,
                )
            await self._sleep(pause)
            waited += pause
            pause = min(pause * 2, POLL_MAX)
            params = {"location": location} if location else None
            job = _object(
                await self._call(
                    client, tokens, "GET", f"{jobs}/{quote(job_id, safe='')}", PERMISSION_EXTRACT,
                    params=params,
                ),
                job_id,
            )  # fmt: skip
        names = await self._list_objects(client, tokens, bucket, prefix)
        if files is not None:
            names = names[:files]
        tables = []
        for name in names:
            url = f"{GCS_URL}/b/{quote(bucket, safe='')}/o/{quote(name, safe='')}"
            headers = {"Authorization": await tokens.bearer(client)}
            async with self._needs(PERMISSION_EXTRACT):
                response = await client.request("GET", url, params={"alt": "media"}, headers=headers)
            if not isinstance(response.body, bytes | bytearray):
                raise BadResponse(f"gs://{bucket}/{name}: not a file")
            tables.append(read_parquet(bytes(response.body), f"gs://{bucket}/{name}"))
        return tables

    async def _list_objects(
        self, client: HttpClient, tokens: AccessTokens, bucket: str, prefix: str
    ) -> list[str]:
        url = f"{GCS_URL}/b/{quote(bucket, safe='')}/o"
        params = {"prefix": prefix, "maxResults": str(LIST_PAGE), "fields": "items(name),nextPageToken"}
        names: list[str] = []
        while True:
            body = _object(
                await self._call(client, tokens, "GET", url, PERMISSION_EXTRACT, params=params), bucket
            )
            items = body.get("items") or []
            if not isinstance(items, list) or not all(
                isinstance(i, Mapping) and isinstance(i.get("name"), str) for i in items
            ):
                raise BadResponse(f"bucket {bucket}: an object without a name")
            names += [str(i["name"]) for i in items if str(i["name"]).endswith(".parquet")]
            following = body.get("nextPageToken")
            if not following:
                return sorted(names)
            params = {**params, "pageToken": str(following)}

    # --- pulls -------------------------------------------------------------------------------------------

    async def read_day(
        self, client: HttpClient, dataset: Dataset, day: date
    ) -> tuple[TableInfo, pa.RecordBatch]:
        """The export table of ``day`` as one batch of ``EVENTS_SCHEMA`` and what ``tables.get`` said."""
        tokens = self._tokens_for(None)
        table = table_id(day)
        info = await self.table_info(client, tokens, dataset, table)
        if info is None:
            today = self._now().astimezone(UTC).date()
            if day >= today - timedelta(days=NOT_EXPORTED_YET_DAYS):
                raise NotPublished(f"{dataset.account}.{table} is not exported yet")
            raise RequestRejected(
                f"{dataset.account}.{table} does not exist: the day was never exported or its table expired "
                "(the BigQuery sandbox deletes tables after 60 days)",
                404,
            )
        zone = await self.time_zone(client, tokens, dataset)
        try:
            parts: Sequence[pa.RecordBatch | pa.Table] = await self.read_table(client, tokens, dataset, table)
            self.read_paths.append((table, "storage"))
        except PermissionMissing:
            bucket = self.bucket()
            if bucket is None:
                raise
            parts = await self.extract_table(client, dataset, table, bucket)
            self.read_paths.append((table, "extract"))
        batch = sort_events(conform(parts, day, zone, f"{dataset.account}.{table}"))
        return info, batch

    async def pull_day_to_lake(
        self, client: HttpClient, writer: LakeWriter, dataset: str, day: date
    ) -> PullRecord:
        """One pull of the export table of ``day``: it replaces the dataset day in full (V-02), its revision
        is the table's ``lastModifiedTime``. Only the writer process calls this (T-01)."""
        target = dataset_of(dataset)
        info, batch = await self.read_day(client, target, day)
        meta = PullMeta(
            source=SOURCE,
            stream=STREAM,
            account_id=target.account,
            window_start=day,
            window_end=day,
            source_revision=f"{info.last_modified_ms:020d}",
            api_version=API_VERSION,
        )
        return writer.write_pull(meta, EVENTS_SCHEMA, [batch] if batch.num_rows else [])

    async def pull_days_to_lake(
        self, client: HttpClient, writer: LakeWriter, dataset: str, start: date, end: date
    ) -> list[PullRecord]:
        """One pull per day of ``[start, end]``, oldest first (the restatement window is D-1…D-3)."""
        return [
            await self.pull_day_to_lake(client, writer, dataset, first)
            for first, _ in split_window(start, end, self.max_window_days)
        ]

    async def pull(self, client: HttpClient, start: date, end: date) -> list[tuple[str, str]]:
        """``(day, "<event_timestamp>:<event_name>")`` of every event of the window's tables, read through
        the Storage Read API with the non-personal probe columns only (``connector:contract``,
        ``mia dev record``): one read session per day."""
        tokens = self._tokens_for(None)
        out: list[tuple[str, str]] = []
        for day, _ in split_window(start, end, self.max_window_days):
            for batch in await self.read_table(client, tokens, self.dataset, table_id(day), PROBE_FIELDS):
                for row in batch.to_pylist():
                    out.append((day.isoformat(), f"{row['event_timestamp']}:{row['event_name']}"))
        return out

    # --- source card -------------------------------------------------------------------------------------

    async def datasets(self, client: HttpClient, tokens: AccessTokens) -> list[Dataset]:
        """Every ``analytics_*`` dataset of every project the key sees, sorted."""
        found: list[Dataset] = []
        for project in await self._pages(client, tokens, f"{BIGQUERY_URL}/projects", "projects"):
            ref = project.get("projectReference") or {}
            pid = ref.get("projectId") if isinstance(ref, Mapping) else None
            if not isinstance(pid, str) or _PROJECT.match(pid) is None:
                continue
            url = f"{BIGQUERY_URL}/projects/{quote(pid, safe='')}/datasets"
            for item in await self._pages(client, tokens, url, "datasets"):
                dref = item.get("datasetReference") or {}
                name = dref.get("datasetId") if isinstance(dref, Mapping) else None
                if isinstance(name, str) and _DATASET.match(name):
                    found.append(Dataset(pid, name))
        return sorted(set(found), key=lambda d: (d.project, d.dataset))

    async def _pages(
        self, client: HttpClient, tokens: AccessTokens, url: str, key: str
    ) -> list[Mapping[str, Any]]:
        params = {"maxResults": str(LIST_PAGE)}
        out: list[Mapping[str, Any]] = []
        while True:
            body = _object(await self._call(client, tokens, "GET", url, PERMISSION_READ, params=params), key)
            items = body.get(key) or []
            if not isinstance(items, list) or not all(isinstance(i, Mapping) for i in items):
                raise BadResponse(f"{key}: not a list of objects")
            out += items
            following = body.get("nextPageToken")
            if not following:
                return out
            params = {**params, "pageToken": str(following)}

    async def newest_table(self, client: HttpClient, tokens: AccessTokens, dataset: Dataset) -> str | None:
        """The newest daily export table of ``dataset`` (``events_YYYYMMDD``), ``None`` before the first."""
        url = (
            f"{BIGQUERY_URL}/projects/{quote(dataset.project, safe='')}/datasets/"
            f"{quote(dataset.dataset, safe='')}/tables"
        )
        names = [
            str((t.get("tableReference") or {}).get("tableId") or "")
            for t in await self._pages(client, tokens, url, "tables")
        ]
        daily = sorted(n for n in names if re.fullmatch(rf"{TABLE_PREFIX}[0-9]{{8}}", n))
        return daily[-1] if daily else None

    async def discover(self, credential: Mapping[str, str]) -> Sequence[DiscoveredPart]:
        """Every GA4 export dataset the key sees as a ``bq_dataset`` binding."""
        tokens = self._tokens_for(credential)
        return [
            DiscoveredPart(
                selector_type=SELECTOR,
                selector_value=d.account,
                label=f"{d.account} (GA4 property {d.property_id})",
            )
            for d in await self.datasets(self.client(), tokens)
        ]

    async def test_connection(self, credential: Mapping[str, str]) -> ConnectionCheck:
        """The key (the dataset list), the newest export table of the first dataset and a read session on it
        (refused with an extract bucket set: the extract fallback, with a warning); the message carries the
        sandbox and export-limit warnings."""
        tokens = self._tokens_for(credential)
        bucket_of(str(credential.get("extract_bucket") or ""))
        client = self.client()
        found = await self.datasets(client, tokens)
        if not found:
            raise PermissionMissing(
                "the service account sees no GA4 export dataset (analytics_<property id>); enable the "
                "BigQuery "
                "export in Firebase or GA4 first",
                permission=PERMISSION_READ,
            )
        first = found[0]
        notes = [f"{len(found)} GA4 export dataset(s) visible."]
        expiration = await self.dataset_expiration(client, tokens, first)
        newest = await self.newest_table(client, tokens, first)
        if newest is None:
            notes.append(f"{first.account} has no daily export table yet (events_YYYYMMDD).")
        else:
            info = await self.table_info(client, tokens, first, newest)
            notes.append(await self._probe_read(client, tokens, credential, first, newest))
            if info is not None:
                notes += export_warnings(expiration, info)
        if newest is None and expiration is not None:
            notes += export_warnings(expiration, None)
        return ConnectionCheck(message=" ".join(notes))

    async def _probe_read(
        self,
        client: HttpClient,
        tokens: AccessTokens,
        credential: Mapping[str, str],
        dataset: Dataset,
        table: str,
    ) -> str:
        """The read path a pull of ``table`` would take: a read session, else the configured extract fallback
        (one downloaded file proves it); the note the connection test shows."""
        try:
            await self.read_session(client, tokens, dataset, table, PROBE_FIELDS)
        except PermissionMissing as refused:
            bucket = self.bucket(credential)
            if bucket is None:
                raise
            extract = self._tokens_for(credential, extract=True)
            try:
                await self.extract_table(client, dataset, table, bucket, tokens=extract, files=1)
            except PermissionMissing as failed:
                raise PermissionMissing(
                    f"the Storage Read API refused the read session ({refused}) and the extract fallback "
                    f"failed too ({failed})",
                    permission=PERMISSION_EXTRACT,
                ) from None
            return (
                f"Warning: the Storage Read API refused the read session ({refused}); "
                f"{dataset.account}.{table} is readable through the extract fallback (gs://{bucket}), which "
                "is slower and leaves the extract files in the bucket (add a lifecycle rule)."
            )
        return f"{dataset.account}.{table} is readable through the Storage Read API."


def export_warnings(expiration: timedelta | None, info: TableInfo | None) -> list[str]:
    """The warnings the panel shows for a dataset: tables that expire (the sandbox) and the 1M limit."""
    out = []
    if expiration is not None or (info is not None and info.expires_ms is not None):
        days = expiration.days if expiration is not None else None
        sandbox = expiration is not None and expiration <= SANDBOX_EXPIRATION
        out.append(
            "Warning: export tables expire"
            + (f" after {days} days" if days is not None else "")
            + (" (BigQuery sandbox)" if sandbox else "")
            + "; MIA must pull every day or the data is lost."
        )
    if info is not None and info.rows >= EXPORT_LIMIT_EVENTS:
        out.append(
            f"Warning: {info.table} has {info.rows} events; a standard GA4 property's daily export stops "
            "above "
            "1M events a day and missed days are not exported again."
        )
    return out


def _zone(name: str) -> str:
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        raise BadResponse(f"{name!r} is not an IANA time zone") from None
    return name
