# SPDX-License-Identifier: AGPL-3.0-only

"""C-02 Adapty (docs/connectors/adapty.md): the cloud export bucket and the Analytics Export API of one app.

One connection reads one Adapty app (keys and exports are per app); the app id is the account of every
pull and the ``adapty_app`` binding that gives the rows their project (U-09).

- **Export path** (``export.py``, main): ``pull_export_to_lake`` lists the user's S3/GCS bucket and reads
  every ``.csv`` file not read yet, one pull per file: an events file → ``events``, a paywall visits file →
  ``paywall_visits`` (``append``; overlapping daily and manual range exports are deduplicated by the
  models) → ``core.revenue_events`` and ``core.paywall_events``. A file is written only after it was
  downloaded and parsed in full (V-02); a re-written file has a new etag and is read again.
- **Analytics path** (``analytics.py``, optional): ``pull_analytics_to_lake`` asks every chart for each
  window of at most 31 days and writes one ``analytics`` pull per window (``replace_scope`` by app day),
  only after every chart of the window was read → ``core.vendor_charts`` (``vendor_computed``).
- **Plan access** (ADR-0030): the export is on every Adapty plan, so there is no plan gate; a missing
  bucket means the export is not configured. A 403 of the Analytics API stops only that optional stream.
- **The server API has no bulk list** of profiles or events, so there is no REST scan.
- **Paywall configuration** (``paywalls.py``, P7.14, owner decision KR4, optional): with the secret key,
  ``pull_paywall_configs_to_lake`` lists the app's paywalls through the server-side API and reads each one
  with its remote configs as one daily full-snapshot ``paywall_configs`` pull (``append``) →
  ``hist.paywall_config``. The public API has no placement or A/B test endpoint, so those stay NULL. A 403
  or a missing key stops only that stream (``optional``).
"""

import json
import os
from collections.abc import AsyncIterator, Callable, Collection, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Final
from urllib.parse import quote

import pyarrow as pa

from mia.connectors.adapty.analytics import (
    ANALYTICS_SCHEMA,
    ANALYTICS_URL,
    API_VERSION,
    CHARTS,
    HOST,
    parse_analytics,
    request_body,
    sort_rows,
)
from mia.connectors.adapty.export import EVENTS, PAYWALL_VISITS, SCHEMAS, read_export_file
from mia.connectors.adapty.paywalls import (
    PAGE_SIZE,
    PAYWALL_CONFIGS_SCHEMA,
    PAYWALLS_URL,
    PERMISSION_SERVER,
    SERVER_API_VERSION,
    is_deleted,
    page_of,
    paywall_id,
    paywall_row,
    sort_paywalls,
)
from mia.connectors.adapty.paywalls import STREAM as PAYWALL_CONFIGS
from mia.connectors.base import (
    AuthError,
    BadResponse,
    ConnectorSpec,
    HttpClient,
    PermissionMissing,
    Transport,
    load_spec,
    make_client,
    split_window,
)
from mia.connectors.base.card import ConnectionCheck, DiscoveredPart
from mia.connectors.base.spec import RateLimitSpec
from mia.connectors.revenuecat.export import BucketLocation, ExportBucket, ExportObject
from mia.lake.manifest import PullRecord
from mia.lake.writer import LakeWriter, PullMeta

SOURCE: Final = "adapty"
ANALYTICS_STREAM: Final = "analytics"
EXPORT_STREAMS: Final = (EVENTS, PAYWALL_VISITS)
PROVIDERS: Final = ("s3", "gcs")
EXPORT_SUFFIXES: Final = (".csv", ".csv.gz")
SELECTOR_TYPE: Final = "adapty_app"
PERMISSION_EXPORT: Final = "export bucket: list and read objects"
PERMISSION_ANALYTICS: Final = "secret API key: Analytics Export"
SECRET_KEY_ENV: Final = "MIA_ADAPTY_SECRET_KEY"  # noqa: S105 - a variable name, not a secret
"""Where ``mia dev record adapty`` (no connection) reads the key."""
_NO_KEY: Final = "no-key-configured"
"""Sent when neither a credential nor the environment names a key: only a fake API accepts it."""
_DOCS_APP: Final = "docs-app"

RAW_SCHEMAS: Final[Mapping[str, pa.Schema]] = {
    **SCHEMAS,
    ANALYTICS_STREAM: ANALYTICS_SCHEMA,
    PAYWALL_CONFIGS: PAYWALL_CONFIGS_SCHEMA,
}
"""Every declared stream's raw schema; the warehouse stands in an empty view for a stream without pulls."""

CAPABILITIES: Final[Sequence[Mapping[str, str]]] = (
    {
        "question_type": "subscription_lifecycle",
        "status": "available",
        "reason": (
            "The daily cloud export carries every subscription event of the previous UTC day with Adapty's "
            "USD and local amounts (core.revenue_events, provider adapty); history comes from manual "
            "date-range exports in the same bucket."
        ),
        "evidence": "https://adapty.io/docs/s3-exports",
    },
    {
        "question_type": "paywall_exposure",
        "status": "available",
        "reason": (
            "The export's paywall visits file lists every paywall shown with placement, paywall and A/B "
            "test revision (core.paywall_events)."
        ),
        "evidence": "https://adapty.io/docs/s3-exports",
    },
)
"""The capability entries of C-02 for ``meta.capabilities``."""

Row = dict[str, Any]


@dataclass(frozen=True)
class ExportResult:
    """What one export run wrote: a pull per new file with rows, and the files it read (the cursor)."""

    records: tuple[PullRecord, ...]
    files_read: tuple[str, ...]


def _app_id(credential: Mapping[str, str] | None) -> str:
    app = str((credential or {}).get("app_id") or "").strip()
    if credential is not None and not app:
        raise AuthError("the credential names no Adapty app_id")
    return app or _DOCS_APP


class AdaptyConnector:
    """The C-02 connector: one Adapty app's export bucket and its optional Analytics Export API."""

    id: str = SOURCE
    schedulable: bool = False
    """No ``pull_stream_to_lake`` yet: the card says "Not syncing in this version" (P14.08)."""
    API_VERSION: str = API_VERSION
    RAW_SCHEMAS: Mapping[str, pa.Schema] = RAW_SCHEMAS
    CAPABILITIES: Sequence[Mapping[str, str]] = CAPABILITIES
    secret_fields: frozenset[str] = frozenset({"secret_key", "export_secret"})

    def __init__(
        self,
        credential: Mapping[str, str] | None = None,
        *,
        transport: Transport | None = None,
        spec_path: Path | None = None,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self.spec: ConnectorSpec = load_spec(
            spec_path or Path(__file__).with_name("connector.yaml"), API_VERSION
        )
        self.egress_domains: frozenset[str] = self.spec.egress_domains
        self.rate_limit: RateLimitSpec = self.spec.rate_limit
        self.max_window_days: int = self.spec.stream(ANALYTICS_STREAM).max_window_days
        self._credential = dict(credential) if credential is not None else None
        self._transport = transport
        self._now = now

    @staticmethod
    def contract_api(host: str, status: int = 200, next_host: str | None = None) -> object:
        """The fake Analytics Export API ``connector:contract`` drives this connector with."""
        from mia.connectors.adapty.fake import FakeAdaptyApi

        return FakeAdaptyApi(status=status, redirect_host=next_host, contract=True)

    # --- credential -----------------------------------------------------------------------------------

    @property
    def app_id(self) -> str:
        return _app_id(self._credential)

    def _key(self, credential: Mapping[str, str] | None = None) -> str:
        chosen = credential if credential is not None else self._credential
        if chosen is not None:
            key = str(chosen.get("secret_key") or "").strip()
            if not key:
                raise AuthError("the credential has no secret key (needed for the Analytics Export API)")
            return key
        return os.environ.get(SECRET_KEY_ENV, "").strip() or _NO_KEY

    def client(self) -> HttpClient:
        """The connection's client: paced by the declared rate limit on the network (T-03)."""
        if self._transport is None:
            return make_client(self.egress_domains, rate_limit=self.rate_limit)
        return make_client(self.egress_domains, self._transport)

    def export_bucket(self, credential: Mapping[str, str] | None = None) -> ExportBucket | None:
        """The export bucket of the credential; None when no export provider is set."""
        chosen = credential if credential is not None else self._credential
        if chosen is None:
            return None
        provider = str(chosen.get("export_provider") or "").strip().lower()
        if provider and provider not in PROVIDERS:
            raise AuthError(f"export_provider must be one of {', '.join(PROVIDERS)}")
        location = BucketLocation.from_credential(chosen)
        return ExportBucket(location, now=self._now) if location is not None else None

    @staticmethod
    @asynccontextmanager
    async def _needs(permission: str, *, optional: bool = False) -> AsyncIterator[None]:
        """Re-raise a 403 as ``PermissionMissing`` naming what the call needs (optional for analytics)."""
        try:
            yield
        except PermissionMissing as exc:
            raise PermissionMissing(
                f"{exc} (needs {permission})", permission=permission, optional=optional
            ) from None

    # --- export path ----------------------------------------------------------------------------------

    async def list_export_files(self, client: HttpClient, bucket: ExportBucket) -> list[ExportObject]:
        async with self._needs(PERMISSION_EXPORT):
            listing = await bucket.list_exports(client)
        return [o for o in listing if o.key.lower().endswith(EXPORT_SUFFIXES)]

    async def pull_export_to_lake(
        self, client: HttpClient, writer: LakeWriter, already_read: Collection[str] = ()
    ) -> ExportResult:
        """Read every export file not in ``already_read`` (``ExportObject.file_id``), one pull per file.

        Only the writer process calls this (T-01).
        """
        bucket = self.export_bucket()
        if bucket is None:
            raise AuthError("the credential configures no export bucket")
        records: list[PullRecord] = []
        read: list[str] = []
        for obj in await self.list_export_files(client, bucket):
            if obj.file_id in already_read:
                continue
            async with self._needs(PERMISSION_EXPORT):
                data = await bucket.download(client, obj)
            kind, rows = read_export_file(obj.key, data)
            if kind is not None:
                meta = PullMeta(source=SOURCE, stream=kind, account_id=self.app_id, api_version=API_VERSION)
                schema = SCHEMAS[kind]
                batches = [pa.RecordBatch.from_pylist(rows, schema=schema)] if rows else []
                records.append(writer.write_pull(meta, schema, batches))
            read.append(obj.file_id)
        return ExportResult(tuple(records), tuple(read))

    # --- analytics path (optional) --------------------------------------------------------------------

    async def chart(
        self, client: HttpClient, chart_id: str, start: date, end: date, key: str | None = None
    ) -> list[Row]:
        """The raw rows of one chart for ``start``..``end`` (one request)."""
        key = key or self._key()
        headers = {
            "Authorization": f"Api-Key {key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Adapty-Tz": "UTC",
        }
        async with self._needs(PERMISSION_ANALYTICS, optional=True):
            response = await client.request(
                "POST", ANALYTICS_URL, headers=headers, content=request_body(chart_id, start, end)
            )
        body = response.body
        if not isinstance(body, Mapping):
            try:
                body = json.loads(body)
            except (UnicodeDecodeError, ValueError) as exc:
                raise BadResponse(f"answer from {HOST} is not JSON") from exc
        return parse_analytics(chart_id, body)

    async def analytics(
        self, client: HttpClient, start: date, end: date, charts: Sequence[str] = CHARTS
    ) -> list[tuple[tuple[date, date], list[Row]]]:
        """Every chart's rows per window of at most ``max_window_days``."""
        key = self._key()
        out = []
        for first, last in split_window(start, end, self.max_window_days):
            rows: list[Row] = []
            for chart_id in charts:
                rows += await self.chart(client, chart_id, first, last, key)
            out.append(((first, last), sort_rows(rows)))
        return out

    async def pull(self, client: HttpClient, start: date, end: date) -> list[tuple[str, str]]:
        """``(day, row key)`` of every analytics row (``connector:contract``, ``mia dev record``)."""
        found: list[tuple[str, str]] = []
        for (first, _last), rows in await self.analytics(client, start, end):
            for r in rows:
                day = r["source_date"].isoformat() if r["source_date"] is not None else ""
                found.append(
                    (
                        day,
                        f"{r['chart_id']}:{r['metric_key']}:{r['period']}:{r['segment']}:"
                        f"{first.isoformat()}:{r['item_index']}",
                    )
                )
        return found

    async def pull_analytics_to_lake(
        self,
        client: HttpClient,
        writer: LakeWriter,
        start: date,
        end: date,
        charts: Sequence[str] = CHARTS,
    ) -> list[PullRecord]:
        """One ``analytics`` pull per window, written only after every chart of the window was read."""
        records = []
        for first, last in split_window(start, end, self.max_window_days):
            ((window, rows),) = await self.analytics(client, first, last, charts)
            meta = PullMeta(
                source=SOURCE,
                stream=ANALYTICS_STREAM,
                account_id=self.app_id,
                window_start=window[0],
                window_end=window[1],
                api_version=API_VERSION,
            )
            batches = [pa.RecordBatch.from_pylist(rows, schema=ANALYTICS_SCHEMA)] if rows else []
            records.append(writer.write_pull(meta, ANALYTICS_SCHEMA, batches))
        return records

    # --- paywall configuration (P7.14, optional) -------------------------------------------------------

    def _server_key(self, credential: Mapping[str, str] | None = None) -> str:
        """The secret key for the server-side API; without one the optional stream is not configured."""
        try:
            return self._key(credential)
        except AuthError:
            raise PermissionMissing(
                f"no secret API key is configured (needs {PERMISSION_SERVER})",
                permission=PERMISSION_SERVER,
                optional=True,
            ) from None

    async def _server_get(
        self, client: HttpClient, url: str, key: str, params: Mapping[str, str] | None = None
    ) -> dict[str, Any]:
        headers = {"Authorization": f"Api-Key {key}", "Accept": "application/json"}
        async with self._needs(PERMISSION_SERVER, optional=True):
            return await client.get(url, params=params, headers=headers)

    async def paywall_configs(self, client: HttpClient, key: str | None = None) -> list[Row]:
        """Every paywall of the app that is not deleted, read one by one with its remote configs."""
        key = key or self._server_key()
        listed: list[object] = []
        number = 1
        while True:
            body = await self._server_get(
                client, PAYWALLS_URL, key, {"page[number]": str(number), "page[size]": str(PAGE_SIZE)}
            )
            items, pages = page_of(body)
            listed += items
            if number >= pages or not items:
                break
            number += 1
        rows = []
        for pid in sorted({paywall_id(i) for i in listed if not is_deleted(i)}):
            detail = await self._server_get(client, f"{PAYWALLS_URL}{quote(pid, safe='')}/", key)
            if not is_deleted(detail):
                rows.append(paywall_row(self.app_id, detail))
        return sort_paywalls(rows)

    async def pull_paywall_configs_to_lake(self, client: HttpClient, writer: LakeWriter) -> PullRecord:
        """The app's paywalls as one full-snapshot pull, written only after the last page and paywall were
        read (V-02); an unchanged snapshot writes nothing (V-08). A 403 or a missing key is an optional
        ``PermissionMissing`` and writes nothing. Only the writer process calls this (T-01)."""
        rows = await self.paywall_configs(client)
        meta = PullMeta(
            source=SOURCE, stream=PAYWALL_CONFIGS, account_id=self.app_id, api_version=SERVER_API_VERSION
        )
        batches = [pa.RecordBatch.from_pylist(rows, schema=PAYWALL_CONFIGS_SCHEMA)] if rows else []
        return writer.write_pull(meta, PAYWALL_CONFIGS_SCHEMA, batches)

    # --- source card ----------------------------------------------------------------------------------

    async def discover(self, credential: Mapping[str, str]) -> Sequence[DiscoveredPart]:
        """The one Adapty app of the credential, as an ``adapty_app`` binding."""
        app = _app_id(credential)
        return [DiscoveredPart(selector_type=SELECTOR_TYPE, selector_value=app, label=f"Adapty app {app}")]

    async def test_connection(self, credential: Mapping[str, str]) -> ConnectionCheck:
        """List the export bucket (a missing right fails) and, with a secret key, ask one chart."""
        app = _app_id(credential)
        client = self.client()
        bucket = self.export_bucket(credential)
        has_key = bool(str(credential.get("secret_key") or "").strip())
        if bucket is None and not has_key:
            raise AuthError("configure the export bucket, the secret API key or both")
        notes = [f"Adapty app {app}."]
        if bucket is not None:
            async with self._needs(PERMISSION_EXPORT):
                files = await bucket.list_exports(client, limit=100)  # one listing page
            exports = [o for o in files if o.key.lower().endswith(EXPORT_SUFFIXES)]
            notes.append(
                f"Export bucket {bucket.location.bucket} ({bucket.location.provider}) is readable"
                + (" and holds export files." if exports else "; no export file has arrived yet.")
            )
        else:
            notes.append("No export bucket is configured, so no events or paywall visits are read.")
        if has_key:
            today = datetime.now(UTC).date() if self._now is None else self._now().date()
            try:
                await self.chart(client, CHARTS[0], today, today, self._key(credential))
            except PermissionMissing:
                notes.append(
                    f"The Analytics Export API is not readable (optional; needs {PERMISSION_ANALYTICS})."
                )
            else:
                notes.append("The Analytics Export API is readable.")
            try:
                await self._server_get(client, PAYWALLS_URL, self._key(credential), {"page[size]": "1"})
            except PermissionMissing:
                notes.append(f"Paywall configuration is not readable (optional; needs {PERMISSION_SERVER}).")
            else:
                notes.append("Paywall configuration is readable.")
        return ConnectionCheck(message=" ".join(notes))
