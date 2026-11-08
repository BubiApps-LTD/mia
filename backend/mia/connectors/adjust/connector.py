# SPDX-License-Identifier: AGPL-3.0-only

"""C-15 Adjust (docs/connectors/adjust.md): the Report Service and the cloud storage upload of named apps.

One connection is an Adjust API token, the app tokens of the project's apps (the token sees every app of
the account, so the connection names what it may read, U-09) and, optionally, the user's own S3/GCS bucket
that Adjust's cloud storage upload writes raw CSV files to. Every pull reads one app: the app token is the
pull's account and the ``mmp_app`` binding that gives the rows their project.

- **Report Service** (``reports.py``): ``report_daily`` asks ``parquet_report`` per app and window of at
  most 31 UTC days with ``cohort_maturity``, ``attribution_source`` and ``attribution_types`` set
  explicitly; each pull replaces its app days in full (``replace_scope``), the last 14 days are read again.
- **SKAN** (P6.11): ``skad_daily`` asks the Report Service's ``skad_*`` postback counts per app, UTC day,
  network and campaign; their names come from the Filters Data endpoint (``skad_metrics``, read at the
  connection test and before every pull, never pinned). The last 40 days are read again.
- **Plan detection** (ADR-0030): Adjust publishes no plan-to-API matrix, so access is tested: one one-day
  request per app (200 → ``available``, 403 → ``plan_or_permission``; 401 stops with ``AuthError``).
  ``plan_access`` keeps the answers and ``meta.capabilities`` turns them into ``plan_detection`` rows. A
  data pull refused with 403 records the refusal and skips that app instead of failing the job; an app this
  instance saw refused is not asked again until a test call answers 200. ``skad_daily`` is tested on its
  own (a one-day request of one discovered ``skad_*`` metric; no such metric offered counts as refused).
- **History** (``history_start``): Adjust publishes no history depth. One request per app over every day
  since 2012 records the earliest day that answers; ``pull_stream_to_lake`` never asks before it.
- **Raw data** (``activities.py``): ``pull_uploads_to_lake`` lists the bucket and reads every uploaded CSV
  file of a named app not read yet, one ``raw_activities`` pull per file (``append``).
- **Errors:** 401 bad token, 403 plan or permission (above), 400 a rejected request, 429 waits
  (``RateLimited``), 5xx/504 after the client's retries is ``TransientError``.
"""

import logging
import os
import re
from collections.abc import AsyncIterator, Callable, Collection, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Final

import pyarrow as pa

from mia.connectors.adjust.activities import ACTIVITY_SCHEMA, is_upload_of, read_upload
from mia.connectors.adjust.reports import (
    ACCESS_AVAILABLE,
    ACCESS_SCHEMA,
    API_VERSION,
    APP_TOKEN,
    HISTORY_FROM,
    HISTORY_SCHEMA,
    HISTORY_START,
    PLAN_ACCESS,
    RAW_ACTIVITIES,
    REPORT_DAILY,
    REPORT_SCHEMA,
    SKAD_DAILY,
    SKAD_SCHEMA,
    Row,
    access_row,
    earliest_day,
    filters_url,
    history_row,
    json_records,
    parquet_records,
    report_rows,
    report_url,
    skad_measures,
    skad_rows,
    skad_url,
    to_batch,
)
from mia.connectors.base import (
    AuthError,
    ConnectorSpec,
    HttpClient,
    PermissionMissing,
    Transport,
    load_spec,
    make_client,
    split_window,
)
from mia.connectors.base.card import ConnectionCheck, DiscoveredPart
from mia.connectors.base.scope import PullScope
from mia.connectors.base.spec import RateLimitSpec
from mia.connectors.revenuecat.export import BucketLocation, ExportBucket, ExportObject
from mia.lake.manifest import PullRecord
from mia.lake.writer import LakeWriter, PullMeta

log = logging.getLogger(__name__)

SOURCE: Final = "adjust"
SELECTOR_TYPE: Final = "mmp_app"
PROVIDERS: Final = ("s3", "gcs")
PERMISSION: Final = "an Adjust plan with Report Service access, and a token user who can see the app"
NO_SKAD: Final = "Adjust's Filters Data endpoint offers no skad_* postback count"
PERMISSION_BUCKET: Final = "upload bucket: list and read objects"
ENV_TOKEN: Final = "MIA_ADJUST_API_TOKEN"  # noqa: S105 - an environment variable name
ENV_APPS: Final = "MIA_ADJUST_APP_TOKENS"
DOCS_TOKEN: Final = "adj-docs-token-not-a-real-token-0000"  # noqa: S105 - a fake's own token
"""A placeholder token only a fake API accepts (the contract suite and the docs fixture)."""
DOCS_APP: Final = "docsapp00001"
DOCS_OTHER_APP: Final = "xyz987uvw654"

RAW_SCHEMAS: Final[Mapping[str, pa.Schema]] = {
    REPORT_DAILY: REPORT_SCHEMA,
    SKAD_DAILY: SKAD_SCHEMA,
    RAW_ACTIVITIES: ACTIVITY_SCHEMA,
    PLAN_ACCESS: ACCESS_SCHEMA,
    HISTORY_START: HISTORY_SCHEMA,
}
"""Every declared stream's raw schema; the warehouse stands in an empty view for a stream without pulls."""

_EVIDENCE_RS: Final = "https://dev.adjust.com/en/api/rs-api/parquet"
_EVIDENCE_UPLOAD: Final = "https://help.adjust.com/en/article/cloud-storage-uploads"
_EVIDENCE_AMM: Final = "https://help.adjust.com/en/article/facebook-raw-data-reporting"
_EVIDENCE_FILTERS: Final = "https://dev.adjust.com/en/api/rs-api/filters-data"

CAPABILITIES: Final[Sequence[Mapping[str, str]]] = (
    {
        "question_type": "mmp_campaign_attribution",
        "status": "available",
        "reason": (
            "Adjust's Report Service answered for an app of this connection: installs, clicks, impressions, "
            "sessions, cost and all revenue per UTC day, network, campaign and country as Adjust attributes "
            "them (core.mmp_aggregate_daily, attribution_source dynamic)."
        ),
        "evidence": _EVIDENCE_RS,
        "plan": REPORT_DAILY,
    },
    {
        "question_type": "mmp_campaign_attribution",
        "status": "unavailable",
        "reason": (
            "Adjust refused the Report Service (403) for an app of this connection: the plan does not "
            "include API access to the report, or the token's user cannot see the app."
        ),
        "evidence": _EVIDENCE_RS,
        "plan": f"{REPORT_DAILY}:denied",
    },
    {
        "question_type": "skan_attribution",
        "status": "available",
        "reason": (
            "Adjust's Report Service answered the skad_* postback counts its Filters Data endpoint offers "
            "for an app of this connection, per UTC day, network and campaign "
            "(core.ad_apple_attribution_daily, source adjust, report skad)."
        ),
        "evidence": _EVIDENCE_FILTERS,
        "platform": "ios",
        "plan": SKAD_DAILY,
    },
    {
        "question_type": "skan_attribution",
        "status": "unavailable",
        "reason": (
            "Adjust refused the skad_* metrics (403) for an app of this connection, or its Filters Data "
            "endpoint offers none: the plan does not include them, or the token's user cannot see the app."
        ),
        "evidence": _EVIDENCE_FILTERS,
        "platform": "ios",
        "plan": f"{SKAD_DAILY}:denied",
    },
    {
        "question_type": "user_level_attribution",
        "status": "restricted",
        "reason": (
            "Adjust has no raw data pull API: installs and events per device arrive only when the user "
            "points "
            "Adjust's cloud storage upload at their own bucket and its CSV definition carries "
            "{activity_kind} and {created_at} (core.mmp_installs, core.mmp_events)."
        ),
        "evidence": _EVIDENCE_UPLOAD,
    },
    {
        "question_type": "meta_user_level_attribution",
        "status": "restricted",
        "reason": (
            "Meta-attributed rows carry campaign details only in cloud storage uploads and only after the "
            "advertiser accepted Meta's Advanced Mobile Measurement terms; MIA keeps those fields hidden "
            "from agents (meta_amm_fields) until the legal review (M-12)."
        ),
        "evidence": _EVIDENCE_AMM,
    },
    {
        "question_type": "aak_attribution",
        "status": "unavailable",
        "reason": "Adjust documents no AdAttributionKit fields in the Report Service (ADR-0030).",
        "evidence": "https://dev.adjust.com/en/api/rs-api/reports/",
        "platform": "ios",
    },
)
"""The capability entries of C-15; ``plan`` entries apply when ``plan_access`` detected that plan label."""


@dataclass(frozen=True)
class UploadResult:
    """What one upload run wrote: a pull per new file of a named app, and the files it read (the cursor)."""

    records: tuple[PullRecord, ...]
    files_read: tuple[str, ...]


def _split_apps(text: str) -> tuple[str, ...]:
    apps = tuple(dict.fromkeys(a for a in re.split(r"[\s,]+", text.strip().lower()) if a))
    bad = [a for a in apps if not APP_TOKEN.fullmatch(a)]
    if bad:
        raise AuthError(f"not an Adjust app token: {', '.join(bad)} (letters and digits, e.g. docsapp00001)")
    return apps


class AdjustConnector:
    """The C-15 connector: Adjust's Report Service and cloud storage upload for the apps of one connection."""

    id: str = SOURCE
    API_VERSION: str = API_VERSION
    RAW_SCHEMAS: Mapping[str, pa.Schema] = RAW_SCHEMAS
    CAPABILITIES: Sequence[Mapping[str, str]] = CAPABILITIES
    secret_fields: frozenset[str] = frozenset({"api_token", "export_secret"})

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
        self.max_window_days: int = self.spec.stream(REPORT_DAILY).max_window_days
        self._credential = dict(credential) if credential is not None else None
        self._transport = transport
        self._now = now or (lambda: datetime.now(UTC))
        self.denied: set[str] = set()
        """App tokens whose Report Service Adjust refused with 403 in this instance: not asked again."""
        self.skad_denied: set[str] = set()
        """App tokens whose ``skad_*`` metrics Adjust refused (or offers none) in this instance."""
        self._skad_metrics: tuple[str, ...] | None = None

    @staticmethod
    def contract_api(host: str, status: int = 200, next_host: str | None = None) -> object:
        """The fake Report Service ``connector:contract`` drives this connector with."""
        from mia.connectors.adjust.fake import FakeAdjustApi

        return FakeAdjustApi(status=status, redirect_host=next_host, account=None)

    # --- credential ------------------------------------------------------------------------------------

    def _chosen(self, credential: Mapping[str, str] | None) -> Mapping[str, str]:
        if credential is not None:
            return credential
        if self._credential is not None:
            return self._credential
        token = os.environ.get(ENV_TOKEN, "").strip()
        if token:  # ``mia dev record adjust`` without a connection
            return {"api_token": token, "app_tokens": os.environ.get(ENV_APPS, "").strip()}
        return {"api_token": DOCS_TOKEN, "app_tokens": DOCS_APP}

    def api_token(self, credential: Mapping[str, str] | None = None) -> str:
        token = str(self._chosen(credential).get("api_token") or "").strip()
        if not token:
            raise AuthError("the credential needs the Adjust API token")
        return token

    def app_tokens(self, credential: Mapping[str, str] | None = None) -> tuple[str, ...]:
        apps = _split_apps(str(self._chosen(credential).get("app_tokens") or ""))
        if not apps:
            raise AuthError("the credential names no Adjust app token")
        return apps

    def export_bucket(self, credential: Mapping[str, str] | None = None) -> ExportBucket | None:
        """The upload bucket of the credential; None when no provider is set."""
        chosen = self._chosen(credential)
        provider = str(chosen.get("export_provider") or "").strip().lower()
        if provider and provider not in PROVIDERS:
            raise AuthError(f"export_provider must be one of {', '.join(PROVIDERS)}")
        location = BucketLocation.from_credential(chosen)
        return ExportBucket(location, now=self._now) if location is not None else None

    def client(self) -> HttpClient:
        """The connection's client: paced by the declared rate limit on the network (T-03)."""
        if self._transport is None:
            return make_client(self.egress_domains, rate_limit=self.rate_limit)
        return make_client(self.egress_domains, self._transport)

    @staticmethod
    @asynccontextmanager
    async def _needs(permission: str) -> AsyncIterator[None]:
        """Re-raise a 403 as ``PermissionMissing`` naming what the call needs."""
        try:
            yield
        except PermissionMissing as exc:
            raise PermissionMissing(f"{exc} (needs {permission})", permission=permission) from None

    # --- report service --------------------------------------------------------------------------------

    async def _get(self, client: HttpClient, url: str, credential: Mapping[str, str] | None = None) -> object:
        headers = {"Authorization": f"Bearer {self.api_token(credential)}"}
        async with self._needs(PERMISSION):
            response = await client.request("GET", url, headers=headers)
        return response.body

    async def report(
        self,
        client: HttpClient,
        app: str,
        first: date,
        last: date,
        *,
        parquet: bool = True,
        credential: Mapping[str, str] | None = None,
    ) -> list[Row]:
        """The raw rows of ``app``'s Report Service for the UTC days ``[first, last]`` (one request)."""
        where = f"Adjust Report Service {app} {first}:{last}"
        body = await self._get(client, report_url(app, first, last, parquet=parquet), credential)
        records = parquet_records(body, where) if parquet else json_records(body, where)
        return report_rows(records, app, where)

    async def probe(self, client: HttpClient, app: str, credential: Mapping[str, str] | None) -> int:
        """``app``'s test call (yesterday's one-day report): 200, or 403 when Adjust refuses it."""
        yesterday = self._now().date() - timedelta(days=1)
        try:
            await self._get(
                client,
                report_url(app, yesterday, yesterday, dimensions=("day", "app_token"), metrics=("installs",)),
                credential,
            )
        except PermissionMissing:
            return 403
        return 200

    async def skad_metrics(
        self, client: HttpClient, credential: Mapping[str, str] | None = None, *, fresh: bool = False
    ) -> tuple[str, ...]:
        """The ``skad_*`` postback counts the Filters Data endpoint offers (ADR-0030); () when it refuses."""
        if self._skad_metrics is None or fresh:
            try:
                body = await self._get(client, filters_url(), credential)
            except PermissionMissing:
                return ()
            self._skad_metrics = skad_measures(body, "Adjust Filters Data")
        return self._skad_metrics

    async def probe_skad(
        self, client: HttpClient, app: str, metrics: Sequence[str], credential: Mapping[str, str] | None
    ) -> tuple[int, str | None]:
        """``app``'s ``skad_daily`` test call: yesterday's one-day request of one discovered metric; 200 with
        a detail when Filters Data offers no ``skad_*`` count (refused without a request)."""
        if not metrics:
            return 200, NO_SKAD
        yesterday = self._now().date() - timedelta(days=1)
        try:
            await self._get(client, skad_url(app, yesterday, yesterday, metrics[:1]), credential)
        except PermissionMissing:
            return 403, f"HTTP 403: Adjust refused the skad_* metrics ({PERMISSION})"
        return 200, None

    async def detect_access(
        self, client: HttpClient, credential: Mapping[str, str] | None = None
    ) -> dict[str, list[Row]]:
        """App → its ``plan_access`` rows (ADR-0030): the Report Service and ``skad_daily``; refused apps join
        ``denied`` / ``skad_denied``, answering ones leave them."""
        out: dict[str, list[Row]] = {}
        metrics = await self.skad_metrics(client, credential, fresh=True)
        for app in self.app_tokens(credential):
            status = await self.probe(client, app, credential)
            detail = None if status == 200 else f"HTTP 403: Adjust refused the Report Service ({PERMISSION})"
            skad_status, skad_detail = await self.probe_skad(client, app, metrics, credential)
            out[app] = [
                access_row(app, REPORT_DAILY, status, self._now(), detail),
                access_row(app, SKAD_DAILY, skad_status, self._now(), skad_detail, offered=bool(metrics)),
            ]
            if status == 200:
                self.denied.discard(app)
            else:
                self.denied.add(app)
            if skad_status == 200 and metrics:
                self.skad_denied.discard(app)
            else:
                self.skad_denied.add(app)
        return out

    async def history_start(self, client: HttpClient, app: str) -> Row:
        """The earliest day ``app``'s Report Service answers (Adjust publishes no history depth)."""
        asked = (HISTORY_FROM, self._now().date() - timedelta(days=1))
        url = report_url(app, *asked, dimensions=("day", "app_token"), metrics=("installs",))
        body = await self._get(client, url)
        earliest = earliest_day(parquet_records(body, f"Adjust history of {app}"), f"Adjust history of {app}")
        return history_row(app, asked, earliest, self._now())

    # --- lake ------------------------------------------------------------------------------------------

    def _meta(self, stream: str, app: str, first: date | None = None, last: date | None = None) -> PullMeta:
        return PullMeta(
            source=SOURCE,
            stream=stream,
            account_id=app,
            window_start=first,
            window_end=last,
            api_version=API_VERSION,
        )

    def _write_access(self, writer: LakeWriter, app: str, rows: Sequence[Row]) -> PullRecord:
        return writer.write_pull(self._meta(PLAN_ACCESS, app), ACCESS_SCHEMA, [to_batch(rows, ACCESS_SCHEMA)])

    async def pull_access_to_lake(self, client: HttpClient, writer: LakeWriter) -> list[PullRecord]:
        """One ``plan_access`` pull per app: the answer of its test call."""
        found = await self.detect_access(client)
        return [self._write_access(writer, app, rows) for app, rows in found.items()]

    async def pull_history_to_lake(self, client: HttpClient, writer: LakeWriter) -> list[PullRecord]:
        """One ``history_start`` pull per app answering the Report Service."""
        records = []
        for app in self.app_tokens():
            if app in self.denied:
                continue
            row = await self.history_start(client, app)
            batch = to_batch([row], HISTORY_SCHEMA)
            records.append(writer.write_pull(self._meta(HISTORY_START, app), HISTORY_SCHEMA, [batch]))
        return records

    def lake_accounts(self, scope: PullScope | None = None) -> tuple[str, ...]:
        """The lake accounts this connection's pulls write: its credential's Adjust app tokens."""
        return self.app_tokens()

    async def pull_stream_to_lake(
        self,
        client: HttpClient,
        writer: LakeWriter,
        stream: str,
        start: date,
        end: date,
        history_floor: Mapping[str, date] | None = None,
    ) -> list[PullRecord]:
        """The pulls of one stream for every app of the connection. ``report_daily`` writes one pull per app
        and window of at most 31 days, each only after its request was read in full (V-02), never before the
        app's measured ``history_floor``; an app Adjust refuses (403) is recorded in ``plan_access`` and
        skipped. Only the writer process calls this (T-01)."""
        if stream == PLAN_ACCESS:
            return await self.pull_access_to_lake(client, writer)
        if stream == HISTORY_START:
            return await self.pull_history_to_lake(client, writer)
        if stream == RAW_ACTIVITIES:
            return list((await self.pull_uploads_to_lake(client, writer)).records)
        if stream == SKAD_DAILY:
            return await self.pull_skad_to_lake(client, writer, start, end, history_floor)
        if stream != REPORT_DAILY:
            raise KeyError(f"{SOURCE} has no stream {stream!r}")
        records: list[PullRecord] = []
        for app in self.app_tokens():
            if app in self.denied:
                continue
            first_day = max(start, (history_floor or {}).get(app, start))
            if first_day > end:
                continue
            for first, last in split_window(first_day, end, self.max_window_days):
                try:
                    rows = await self.report(client, app, first, last)
                except PermissionMissing as exc:
                    records.append(self._refused(writer, app, exc))
                    break
                batches = [to_batch(rows, REPORT_SCHEMA)] if rows else []
                records.append(
                    writer.write_pull(self._meta(REPORT_DAILY, app, first, last), REPORT_SCHEMA, batches)
                )
        return records

    async def pull_skad_to_lake(
        self,
        client: HttpClient,
        writer: LakeWriter,
        start: date,
        end: date,
        history_floor: Mapping[str, date] | None = None,
    ) -> list[PullRecord]:
        """``skad_daily``: the discovered ``skad_*`` counts, one pull per app and window of at most 31 days
        (V-02); without a discovered metric nothing is asked. A 403 is recorded and the app skipped. The
        metrics are discovered again before each pull: a renamed count is asked by its new name."""
        metrics = await self.skad_metrics(client, fresh=True)
        if not metrics:
            return []
        window_days = self.spec.stream(SKAD_DAILY).max_window_days
        records: list[PullRecord] = []
        for app in self.app_tokens():
            if app in self.skad_denied:
                continue
            first_day = max(start, (history_floor or {}).get(app, start))
            if first_day > end:
                continue
            for first, last in split_window(first_day, end, window_days):
                where = f"Adjust skad_* {app} {first}:{last}"
                try:
                    body = await self._get(client, skad_url(app, first, last, metrics))
                except PermissionMissing as exc:
                    self.skad_denied.add(app)
                    log.warning("adjust %s refused the skad_* metrics: skipped (%s)", app, exc)
                    detail = f"HTTP 403: Adjust refused the skad_* metrics ({PERMISSION})"
                    row = access_row(app, SKAD_DAILY, 403, self._now(), detail)
                    records.append(self._write_access(writer, app, [row]))
                    break
                rows = skad_rows(parquet_records(body, where), app, metrics, where)
                batches = [to_batch(rows, SKAD_SCHEMA)] if rows else []
                records.append(
                    writer.write_pull(self._meta(SKAD_DAILY, app, first, last), SKAD_SCHEMA, batches)
                )
        return records

    def _refused(self, writer: LakeWriter, app: str, exc: PermissionMissing) -> PullRecord:
        """A report pull Adjust refused: the app is skipped and the refusal recorded."""
        self.denied.add(app)
        log.warning("adjust %s refused the Report Service: skipped until a test call answers (%s)", app, exc)
        detail = f"HTTP 403: Adjust refused the Report Service ({PERMISSION})"
        return self._write_access(writer, app, [access_row(app, REPORT_DAILY, 403, self._now(), detail)])

    async def list_uploads(self, client: HttpClient, bucket: ExportBucket) -> list[ExportObject]:
        """The uploaded CSV files of the connection's apps; files of other apps are never read (U-09)."""
        apps = self.app_tokens()
        async with self._needs(PERMISSION_BUCKET):
            listing = await bucket.list_exports(client)
        return [o for o in listing if is_upload_of(o.key, apps)]

    async def pull_uploads_to_lake(
        self, client: HttpClient, writer: LakeWriter, already_read: Collection[str] = ()
    ) -> UploadResult:
        """Read every uploaded file not in ``already_read`` (``ExportObject.file_id``), one pull per file
        with lines, each written only after the whole file was parsed (V-02). Only the writer calls this."""
        bucket = self.export_bucket()
        if bucket is None:
            raise AuthError("the credential configures no upload bucket")
        records: list[PullRecord] = []
        read: list[str] = []
        for obj in await self.list_uploads(client, bucket):
            if obj.file_id in already_read:
                continue
            async with self._needs(PERMISSION_BUCKET):
                data = await bucket.download(client, obj)
            rows = read_upload(obj.key, data)
            if rows:
                app = rows[0]["app_token"]
                batch = to_batch(rows, ACTIVITY_SCHEMA)
                records.append(writer.write_pull(self._meta(RAW_ACTIVITIES, app), ACTIVITY_SCHEMA, [batch]))
            read.append(obj.file_id)
        return UploadResult(tuple(records), tuple(read))

    async def pull(self, client: HttpClient, start: date, end: date) -> list[tuple[str, str]]:
        """``(day, app/network/campaign/country)`` of every Report Service row of the window
        (``connector:contract``, ``mia dev record``). It asks the JSON variant with the same parameters:
        a Parquet answer is binary and the recorder cannot redact it into a fixture."""
        out: list[tuple[str, str]] = []
        for app in self.app_tokens():
            for first, last in split_window(start, end, self.max_window_days):
                for r in await self.report(client, app, first, last, parquet=False):
                    key = "/".join(str(r[k] or "-") for k in ("network", "campaign", "country_code"))
                    out.append((r["source_date"].isoformat(), f"{app}/{key}"))
        return out

    # --- source card -----------------------------------------------------------------------------------

    async def discover(self, credential: Mapping[str, str]) -> Sequence[DiscoveredPart]:
        """Each app token of the credential as an ``mmp_app`` binding part."""
        return [
            DiscoveredPart(selector_type=SELECTOR_TYPE, selector_value=app, label=f"Adjust app {app}")
            for app in self.app_tokens(credential)
        ]

    async def test_connection(self, credential: Mapping[str, str]) -> ConnectionCheck:
        """The plan test of every app and, with a bucket, one listing page of it. Fails when Adjust refuses
        both the Report Service and its SKAN counts for every app and no bucket is configured."""
        client = self.client()
        found = await self.detect_access(client, credential)
        readable = [a for a, rows in found.items() if rows[0]["access"] == ACCESS_AVAILABLE]
        refused = [a for a in found if a not in readable]
        notes = [f"Adjust token works for {len(found)} app(s)."]
        if readable:
            notes.append(f"Report Service readable for {', '.join(readable)}.")
        if refused:
            notes.append(
                f"Report Service refused for {', '.join(refused)} (not in the plan or not allowed); "
                "tested again every day."
            )
        skan = [a for a, rows in found.items() if rows[1]["access"] == ACCESS_AVAILABLE]
        metrics = self._skad_metrics or ()
        if skan:
            notes.append(f"SKAN counts ({', '.join(metrics)}) readable for {', '.join(skan)}.")
        elif not metrics:
            notes.append("Adjust's Filters Data endpoint offers no skad_* postback count for this token.")
        bucket = self.export_bucket(credential)
        if bucket is None:
            if not readable and not skan:
                raise PermissionMissing(
                    "Adjust refused the Report Service and its SKAN counts for every app "
                    "and no upload bucket is configured",
                    permission=PERMISSION,
                )
            notes.append("No upload bucket is configured, so no raw installs or events are read.")
        else:
            apps = self.app_tokens(credential)
            async with self._needs(PERMISSION_BUCKET):
                files = await bucket.list_exports(client, limit=100)  # one listing page
            ours = [o for o in files if is_upload_of(o.key, apps)]
            notes.append(
                f"Upload bucket {bucket.location.bucket} ({bucket.location.provider}) is readable"
                + (
                    "; it holds uploads of these apps."
                    if ours
                    else "; no upload of these apps has arrived yet."
                )
            )
        return ConnectionCheck(message=" ".join(notes))
