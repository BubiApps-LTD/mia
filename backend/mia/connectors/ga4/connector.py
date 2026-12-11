# SPDX-License-Identifier: AGPL-3.0-only

"""C-06 Firebase / GA4 standard mode (docs/connectors/ga4.md, ADR-0008): Data API reports, no SDK.

- **Credential:** a service account JSON key added to each GA4 property as a Viewer. Every request carries
  a one-hour access token traded for a signed assertion with the ``analytics.readonly`` scope only (the
  Google service-account token of ``google_play.token``).
- **Properties:** the Admin API's ``accountSummaries`` lists the properties the key sees; discovery offers
  each as a ``ga4_property`` binding. A property is the connection's account of a pull (``account_id``).
- **Reports** (Data API ``v1beta`` ``runReport``, ``reports.py``): the five default report definitions, one
  lake stream each. A window is split into ``max_window_days`` chunks; each chunk is one pull written after
  its last page (``offset``/``limit``, ``rowCount``), which replaces its property days in full (V-02).
  Thresholding, sampling and ``(other)`` flags travel on every row (V-05).
- **Agent reports** (``custom.py``, P5.02): ``source_query_ga4`` definitions as ``runReport`` or the
  ``v1alpha`` ``runFunnelReport`` (``FUNNEL_API_VERSION``), one ``agent_reports`` pull per definition and
  range; ``pull_saved_reports_to_lake`` is the scheduled pull of the saved definitions on the schedule.
- **SKAN conversion value schemas** (``skan_schema.py``, P6.08): the Admin API ``v1alpha``
  (``SKAN_API_VERSION``) schema of every iOS app data stream of a property, one ``skan_cv_schemas`` snapshot
  pull per property → ``hist.conversion_value_schemas``.
- **Quota:** every request asks ``returnPropertyQuota``; the ``QuotaGuard`` refuses the next request with
  ``RateLimited`` once a budget is at its reserve, so MIA never exhausts the property's quota.
- **T-08:** ``API_VERSION`` pins the Data API; the funnel endpoint and the Admin API have their own
  constants. All are in ``docs/deprecations.yaml``.
- **Fake API** (``fake.py``): the contract suite and the fixture scenario drive the connector through it.
"""

import json
import os
import re
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from contextlib import AbstractAsyncContextManager, asynccontextmanager, nullcontext
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Final
from urllib.parse import quote

import pyarrow as pa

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
from mia.connectors.base.scope import PullScope
from mia.connectors.base.spec import RateLimitSpec
from mia.connectors.ga4.custom import (
    AGENT_SCHEMA,
    AGENT_STREAM,
    AgentReport,
    agent_account,
    funnel_answer_rows,
    funnel_body,
    load_definition,
    report_answer_rows,
    report_body,
    to_agent_batch,
)
from mia.connectors.ga4.reports import (
    DEFAULT_REPORTS,
    EVENTS_DAILY,
    REPORT_SCHEMA,
    QuotaGuard,
    ReportDef,
    Row,
    report_rows,
    request_body,
    to_report_batch,
)
from mia.connectors.ga4.skan_schema import (
    SCHEMA_ROWS,
    SKAN_API_VERSION,
    SKAN_SCHEMA_STREAM,
    STREAMS_PAGE,
    ios_streams,
    schema_path,
    schema_rows,
    streams_path,
    to_schema_batch,
)
from mia.connectors.google_play.token import AccessTokens, load_service_account
from mia.lake.manifest import PullRecord
from mia.lake.suppression import SuppressedMeanwhileError
from mia.lake.writer import LakeWriter, PullMeta

API_VERSION: Final = "v1beta"
"""Google Analytics Data API version (runReport; T-08, docs/deprecations.yaml)."""
ADMIN_API_VERSION: Final = "v1beta"
"""Google Analytics Admin API version (the property list)."""
FUNNEL_API_VERSION: Final = "v1alpha"
"""Data API version of runFunnelReport, still alpha (R-11; docs/deprecations.yaml)."""

SOURCE: Final = "ga4"
PROPERTY_SELECTOR: Final = "ga4_property"
"""The binding that names a GA4 property a scheduled pull reads (P11.14)."""
DATA_HOST: Final = "analyticsdata.googleapis.com"
ADMIN_HOST: Final = "analyticsadmin.googleapis.com"
DATA_URL: Final = f"https://{DATA_HOST}/{API_VERSION}"
ADMIN_URL: Final = f"https://{ADMIN_HOST}/{ADMIN_API_VERSION}"
FUNNEL_URL: Final = f"https://{DATA_HOST}/{FUNNEL_API_VERSION}"
SCOPES: Final = ("https://www.googleapis.com/auth/analytics.readonly",)
"""The read-only Analytics scope, nothing else (D-13)."""
PAGE_LIMIT: Final = 250_000
AGENT_WRITE_ATTEMPTS: Final = 3
"""Lake writes of one agent answer when the erasure list grows under it (``SuppressedMeanwhileError``)."""
"""runReport returns at most 250,000 rows per request."""
SUMMARIES_PAGE: Final = 200

PERMISSION_VIEWER: Final = "Viewer role on the GA4 property (Admin → Property access management)"
ENV_KEY_FILE: Final = "MIA_GA4_SERVICE_ACCOUNT_FILE"
ENV_PROPERTY: Final = "MIA_GA4_PROPERTY"
"""Where ``mia dev record ga4`` (no connection) reads the key and the property."""
DOCS_TOKEN: Final = "mia-docs-token"  # noqa: S105 - a placeholder only a fake API accepts
"""Sent when no key is configured: only a fake API accepts it (contract suite, documentation fixtures)."""
NO_PROPERTY: Final = "100000000"
_PROPERTY: Final = re.compile(r"\A(?:properties/)?([0-9]{1,20})\Z")

RAW_SCHEMAS: Final[Mapping[str, pa.Schema]] = {
    **{report.stream: REPORT_SCHEMA for report in DEFAULT_REPORTS},
    AGENT_STREAM: AGENT_SCHEMA,
    SKAN_SCHEMA_STREAM: SCHEMA_ROWS,
}
"""Every declared stream's raw schema; the warehouse stands in an empty view for a stream without pulls."""


def property_id_of(text: str) -> str:
    """The numeric property id of ``123`` or ``properties/123``; ``AuthError`` otherwise."""
    match = _PROPERTY.match(text.strip())
    if match is None:
        raise AuthError(f"{text!r} is not a GA4 property id (digits, or properties/<digits>)")
    return match.group(1)


def _json_object(body: object, where: str) -> Mapping[str, Any]:
    if isinstance(body, Mapping):
        return body
    try:
        decoded = json.loads(body) if isinstance(body, bytes | bytearray | str) else None
    except (UnicodeDecodeError, ValueError):
        decoded = None
    if not isinstance(decoded, dict):
        raise BadResponse(f"{where}: the answer is not a JSON object")
    return decoded


CAPABILITIES: Final[Sequence[Mapping[str, str]]] = (
    {
        "question_type": "aggregate_only",
        "status": "available",
        "reason": (
            "Standard mode: Data API reports answer aggregate questions by day, dimension and cohort, with "
            "GA4's thresholding, sampling and (other) flags on every row."
        ),
        "evidence": "https://developers.google.com/analytics/devguides/reporting/data/v1",
    },
    {
        "question_type": "user_level_join",
        "status": "unavailable",
        "reason": (
            "Standard mode: Data API reports are aggregated and carry no user ID, so GA4 rows cannot be "
            "joined to other sources per user. The BigQuery bridge (deep mode) carries user_pseudo_id and "
            "user_id."
        ),
        "evidence": "https://developers.google.com/analytics/devguides/reporting/data/v1/api-schema",
    },
)
"""The capability entries of C-06 for ``meta.capabilities`` (standard mode, ADR-0008)."""


@dataclass(frozen=True)
class AgentPull:
    """One agent definition pull (P15.18): its lake record and the exact rows it wrote (``AGENT_SCHEMA``).

    The batch is the rows as stored, after the erasure list dropped any (``LakeWriter.write_pull``'s
    ``stored``), never GA4's answer as delivered: a row of a person erased while the call waited to write is
    not in it (P17 review round 2). It is the call's answer also when the pull was unchanged (V-08
    ``same_as``, no file written): the delivered rows are identical by content hash and filtered by the same
    list, so the tool builds its page from it without reading the lake."""

    record: PullRecord
    batch: pa.RecordBatch


class Ga4Connector:
    """The C-06 connector: the default GA4 reports of the properties a service account sees."""

    id: str = SOURCE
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
        property_id: str | None = None,
        quota: QuotaGuard | None = None,
        page_limit: int = PAGE_LIMIT,
    ) -> None:
        self.spec: ConnectorSpec = load_spec(
            spec_path or Path(__file__).with_name("connector.yaml"), API_VERSION
        )
        self.egress_domains: frozenset[str] = self.spec.egress_domains
        self.rate_limit: RateLimitSpec = self.spec.rate_limit
        self.max_window_days: int = self.spec.stream(EVENTS_DAILY.stream).max_window_days
        self._credential = dict(credential) if credential is not None else None
        self._transport = transport
        self._now = now or (lambda: datetime.now(UTC))
        self._tokens: AccessTokens | None = None
        self.quota: QuotaGuard = quota or QuotaGuard()
        """The property quota GA4 last reported, per property (kept across the connector's pulls)."""
        self.page_limit = page_limit
        self.property_id = property_id_of(
            property_id or os.environ.get(ENV_PROPERTY, "").strip() or NO_PROPERTY
        )
        """The property ``pull`` (contract suite, ``mia dev record``) reads."""

    @staticmethod
    def contract_api(host: str, status: int = 200, next_host: str | None = None) -> object:
        """The fake GA4 APIs ``connector:contract`` drives this connector with."""
        from mia.connectors.ga4.fake import FakeGa4Api

        return FakeGa4Api(status=status, redirect_host=next_host)

    # --- credential --------------------------------------------------------------------------------------

    def _tokens_for(self, credential: Mapping[str, str] | None) -> AccessTokens:
        if credential is not None:
            return self._from_credential(credential)
        if self._tokens is None:
            self._tokens = self._default_tokens()
        return self._tokens

    def _from_credential(self, credential: Mapping[str, str]) -> AccessTokens:
        text = str(credential.get("service_account_json") or "")
        if not text.strip():
            raise AuthError("the credential needs the service account JSON key")
        return AccessTokens(load_service_account(text), self._now, scopes=SCOPES)

    def _default_tokens(self) -> AccessTokens:
        if self._credential is not None:
            return self._from_credential(self._credential)
        key_file = os.environ.get(ENV_KEY_FILE, "").strip()
        if key_file:
            account = load_service_account(Path(key_file).read_text(encoding="utf-8"))
            return AccessTokens(account, self._now, scopes=SCOPES)
        return AccessTokens(None, self._now, static=DOCS_TOKEN, scopes=SCOPES)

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

    # --- reports -----------------------------------------------------------------------------------------

    async def run_report(
        self,
        client: HttpClient,
        tokens: AccessTokens,
        property_id: str,
        report: ReportDef,
        start: date,
        end: date,
        *,
        first_page_only: bool = False,
    ) -> list[Row]:
        """The raw rows of ``report`` for ``[start, end]`` (property days), every page.

        The quota guard is asked before every request and fed from every answer (``returnPropertyQuota``).
        """
        url = f"{DATA_URL}/properties/{quote(property_id, safe='')}:runReport"
        rows: list[Row] = []
        offset = 0
        while True:
            self.quota.check(property_id, self._now())
            body = request_body(report, start, end, offset, self.page_limit)
            headers = {
                "Authorization": await tokens.bearer(client),
                "Accept": "application/json",
                "Content-Type": "application/json",
            }
            async with self._needs(PERMISSION_VIEWER):
                response = await client.request(
                    "POST", url, headers=headers, content=json.dumps(body, separators=(",", ":")).encode()
                )
            answer = _json_object(response.body, f"GA4 report {report.report_def_id}")
            self.quota.observe(property_id, answer, self._now())
            page = answer.get("rows") or []
            if not isinstance(page, list):
                raise BadResponse(f"GA4 report {report.report_def_id}: rows is not a list")
            rows += report_rows(report, property_id, answer)
            total = answer.get("rowCount", 0)
            if isinstance(total, bool) or not isinstance(total, int | str):
                raise BadResponse(f"GA4 report {report.report_def_id}: rowCount is not a number")
            offset += len(page)
            if first_page_only or not page or offset >= int(total):
                return rows

    async def pull_report_to_lake(
        self,
        client: HttpClient,
        writer: LakeWriter,
        property_id: str,
        report: ReportDef,
        start: date,
        end: date,
    ) -> list[PullRecord]:
        """One pull per ``max_window_days`` chunk of ``[start, end]``, written after its last page.

        A pull replaces the property days of its window in full, also when it has no row (V-02). Only the
        writer process calls this (T-01).
        """
        tokens, prop = self._tokens_for(None), property_id_of(property_id)
        window = self.spec.stream(report.stream).max_window_days
        records = []
        for first, last in split_window(start, end, window):
            rows = await self.run_report(client, tokens, prop, report, first, last)
            rows.sort(
                key=lambda r: (r["source_date"], r["cohort_nth_day"] or 0, r["dimensions_json"], r["metric"])
            )
            meta = PullMeta(
                source=SOURCE,
                stream=report.stream,
                account_id=prop,
                window_start=first,
                window_end=last,
                api_version=API_VERSION,
            )
            records.append(writer.write_pull(meta, REPORT_SCHEMA, [to_report_batch(rows)] if rows else []))
        return records

    async def pull_reports_to_lake(
        self,
        client: HttpClient,
        writer: LakeWriter,
        property_id: str,
        start: date,
        end: date,
        reports: Sequence[ReportDef] = DEFAULT_REPORTS,
    ) -> list[PullRecord]:
        """Every report of ``reports`` for ``[start, end]``; a quota refusal stops before the next request."""
        records: list[PullRecord] = []
        for report in reports:
            records += await self.pull_report_to_lake(client, writer, property_id, report, start, end)
        return records

    async def pull(self, client: HttpClient, start: date, end: date) -> list[tuple[str, str]]:
        """``(day, dimensions)`` of every ``events_daily`` row of the window (``connector:contract``,
        ``mia dev record``): one request series per window of at most ``max_window_days`` days."""
        tokens = self._tokens_for(None)
        out: list[tuple[str, str]] = []
        for first, last in split_window(start, end, self.max_window_days):
            for row in await self.run_report(client, tokens, self.property_id, EVENTS_DAILY, first, last):
                if row["metric"] == EVENTS_DAILY.metrics[0]:
                    out.append((row["source_date"].isoformat(), str(row["dimensions_json"])))
        return out

    # --- agent-defined reports (source_query_ga4, P5.02) -------------------------------------------------

    async def property_settings(
        self, client: HttpClient, tokens: AccessTokens, property_id: str
    ) -> tuple[str, str | None]:
        """The property's time zone and currency (Admin API ``properties/{id}``): a funnel answer has none."""
        url = f"{ADMIN_URL}/properties/{quote(property_id, safe='')}"
        headers = {"Authorization": await tokens.bearer(client), "Accept": "application/json"}
        async with self._needs(PERMISSION_VIEWER):
            response = await client.request("GET", url, headers=headers)
        body = _json_object(response.body, f"GA4 property {property_id}")
        tz, currency = body.get("timeZone"), body.get("currencyCode")
        if not isinstance(tz, str) or not tz:
            raise BadResponse(f"GA4 property {property_id}: no time zone")
        return tz, currency if isinstance(currency, str) and currency else None

    async def run_agent_report(
        self,
        client: HttpClient,
        tokens: AccessTokens,
        property_id: str,
        report: AgentReport,
        start: date,
        end: date,
        *,
        quota: QuotaGuard,
        before: Callable[[], None] = lambda: None,
        after: Callable[[Mapping[str, Any]], None] = lambda _: None,
    ) -> list[Row]:
        """The raw rows of an agent definition for ``[start, end]``: one ``runReport`` (v1beta) or
        ``runFunnelReport`` (v1alpha) request.

        ``quota`` (the tool's reserve) and ``before`` (the tool's budget) are asked before the request;
        ``after`` gets the answer (its ``propertyQuota``), also when its rows are refused as too many.
        """
        settings = None
        if report.kind == "funnel":
            settings = await self.property_settings(client, tokens, property_id)
        quota.check(property_id, self._now())
        before()
        if report.kind == "report":
            url, body = (
                f"{DATA_URL}/properties/{quote(property_id, safe='')}:runReport",
                report_body(report, start, end),
            )
        else:
            url, body = (
                f"{FUNNEL_URL}/properties/{quote(property_id, safe='')}:runFunnelReport",
                funnel_body(report, start, end),
            )
        headers = {
            "Authorization": await tokens.bearer(client),
            "Accept": "application/json",
            "Content-Type": "application/json",
        }
        async with self._needs(PERMISSION_VIEWER):
            response = await client.request(
                "POST", url, headers=headers, content=json.dumps(body, separators=(",", ":")).encode()
            )
        answer = _json_object(response.body, f"GA4 agent report {report.report_def_id}")
        quota.observe(property_id, answer, self._now())
        after(answer)
        if settings is None:
            return report_answer_rows(report, property_id, answer, start, end)
        return funnel_answer_rows(
            report, property_id, answer, start, end, time_zone=settings[0], currency=settings[1]
        )

    async def pull_agent_report_to_lake(
        self,
        client: HttpClient,
        writer: LakeWriter,
        property_id: str,
        report: AgentReport,
        today: date,
        *,
        quota: QuotaGuard,
        before: Callable[[], None] = lambda: None,
        after: Callable[[Mapping[str, Any]], None] = lambda _: None,
        admit: Callable[[], AbstractAsyncContextManager[object]] = nullcontext,
    ) -> AgentPull:
        """One pull of an agent definition over its range (account ``<property>:<report_def_id>``).

        The pull replaces that definition's answer for the same range in full, also when it has no row
        (V-02). Returns the record with the rows written (P15.18). Only the writer process calls this (T-01).
        ``admit`` is entered around the lake write only, after the report was fetched: the agent's call waits
        there for a running erasure (``mia.lake.suppression.pull_admission``, P17 review R3-1). The pull's
        ``pulled_at`` is when GA4 answered, taken before that wait, so an answer that waited never replaces a
        newer answer of the same definition and range written meanwhile (P17 review round 2).
        """
        prop = property_id_of(property_id)
        start, end = report.date_range(today)
        rows = await self.run_agent_report(
            client, self._tokens_for(None), prop, report, start, end, quota=quota, before=before, after=after
        )
        answered = writer.now()  # before the admission wait: the pull ranks by GA4's answer (P17 review r2)
        rows.sort(key=lambda r: (r["source_date"], r["dimensions_json"], r["metric"]))
        meta = PullMeta(
            source=SOURCE,
            stream=AGENT_STREAM,
            account_id=agent_account(prop, report.report_def_id),
            window_start=start,
            window_end=end,
            api_version=API_VERSION if report.kind == "report" else FUNNEL_API_VERSION,
        )
        batch = to_agent_batch(rows)
        stored: list[pa.RecordBatch] = []
        async with admit():
            for attempt in range(1, AGENT_WRITE_ATTEMPTS + 1):
                try:
                    record = writer.write_pull(
                        meta, AGENT_SCHEMA, [batch] if rows else [], pulled_at=answered, stored=stored
                    )
                    break
                except SuppressedMeanwhileError:
                    # an id of the answer went on the erasure list while it was staged; nothing was
                    # committed: write the answer (in memory) again under the grown list (root-cause round)
                    if attempt == AGENT_WRITE_ATTEMPTS:
                        raise
        return AgentPull(record, stored[0] if stored else batch.slice(0, 0))

    async def pull_saved_reports_to_lake(
        self,
        client: HttpClient,
        writer: LakeWriter,
        property_id: str,
        reports: Sequence[AgentReport],
        today: date,
        quota: QuotaGuard | None = None,
    ) -> list[PullRecord]:
        """The scheduled pull of ``agent_reports``: every saved definition of the property put on the
        schedule, under the scheduled pulls' quota guard; a quota refusal stops before the next request."""
        return [
            (
                await self.pull_agent_report_to_lake(
                    client, writer, property_id, report, today, quota=quota or self.quota
                )
            ).record
            for report in reports
        ]

    # --- SKAN conversion value schemas (P6.08) -----------------------------------------------------------

    async def _admin_get(
        self, client: HttpClient, tokens: AccessTokens, path: str, params: Mapping[str, str], where: str
    ) -> Mapping[str, Any]:
        headers = {"Authorization": await tokens.bearer(client), "Accept": "application/json"}
        async with self._needs(PERMISSION_VIEWER):
            response = await client.request(
                "GET", f"https://{ADMIN_HOST}{path}", params=dict(params), headers=headers
            )
        return _json_object(response.body, where)

    async def skan_schemas(self, client: HttpClient, tokens: AccessTokens, property_id: str) -> list[Row]:
        """The raw ``skan_cv_schemas`` rows of every iOS app data stream of ``property_id``."""
        where = f"GA4 data streams of properties/{property_id}"
        streams: list[tuple[str, str | None]] = []
        params = {"pageSize": str(STREAMS_PAGE)}
        while True:
            body = await self._admin_get(client, tokens, streams_path(property_id), params, where)
            streams += ios_streams(body, where)
            following = body.get("nextPageToken")
            if not following:
                break
            params = {**params, "pageToken": str(following)}
        rows: list[Row] = []
        for stream_id, bundle in sorted(streams):
            answer = await self._admin_get(
                client, tokens, schema_path(property_id, stream_id), {}, f"{where}: {stream_id} schema"
            )
            rows += schema_rows(answer, property_id, stream_id, bundle)
        return rows

    async def pull_skan_schemas_to_lake(
        self, client: HttpClient, writer: LakeWriter, property_id: str
    ) -> PullRecord:
        """One ``skan_cv_schemas`` snapshot pull of the property, written after every stream was read;
        an unchanged snapshot writes no file (V-08). Only the writer process calls this (T-01)."""
        prop = property_id_of(property_id)
        rows = await self.skan_schemas(client, self._tokens_for(None), prop)
        meta = PullMeta(
            source=SOURCE, stream=SKAN_SCHEMA_STREAM, account_id=prop, api_version=SKAN_API_VERSION
        )
        return writer.write_pull(meta, SCHEMA_ROWS, [to_schema_batch(rows)] if rows else [])

    # --- the app's scheduler (P11.14) --------------------------------------------------------------------

    gap_streams: frozenset[str] = frozenset(r.stream for r in DEFAULT_REPORTS)
    """The day streams the daily gap scan checks: a report pull covers exactly the days of its window."""
    bound_selector: str = PROPERTY_SELECTOR
    """Every pull reads the connection's bound GA4 properties: history is backfilled per bound property."""

    def lake_accounts(self, scope: PullScope) -> tuple[str, ...]:
        """The lake accounts this connection's report pulls write: its bound GA4 properties."""
        return tuple(property_id_of(p) for p in scope.bound(PROPERTY_SELECTOR))

    async def pull_stream_to_lake(
        self,
        client: HttpClient,
        writer: LakeWriter,
        stream: str,
        start: date,
        end: date,
        *,
        scope: PullScope | None = None,
    ) -> list[PullRecord]:
        """The scheduler's pull of one declared stream for every bound GA4 property (``ga4_property``).

        A default report reads ``[start, end]``; ``agent_reports`` runs the definitions the agent put on the
        schedule for the property (none: nothing to pull); ``skan_cv_schemas`` takes the property's snapshot.
        Only the writer process calls this (T-01).
        """
        reports = {r.stream: r for r in DEFAULT_REPORTS}
        if stream not in reports and stream not in (AGENT_STREAM, SKAN_SCHEMA_STREAM):
            raise KeyError(f"{SOURCE} has no stream {stream!r}")
        chosen = scope or PullScope()
        records: list[PullRecord] = []
        for property_id in chosen.require(PROPERTY_SELECTOR, "GA4 property"):
            if stream in reports:
                records += await self.pull_report_to_lake(
                    client, writer, property_id, reports[stream], start, end
                )
            elif stream == AGENT_STREAM:
                saved = [
                    load_definition(text) for text in chosen.scheduled_reports(property_id_of(property_id))
                ]
                today = self._now().astimezone(UTC).date()
                records += await self.pull_saved_reports_to_lake(client, writer, property_id, saved, today)
            else:
                records.append(await self.pull_skan_schemas_to_lake(client, writer, property_id))
        return records

    # --- source card -------------------------------------------------------------------------------------

    async def properties(self, client: HttpClient, tokens: AccessTokens) -> list[Row]:
        """Every GA4 property the key sees (Admin API ``accountSummaries``), sorted by property id."""
        url = f"{ADMIN_URL}/accountSummaries"
        params = {"pageSize": str(SUMMARIES_PAGE)}
        found: dict[str, Row] = {}
        while True:
            headers = {"Authorization": await tokens.bearer(client), "Accept": "application/json"}
            async with self._needs(PERMISSION_VIEWER):
                response = await client.request("GET", url, params=params, headers=headers)
            body = _json_object(response.body, "GA4 account summaries")
            summaries = body.get("accountSummaries") or []
            if not isinstance(summaries, list):
                raise BadResponse("GA4 account summaries: accountSummaries is not a list")
            for summary in summaries:
                if not isinstance(summary, Mapping):
                    raise BadResponse("GA4 account summaries: a summary is not an object")
                for prop in summary.get("propertySummaries") or []:
                    if not isinstance(prop, Mapping) or not isinstance(prop.get("property"), str):
                        raise BadResponse("GA4 account summaries: a property without its name")
                    pid = property_id_of(str(prop["property"]))
                    found.setdefault(
                        pid,
                        {
                            "property_id": pid,
                            "display_name": str(prop.get("displayName") or pid),
                            "account_name": str(summary.get("displayName") or ""),
                        },
                    )
            following = body.get("nextPageToken")
            if not following:
                return [found[k] for k in sorted(found, key=lambda p: (len(p), p))]
            params = {**params, "pageToken": str(following)}

    async def discover(self, credential: Mapping[str, str]) -> Sequence[DiscoveredPart]:
        """Every property the key sees as a ``ga4_property`` binding (its numeric id)."""
        tokens = self._tokens_for(credential)
        return [
            DiscoveredPart(
                selector_type="ga4_property",
                selector_value=str(p["property_id"]),
                label=f"{p['display_name']} (properties/{p['property_id']})",
            )
            for p in await self.properties(self.client(), tokens)
        ]

    async def test_connection(self, credential: Mapping[str, str]) -> ConnectionCheck:
        """The key (the property list), then one small report of the first property and its quota."""
        tokens = self._tokens_for(credential)
        client = self.client()
        props = await self.properties(client, tokens)
        if not props:
            raise PermissionMissing("the service account sees no GA4 property", permission=PERMISSION_VIEWER)
        first = props[0]
        day = self._now().astimezone(UTC).date() - timedelta(days=1)
        await self.run_report(
            client, tokens, str(first["property_id"]), EVENTS_DAILY, day, day, first_page_only=True
        )
        notes = [f"{len(props)} GA4 property(ies) visible; reports of {first['display_name']} are readable."]
        left = self.quota.current(str(first["property_id"]), self._now())
        if "tokensPerDay" in left:
            notes.append(f"{left['tokensPerDay']} daily quota tokens left.")
        return ConnectionCheck(message=" ".join(notes))
