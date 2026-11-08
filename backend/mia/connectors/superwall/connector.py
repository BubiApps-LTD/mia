# SPDX-License-Identifier: AGPL-3.0-only

"""C-03 Superwall (docs/connectors/superwall.md): the Query API of one organization's applications.

One connection is an organization API key with ``data:read`` and the Superwall application ids of the
project's apps (the key itself sees the whole organization, so the connection names what it may read, U-09).
Every pull reads one application: the application id is the pull's account and the ``superwall_app``
binding that gives the rows their project.

- **Streams** (``query.py``): ``events`` (``sw.events_rep``) → ``core.paywall_events``; ``transactions``
  (``open_revenue.attributed_events_by_ts_rep FINAL``) kept in raw until its columns are pinned from a real
  answer (P6.10); ``hourly_summary`` (``sw.events_hr_agg FINAL``, Superwall's own aggregation) →
  ``core.vendor_charts`` (``vendor_computed``); ``history_start``: the earliest row of each table.
- **Incremental:** hourly, every pull re-reads the last 48 hours (``restatement_days: 2``); each UTC day is
  one statement and one pull that replaces the application day in full (``replace_scope``), written only after
  every page of the day was read (V-02). Events are deduplicated by ``event_key`` in the model.
- **Backfill:** ``backfill_to_lake`` measures the history start first (Superwall publishes no retention,
  ADR-0030), records it (``history_start``) and pulls day by day from the newest day back to it, so a
  statement reads one day and stays far under the 20 GB per-query ceiling.
- **Schema check:** ``DESCRIBE TABLE`` before each pull; drift stops the stream (``SchemaDrift``).
- **Errors:** 401 bad key, 403 the key lacks ``data:read``, 404 unknown organization, 429 backs off
  (``RateLimited``), 500 is a ClickHouse error (``TransientError`` after the client's retries).
- **Paywall configuration** (``paywalls.py``, P7.14, owner decision KR4): ``pull_paywall_configs_to_lake``
  reads the campaigns (placements, audiences, variants) and paywalls of each application through the REST
  API V2 as one daily full-snapshot ``paywall_configs`` pull (``append``) → ``hist.paywall_config``; it needs
  the ``campaigns:read`` and ``paywalls:read`` scopes, and a 403 there stops only that stream (``optional``).
"""

import os
import re
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime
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
    RequestRejected,
    Transport,
    UnknownStream,
    backfill_windows,
    load_spec,
    make_client,
    split_window,
)
from mia.connectors.base.card import ConnectionCheck, DiscoveredPart
from mia.connectors.base.scope import PullScope
from mia.connectors.base.spec import RateLimitSpec
from mia.connectors.superwall.paywalls import (
    PAGE_LIMIT,
    PAYWALL_CONFIGS_SCHEMA,
    REST_API_VERSION,
    REST_BASE,
    SCOPE_CAMPAIGNS,
    SCOPE_PAYWALLS,
    campaign_rows,
    list_items,
    parse_paywall,
    sort_rows,
    unshown_rows,
    variant_paywalls,
)
from mia.connectors.superwall.paywalls import STREAM as PAYWALL_CONFIGS
from mia.connectors.superwall.query import (
    API_VERSION,
    APPLICATION_ID,
    EVENTS,
    HISTORY_SCHEMA,
    HISTORY_START,
    HOURLY_SUMMARY,
    ORGANIZATION_ID,
    SCHEMAS,
    TABLES,
    TRANSACTIONS,
    Described,
    Row,
    TableSpec,
    check_schema,
    decode,
    describe_sql,
    earliest_of,
    earliest_sql,
    event_row,
    history_row,
    hourly_rows,
    parse_describe,
    query_url,
    rows_of,
    select_sql,
    to_batch,
    transaction_row,
)
from mia.lake.manifest import PullRecord
from mia.lake.writer import LakeWriter, PullMeta

SOURCE: Final = "superwall"
SELECTOR_TYPE: Final = "superwall_app"
PAGE_ROWS: Final = 50_000
PERMISSION: Final = "organization API key with the data:read scope"
DATA_STREAMS: Final = (EVENTS, TRANSACTIONS, HOURLY_SUMMARY)
ENV_KEY: Final = "MIA_SUPERWALL_API_KEY"
ENV_ORG: Final = "MIA_SUPERWALL_ORGANIZATION_ID"
ENV_APPS: Final = "MIA_SUPERWALL_APPLICATION_IDS"
DOCS_KEY: Final = "sw_fixture_notarealkey"
DOCS_ORG: Final = "docs-org"
DOCS_APP: Final = "4021"

RAW_SCHEMAS: Final[Mapping[str, pa.Schema]] = {**SCHEMAS, PAYWALL_CONFIGS: PAYWALL_CONFIGS_SCHEMA}
"""Every declared stream's raw schema; the warehouse stands in an empty view for a stream without pulls."""

CAPABILITIES: Final[Sequence[Mapping[str, str]]] = (
    {
        "question_type": "paywall_exposure",
        "status": "available",
        "reason": (
            "Superwall's raw SDK events (sw.events_rep) list every paywall open, close and decline with "
            "the placement that presented it (core.paywall_events, provider superwall); sandbox events "
            "stay in raw."
        ),
        "evidence": "https://superwall.com/docs/dashboard/guides/query-clickhouse",
    },
)
"""The capability entries of C-03 for ``meta.capabilities``."""


def _split_apps(text: str) -> tuple[str, ...]:
    apps = tuple(dict.fromkeys(a for a in re.split(r"[\s,]+", text.strip()) if a))
    bad = [a for a in apps if not APPLICATION_ID.fullmatch(a)]
    if bad:
        raise AuthError(f"not a Superwall application id: {', '.join(bad)}")
    return apps


class SuperwallConnector:
    """The C-03 connector: Superwall's Query API for the applications of one connection."""

    id: str = SOURCE
    API_VERSION: str = API_VERSION
    RAW_SCHEMAS: Mapping[str, pa.Schema] = RAW_SCHEMAS
    CAPABILITIES: Sequence[Mapping[str, str]] = CAPABILITIES
    secret_fields: frozenset[str] = frozenset({"api_key"})
    personal_fields: frozenset[str] = frozenset({"appUserId", "originalAppUserId", "aliasId"})

    def __init__(
        self,
        credential: Mapping[str, str] | None = None,
        *,
        transport: Transport | None = None,
        spec_path: Path | None = None,
        now: Callable[[], datetime] | None = None,
        page_rows: int = PAGE_ROWS,
    ) -> None:
        self.spec: ConnectorSpec = load_spec(
            spec_path or Path(__file__).with_name("connector.yaml"), API_VERSION
        )
        self.egress_domains: frozenset[str] = self.spec.egress_domains
        self.rate_limit: RateLimitSpec = self.spec.rate_limit
        self.max_window_days: int = self.spec.stream(EVENTS).max_window_days
        self._credential = dict(credential) if credential is not None else None
        self._transport = transport
        self._now = now or (lambda: datetime.now(UTC))
        self.page_rows = page_rows

    @staticmethod
    def contract_api(host: str, status: int = 200, next_host: str | None = None) -> object:
        """The fake Query API ``connector:contract`` drives this connector with."""
        from mia.connectors.superwall.fake import FakeSuperwallApi

        return FakeSuperwallApi(status=status, redirect_host=next_host, contract=True)

    # --- credential -----------------------------------------------------------------------------------

    def _chosen(self, credential: Mapping[str, str] | None) -> Mapping[str, str]:
        if credential is not None:
            return credential
        if self._credential is not None:
            return self._credential
        key = os.environ.get(ENV_KEY, "").strip()
        if key:  # ``mia dev record superwall`` without a connection
            return {
                "api_key": key,
                "organization_id": os.environ.get(ENV_ORG, "").strip(),
                "application_ids": os.environ.get(ENV_APPS, "").strip(),
            }
        return {"api_key": DOCS_KEY, "organization_id": DOCS_ORG, "application_ids": DOCS_APP}

    def api_key(self, credential: Mapping[str, str] | None = None) -> str:
        key = str(self._chosen(credential).get("api_key") or "").strip()
        if not key:
            raise AuthError("the credential needs the Superwall organization API key")
        return key

    def organization_id(self, credential: Mapping[str, str] | None = None) -> str:
        org = str(self._chosen(credential).get("organization_id") or "").strip()
        if not ORGANIZATION_ID.fullmatch(org):
            raise AuthError("the credential needs the Superwall organization id")
        return org

    def application_ids(self, credential: Mapping[str, str] | None = None) -> tuple[str, ...]:
        apps = _split_apps(str(self._chosen(credential).get("application_ids") or ""))
        if not apps:
            raise AuthError("the credential names no Superwall application id")
        return apps

    def client(self) -> HttpClient:
        """The connection's client: paced by the declared rate limit on the network (T-03)."""
        if self._transport is None:
            return make_client(self.egress_domains, rate_limit=self.rate_limit)
        return make_client(self.egress_domains, self._transport)

    # --- requests -------------------------------------------------------------------------------------

    @staticmethod
    @asynccontextmanager
    async def _needs() -> AsyncIterator[None]:
        try:
            yield
        except PermissionMissing as exc:
            raise PermissionMissing(f"{exc} (needs an {PERMISSION})", permission=PERMISSION) from None

    async def query(
        self, client: HttpClient, sql: str, credential: Mapping[str, str] | None = None
    ) -> Mapping[str, Any]:
        """Send one read-only statement; the decoded ``FORMAT JSON`` answer."""
        headers = {
            "Authorization": f"Bearer {self.api_key(credential)}",
            "Content-Type": "text/plain; charset=utf-8",
            "Accept": "application/json",
        }
        async with self._needs():
            response = await client.request(
                "POST", query_url(self.organization_id(credential)), headers=headers, content=sql.encode()
            )
        return decode(response.body)

    async def describe(
        self, client: HttpClient, spec: TableSpec, credential: Mapping[str, str] | None = None
    ) -> Described:
        """``DESCRIBE TABLE`` checked against the stream's pinned columns (``SchemaDrift`` on drift)."""
        described = parse_describe(await self.query(client, describe_sql(spec), credential), spec)
        check_schema(spec, described)
        return described

    async def earliest(
        self, client: HttpClient, spec: TableSpec, described: Described, app: str
    ) -> datetime | None:
        """The time of the oldest row ``spec``'s table serves for ``app`` (None when it has none)."""
        body = await self.query(client, earliest_sql(spec, described, app))
        return earliest_of(body, f"earliest row of {spec.table}")

    async def table_rows(
        self, client: HttpClient, spec: TableSpec, described: Described, app: str, first: date, last: date
    ) -> list[dict[str, Any]]:
        """Every row of ``[first, last]`` of one application, page by page until a short page."""
        out: list[dict[str, Any]] = []
        offset = 0
        while True:
            sql = select_sql(spec, described, app, first, last, self.page_rows, offset)
            page = rows_of(await self.query(client, sql), spec.table)
            out += page
            if len(page) < self.page_rows:
                return out
            offset += self.page_rows

    async def stream_rows(
        self, client: HttpClient, stream: str, described: Described, app: str, first: date, last: date
    ) -> list[Row]:
        """The raw rows of one stream for one application and window."""
        spec = TABLES[stream]
        rows = await self.table_rows(client, spec, described, app, first, last)
        if stream == EVENTS:
            return [event_row(r, app) for r in rows]
        if stream == TRANSACTIONS:
            return [transaction_row(r, app) for r in rows]
        return [long for r in rows for long in hourly_rows(r, app, described)]

    # --- paywall configuration (P7.14) ---------------------------------------------------------------

    @staticmethod
    @asynccontextmanager
    async def _scope(scope: str) -> AsyncIterator[None]:
        """A 403 of the REST API names the scope; it stops only the optional configuration stream."""
        try:
            yield
        except PermissionMissing as exc:
            permission = f"organization API key with the {scope} scope"
            raise PermissionMissing(
                f"{exc} (needs an {permission})", permission=permission, optional=True
            ) from None

    async def _rest_list(
        self, client: HttpClient, path: str, scope: str, params: Mapping[str, str], *, limit: int = PAGE_LIMIT
    ) -> list[object]:
        """Every item of a REST API V2 list, following ``starting_after`` while ``has_more``."""
        headers = {"Authorization": f"Bearer {self.api_key()}", "Accept": "application/json"}
        found: list[object] = []
        after: str | None = None
        while True:
            query = {**params, "limit": str(limit)} | ({"starting_after": after} if after else {})
            async with self._scope(scope):
                body = await client.get(f"{REST_BASE}{path}", params=query, headers=headers)
            items, has_more = list_items(body, path)
            found += items
            if not has_more or not items:
                return found
            last = items[-1]
            after = str(last.get("id") or "") if isinstance(last, Mapping) else ""
            if not after:
                raise BadResponse(f"answer from {REST_BASE}{path}: the last item has no id to page from")

    async def _paywall(self, client: HttpClient, paywall_id: str) -> Mapping[str, Any] | None:
        """One paywall by id (a variant may name one the list leaves out); None when it is gone."""
        headers = {"Authorization": f"Bearer {self.api_key()}", "Accept": "application/json"}
        try:
            async with self._scope(SCOPE_PAYWALLS):
                return await client.get(f"{REST_BASE}/paywalls/{quote(paywall_id, safe='')}", headers=headers)
        except RequestRejected as exc:
            if exc.status == 404:
                return None
            raise

    async def paywall_configs(self, client: HttpClient, app: str) -> list[Row]:
        """Every live campaign's placement by variant of one application and every paywall no campaign shows,
        one row each, sorted and deduplicated."""
        live = {"application_id": app, "archived": "false"}
        campaigns = await self._rest_list(client, "/campaigns", SCOPE_CAMPAIGNS, live)
        listed = await self._rest_list(
            client, "/paywalls", SCOPE_PAYWALLS, {**live, "include_legacy_editor": "true",
                                                  "exclude_global_templates": "true"},
        )  # fmt: skip
        paywalls = {str(p["paywall_id"]): p for p in map(parse_paywall, listed)}
        shown: set[str] = set()
        for campaign in campaigns:
            shown |= variant_paywalls(campaign)
        for missing in sorted(shown - set(paywalls)):
            found = await self._paywall(client, missing)
            if found is not None:
                paywalls[missing] = parse_paywall(found)
        rows = [row for c in campaigns for row in campaign_rows(app, c, paywalls)]
        rows += unshown_rows(app, paywalls, shown)
        return sort_rows(rows)

    async def pull_paywall_configs_to_lake(self, client: HttpClient, writer: LakeWriter) -> list[PullRecord]:
        """One full-snapshot ``paywall_configs`` pull per application, written only after every page of both
        lists was read (V-02); an unchanged snapshot writes nothing (V-08). A 403 is an optional
        ``PermissionMissing`` naming the scope and writes nothing. Only the writer process calls this
        (T-01)."""
        records = []
        for app in self.application_ids():
            rows = await self.paywall_configs(client, app)
            meta = PullMeta(
                source=SOURCE, stream=PAYWALL_CONFIGS, account_id=app, api_version=REST_API_VERSION
            )
            batches = [pa.RecordBatch.from_pylist(rows, schema=PAYWALL_CONFIGS_SCHEMA)] if rows else []
            records.append(writer.write_pull(meta, PAYWALL_CONFIGS_SCHEMA, batches))
        return records

    async def _test_configuration(self, client: HttpClient, credential: Mapping[str, str], app: str) -> str:
        """One page of campaigns and of paywalls: whether the optional configuration stream is readable."""
        headers = {"Authorization": f"Bearer {self.api_key(credential)}", "Accept": "application/json"}
        try:
            for path, scope in (("/campaigns", SCOPE_CAMPAIGNS), ("/paywalls", SCOPE_PAYWALLS)):
                async with self._scope(scope):
                    body = await client.get(
                        f"{REST_BASE}{path}", params={"application_id": app, "limit": "1"}, headers=headers
                    )
                list_items(body, path)
        except PermissionMissing as exc:
            return f" Paywall configuration is not readable (optional; needs an {exc.permission})."
        return " Paywall configuration (campaigns and paywalls) is readable."

    # --- lake -----------------------------------------------------------------------------------------

    def _meta(self, stream: str, app: str, first: date | None = None, last: date | None = None) -> PullMeta:
        return PullMeta(
            source=SOURCE,
            stream=stream,
            account_id=app,
            window_start=first,
            window_end=last,
            api_version=API_VERSION,
        )

    def lake_accounts(self, scope: PullScope | None = None) -> tuple[str, ...]:
        """The lake accounts this connection's pulls write: its credential's Superwall applications."""
        return self.application_ids()

    async def pull_stream_to_lake(
        self,
        client: HttpClient,
        writer: LakeWriter,
        stream: str,
        start: date,
        end: date,
        history_floor: date | None = None,
    ) -> list[PullRecord]:
        """One pull per application and UTC day of ``[start, end]`` (clipped to ``history_floor``), each a
        ``replace_scope`` of its day written only after every page was read (V-02); ``paywall_configs`` is
        one full snapshot per application whatever the window. A stream without a pull is ``UnknownStream``.
        Only the writer process calls this (T-01)."""
        if stream == HISTORY_START:
            return await self.pull_history_to_lake(client, writer)
        if stream == PAYWALL_CONFIGS:
            return await self.pull_paywall_configs_to_lake(client, writer)
        if stream not in DATA_STREAMS:
            raise UnknownStream(f"{SOURCE} has no stream {stream!r}")
        if history_floor is not None:
            start = max(start, history_floor)
        if start > end:
            return []
        described = await self.describe(client, TABLES[stream])
        schema = SCHEMAS[stream]
        records = []
        for app in self.application_ids():
            for first, last in split_window(start, end, self.spec.stream(stream).max_window_days):
                rows = await self.stream_rows(client, stream, described, app, first, last)
                batches = [to_batch(rows, schema)] if rows else []
                records.append(writer.write_pull(self._meta(stream, app, first, last), schema, batches))
        return records

    async def history_starts(self, client: HttpClient) -> dict[str, dict[str, datetime | None]]:
        """Application → stream → earliest available row (the measured history start, ADR-0030)."""
        described = {s: await self.describe(client, TABLES[s]) for s in DATA_STREAMS}
        return {
            app: {s: await self.earliest(client, TABLES[s], described[s], app) for s in DATA_STREAMS}
            for app in self.application_ids()
        }

    def _write_history(
        self, writer: LakeWriter, starts: Mapping[str, Mapping[str, datetime | None]]
    ) -> list[PullRecord]:
        records = []
        for app, found in starts.items():
            rows = [history_row(TABLES[s], found[s]) for s in DATA_STREAMS]
            meta = self._meta(HISTORY_START, app)
            records.append(writer.write_pull(meta, HISTORY_SCHEMA, [to_batch(rows, HISTORY_SCHEMA)]))
        return records

    async def pull_history_to_lake(self, client: HttpClient, writer: LakeWriter) -> list[PullRecord]:
        """One ``history_start`` pull per application: every table's earliest row and its caveat."""
        return self._write_history(writer, await self.history_starts(client))

    async def backfill_to_lake(
        self, client: HttpClient, writer: LakeWriter, stream: str, end: date
    ) -> list[PullRecord]:
        """Measure and record the history start, then pull ``stream`` day by day from ``end`` back to the
        oldest day any application still serves (newest first); days before it are never requested."""
        if stream not in DATA_STREAMS:
            raise UnknownStream(f"{SOURCE} has no date-window stream {stream!r} to backfill")
        starts = await self.history_starts(client)
        records = self._write_history(writer, starts)
        described = await self.describe(client, TABLES[stream])
        schema = SCHEMAS[stream]
        for app in self.application_ids():
            earliest = starts[app][stream]
            if earliest is None or earliest.date() > end:
                continue
            for first, last in backfill_windows(
                earliest.date(), end, self.spec.stream(stream).max_window_days
            ):
                rows = await self.stream_rows(client, stream, described, app, first, last)
                batches = [to_batch(rows, schema)] if rows else []
                records.append(writer.write_pull(self._meta(stream, app, first, last), schema, batches))
        return records

    async def pull(self, client: HttpClient, start: date, end: date) -> list[tuple[str, str]]:
        """``(day, application:event key)`` of every event of the window (``connector:contract``,
        ``mia dev record``): the schema check, then one statement series per application and UTC day."""
        described = await self.describe(client, TABLES[EVENTS])
        out: list[tuple[str, str]] = []
        for app in self.application_ids():
            for first, last in split_window(start, end, self.max_window_days):
                for r in await self.stream_rows(client, EVENTS, described, app, first, last):
                    out.append((r["source_date"].isoformat(), f"{app}:{r['event_key']}"))
        return out

    # --- source card ----------------------------------------------------------------------------------

    async def discover(self, credential: Mapping[str, str]) -> Sequence[DiscoveredPart]:
        """Each application id of the credential as a ``superwall_app`` binding part."""
        return [
            DiscoveredPart(
                selector_type=SELECTOR_TYPE, selector_value=app, label=f"Superwall application {app}"
            )
            for app in self.application_ids(credential)
        ]

    async def test_connection(self, credential: Mapping[str, str]) -> ConnectionCheck:
        """``DESCRIBE`` every table the connection reads: the key, its ``data:read`` scope, the organization
        and the pinned columns are checked in one go; then one page of campaigns and paywalls tells whether
        the optional paywall configuration is readable."""
        client = self.client()
        for stream in DATA_STREAMS:
            await self.describe(client, TABLES[stream], credential)
        apps = self.application_ids(credential)
        configuration = await self._test_configuration(client, credential, apps[0])
        return ConnectionCheck(
            message=(
                f"Superwall organization {self.organization_id(credential)} is readable with data:read and "
                f"its tables have the expected columns; {len(apps)} application(s): {', '.join(apps)}. "
                "Superwall publishes no retention period: the first pull measures the earliest available row."
                + configuration
            )
        )
