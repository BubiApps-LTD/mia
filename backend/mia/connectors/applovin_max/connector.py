# SPDX-License-Identifier: AGPL-3.0-only

"""C-13 AppLovin MAX (docs/connectors/applovin-max.md): Revenue Reporting and User-Level Ad Revenue.

- **Credential:** the account's Report Key (``api_key`` query parameter; AppLovin has no other way to send
  it) and an optional account name that keeps two AppLovin accounts apart in the lake (default ``max``).
- **Reads** (``reports.py``): ``maxReport`` → ``revenue_daily``, one pull per window of at most 45 UTC days,
  paged with ``limit``/``offset`` under a total sort order; ``max/userAdRevenueReport`` → the CSV link of each
  app with revenue that day → ``user_revenue_daily``, one pull per UTC day holding every app's rows. Each
  pull is a ``replace_scope`` of its account days, written even with no row (V-02).
- **Retention (V-06):** both APIs serve only the last 45 days; the streams declare it
  (``retention_window_days``) so the daily gap scan re-queues a missed day before it is gone and records a
  lost one in ``meta.gaps``. A request for a day AppLovin no longer serves is refused before it is sent.
- **Model:** ``core.ad_revenue_daily`` (report ``max``) and ``core.user_ad_revenue``; the project comes from
  the ``ad_unit`` bindings.
- **T-08:** AppLovin's reporting APIs carry no version number; ``API_VERSION`` pins the MAX endpoint family
  (``/maxReport``, ``/max/userAdRevenueReport``) whose path carries it (docs/deprecations.yaml).
- **Fake API** (``fake.py``): the contract suite and the fixture scenario drive the connector through it.
"""

import os
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Final
from urllib.parse import urlencode

import pyarrow as pa

from mia.connectors.applovin_max.reports import (
    APP_COLUMNS,
    REVENUE_COLUMNS,
    REVENUE_SCHEMA,
    REVENUE_SORT,
    USER_SCHEMA,
    Row,
    report_url,
    revenue_key,
    revenue_page,
    revenue_row,
    to_batch,
    user_key,
    user_rows,
)
from mia.connectors.base import (
    AuthError,
    BadResponse,
    ConnectorError,
    ConnectorSpec,
    HttpClient,
    PermissionMissing,
    RequestRejected,
    Transport,
    load_spec,
    make_client,
    split_window,
)
from mia.connectors.base.card import ConnectionCheck, DiscoveredPart
from mia.connectors.base.scope import PullScope
from mia.connectors.base.spec import RateLimitSpec
from mia.lake.manifest import PullRecord
from mia.lake.writer import LakeWriter, PullMeta

API_VERSION: Final = "max"
"""The MAX reporting endpoint family (``/maxReport``, ``/max/userAdRevenueReport``; T-08, deprecations)."""
SOURCE: Final = "applovin_max"
API_HOST: Final = "r.applovin.com"
REVENUE_URL: Final = f"https://{API_HOST}/{API_VERSION}Report"
USER_URL: Final = f"https://{API_HOST}/{API_VERSION}/userAdRevenueReport"
PAGE_ROWS: Final = 10_000
RETENTION_DAYS: Final = 45
"""AppLovin serves the last 45 days of both reports (V-06)."""
REVENUE_STREAM: Final = "revenue_daily"
USER_STREAM: Final = "user_revenue_daily"
DEFAULT_ACCOUNT: Final = "max"

ENV_REPORT_KEY: Final = "MIA_APPLOVIN_REPORT_KEY"
ENV_ACCOUNT: Final = "MIA_APPLOVIN_ACCOUNT_NAME"
"""Where ``mia dev record applovin_max`` (no connection) reads the Report Key and the account name."""
DOCS_KEY: Final = "mia-docs-report-key-0000"
"""A placeholder Report Key only a fake API accepts (the contract suite and the docs fixture)."""

PERMISSION_REPORTS: Final = (
    "a valid Report Key of the AppLovin account (AppLovin dashboard → Account → Keys); a regenerated key "
    "replaces the old one"
)

RAW_SCHEMAS: Final[Mapping[str, pa.Schema]] = {REVENUE_STREAM: REVENUE_SCHEMA, USER_STREAM: USER_SCHEMA}
"""Every declared stream's raw schema; the warehouse stands in an empty view for a stream without pulls."""


CAPABILITIES: Final[Sequence[Mapping[str, str]]] = (
    {
        "question_type": "user_level_join",
        "status": "available",
        "reason": (
            "User-Level Ad Revenue rows carry the device advertising ID, IDFV and the app's own user ID, so "
            "ad revenue can be joined to other sources per user within the 45 days AppLovin serves."
        ),
        "evidence": "https://developers.applovin.com/en/max/reporting-apis/user-level-ad-revenue-api",
    },
    {
        "question_type": "campaign_cohort_ad_revenue",
        "status": "available",
        "reason": (
            "Ad revenue per user and day (core.user_ad_revenue); by campaign or install cohort only joined "
            "with an attribution source on the same user or device keys. Revenue Reporting itself is "
            "aggregate by app, ad unit, network and country."
        ),
        "evidence": "https://developers.applovin.com/en/max/reporting-apis/user-level-ad-revenue-api",
    },
)
"""The capability entries of C-13 for ``meta.capabilities``."""


class AppLovinMaxConnector:
    """The C-13 connector: MAX Revenue Reporting and User-Level Ad Revenue of one AppLovin account."""

    id: str = SOURCE
    API_VERSION: str = API_VERSION
    RAW_SCHEMAS: Mapping[str, pa.Schema] = RAW_SCHEMAS
    CAPABILITIES: Sequence[Mapping[str, str]] = CAPABILITIES
    secret_fields: frozenset[str] = frozenset({"report_key"})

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
        self.max_window_days: int = self.spec.stream(REVENUE_STREAM).max_window_days
        self._credential = dict(credential) if credential is not None else None
        self._transport = transport
        self._now = now or (lambda: datetime.now(UTC))
        self.page_rows = page_rows

    @staticmethod
    def contract_api(host: str, status: int = 200, next_host: str | None = None) -> object:
        """The fake MAX API ``connector:contract`` drives this connector with."""
        from mia.connectors.applovin_max.fake import FakeMaxApi

        return FakeMaxApi(status=status, redirect_host=next_host, retention_days=None)

    # --- credential --------------------------------------------------------------------------------------

    def _environment(self) -> dict[str, str] | None:
        key = os.environ.get(ENV_REPORT_KEY, "").strip()
        if not key:
            return None
        account = os.environ.get(ENV_ACCOUNT, "").strip()
        return {"report_key": key, **({"account_name": account} if account else {})}

    def _chosen(self, credential: Mapping[str, str] | None) -> Mapping[str, str]:
        if credential is not None:
            return credential
        if self._credential is not None:
            return self._credential
        return self._environment() or {"report_key": DOCS_KEY}

    def report_key(self, credential: Mapping[str, str] | None = None) -> str:
        key = str(self._chosen(credential).get("report_key") or "").strip()
        if not key:
            raise AuthError("the credential needs the AppLovin Report Key")
        return key

    def account_id(self, credential: Mapping[str, str] | None = None) -> str:
        """The lake account of the connection: the account name, else ``max``."""
        return str(self._chosen(credential).get("account_name") or "").strip() or DEFAULT_ACCOUNT

    def client(self) -> HttpClient:
        """The connection's client: paced by the declared rate limit on the network (T-03)."""
        if self._transport is None:
            return make_client(self.egress_domains, rate_limit=self.rate_limit)
        return make_client(self.egress_domains, self._transport)

    # --- requests ------------------------------------------------------------------------------------

    def oldest_served(self) -> date:
        """The oldest UTC day AppLovin still serves (V-06)."""
        return self._now().date() - timedelta(days=RETENTION_DAYS)

    def _check_retention(self, start: date) -> None:
        if start < self.oldest_served():
            raise BadResponse(
                f"AppLovin MAX serves only the last {RETENTION_DAYS} days; {start.isoformat()} is older than "
                f"{self.oldest_served().isoformat()}"
            )

    async def _get(self, client: HttpClient, url: str) -> object:
        try:
            response = await client.request("GET", url, headers={"Accept": "application/json"})
        except PermissionMissing as exc:
            if exc.permission is not None:
                raise
            raise PermissionMissing(
                f"{exc} (needs {PERMISSION_REPORTS})", permission=PERMISSION_REPORTS
            ) from None
        return response.body

    async def revenue_rows(
        self,
        client: HttpClient,
        start: date,
        end: date,
        columns: Sequence[str] = REVENUE_COLUMNS,
        credential: Mapping[str, str] | None = None,
    ) -> list[Mapping[str, Any]]:
        """Every Revenue Reporting result of ``columns`` for the UTC days ``[start, end]``, page by page."""
        key = self.report_key(credential)
        sort = [c for c in REVENUE_SORT if c in columns]
        out: list[Mapping[str, Any]] = []
        offset = 0
        while True:
            params = [
                ("api_key", key),
                ("start", start.isoformat()),
                ("end", end.isoformat()),
                ("columns", ",".join(columns)),
                ("format", "json"),
                *((f"sort_{c}", "ASC") for c in sort),
                ("limit", str(self.page_rows)),
                ("offset", str(offset)),
            ]
            page = revenue_page(await self._get(client, f"{REVENUE_URL}?{urlencode(params)}")).rows
            out += page
            if len(page) < self.page_rows:
                return out
            offset += len(page)

    async def revenue(self, client: HttpClient, start: date, end: date) -> list[Row]:
        """The ``revenue_daily`` raw rows of ``[start, end]`` (one window of at most 45 days)."""
        return sorted((revenue_row(r) for r in await self.revenue_rows(client, start, end)), key=revenue_key)

    async def apps_by_day(
        self, client: HttpClient, start: date, end: date
    ) -> dict[date, list[tuple[str, str]]]:
        """``(package name, platform)`` of every app with revenue on each day of ``[start, end]``."""
        found: dict[date, set[tuple[str, str]]] = {}
        for raw in await self.revenue_rows(client, start, end, APP_COLUMNS):
            row = revenue_row(raw)
            if row["package_name"] is None or row["platform"] is None:
                continue
            found.setdefault(row["source_date"], set()).add((row["package_name"], row["platform"].lower()))
        return {day: sorted(apps) for day, apps in found.items()}

    async def user_revenue(self, client: HttpClient, day: date, apps: Sequence[tuple[str, str]]) -> list[Row]:
        """The aggregated User-Level rows of every app in ``apps`` on ``day``."""
        key = self.report_key()
        rows: list[Row] = []
        for package_name, platform in apps:
            params = [
                ("api_key", key),
                ("date", day.isoformat()),
                ("platform", platform),
                ("application", package_name),
                ("aggregated", "true"),
            ]
            link = report_url(await self._get(client, f"{USER_URL}?{urlencode(params)}"))
            csv_body = (await client.request("GET", link, headers={"Accept": "text/csv"})).body
            rows += user_rows(csv_body, day, package_name, platform)
        return sorted(rows, key=user_key)

    # --- lake ------------------------------------------------------------------------------------------

    def _meta(self, stream: str, first: date, last: date) -> PullMeta:
        return PullMeta(
            source=SOURCE,
            stream=stream,
            account_id=self.account_id(),
            window_start=first,
            window_end=last,
            api_version=API_VERSION,
        )

    async def pull_revenue_to_lake(
        self, client: HttpClient, writer: LakeWriter, start: date, end: date
    ) -> list[PullRecord]:
        """One ``revenue_daily`` pull per window chunk of ``[start, end]``: each replaces the account days
        of its window in full, even with no row left (V-02). Only the writer process calls this (T-01)."""
        self._check_retention(start)
        records = []
        for first, last in split_window(start, end, self.spec.stream(REVENUE_STREAM).max_window_days):
            rows = await self.revenue(client, first, last)
            batches = [to_batch(rows, REVENUE_SCHEMA)] if rows else []
            records.append(
                writer.write_pull(self._meta(REVENUE_STREAM, first, last), REVENUE_SCHEMA, batches)
            )
        return records

    async def pull_user_revenue_to_lake(
        self, client: HttpClient, writer: LakeWriter, start: date, end: date
    ) -> list[PullRecord]:
        """One ``user_revenue_daily`` pull per UTC day of ``[start, end]`` holding every app with revenue that
        day; a day without such an app is an explicit empty pull (V-02). A day whose report cannot be read is
        not written and does not stop the other days; the first such error is raised after them, so the job
        fails and the daily gap scan re-queues the missing day while AppLovin still serves it (V-06)."""
        self._check_retention(start)
        apps = await self.apps_by_day(client, start, end)
        records = []
        failed: list[ConnectorError] = []
        for day, _ in split_window(start, end, 1):
            try:
                rows = await self.user_revenue(client, day, apps.get(day, []))
            except (BadResponse, RequestRejected) as exc:
                failed.append(exc)
                continue
            batches = [to_batch(rows, USER_SCHEMA)] if rows else []
            records.append(writer.write_pull(self._meta(USER_STREAM, day, day), USER_SCHEMA, batches))
        if failed:
            raise failed[0]
        return records

    def lake_accounts(self, scope: PullScope | None = None) -> tuple[str, ...]:
        """The lake account this connection's pulls write: its credential's MAX account."""
        return (self.account_id(),)

    async def pull_stream_to_lake(
        self, client: HttpClient, writer: LakeWriter, stream: str, start: date, end: date
    ) -> list[PullRecord]:
        """The pull of one declared stream (the scheduler's handler names the stream of its job)."""
        if stream == REVENUE_STREAM:
            return await self.pull_revenue_to_lake(client, writer, start, end)
        if stream == USER_STREAM:
            return await self.pull_user_revenue_to_lake(client, writer, start, end)
        raise KeyError(f"{SOURCE} has no stream {stream!r}")

    async def pull(self, client: HttpClient, start: date, end: date) -> list[tuple[str, str]]:
        """``(day, app/platform/ad unit/network/country/format)`` of every Revenue Reporting row of the window
        (``connector:contract``, ``mia dev record``): one request series per window of at most 45 days."""
        out: list[tuple[str, str]] = []
        for first, last in split_window(start, end, self.max_window_days):
            out += [
                (
                    r["source_date"].isoformat(),
                    "/".join(
                        str(r[k] or "-")
                        for k in ("package_name", "platform", "ad_unit_id", "network", "country", "ad_format")
                    ),
                )
                for r in await self.revenue(client, first, last)
            ]
        return out

    # --- source card --------------------------------------------------------------------------------

    def _recent(self) -> tuple[date, date]:
        yesterday = self._now().date() - timedelta(days=1)
        return yesterday - timedelta(days=6), yesterday

    async def discover(self, credential: Mapping[str, str]) -> Sequence[DiscoveredPart]:
        """Each MAX ad unit with revenue in the last 7 days as an ``ad_unit`` binding part, with its app."""
        client = self.client()
        columns = ("package_name", "platform", "application", "max_ad_unit_id", "max_ad_unit", "ad_format")
        units: dict[str, str] = {}
        for raw in await self.revenue_rows(client, *self._recent(), columns, credential):
            unit = str(raw.get("max_ad_unit_id") or "").strip()
            if not unit or unit in units:
                continue
            app = raw.get("application") or raw.get("package_name") or "?"
            units[unit] = (
                f"{app} ({raw.get('platform') or '?'}) / {raw.get('max_ad_unit') or unit} "
                f"({raw.get('ad_format') or '?'})"
            )
        return [DiscoveredPart("ad_unit", unit, label) for unit, label in sorted(units.items())]

    async def test_connection(self, credential: Mapping[str, str]) -> ConnectionCheck:
        """The Report Key reads the last 7 days of Revenue Reporting; names the apps and ad units it saw."""
        client = self.client()
        columns = ("package_name", "platform", "max_ad_unit_id")
        rows = await self.revenue_rows(client, *self._recent(), columns, credential)
        apps = {(r.get("package_name"), r.get("platform")) for r in rows}
        units = {r.get("max_ad_unit_id") for r in rows}
        return ConnectionCheck(
            message=(
                f"AppLovin MAX account {self.account_id(credential)} is readable: {len(apps)} app(s) and "
                f"{len(units)} ad unit(s) with revenue in the last 7 days. AppLovin keeps report data for "
                f"{RETENTION_DAYS} days only."
            )
        )
