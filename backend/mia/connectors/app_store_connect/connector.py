# SPDX-License-Identifier: AGPL-3.0-only

"""C-04 App Store Connect (docs/connectors/app-store-connect.md): sales, finance, analytics, reviews, apps.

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
- **Analytics Reports** (``analytics.py``, per app): ``ensure_requests`` keeps one active ``ONGOING`` request
  (created anew when Apple stopped the old one for inactivity, ``stoppedDueToInactivity``) and takes one
  ``ONE_TIME_SNAPSHOT`` of the history; creating a request needs the Admin role once. Every DAILY instance of
  the App Store engagement and App Downloads reports is one pull (``source_revision`` = ``processingDate``);
  a newer instance replaces the older rows of the same app day → ``core.store_engagement_daily``,
  ``core.store_installs_daily``.
- **Reviews** (``/v1/apps/{id}/customerReviews``): newest first, down to the newest review already stored
  (``keyed_upsert`` on the review id) → ``core.store_reviews``.
- **Apps** (``/v1/apps``): the team's apps (full snapshot): discovery offers each as a ``store_app``
  binding (Apple ID); the SKU links in-app purchase sales lines to their app.
- **Price schedules and builds** (``config.py``, P7.11, owner decision KR4): full snapshots of the team's
  in-app purchase and subscription price entries, of its subscriptions' introductory offers (P14.28) and of
  its builds (with the Xcode Cloud source commit when the run names one) → ``hist.product_prices``,
  ``hist.app_builds``. Reading prices needs the App Manager role.
- **Product page metadata** (``product_pages.py``, P4.23, SP-16): full snapshots of the team's custom
  product pages and Product Page Optimization experiments with their treatments →
  ``hist.custom_product_pages``, ``hist.product_page_experiments``. Apple serves no experiment results; the
  App Manager role reads both.
- **Optional roles (P11.60):** a 403 on a role the connection test reports as optional (Finance, Customer
  Support, App Manager) is an optional ``PermissionMissing``: the stream stops, the connection keeps its
  status (P11.39 holds only the stream). A per-app stream (reviews, the snapshots) skips only the app that
  failed; a snapshot that skipped an app is written ``complete = false``. The Sales and Reports role stays
  required.
- **T-08:** the pinned version ``v1`` is the first path segment of every request; the report versions are
  constants of ``reports.py``.
- **Fake API** (``fake.py``): the contract suite and the fixture scenario drive the connector through it.
"""

import hashlib
import json
import logging
import os
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable, Mapping, Sequence
from contextlib import aclosing, asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Final, cast
from urllib.parse import quote, urljoin
from zoneinfo import ZoneInfo

import pyarrow as pa
from cryptography.hazmat.primitives.asymmetric import ec

from mia.connectors.app_store_connect.analytics import (
    ANALYTICS_REPORTS,
    ANALYTICS_SCHEMA,
    GRANULARITY,
    ONE_TIME_SNAPSHOT,
    ONGOING,
    AnalyticsReport,
    Instance,
    instance_rows,
    iso_day,
    to_analytics_batch,
)
from mia.connectors.app_store_connect.config import (
    AUTO_RENEWABLE,
    BUILDS_SCHEMA,
    BUILDS_STREAM,
    PRICE_SCHEDULES_SCHEMA,
    PRICE_SCHEDULES_STREAM,
    build_key,
    build_rows,
    ci_commits,
    intro_offer_rows,
    price_key,
    price_rows,
)
from mia.connectors.app_store_connect.product_pages import (
    CUSTOM_PRODUCT_PAGES_SCHEMA,
    CUSTOM_PRODUCT_PAGES_STREAM,
    PRODUCT_PAGE_EXPERIMENTS_SCHEMA,
    PRODUCT_PAGE_EXPERIMENTS_STREAM,
    TREATMENT_LIMIT,
    experiment_key,
    experiment_rows,
    page_key,
    page_rows,
)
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
from mia.connectors.base.plannable import ConnectionFacts, bound_part_wait
from mia.connectors.base.scope import PullScope
from mia.connectors.base.skips import skipped_text
from mia.connectors.base.spec import RateLimitSpec
from mia.lake.manifest import PullRecord
from mia.lake.writer import LakeWriter, PullMeta

log = logging.getLogger(__name__)


def _renewal(tokens: TokenSource) -> Callable[[], Mapping[str, str]]:
    """The ``reauthorize`` of a request: a stray 401 is answered by a newly signed token (ADR-0047)."""
    return lambda: {"Authorization": tokens.renew()}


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
NOT_PUBLISHED_RECHECK: Final = timedelta(hours=1)
"""A daily report Apple has not published yet is asked for again at least this often, so a late file is
picked up soon after it appears (P11.34). Its publication moment (08:00 PT + 4 h grace = 12:00 PT the next
day) is declared once, in connector.yaml (``publication_time`` + ``publication_grace``)."""
FINANCE_GRACE_MONTHS: Final = 2
"""A fiscal month's report missing before the start of the second month after it is not published yet."""

ROLE_SALES: Final = "Sales and Reports role"
ROLE_FINANCE: Final = "Finance role"
ROLE_REVIEWS: Final = "Customer Support role"
ROLE_APPS: Final = "App Store Connect API access to apps"
ROLE_ADMIN: Final = "Admin role, needed once to create the Analytics Reports requests"
ROLE_APP_MANAGER: Final = "App Manager role"
"""Reads in-app purchases, subscriptions and their price schedules, the builds (P7.11), and the custom product
pages and product page experiments (P4.23)."""
OPTIONAL_ROLES: Final[frozenset[str]] = frozenset({ROLE_FINANCE, ROLE_REVIEWS, ROLE_APP_MANAGER})
"""Roles the connection test reports as optional (P11.60): a 403 on one at pull time stops only its stream
(``PermissionMissing(optional=True)``), never the connection (J-09). The Sales and Reports role stays
required."""
APP_SELECTOR: Final = "store_app"
"""The part of the team a project binds: one app, by its Apple ID."""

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
        ("source_date", pa.date32(), True),
        ("source_tz", pa.string(), True),
        ("response_id", pa.string(), True),
        ("response_body", pa.string(), True),
        ("response_last_modified_at", TS, True),
        ("response_state", pa.string(), True),
    ]
)
"""The raw ``customer_reviews`` pull: one row per review read (the lake adds provenance, V-02).
``source_date`` and ``source_tz`` (P14.27, V-03) are the day of ``createdDate`` in the offset Apple reported
and that offset; files written before P14.27 have them NULL until the monthly full re-read."""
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
    **{report.stream: ANALYTICS_SCHEMA for report in ANALYTICS_REPORTS},
    REVIEWS_STREAM: REVIEWS_SCHEMA,
    APPS_STREAM: APPS_SCHEMA,
    PRICE_SCHEDULES_STREAM: PRICE_SCHEDULES_SCHEMA,
    BUILDS_STREAM: BUILDS_SCHEMA,
    CUSTOM_PRODUCT_PAGES_STREAM: CUSTOM_PRODUCT_PAGES_SCHEMA,
    PRODUCT_PAGE_EXPERIMENTS_STREAM: PRODUCT_PAGE_EXPERIMENTS_SCHEMA,
}
"""Every declared stream's raw schema; the warehouse stands in an empty view for a stream without pulls."""
RAW_APP_KEYS: Final[Mapping[str, tuple[str, ...]]] = {
    **{report.stream: ("app_id",) for report in ANALYTICS_REPORTS},
    "sales_summary_daily": ("Apple Identifier",),
    "finance_monthly": ("Apple Identifier",),
    "subscription_summary_daily": ("App Apple ID",),
    "subscription_event_daily": ("App Apple ID",),
    "subscriber_detailed_daily": ("App Apple ID",),
    REVIEWS_STREAM: ("app_id",),
    APPS_STREAM: ("app_id",),
    PRICE_SCHEDULES_STREAM: ("app_id",),
    BUILDS_STREAM: ("app_id",),
    CUSTOM_PRODUCT_PAGES_STREAM: ("app_id",),
    PRODUCT_PAGE_EXPERIMENTS_STREAM: ("app_id",),
}
"""Where each stream's rows name their store item (P14.02): raw columns or ``fields_json`` keys, first
non-empty wins. The raw views expose it as ``store_item_ref``; ``link.store_item_app`` maps it to its app (an
in-app purchase's 'Apple Identifier' to its parent app) and project."""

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


def _reported_day(obj: Mapping[str, Any], key: str, where: str) -> Row:
    """``source_date`` and ``source_tz`` of an ISO 8601 timestamp: its day in the offset the source wrote
    (P14.27, V-03). A whole-hour offset is named as its IANA ``Etc/GMT`` zone (inverted POSIX sign: -08:00 is
    Etc/GMT+8, Z is UTC); any other offset keeps the reported ``+HH:MM`` text."""
    text = _text(obj, key, where, required=True)
    try:
        moment = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        raise BadResponse(f"{where}: {key} is not an ISO 8601 timestamp") from None
    offset = moment.utcoffset()
    if offset is None:
        raise BadResponse(f"{where}: {key} has no time zone")
    minutes = int(offset.total_seconds()) // 60
    if minutes == 0:
        zone = "UTC"
    elif minutes % 60 == 0:
        zone = f"Etc/GMT{-minutes // 60:+d}"
    else:
        sign = "+" if minutes > 0 else "-"
        zone = f"{sign}{abs(minutes) // 60:02d}:{abs(minutes) % 60:02d}"
    return {"source_date": moment.date(), "source_tz": zone}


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
        **_reported_day(attrs, "createdDate", where),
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


@dataclass(frozen=True)
class AnalyticsRequest:
    """One Analytics Reports request of an app as listed."""

    request_id: str
    access_type: str
    stopped: bool
    """``stoppedDueToInactivity``: Apple stopped an ONGOING request nobody read for a long time."""


@dataclass(frozen=True)
class RequestsState:
    """The app's requests after ``ensure_requests``: what is read and what was created now."""

    app_id: str
    requests: tuple[AnalyticsRequest, ...]
    created: tuple[str, ...]
    """The access types created by this call (``ONGOING``, ``ONE_TIME_SNAPSHOT``)."""
    recreated: bool
    """The ONGOING request had been stopped for inactivity and was created anew."""


@dataclass(frozen=True)
class AnalyticsResult:
    """What one analytics pull of an app wrote; ``instance_ids`` is the caller's cursor (read or seen)."""

    requests: RequestsState
    records: list[PullRecord]
    instance_ids: frozenset[str]


def _json_object(body: object, where: str) -> Mapping[str, Any]:
    if isinstance(body, Mapping):
        return body
    try:
        decoded = json.loads(body) if isinstance(body, bytes | bytearray | str) else None
    except (UnicodeDecodeError, json.JSONDecodeError):
        decoded = None
    if not isinstance(decoded, dict):
        raise BadResponse(f"{where}: the answer is not a JSON object")
    return decoded


class _OffersNotFound(RequestRejected):
    """Apple answered 404 for some of an app's subscriptions' introductory offers (P14.28 check): ``rows``
    keeps everything else the app's price read found. The snapshot is written ``complete = false`` (it misses
    offers, so it is never published, V-02) and the stream stops with this request error, never silently."""

    def __init__(self, count: int, rows: list[Row]) -> None:
        super().__init__(f"the introductory offers of {count} subscription(s) were not found (HTTP 404)", 404)
        self.rows = rows


class _NothingRead(RequestRejected):
    """No app of the team could be read and every failure is an app bound to no project (P14.04 (b), review
    r2): the snapshot is written ``complete = false`` and the pull ends without a stop, so nothing is held
    and the empty snapshot never reads as "every app's rows ended" in hist. Never raised."""

    def __init__(self, stream: str, total: int) -> None:
        super().__init__(
            f"app_store_connect {stream}: no app of the team could be read ({total} app(s) bound to no "
            "project failed); the snapshot is not published",
            403,
        )


def _skipped(
    stream: str, skipped: Sequence[tuple[str, PermissionMissing | _OffersNotFound]], total: int
) -> PermissionMissing | RequestRejected:
    """The error a per-app stream stops with after reading every app it could: the skipped apps and the
    first reason, optional, so the stream's hold names the role the owner can grant (P11.39) and the
    connection is never put on ``auth_error`` (P11.60). A first reason that is a 404 on introductory offers
    stays a request error (``RequestRejected``) in the same skip text."""
    app_id, first = skipped[0]
    text = skipped_text(stream, [a for a, _ in skipped], total, app_id, str(first))
    if isinstance(first, _OffersNotFound):
        return RequestRejected(text, first.status)
    return PermissionMissing(text, permission=first.permission, optional=True)


def fiscal_months(start: date, end: date) -> list[date]:
    """The first day of every month label from ``start``'s month to ``end``'s month."""
    months = []
    cur = start.replace(day=1)
    while cur <= end:
        months.append(cur)
        cur = (cur + timedelta(days=32)).replace(day=1)
    return months


CAPABILITIES: Final[Sequence[Mapping[str, str]]] = (
    {
        "question_type": "product_page_experiment_results",
        "platform": "ios",
        "status": "unavailable",
        "reason": (
            "Product Page Optimization results (impressions, conversion per treatment) are not in the App "
            "Store Connect API or in the Analytics Reports; the API only lists experiments and treatments "
            "(name, state, traffic share, dates), which MIA keeps as daily snapshots in "
            "hist.product_page_experiments. SP-16, P4.15, P4.23."
        ),
        "evidence": "https://developer.apple.com/documentation/appstoreconnectapi/appstoreversionexperimentv2",
    },
    {
        "question_type": "custom_product_page_breakdown",
        "platform": "ios",
        "status": "unavailable",
        "reason": (
            "Apple names the custom product page of a line (Page Title) only in the Detailed Analytics "
            "Reports; MIA pulls the Standard reports, so engagement and downloads have no product page "
            "breakdown. SP-16, P4.15."
        ),
        "evidence": "https://developer.apple.com/documentation/analytics-reports/app-download",
    },
    {
        "question_type": "introductory_offer_config",
        "platform": "ios",
        "status": "available",
        "reason": (
            "The daily price_schedules snapshot reads every auto-renewable subscription's introductory "
            "offers (free trial, pay-as-you-go, pay-up-front) per territory: offer mode, duration, number of "
            "periods, start and end date and the offer price point as Apple states them, in "
            "hist.product_prices (offer_id set, offer_phase 0). Needs the App Manager role. P14.28."
        ),
        "evidence": "https://developer.apple.com/documentation/appstoreconnectapi/subscriptionintroductoryoffer",
    },
    {
        "question_type": "promotional_offer_config",
        "platform": "ios",
        "status": "unavailable",
        "reason": (
            "MIA reads App Store introductory offers only; promotional offers, offer codes and win-back "
            "offers are not pulled, so their configuration is unknown to MIA, not absent. P14.28."
        ),
        "evidence": "https://developer.apple.com/documentation/appstoreconnectapi/subscriptionpromotionaloffer",
    },
)
"""The capability entries of C-04 for ``meta.capabilities`` (SP-16, docs/connectors/app-store-connect.md)."""


# --- connector ---------------------------------------------------------------------------------------------


class AppStoreConnectConnector:
    """The C-04 connector: report files, reviews and apps of one App Store Connect team."""

    id: str = SOURCE
    API_VERSION: str = API_VERSION
    RAW_SCHEMAS: Mapping[str, pa.Schema] = RAW_SCHEMAS
    RAW_APP_KEYS: Mapping[str, tuple[str, ...]] = RAW_APP_KEYS
    CAPABILITIES: Sequence[Mapping[str, str]] = CAPABILITIES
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
        """Re-raise a 403 as ``PermissionMissing`` naming the role the call needs; one of the
        ``OPTIONAL_ROLES`` is ``optional``, so it never puts the connection on ``auth_error`` (P11.60)."""
        try:
            yield
        except PermissionMissing as exc:
            if exc.permission is not None:
                raise
            raise PermissionMissing(
                f"{exc} (needs the {permission})",
                permission=permission,
                optional=permission in OPTIONAL_ROLES,
            ) from None

    async def _per_app[T](
        self,
        client: HttpClient,
        stream: str,
        read: Callable[[str], Awaitable[list[T]]],
        *,
        apps: Sequence[str] | None = None,
        bound: Sequence[str] | None = None,
    ) -> tuple[list[T], PermissionMissing | RequestRejected | None]:
        """``read`` of every app of the team, or of ``apps`` (P11.60: per-app isolation, as Google Play since
        P11.40).

        An app whose read fails with an optional ``PermissionMissing`` is skipped and the other apps are
        read. Returns the results and, when an app was skipped, the error the stream stops with after its
        caller wrote the others (``_skipped``); when every app failed, the stream stops at once.

        P14.04: with ``bound`` (a snapshot of the scheduler's pull: the apps bound to a project), an app bound
        to no project whose read fails is left out and named once in the log; the snapshot stays complete and
        the stream is never held for it.

        P14.28 check: an app whose price read met a 404 on some introductory offers (``_OffersNotFound``)
        keeps its other rows and stops the stream like a skipped app (the snapshot is incomplete). Review r1:
        an unbound app's 404 keeps its rows too and is only left out; failures of unbound apps alone (also
        with nothing bound) never stop the stream. Review r2: when no app could be read at all, the returned
        ``_NothingRead`` makes the caller write the snapshot incomplete without a stop."""
        app_ids = list(apps) if apps is not None else await self._team_app_ids(client, self._tokens_for(None))
        mine = None if bound is None else set(bound)
        out: list[T] = []
        skipped: list[tuple[str, PermissionMissing | _OffersNotFound]] = []
        left_out: list[tuple[str, PermissionMissing | _OffersNotFound]] = []
        partial = 0
        for app_id in app_ids:
            try:
                out += await read(app_id)
            except PermissionMissing as exc:
                if not exc.optional:
                    raise
                (left_out if mine is not None and app_id not in mine else skipped).append((app_id, exc))
            except _OffersNotFound as exc:
                # the price rows read before the 404 are kept: dropping them from a complete snapshot would
                # end and re-open the app's prices in hist (review r1); a bound app also stops the stream
                out += cast("list[T]", exc.rows)
                if mine is not None and app_id not in mine:
                    left_out.append((app_id, exc))
                else:
                    skipped.append((app_id, exc))
                    partial += 1
        if skipped and len(skipped) - partial + len(left_out) == len(app_ids):
            # every app failed and a bound app is among them; failures of unbound apps alone never hold the
            # stream, also with nothing bound (P14.04 (b), review r1)
            raise _skipped(stream, skipped + left_out, len(app_ids))
        if left_out:
            log.warning(
                "app_store_connect %s: %d app(s) bound to no project left out, their read failed: %s",
                stream, len(left_out), ", ".join(a for a, _ in left_out),
            )  # fmt: skip
        unread = [a for a, e in left_out if not isinstance(e, _OffersNotFound)]
        if not skipped and app_ids and len(unread) == len(app_ids):
            # review r2: no app could be read, so the snapshot is not the team; it is written incomplete
            # (never published, hist keeps the last good versions) and never held (P14.04 (b))
            return out, _NothingRead(stream, len(app_ids))
        if not skipped:
            return out, None
        return out, _skipped(stream, skipped, len(app_ids) - len(left_out))

    # --- report files ----------------------------------------------------------------------------------

    def _published_until(self, kind: ReportKind, label: date) -> datetime:
        """Until when a missing file of ``label`` means "not published yet" rather than "no data"."""
        if kind is FINANCE:
            year, month = label.year, label.month + FINANCE_GRACE_MONTHS
            year, month = year + (month - 1) // 12, (month - 1) % 12 + 1
            return datetime(year, month, 1, tzinfo=ZoneInfo(REPORT_TZ))
        # one source of truth with the scheduler: the stream's declared publication time plus grace
        return self.spec.stream(kind.stream).schedule.published_at(label)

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
                    "GET", f"{BASE_URL}/{kind.endpoint}", params=params, headers=headers,
                    reauthorize=_renewal(tokens),
                )  # fmt: skip
        except RequestRejected as exc:
            if exc.status != 404:
                raise
            until = self._published_until(kind, label)
            moment = self._now()
            if moment < until:
                raise NotPublished(
                    f"{kind.report_type} {period} is not published yet",
                    retry_after=min(until - moment, NOT_PUBLISHED_RECHECK),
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
                body = await client.get(url, params=query, headers=headers, reauthorize=_renewal(tokens))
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
            source=SOURCE, stream=REVIEWS_STREAM, account_id=self._vendor(), api_version=API_VERSION,
            store_app_ref=app_id,
        )  # fmt: skip
        ordered = sorted(rows, key=lambda r: str(r["review_id"]))
        batch = pa.RecordBatch.from_pylist(ordered, schema=REVIEWS_SCHEMA)
        record = writer.write_pull(meta, REVIEWS_SCHEMA, [batch] if ordered else [])
        return ReviewsResult(record, str(rows[0]["review_id"]) if rows else last_seen_id)

    # --- Analytics Reports -----------------------------------------------------------------------------

    async def analytics_requests(
        self, client: HttpClient, tokens: TokenSource, app_id: str
    ) -> list[AnalyticsRequest]:
        """Every Analytics Reports request of the app, sorted by id."""
        path = f"/apps/{quote(app_id, safe='')}/analyticsReportRequests"
        params = {
            "limit": str(PAGE_LIMIT),
            "fields[analyticsReportRequests]": "accessType,stoppedDueToInactivity",
        }
        found: dict[str, AnalyticsRequest] = {}
        async for page in self._pages(client, tokens, path, params, ROLE_SALES):
            for item in page["data"]:
                rid, attrs = _resource(item, "analyticsReportRequests", "analytics report request")
                access = _text(attrs, "accessType", "analytics report request", required=True)
                stopped = attrs.get("stoppedDueToInactivity")
                if stopped is not None and not isinstance(stopped, bool):
                    raise BadResponse("analytics report request: stoppedDueToInactivity is not a boolean")
                found.setdefault(rid, AnalyticsRequest(rid, str(access), bool(stopped)))
        return [found[k] for k in sorted(found)]

    async def _create_request(
        self, client: HttpClient, tokens: TokenSource, app_id: str, access: str
    ) -> None:
        body = {
            "data": {
                "type": "analyticsReportRequests",
                "attributes": {"accessType": access},
                "relationships": {"app": {"data": {"type": "apps", "id": app_id}}},
            }
        }
        headers = {
            "Authorization": tokens.bearer(),
            "Accept": "application/json",
            "Content-Type": "application/json",
        }
        try:
            async with self._needs(ROLE_ADMIN):
                response = await client.request(
                    "POST",
                    f"{BASE_URL}/analyticsReportRequests",
                    headers=headers,
                    content=json.dumps(body, separators=(",", ":")).encode("utf-8"),
                    reauthorize=_renewal(tokens),
                )
        except RequestRejected as exc:
            if exc.status == 409:  # Apple already has one: the next listing shows it
                return
            raise
        _resource(_json_object(response.body, "analytics report request").get("data"),
                  "analyticsReportRequests", "created analytics report request")  # fmt: skip

    async def ensure_requests(self, client: HttpClient, tokens: TokenSource, app_id: str) -> RequestsState:
        """One active ONGOING request (re-created after ``stoppedDueToInactivity``) and one snapshot."""
        requests = await self.analytics_requests(client, tokens, app_id)
        ongoing = [r for r in requests if r.access_type == ONGOING]
        recreated = bool(ongoing) and all(r.stopped for r in ongoing)
        created = []
        if not any(not r.stopped for r in ongoing):
            await self._create_request(client, tokens, app_id, ONGOING)
            created.append(ONGOING)
        if not any(r.access_type == ONE_TIME_SNAPSHOT for r in requests):
            await self._create_request(client, tokens, app_id, ONE_TIME_SNAPSHOT)
            created.append(ONE_TIME_SNAPSHOT)
        if created:
            requests = await self.analytics_requests(client, tokens, app_id)
        return RequestsState(app_id, tuple(requests), tuple(created), recreated)

    async def _report_ids(
        self, client: HttpClient, tokens: TokenSource, request_id: str, report: AnalyticsReport
    ) -> list[str]:
        path = f"/analyticsReportRequests/{quote(request_id, safe='')}/reports"
        params = {"filter[category]": report.category, "limit": str(PAGE_LIMIT)}
        ids = []
        async for page in self._pages(client, tokens, path, params, ROLE_SALES):
            for item in page["data"]:
                report_id, attrs = _resource(item, "analyticsReports", "analytics report")
                if attrs.get("name") == report.name:
                    ids.append(report_id)
        return sorted(set(ids))

    async def _instances(self, client: HttpClient, tokens: TokenSource, report_id: str) -> list[Instance]:
        path = f"/analyticsReports/{quote(report_id, safe='')}/instances"
        params = {"filter[granularity]": GRANULARITY, "limit": str(PAGE_LIMIT)}
        out = []
        async for page in self._pages(client, tokens, path, params, ROLE_SALES):
            for item in page["data"]:
                iid, attrs = _resource(item, "analyticsReportInstances", "analytics report instance")
                if attrs.get("granularity") not in (None, GRANULARITY):
                    continue
                processed = _text(attrs, "processingDate", "analytics report instance", required=True)
                out.append(
                    Instance(iid, iso_day(str(processed), "processingDate", "analytics report instance"))
                )
        return out

    async def _segments(self, client: HttpClient, tokens: TokenSource, instance_id: str) -> list[str]:
        """The texts of the instance's segments in segment id order; each file's MD5 checksum is checked."""
        path = f"/analyticsReportInstances/{quote(instance_id, safe='')}/segments"
        where = f"analytics report instance {instance_id}"
        listed: list[tuple[str, str, str | None]] = []
        async for page in self._pages(client, tokens, path, {"limit": str(PAGE_LIMIT)}, ROLE_SALES):
            for item in page["data"]:
                sid, attrs = _resource(item, "analyticsReportSegments", where)
                url = _text(attrs, "url", where, required=True)
                listed.append((sid, str(url), _text(attrs, "checksum", where)))
        texts = []
        for sid, url, checksum in sorted(listed):
            # a pre-signed download: the API token is not sent along (another host may serve it)
            response = await client.request("GET", url, headers={"Accept": "application/a-gzip, */*"})
            body = response.body
            if not isinstance(body, bytes | bytearray):
                raise BadResponse(f"{where}: segment {sid} is not a file")
            if checksum and hashlib.md5(bytes(body)).hexdigest() != checksum.lower():  # noqa: S324 - Apple's checksum
                raise BadResponse(f"{where}: segment {sid} does not match its checksum")
            texts.append(decode_body(body, f"{where} segment {sid}"))
        return texts

    async def pull_analytics_to_lake(
        self,
        client: HttpClient,
        writer: LakeWriter,
        app_id: str,
        reports: Sequence[AnalyticsReport] = ANALYTICS_REPORTS,
        seen: frozenset[str] = frozenset(),
    ) -> AnalyticsResult:
        """One pull per DAILY instance of the app's reports not in ``seen``, oldest ``processingDate`` first.

        First makes sure the requests exist (``ensure_requests``). The pull's window is the span of the
        instance's ``Date`` values and its ``source_revision`` the ``processingDate``; an instance without
        lines is an ``empty`` pull that replaces no day. Only the writer process calls this (T-01).
        """
        tokens, vendor = self._tokens_for(None), self._vendor()
        state = await self.ensure_requests(client, tokens, app_id)
        read = set(seen)
        records = []
        for report in reports:
            found: dict[str, tuple[str, Instance]] = {}
            for request in state.requests:
                for report_id in await self._report_ids(client, tokens, request.request_id, report):
                    for instance in await self._instances(client, tokens, report_id):
                        found.setdefault(instance.instance_id, (report_id, instance))
            ordered = sorted(found.values(), key=lambda v: (v[1].processing_date, v[1].instance_id))
            for report_id, instance in ordered:
                if instance.instance_id in read:
                    continue
                texts = await self._segments(client, tokens, instance.instance_id)
                where = f"{report.name} instance {instance.instance_id}"
                rows = instance_rows(report, app_id, report_id, instance, texts, where)
                days = [r["source_date"] for r in rows]
                meta = PullMeta(
                    source=SOURCE,
                    stream=report.stream,
                    account_id=vendor,
                    window_start=min(days) if days else None,
                    window_end=max(days) if days else None,
                    source_revision=instance.processing_date.isoformat(),
                    api_version=API_VERSION,
                    store_app_ref=app_id,
                )
                records.append(
                    writer.write_pull(meta, ANALYTICS_SCHEMA, [to_analytics_batch(rows)] if rows else [])
                )
                read.add(instance.instance_id)
        return AnalyticsResult(state, records, frozenset(read))

    # --- price schedules and builds (P7.11) --------------------------------------------------------------

    async def price_schedules(self, client: HttpClient, tokens: TokenSource, app_id: str) -> list[Row]:
        """Every price entry of the app's in-app purchases (manual and automatic) and subscriptions."""
        app = quote(app_id, safe="")
        rows: list[Row] = []
        iap_params = {"limit": str(PAGE_LIMIT), "fields[inAppPurchases]": "productId,inAppPurchaseType"}
        purchases: list[tuple[str, str, str]] = []
        async for page in self._pages(client, tokens, f"/apps/{app}/inAppPurchasesV2", iap_params,
                                      ROLE_APP_MANAGER):  # fmt: skip
            for item in page["data"]:
                iap_id, attrs = _resource(item, "inAppPurchases", "in-app purchase")
                product = _text(attrs, "productId", "in-app purchase", required=True)
                kind = _text(attrs, "inAppPurchaseType", "in-app purchase", required=True)
                purchases.append((iap_id, str(product), str(kind)))
        price_params = {
            "limit": str(PAGE_LIMIT),
            "include": "inAppPurchasePricePoint,territory",
            "fields[inAppPurchasePricePoints]": "customerPrice,proceeds",
            "fields[territories]": "currency",
        }
        for iap_id, product, kind in sorted(set(purchases)):
            # the price schedule of an in-app purchase has the purchase's id
            for relation, manual in (("manualPrices", True), ("automaticPrices", False)):
                path = f"/inAppPurchasePriceSchedules/{quote(iap_id, safe='')}/{relation}"
                async for page in self._pages(client, tokens, path, price_params, ROLE_APP_MANAGER):
                    rows += price_rows(
                        page, app_id=app_id, product_id=product, product_kind=kind,
                        price_type="inAppPurchasePrices", point_relationship="inAppPurchasePricePoint",
                        manual=manual,
                    )  # fmt: skip
        groups: list[str] = []
        async for page in self._pages(client, tokens, f"/apps/{app}/subscriptionGroups",
                                      {"limit": str(PAGE_LIMIT)}, ROLE_APP_MANAGER):  # fmt: skip
            groups += [
                _resource(item, "subscriptionGroups", "subscription group")[0] for item in page["data"]
            ]
        subscriptions: list[tuple[str, str]] = []
        for group in sorted(set(groups)):
            path = f"/subscriptionGroups/{quote(group, safe='')}/subscriptions"
            params = {"limit": str(PAGE_LIMIT), "fields[subscriptions]": "productId"}
            async for page in self._pages(client, tokens, path, params, ROLE_APP_MANAGER):
                for item in page["data"]:
                    sub_id, attrs = _resource(item, "subscriptions", "subscription")
                    subscriptions.append(
                        (sub_id, str(_text(attrs, "productId", "subscription", required=True)))
                    )
        sub_params = {
            "limit": str(PAGE_LIMIT),
            "include": "subscriptionPricePoint,territory",
            "fields[subscriptionPricePoints]": "customerPrice,proceeds",
            "fields[territories]": "currency",
        }
        for sub_id, product in sorted(set(subscriptions)):
            path = f"/subscriptions/{quote(sub_id, safe='')}/prices"
            async for page in self._pages(client, tokens, path, sub_params, ROLE_APP_MANAGER):
                rows += price_rows(
                    page, app_id=app_id, product_id=product, product_kind=AUTO_RENEWABLE,
                    price_type="subscriptionPrices", point_relationship="subscriptionPricePoint", manual=None,
                )  # fmt: skip
        offer_params = {
            "limit": str(PAGE_LIMIT),
            "include": "territory,subscriptionPricePoint",
            "fields[subscriptionPricePoints]": "customerPrice,proceeds",
            "fields[territories]": "currency",
        }
        not_found = 0
        for sub_id, product in sorted(set(subscriptions)):
            # introductory offers (P14.28): free trials, pay-as-you-go and pay-up-front, one call a day each
            path = f"/subscriptions/{quote(sub_id, safe='')}/introductoryOffers"
            offers: list[Row] = []
            try:
                async for page in self._pages(client, tokens, path, offer_params, ROLE_APP_MANAGER):
                    offers += intro_offer_rows(page, app_id=app_id, product_id=product)
            except RequestRejected as exc:
                if exc.status != 404:
                    raise
                not_found += 1  # the other subscriptions are still read; the stream stops after the app
                continue
            rows += offers
        if not_found:
            raise _OffersNotFound(not_found, rows)
        return rows

    async def _xcode_cloud_commits(
        self, client: HttpClient, tokens: TokenSource, app_id: str
    ) -> dict[str, str]:
        """Build id → source commit of the app's Xcode Cloud runs; empty without Xcode Cloud (404) or access
        to it (403): those builds name no commit."""
        headers = {"Authorization": tokens.bearer(), "Accept": "application/json"}
        try:
            url = f"{BASE_URL}/apps/{quote(app_id, safe='')}/ciProduct"
            body = await client.get(url, headers=headers, reauthorize=_renewal(tokens))
        except PermissionMissing:
            return {}
        except RequestRejected as exc:
            if exc.status == 404:
                return {}
            raise
        product_id, _ = _resource(body.get("data"), "ciProducts", "Xcode Cloud product")
        path = f"/ciProducts/{quote(product_id, safe='')}/buildRuns"
        params = {"limit": str(PAGE_LIMIT), "include": "builds", "fields[ciBuildRuns]": "sourceCommit,builds"}
        commits: dict[str, str] = {}
        try:
            async for page in self._pages(client, tokens, path, params, ROLE_APP_MANAGER):
                for build_id, sha in ci_commits(page).items():
                    commits.setdefault(build_id, sha)
        except PermissionMissing:
            return {}
        return commits

    async def builds(self, client: HttpClient, tokens: TokenSource, app_id: str) -> list[Row]:
        """Every build of the app with its versions, state and (Xcode Cloud) source commit."""
        commits = await self._xcode_cloud_commits(client, tokens, app_id)
        params = {
            "filter[app]": app_id,
            "limit": str(PAGE_LIMIT),
            "include": "preReleaseVersion,appStoreVersion",
            "fields[preReleaseVersions]": "version,platform",
            "fields[appStoreVersions]": "versionString,platform,appStoreState,appVersionState",
        }
        rows: list[Row] = []
        async for page in self._pages(client, tokens, "/builds", params, ROLE_APP_MANAGER):
            rows += build_rows(page, app_id, commits)
        return rows

    async def _team_app_ids(self, client: HttpClient, tokens: TokenSource) -> list[str]:
        """Every app of the team. A snapshot pull always covers all of them: hist reads each published pull
        as the complete snapshot of the vendor account, so a pull scoped to some apps would close the
        versions of every other app (P4 review r1)."""
        return [str(app["app_id"]) for app in await self.apps(client, tokens)]

    async def pull_price_schedules_to_lake(
        self, client: HttpClient, writer: LakeWriter, *, bound: Sequence[str] | None = None
    ) -> PullRecord:
        """The price entries of every app of the team as one full-snapshot pull, written
        only after the last page read (V-02); an unchanged snapshot writes nothing (V-08). Only the writer
        process calls this (T-01)."""
        tokens = self._tokens_for(None)
        rows, skipped = await self._per_app(
            client,
            PRICE_SCHEDULES_STREAM,
            lambda app_id: self.price_schedules(client, tokens, app_id),
            bound=bound,
        )
        return self._write_snapshot(writer, PRICE_SCHEDULES_STREAM, PRICE_SCHEDULES_SCHEMA,
                                    sorted(rows, key=price_key), skipped)  # fmt: skip

    async def pull_builds_to_lake(
        self, client: HttpClient, writer: LakeWriter, *, bound: Sequence[str] | None = None
    ) -> PullRecord:
        """The builds of every app of the team as one full-snapshot pull (V-02, V-08)."""
        tokens = self._tokens_for(None)
        rows, skipped = await self._per_app(
            client, BUILDS_STREAM, lambda app_id: self.builds(client, tokens, app_id), bound=bound
        )
        return self._write_snapshot(
            writer, BUILDS_STREAM, BUILDS_SCHEMA, sorted(rows, key=build_key), skipped
        )

    # --- product page metadata (P4.23, SP-16) ----------------------------------------------------------

    async def custom_product_pages(self, client: HttpClient, tokens: TokenSource, app_id: str) -> list[Row]:
        """Every custom product page of the app (name, URL, visible)."""
        path = f"/apps/{quote(app_id, safe='')}/appCustomProductPages"
        params = {"limit": str(PAGE_LIMIT), "fields[appCustomProductPages]": "name,url,visible"}
        rows: list[Row] = []
        async for page in self._pages(client, tokens, path, params, ROLE_APP_MANAGER):
            rows += page_rows(page, app_id)
        return rows

    async def product_page_experiments(
        self, client: HttpClient, tokens: TokenSource, app_id: str
    ) -> list[Row]:
        """Every Product Page Optimization experiment of the app, one row per treatment."""
        path = f"/apps/{quote(app_id, safe='')}/appStoreVersionExperimentsV2"
        params = {
            "limit": str(PAGE_LIMIT),
            "fields[appStoreVersionExperiments]": (
                "name,platform,state,trafficProportion,startDate,endDate,appStoreVersionExperimentTreatments"
            ),
            "include": "appStoreVersionExperimentTreatments",
            "limit[appStoreVersionExperimentTreatments]": str(TREATMENT_LIMIT),
            "fields[appStoreVersionExperimentTreatments]": "name,promotedDate",
        }
        rows: list[Row] = []
        async for page in self._pages(client, tokens, path, params, ROLE_APP_MANAGER):
            rows += experiment_rows(page, app_id)
        return rows

    async def pull_custom_product_pages_to_lake(
        self, client: HttpClient, writer: LakeWriter, *, bound: Sequence[str] | None = None
    ) -> PullRecord:
        """The custom product pages of every app of the team as one full-snapshot pull
        (V-02, V-08). Only the writer process calls this (T-01)."""
        tokens = self._tokens_for(None)
        rows, skipped = await self._per_app(
            client, CUSTOM_PRODUCT_PAGES_STREAM,
            lambda app_id: self.custom_product_pages(client, tokens, app_id), bound=bound,
        )  # fmt: skip
        return self._write_snapshot(writer, CUSTOM_PRODUCT_PAGES_STREAM, CUSTOM_PRODUCT_PAGES_SCHEMA,
                                    sorted(rows, key=page_key), skipped)  # fmt: skip

    async def pull_product_page_experiments_to_lake(
        self, client: HttpClient, writer: LakeWriter, *, bound: Sequence[str] | None = None
    ) -> PullRecord:
        """The product page experiments of every app of the team as one full-snapshot
        pull (V-02, V-08). Only the writer process calls this (T-01)."""
        tokens = self._tokens_for(None)
        rows, skipped = await self._per_app(
            client, PRODUCT_PAGE_EXPERIMENTS_STREAM,
            lambda app_id: self.product_page_experiments(client, tokens, app_id), bound=bound,
        )  # fmt: skip
        return self._write_snapshot(writer, PRODUCT_PAGE_EXPERIMENTS_STREAM, PRODUCT_PAGE_EXPERIMENTS_SCHEMA,
                                    sorted(rows, key=experiment_key), skipped)  # fmt: skip

    def _write_snapshot(
        self,
        writer: LakeWriter,
        stream: str,
        schema: pa.Schema,
        rows: list[Row],
        skipped: PermissionMissing | RequestRejected | None = None,
    ) -> PullRecord:
        """One full snapshot of the team. A snapshot that skipped an app (``skipped``, P11.60) is written
        ``complete = false``: kept in the lake but never published, because the app's absence would read as
        "its rows ended" in the ``hist`` versions (V-02); then the stream stops naming the skipped apps."""
        meta = PullMeta(
            source=SOURCE, stream=stream, account_id=self._vendor(), api_version=API_VERSION,
            complete=skipped is None,
        )  # fmt: skip
        batches = [pa.RecordBatch.from_pylist(rows, schema=schema)] if rows else []
        record = writer.write_pull(meta, schema, batches)
        if isinstance(skipped, _NothingRead):
            log.warning("%s", skipped, extra={"stream": stream, "snapshot_unpublished": True})
        elif skipped is not None:
            raise skipped
        return record

    # --- the app's scheduler (P11.14) --------------------------------------------------------------------

    part_streams: frozenset[str] = frozenset({*(r.stream for r in ANALYTICS_REPORTS), REVIEWS_STREAM})
    """P14.04: the per-app streams the scheduler's pulls read only for the apps bound to a project through
    this connection; with none bound they are not planned (``plannable``)."""

    def plannable(self, stream: str, connection: ConnectionFacts) -> str | None:
        """Why ``stream`` is not scheduled for ``connection`` (P11.52, P14.04), or ``None`` when it is."""
        return bound_part_wait(self.part_streams, APP_SELECTOR, "app", stream, connection)

    gap_streams: frozenset[str] = frozenset(k.stream for k in SALES_REPORTS)
    """The day streams the daily gap scan checks: each daily report file is a pull of exactly its day."""

    def lake_accounts(self, scope: PullScope) -> tuple[str, ...]:
        """The lake account this connection's pulls write: the credential's vendor number."""
        return (self._vendor(),)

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
        """The scheduler's pull of one declared stream of the team (the credential's vendor number).

        The Sales and Trends reports read ``[start, end]`` day by day and the financial report its fiscal
        months; the Analytics Reports and reviews read the apps ``scope`` binds (P14.04; nothing with none
        bound, every app of the team without ``scope``) and the snapshots read every app of the team, where an
        app bound to no project that fails is left out (``_per_app``). An analytics instance or review read
        again writes no new file (V-08). Only the writer process calls this (T-01).
        """
        sales = {k.stream: k for k in SALES_REPORTS}
        analytics = {r.stream: r for r in ANALYTICS_REPORTS}
        snapshots = {
            PRICE_SCHEDULES_STREAM: self.pull_price_schedules_to_lake,
            BUILDS_STREAM: self.pull_builds_to_lake,
            CUSTOM_PRODUCT_PAGES_STREAM: self.pull_custom_product_pages_to_lake,
            PRODUCT_PAGE_EXPERIMENTS_STREAM: self.pull_product_page_experiments_to_lake,
        }
        if stream in sales:
            return await self.pull_reports_to_lake(client, writer, start, end, (sales[stream],))
        if stream == FINANCE.stream:
            return await self.pull_finance_to_lake(client, writer, start, end)
        bound = scope.bound(APP_SELECTOR) if scope is not None else None
        if stream == APPS_STREAM:
            return [await self.pull_apps_to_lake(client, writer)]
        if stream in snapshots:
            return [await snapshots[stream](client, writer, bound=bound)]
        if stream not in analytics and stream != REVIEWS_STREAM:
            raise KeyError(f"{SOURCE} has no stream {stream!r}")
        if bound is not None and not bound:
            return []  # P14.04: nothing bound, no app of the team is read (``plannable`` waits)
        apps = sorted(set(bound)) if bound is not None else None
        if stream == REVIEWS_STREAM:
            # P11.60: one app's optional 403 (Customer Support role) skips only that app
            async def reviews(app_id: str) -> list[PullRecord]:
                return [(await self.pull_reviews_to_lake(client, writer, app_id)).record]

            records, skipped = await self._per_app(client, stream, reviews, apps=apps)
            if skipped is not None:
                raise skipped
            return records
        records = []
        app_ids = apps if apps is not None else await self._team_app_ids(client, self._tokens_for(None))
        failed: list[tuple[str, PermissionMissing | RequestRejected]] = []
        for app_id in app_ids:
            # review r1/r2: one bound app's failure (a stale binding of an app moved off the team, a role it
            # lacks) never stops the other bound apps' analytics
            try:
                records += (
                    await self.pull_analytics_to_lake(client, writer, app_id, (analytics[stream],))
                ).records
            except (PermissionMissing, RequestRejected) as exc:
                failed.append((app_id, exc))
        if failed and len(failed) == len(app_ids):
            raise failed[0][1]  # nothing readable: the error itself (a key-wide role or credential problem)
        if failed:
            # review r2: such a failure is permanent, so a stop would hold the stream (P11.39) and leave the
            # readable apps' analytics stale from the next night on. The job ends normally; the unreadable
            # apps are named in one structured warning (app ids and the reason only, S-01).
            first_app, first = failed[0]
            unread = tuple(a for a, _ in failed)
            log.warning(
                "%s", skipped_text(stream, unread, len(app_ids), first_app, str(first)),
                extra={"stream": stream, "skipped_apps": unread},
            )  # fmt: skip
        return records

    # --- source card ----------------------------------------------------------------------------------

    async def discover(self, credential: Mapping[str, str]) -> Sequence[DiscoveredPart]:
        """Every app of the team as a ``store_app`` binding (its Apple ID)."""
        tokens = self._tokens_for(credential)
        self._vendor(credential)
        return [
            DiscoveredPart(
                selector_type=APP_SELECTOR,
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
            first = quote(str(apps[0]["app_id"]), safe="")
            try:
                pages = self._pages(client, tokens, f"/apps/{first}/inAppPurchasesV2", {"limit": "1"},
                                    ROLE_APP_MANAGER)  # fmt: skip
                async with aclosing(pages):
                    await anext(pages)
            except PermissionMissing:
                notes.append(
                    f"Price schedules and builds are not readable (optional; needs the {ROLE_APP_MANAGER})."
                )
            else:
                notes.append("Price schedules and builds are readable.")
        return ConnectionCheck(message=" ".join(notes))
