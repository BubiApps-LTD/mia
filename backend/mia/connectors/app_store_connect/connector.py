# SPDX-License-Identifier: AGPL-3.0-only

"""C-04 App Store Connect (docs/connectors/app-store-connect.md): sales, finance, reviews and apps.

- **Credential:** a team API key (issuer id, key id, ``.p8`` private key) and the vendor number. Every
  request carries a short ES256 token (``token.py``, < 20 minutes), signed anew before it expires.
- **Sales & Trends** (``/v1/salesReports``): the daily SALES/SUMMARY, SUBSCRIPTION/SUMMARY,
  SUBSCRIPTION_EVENT/SUMMARY and SUBSCRIBER/DETAILED files (``reports.py``). A file is keyed by vendor,
  type, sub type, frequency, day and version and never changes, so each file is one pull of its stream
  (account = vendor number, window = the day) and a re-read of the same file writes nothing (V-08). HTTP 404
  is a day without a file; before the day's publication time (+ grace) it is ``NotPublished`` instead.
  SALES → ``core.store_sales``; the subscription reports stay in ``raw``.
- **Finance** (``/v1/financeReports``): the FINANCIAL report of all regions (``ZZ``) per fiscal month, one
  pull per month; raw only.
- **Reviews** (``/v1/apps/{id}/customerReviews``): newest first, down to the newest review already stored
  (``keyed_upsert`` on the review id) → ``core.store_reviews``.
- **Apps** (``/v1/apps``): the team's apps (full snapshot): discovery offers each as a ``store_app``
  binding (Apple ID); the SKU links in-app purchase sales lines to their app.
- **T-08:** the pinned version ``v1`` is the first path segment of every request; the report versions are
  constants of ``reports.py``.
- **Fake API** (``fake.py``): the contract suite and the fixture scenario drive the connector through it.
"""

import os
from collections.abc import AsyncGenerator, AsyncIterator, Callable, Mapping, Sequence
from contextlib import aclosing, asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any, Final
from urllib.parse import quote, urljoin
from zoneinfo import ZoneInfo

import pyarrow as pa
from cryptography.hazmat.primitives.asymmetric import ec

from mia.connectors.app_store_connect.reports import (
    FINANCE,
    REPORT_KINDS,
    REPORT_SCHEMA,
    REPORT_TZ,
    SALES_REPORTS,
    SALES_SUMMARY,
    ReportKind,
    decode_body,
    report_rows,
    schema_of,
    to_batch,
)
from mia.connectors.app_store_connect.token import TokenSource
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
from mia.lake.manifest import PullRecord
from mia.lake.writer import LakeWriter, PullMeta

API_VERSION: Final = "v1"
"""App Store Connect API version (T-08, docs/deprecations.yaml)."""

HOST: Final = "api.appstoreconnect.apple.com"
ORIGIN: Final = f"https://{HOST}"
BASE_URL: Final = f"{ORIGIN}/{API_VERSION}"
SOURCE: Final = "app_store_connect"
REVIEWS_STREAM: Final = "customer_reviews"
APPS_STREAM: Final = "apps"
PAGE_LIMIT: Final = 200
"""Items asked per list page (the API's maximum)."""
PUBLISHED_GRACE: Final = time(12, 0)
"""A daily report missing before 12:00 PT of the next day is not published yet (Apple targets ~08:00)."""
FINANCE_GRACE_MONTHS: Final = 2
"""A fiscal month's report missing before the start of the second month after it is not published yet."""

ROLE_SALES: Final = "Sales and Reports role"
ROLE_FINANCE: Final = "Finance role"
ROLE_REVIEWS: Final = "Customer Support role"
ROLE_APPS: Final = "App Store Connect API access to apps"

ENV_ISSUER: Final = "MIA_ASC_ISSUER_ID"
ENV_KEY_ID: Final = "MIA_ASC_KEY_ID"
ENV_KEY_FILE: Final = "MIA_ASC_PRIVATE_KEY_FILE"
ENV_VENDOR: Final = "MIA_ASC_VENDOR_NUMBER"
"""Where ``mia dev record app_store_connect`` (no connection) reads the key and the vendor number."""
_NO_VENDOR: Final = "00000000"
"""Sent when neither a credential nor the environment names a vendor: only a fake API accepts it."""

TS: Final = pa.timestamp("us", tz="UTC")
REVIEWS_SCHEMA: Final[pa.Schema] = schema_of(
    [
        ("review_id", pa.string(), False),
        ("app_id", pa.string(), False),
        ("rating", pa.int64(), True),
        ("title", pa.string(), True),
        ("body", pa.string(), True),
        ("reviewer_nickname", pa.string(), True),
        ("territory", pa.string(), True),
        ("created_at", TS, True),
        ("response_id", pa.string(), True),
        ("response_body", pa.string(), True),
        ("response_last_modified_at", TS, True),
        ("response_state", pa.string(), True),
    ]
)
"""The raw ``customer_reviews`` pull: one row per review read (the lake adds provenance, V-02)."""
APPS_SCHEMA: Final[pa.Schema] = schema_of(
    [
        ("app_id", pa.string(), False),
        ("bundle_id", pa.string(), True),
        ("name", pa.string(), True),
        ("sku", pa.string(), True),
        ("primary_locale", pa.string(), True),
    ]
)
RAW_SCHEMAS: Final[Mapping[str, pa.Schema]] = {
    **{kind.stream: REPORT_SCHEMA for kind in REPORT_KINDS},
    REVIEWS_STREAM: REVIEWS_SCHEMA,
    APPS_STREAM: APPS_SCHEMA,
}
"""Every declared stream's raw schema; the warehouse stands in an empty view for a stream without pulls."""

Row = dict[str, Any]


# --- parsing -----------------------------------------------------------------------------------------------


def _text(obj: Mapping[str, Any], key: str, where: str, *, required: bool = False) -> str | None:
    value = obj.get(key)
    if value is None or value == "":
        if required:
            raise BadResponse(f"{where}: {key} is missing")
        return None
    if isinstance(value, bool) or not isinstance(value, str | int):
        raise BadResponse(f"{where}: {key} is not text")
    return str(value)


def _instant(obj: Mapping[str, Any], key: str, where: str) -> datetime | None:
    """An ISO 8601 timestamp with an offset as an aware UTC datetime (V-03)."""
    text = _text(obj, key, where)
    if text is None:
        return None
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        raise BadResponse(f"{where}: {key} is not an ISO 8601 timestamp") from None
    if moment.tzinfo is None:
        raise BadResponse(f"{where}: {key} has no time zone")
    return moment.astimezone(UTC)


def _resource(item: object, kind: str, where: str) -> tuple[str, Mapping[str, Any]]:
    if not isinstance(item, Mapping) or item.get("type") != kind:
        raise BadResponse(f"{where}: expected {kind} resources")
    attributes = item.get("attributes") or {}
    if not isinstance(attributes, Mapping):
        raise BadResponse(f"{where}: attributes is not an object")
    return str(_text(item, "id", where, required=True)), attributes


def parse_app(item: object) -> Row:
    app_id, attrs = _resource(item, "apps", "app")
    return {
        "app_id": app_id,
        "bundle_id": _text(attrs, "bundleId", "app"),
        "name": _text(attrs, "name", "app"),
        "sku": _text(attrs, "sku", "app"),
        "primary_locale": _text(attrs, "primaryLocale", "app"),
    }


def parse_review(item: object, app_id: str, responses: Mapping[str, Mapping[str, Any]]) -> Row:
    where = "customer review"
    review_id, attrs = _resource(item, "customerReviews", where)
    rating = attrs.get("rating")
    if rating is not None and (
        isinstance(rating, bool) or not isinstance(rating, int) or not 1 <= rating <= 5
    ):
        raise BadResponse(f"{where}: rating is not 1 to 5")
    response_id: str | None = None
    relationships = item.get("relationships") if isinstance(item, Mapping) else None
    if isinstance(relationships, Mapping):
        linked = (relationships.get("response") or {}).get("data")
        if isinstance(linked, Mapping):
            response_id = _text(linked, "id", where)
    response = responses.get(response_id or "", {})
    return {
        "review_id": review_id,
        "app_id": app_id,
        "rating": rating,
        "title": _text(attrs, "title", where),
        "body": _text(attrs, "body", where),
        "reviewer_nickname": _text(attrs, "reviewerNickname", where),
        "territory": _text(attrs, "territory", where),
        "created_at": _instant(attrs, "createdDate", where),
        "response_id": response_id if response else None,
        "response_body": _text(response, "responseBody", where),
        "response_last_modified_at": _instant(response, "lastModifiedDate", where),
        "response_state": _text(response, "state", where),
    }


def _included_responses(body: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    out: dict[str, Mapping[str, Any]] = {}
    for item in body.get("included") or ():
        if isinstance(item, Mapping) and item.get("type") == "customerReviewResponses":
            rid, attrs = _resource(item, "customerReviewResponses", "review response")
            out[rid] = attrs
    return out


# --- results -----------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class ReviewsResult:
    """What one reviews pull wrote and the newest review id it saw (the caller's cursor)."""

    record: PullRecord
    newest_id: str | None


def fiscal_months(start: date, end: date) -> list[date]:
    """The first day of every month label from ``start``'s month to ``end``'s month."""
    months = []
    cur = start.replace(day=1)
    while cur <= end:
        months.append(cur)
        cur = (cur + timedelta(days=32)).replace(day=1)
    return months


# --- connector ---------------------------------------------------------------------------------------------


class AppStoreConnectConnector:
    """The C-04 connector: report files, reviews and apps of one App Store Connect team."""

    id: str = SOURCE
    API_VERSION: str = API_VERSION
    RAW_SCHEMAS: Mapping[str, pa.Schema] = RAW_SCHEMAS
    personal_fields: frozenset[str] = frozenset({"subscriber_id", "reviewernickname"})
    """Recorded fixtures pseudonymise Apple's Subscriber ID column and reviewer nicknames."""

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
        self.max_window_days: int = self.spec.stream(SALES_SUMMARY.stream).max_window_days
        self._credential = dict(credential) if credential is not None else None
        self._transport = transport
        self._now = now or (lambda: datetime.now(UTC))
        self._tokens: TokenSource | None = None

    @staticmethod
    def contract_api(host: str, status: int = 200, next_host: str | None = None) -> object:
        """The fake App Store Connect API ``connector:contract`` drives this connector with."""
        from mia.connectors.app_store_connect.fake import FakeAppStoreConnectApi

        return FakeAppStoreConnectApi(host=host, status=status, redirect_host=next_host)

    # --- credential ----------------------------------------------------------------------------------

    def _tokens_for(self, credential: Mapping[str, str] | None) -> TokenSource:
        if credential is not None:
            return TokenSource.from_credential(credential, self._now)
        if self._tokens is None:
            self._tokens = self._default_tokens()
        return self._tokens

    def _default_tokens(self) -> TokenSource:
        if self._credential is not None:
            return TokenSource.from_credential(self._credential, self._now)
        key_file = os.environ.get(ENV_KEY_FILE, "").strip()
        if key_file:
            return TokenSource.from_credential(
                {
                    "issuer_id": os.environ.get(ENV_ISSUER, ""),
                    "key_id": os.environ.get(ENV_KEY_ID, ""),
                    "private_key": Path(key_file).read_text(encoding="utf-8"),
                },
                self._now,
            )
        # no key configured: a throwaway key that only a fake API accepts (contract, docs fixtures)
        return TokenSource(
            "00000000-0000-0000-0000-000000000000", "NOKEY00000", ec.generate_private_key(ec.SECP256R1()),
            self._now,
        )  # fmt: skip

    def _vendor(self, credential: Mapping[str, str] | None = None) -> str:
        chosen = credential if credential is not None else self._credential
        if chosen is not None:
            vendor = str(chosen.get("vendor_number") or "").strip()
            if not vendor:
                raise AuthError("the credential has no vendor number")
            return vendor
        return os.environ.get(ENV_VENDOR, "").strip() or _NO_VENDOR

    def client(self) -> HttpClient:
        """The connection's client: paced by the declared rate limit on the network (T-03)."""
        if self._transport is None:
            return make_client(self.egress_domains, rate_limit=self.rate_limit)
        return make_client(self.egress_domains, self._transport)

    @staticmethod
    @asynccontextmanager
    async def _needs(permission: str) -> AsyncIterator[None]:
        """Re-raise a 403 as ``PermissionMissing`` naming the role the call needs."""
        try:
            yield
        except PermissionMissing as exc:
            if exc.permission is not None:
                raise
            raise PermissionMissing(f"{exc} (needs the {permission})", permission=permission) from None

    # --- report files ----------------------------------------------------------------------------------

    def _published_until(self, kind: ReportKind, label: date) -> datetime:
        """Until when a missing file of ``label`` means "not published yet" rather than "no data"."""
        if kind is FINANCE:
            year, month = label.year, label.month + FINANCE_GRACE_MONTHS
            year, month = year + (month - 1) // 12, (month - 1) % 12 + 1
            return datetime(year, month, 1, tzinfo=ZoneInfo(REPORT_TZ))
        return datetime.combine(label + timedelta(days=1), PUBLISHED_GRACE, tzinfo=ZoneInfo(REPORT_TZ))

    async def fetch_report(
        self, client: HttpClient, kind: ReportKind, label: date, tokens: TokenSource, vendor: str
    ) -> list[Row]:
        """The raw rows of one report file (``label``: the day, or the fiscal month's first day)."""
        period = label.strftime("%Y-%m") if kind is FINANCE else label.isoformat()
        params = {
            "filter[frequency]": kind.frequency,
            "filter[reportDate]": period,
            "filter[reportType]": kind.report_type,
            "filter[vendorNumber]": vendor,
        }
        if kind.sub_type:
            params["filter[reportSubType]"] = kind.sub_type
        if kind.version is not None:
            params["filter[version]"] = kind.version
        if kind.region_code is not None:
            params = {k: v for k, v in params.items() if k != "filter[frequency]"}
            params["filter[regionCode]"] = kind.region_code
        headers = {"Authorization": tokens.bearer(), "Accept": "application/a-gzip, application/json"}
        role = ROLE_FINANCE if kind is FINANCE else ROLE_SALES
        try:
            async with self._needs(role):
                response = await client.request(
                    "GET", f"{BASE_URL}/{kind.endpoint}", params=params, headers=headers
                )
        except RequestRejected as exc:
            if exc.status != 404:
                raise
            until = self._published_until(kind, label)
            moment = self._now()
            if moment < until:
                raise NotPublished(
                    f"{kind.report_type} {period} is not published yet", retry_after=until - moment
                ) from None
            return []  # no file: no sales (or no subscriptions) that day
        where = f"{kind.report_type} {period}"
        text = decode_body(response.body, where)
        return report_rows(kind, text, label, where, period if kind is FINANCE else None)

    async def pull_reports_to_lake(
        self,
        client: HttpClient,
        writer: LakeWriter,
        start: date,
        end: date,
        kinds: Sequence[ReportKind] = SALES_REPORTS,
    ) -> list[PullRecord]:
        """One pull per report file of ``[start, end]``: per kind, per day, oldest first (V-02, V-08).

        A day without a file is an explicit ``empty`` pull; a re-read of an unchanged file writes nothing.
        Only the writer process calls this (T-01).
        """
        tokens, vendor = self._tokens_for(None), self._vendor()
        records = []
        for kind in kinds:
            if kind is FINANCE:
                raise ValueError("the financial report is pulled with pull_finance_to_lake")
            for day, _ in split_window(start, end, 1):
                rows = await self.fetch_report(client, kind, day, tokens, vendor)
                records.append(self._write(writer, kind, vendor, day, day, rows))
        return records

    async def pull_finance_to_lake(
        self, client: HttpClient, writer: LakeWriter, start: date, end: date
    ) -> list[PullRecord]:
        """One pull per fiscal month label of ``[start, end]``; the month's first day is its source_date."""
        tokens, vendor = self._tokens_for(None), self._vendor()
        records = []
        for month in fiscal_months(start, end):
            rows = await self.fetch_report(client, FINANCE, month, tokens, vendor)
            records.append(self._write(writer, FINANCE, vendor, month, month, rows))
        return records

    @staticmethod
    def _write(
        writer: LakeWriter, kind: ReportKind, vendor: str, start: date, end: date, rows: list[Row]
    ) -> PullRecord:
        meta = PullMeta(
            source=SOURCE,
            stream=kind.stream,
            account_id=vendor,
            window_start=start,
            window_end=end,
            api_version=API_VERSION,
        )
        return writer.write_pull(meta, REPORT_SCHEMA, [to_batch(rows)] if rows else [])

    async def pull(self, client: HttpClient, start: date, end: date) -> list[tuple[str, str]]:
        """``(day, SALES:day:line)`` of every SALES line of the window (``connector:contract``, ``mia dev
        record``): one request per day."""
        tokens, vendor = self._tokens_for(None), self._vendor()
        out: list[tuple[str, str]] = []
        for day, _ in split_window(start, end, self.max_window_days):
            for row in await self.fetch_report(client, SALES_SUMMARY, day, tokens, vendor):
                out.append((day.isoformat(), f"SALES:{day.isoformat()}:{row['line_number']}"))
        return out

    # --- JSON:API lists --------------------------------------------------------------------------------

    async def _pages(
        self,
        client: HttpClient,
        tokens: TokenSource,
        path: str,
        params: Mapping[str, str],
        permission: str,
    ) -> AsyncGenerator[Mapping[str, Any]]:
        """Every page of a list endpoint, following ``links.next`` to the end."""
        url: str | None = f"{BASE_URL}{path}"
        query: Mapping[str, str] | None = params
        while url is not None:
            headers = {"Authorization": tokens.bearer(), "Accept": "application/json"}
            async with self._needs(permission):
                body = await client.get(url, params=query, headers=headers)
            if not isinstance(body.get("data"), list):
                raise BadResponse(f"answer from {HOST}{path} is not a resource list")
            yield body
            links = body.get("links")
            following = links.get("next") if isinstance(links, Mapping) else None
            if following is None or following == "":
                url = None
            elif isinstance(following, str):
                url = urljoin(ORIGIN, following)  # an absolute URL is checked against the allowlist
                query = None  # the next link carries the cursor and the limit
            else:
                raise BadResponse(f"answer from {HOST}{path} has a malformed next link")

    async def apps(self, client: HttpClient, tokens: TokenSource, *, limit: int = PAGE_LIMIT) -> list[Row]:
        """Every app of the team, sorted by Apple ID."""
        params = {"limit": str(limit), "fields[apps]": "name,bundleId,sku,primaryLocale"}
        rows: dict[str, Row] = {}
        async for page in self._pages(client, tokens, "/apps", params, ROLE_APPS):
            for item in page["data"]:
                app = parse_app(item)
                rows.setdefault(str(app["app_id"]), app)
        return [rows[k] for k in sorted(rows)]

    async def pull_apps_to_lake(self, client: HttpClient, writer: LakeWriter) -> PullRecord:
        """The team's app list as one full-snapshot pull (written only after the last page)."""
        rows = await self.apps(client, self._tokens_for(None))
        meta = PullMeta(source=SOURCE, stream=APPS_STREAM, account_id=self._vendor(), api_version=API_VERSION)
        batch = pa.RecordBatch.from_pylist(rows, schema=APPS_SCHEMA)
        return writer.write_pull(meta, APPS_SCHEMA, [batch] if rows else [])

    async def reviews(
        self,
        client: HttpClient,
        tokens: TokenSource,
        app_id: str,
        last_seen_id: str | None = None,
        *,
        limit: int = PAGE_LIMIT,
        first_page_only: bool = False,
    ) -> list[Row]:
        """The app's reviews newest first, stopping before ``last_seen_id`` (all of them without it)."""
        path = f"/apps/{quote(app_id, safe='')}/customerReviews"
        params = {"sort": "-createdDate", "limit": str(limit), "include": "response"}
        rows: list[Row] = []
        seen: set[str] = set()
        async with aclosing(self._pages(client, tokens, path, params, ROLE_REVIEWS)) as pages:
            async for page in pages:
                responses = _included_responses(page)
                for item in page["data"]:
                    review = parse_review(item, app_id, responses)
                    if review["review_id"] == last_seen_id:
                        return rows
                    if review["review_id"] not in seen:
                        seen.add(str(review["review_id"]))
                        rows.append(review)
                if first_page_only:
                    break
        return rows

    async def pull_reviews_to_lake(
        self, client: HttpClient, writer: LakeWriter, app_id: str, last_seen_id: str | None = None
    ) -> ReviewsResult:
        """The reviews newer than ``last_seen_id`` as one pull (written only after the last page read)."""
        rows = await self.reviews(client, self._tokens_for(None), app_id, last_seen_id)
        meta = PullMeta(
            source=SOURCE, stream=REVIEWS_STREAM, account_id=self._vendor(), api_version=API_VERSION
        )
        ordered = sorted(rows, key=lambda r: str(r["review_id"]))
        batch = pa.RecordBatch.from_pylist(ordered, schema=REVIEWS_SCHEMA)
        record = writer.write_pull(meta, REVIEWS_SCHEMA, [batch] if ordered else [])
        return ReviewsResult(record, str(rows[0]["review_id"]) if rows else last_seen_id)

    # --- source card ----------------------------------------------------------------------------------

    async def discover(self, credential: Mapping[str, str]) -> Sequence[DiscoveredPart]:
        """Every app of the team as a ``store_app`` binding (its Apple ID)."""
        tokens = self._tokens_for(credential)
        self._vendor(credential)
        return [
            DiscoveredPart(
                selector_type="store_app",
                selector_value=str(app["app_id"]),
                label=f"{app['name'] or app['app_id']} ({app['bundle_id'] or 'no bundle ID'})",
            )
            for app in await self.apps(self.client(), tokens)
        ]

    async def test_connection(self, credential: Mapping[str, str]) -> ConnectionCheck:
        """The key (one app), the vendor's sales reports (required), then finance and reviews (optional)."""
        tokens = self._tokens_for(credential)
        vendor = self._vendor(credential)
        client = self.client()
        apps = await self.apps(client, tokens, limit=PAGE_LIMIT)
        today = self._now().astimezone(ZoneInfo(REPORT_TZ)).date()
        # a day surely published: a 404 there means "no sales", which still proves the role and the vendor
        try:
            await self.fetch_report(client, SALES_SUMMARY, today - timedelta(days=3), tokens, vendor)
        except RequestRejected as exc:
            raise RequestRejected(
                f"{exc} (check the vendor number in Payments and Financial Reports)", exc.status
            ) from None
        notes = [f"{len(apps)} app(s) on the team; sales reports of vendor {vendor} are readable."]
        month = (today.replace(day=1) - timedelta(days=1)).replace(day=1)
        month = (month - timedelta(days=1)).replace(day=1)  # two months back: published by now
        try:
            await self.fetch_report(client, FINANCE, month, tokens, vendor)
        except PermissionMissing:
            notes.append(f"The financial report is not readable (optional; needs the {ROLE_FINANCE}).")
        except RequestRejected:
            notes.append("The financial report could not be read for this vendor (optional).")
        else:
            notes.append("The financial report is readable.")
        if apps:
            try:
                await self.reviews(client, tokens, str(apps[0]["app_id"]), limit=1, first_page_only=True)
            except PermissionMissing:
                notes.append(f"Customer reviews are not readable (optional; needs the {ROLE_REVIEWS}).")
            else:
                notes.append("Customer reviews are readable.")
        return ConnectionCheck(message=" ".join(notes))
