# SPDX-License-Identifier: AGPL-3.0-only

"""C-05 Google Play (docs/connectors/google-play.md): report bucket, vitals, voided purchases, reviews.

- **Credential:** a service account JSON key (invited as a user in Play Console) and the report bucket's
  Cloud Storage URI. Every request carries a one-hour access token traded for a signed assertion
  (``token.py``) with the read scopes ``devstorage.read_only``, ``playdeveloperreporting`` and
  ``androidpublisher`` only.
- **Report bucket** (Cloud Storage JSON API ``v1``, ``bucket.py``): the statistics (installs, ratings,
  crashes, store performance), reviews, sales, earnings and subscription files. The bucket is listed per
  family; an object is downloaded again only when its ``generation`` changed and its MD5 differs from the one
  read last (the caller keeps ``BucketResult.objects`` as the cursor). Each download is one pull
  (``source_revision`` = ``<object>@<generation>``, ``#p<n>`` for the finance families' parse revision,
  window = the file's month) that replaces the older generation of the same object in full. Installs
  (country files) → ``core.store_installs_daily``, every
  statistics file (installs, ratings, crashes, store performance) → ``core.play_stats_daily``, ratings →
  ``core.store_ratings_daily`` (P14.20), review files → ``core.store_reviews``; the other families stay in
  ``raw``.
- **Vitals** (Play Developer Reporting API ``v1beta1``, ``vitals.py``): daily crash rate, ANR rate and slow
  start rate per app as Google computes them → ``core.store_vitals_daily`` (vendor_computed).
- **Voided purchases** (Android Publisher API ``v3``): the last 30 days, pulled daily with a 30-day overlap
  (``keyed_upsert`` on the order id); raw only. The request stays inside the API's range (P11.40):
  ``startTime`` no older than now - 30 days (plus 5 minutes of margin), ``endTime`` never in the future.
- **Optional permissions (P11.40):** a 403 on a permission the connection test treats as optional (financial
  data, reviews, monetization, track releases) is an optional ``PermissionMissing``: the stream stops, the
  connection keeps its status. A per-app stream skips only the app that failed (an optional 403 or a
  ``RequestRejected``), writes the other apps and then stops naming the skipped apps.
- **Reviews** (Android Publisher API ``v3``): the reviews of the last 7 days the API returns
  (``keyed_upsert`` on the review id) → ``core.store_reviews``; the bucket's review files are the primary
  source for older reviews.
- **Prices and releases** (``config.py``, P7.12, owner decision KR4): full snapshots of every app's
  subscription base plan, offer and one-time product regional prices (monetization API) and of its track
  releases with their version codes (read inside an edit that is deleted, never committed) →
  ``hist.product_prices``, ``hist.app_builds``.
- **Apps:** the Reporting API's ``apps:search`` lists the apps the service account sees; discovery offers each
  as a ``store_app`` binding (package name).
- **T-08:** ``API_VERSION`` pins the Android Publisher API; the Reporting and Storage APIs have their own
  constants. All three are in ``docs/deprecations.yaml``.
- **Fake API** (``fake.py``): the contract suite and the fixture scenario drive the connector through it.
"""

import json
import logging
import os
import re
from collections.abc import AsyncIterator, Callable, Collection, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any, Final
from urllib.parse import quote
from zoneinfo import ZoneInfo

import pyarrow as pa

from mia.connectors.base import (
    AuthError,
    BadResponse,
    ConnectorError,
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
from mia.connectors.base.skips import SKIPPED_SHOWN, skipped_text
from mia.connectors.base.spec import RateLimitSpec
from mia.connectors.google_play.bucket import (
    BUCKET_FAMILIES,
    BUCKET_SCHEMA,
    GENERATION_DIGITS,
    BucketFamily,
    BucketObject,
    classify,
    decode_report,
    object_rows,
    revision_package,
    schema_of,
    split_revision,
    to_bucket_batch,
)
from mia.connectors.google_play.config import (
    BASE_PLAN_PRICES_SCHEMA,
    BASE_PLAN_PRICES_STREAM,
    RELEASES_SCHEMA,
    RELEASES_STREAM,
    offer_rows,
    one_time_rows,
    price_key,
    release_key,
    release_rows,
    subscription_rows,
)
from mia.connectors.google_play.token import AccessTokens, load_service_account
from mia.connectors.google_play.vitals import (
    METRIC_SETS,
    VITALS_SCHEMA,
    VITALS_TZ,
    MetricSet,
    daily_freshness,
    query_body,
    to_vitals_batch,
    vitals_rows,
)
from mia.lake.manifest import PullRecord
from mia.lake.writer import LakeWriter, PullMeta

log = logging.getLogger(__name__)

API_VERSION: Final = "v3"
"""Android Publisher API version (voided purchases, reviews; T-08, docs/deprecations.yaml)."""
REPORTING_API_VERSION: Final = "v1beta1"
"""Play Developer Reporting API version (vitals, app list)."""
STORAGE_API_VERSION: Final = "v1"
"""Cloud Storage JSON API version (the report bucket)."""

SOURCE: Final = "google_play"
APP_SELECTOR: Final = "store_app"
"""The binding selector of one Play app (its package name)."""
PUBLISHER_HOST: Final = "androidpublisher.googleapis.com"
REPORTING_HOST: Final = "playdeveloperreporting.googleapis.com"
STORAGE_HOST: Final = "storage.googleapis.com"
PUBLISHER_URL: Final = f"https://{PUBLISHER_HOST}/androidpublisher/{API_VERSION}"
REPORTING_URL: Final = f"https://{REPORTING_HOST}/{REPORTING_API_VERSION}"
STORAGE_URL: Final = f"https://{STORAGE_HOST}/storage/{STORAGE_API_VERSION}"

VOIDED_STREAM: Final = "voided_purchases"
REVIEWS_STREAM: Final = "reviews"
VITALS_STREAM: Final = "vitals_daily"
VOIDED_DAYS: Final = 30
"""The API returns voided purchases of the last 30 days; every pull reads all of them again."""
VOIDED_DAYS_SPAN: Final = timedelta(days=VOIDED_DAYS)
VOIDED_PAGE: Final = 1000
REVIEWS_PAGE: Final = 100
APPS_PAGE: Final = 1000
LIST_PAGE: Final = 1000
PRODUCTS_PAGE: Final = 1000

PERMISSION_APPS: Final = "'View app information' permission (Global) in Play Console"
PERMISSION_BUCKET: Final = (
    "access to the report bucket: invite the service account in Play Console (Users and permissions) "
    "with 'View app information'"
)
PERMISSION_FINANCE: Final = "'View financial data' permission (Global) in Play Console"
PERMISSION_REVIEWS: Final = "'Reply to reviews' permission in Play Console"
PERMISSION_MONETIZATION: Final = (
    "'View app information' permission (Global) in Play Console, which reads subscriptions, offers and "
    "in-app products"
)
PERMISSION_RELEASES: Final = (
    "'View app information' permission (Global) in Play Console; reading tracks opens an edit, which Play "
    "may also refuse without 'Release apps to testing tracks'"
)

OPTIONAL_PERMISSIONS: Final[frozenset[str]] = frozenset(
    {PERMISSION_FINANCE, PERMISSION_REVIEWS, PERMISSION_MONETIZATION, PERMISSION_RELEASES}
)
"""Permissions the connection test reports as optional (P11.40): a 403 on one at pull time stops only its
stream (``PermissionMissing(optional=True)``), never the connection (J-09)."""
FINANCE_STREAMS: Final[frozenset[str]] = frozenset({"sales_reports", "earnings_reports"})
"""Bucket families read with the 'View financial data' permission."""
VOIDED_MARGIN: Final = timedelta(minutes=5)
"""How far inside the API's 30-day limit a voided purchases request starts (clock skew, request time)."""
VITALS_BEHIND_WAIT: Final = timedelta(hours=6)
"""How long a vitals job waits for an app behind the others on days older than the restatement window."""
SUSPENDED_TEXT: Final = "the app is suspended"
NOT_FOUND_TEXT: Final = "no application was found"
"""Google's answers for an app the account lists but cannot read (P11.71): a 403 "The app is suspended." and
a 404 "No application was found for the given package name." (the pilot's suspended app on voided
purchases; a removed app)."""

ENV_KEY_FILE: Final = "MIA_PLAY_SERVICE_ACCOUNT_FILE"
ENV_BUCKET: Final = "MIA_PLAY_BUCKET"
ENV_PACKAGE: Final = "MIA_PLAY_PACKAGE"
"""Where ``mia dev record google_play`` (no connection) reads the key, the bucket and the app."""
DOCS_TOKEN: Final = "mia-docs-token"  # noqa: S105 - a placeholder only a fake API accepts
"""Sent when no key is configured: only a fake API accepts it (contract suite, documentation fixtures)."""
NO_BUCKET: Final = "pubsite_prod_rev_00000000000000000000"
NO_PACKAGE: Final = "com.example.contract"
_BUCKET: Final = re.compile(r"\A(?:gs://)?(pubsite_prod(?:_rev)?_(\d+))(?:/[^\s]*)?\Z")
"""``gs://pubsite_prod_<number>`` (current consoles) or ``pubsite_prod_rev_<number>`` (older ones), with or
without a folder path: Play Console's "Copy Cloud Storage URI" button copies the folder of a report
(``gs://pubsite_prod_<number>/earnings/``); only the bucket name is kept (P4.14 live check)."""
PROBE_OBJECTS: Final = 50
"""Objects the live check (``live_probe``) lists per bucket family: one page, never followed."""
PROBE_REPORTS: Final = ("installs", "crashes")
"""Statistics the live check downloads (the app's newest ``_overview`` file): counts only, no free text."""

TS: Final = pa.timestamp("us", tz="UTC")
VOIDED_SCHEMA: Final[pa.Schema] = schema_of(
    [
        ("source_date", pa.date32(), False),
        ("source_tz", pa.string(), False),
        ("package_name", pa.string(), False),
        ("order_id", pa.string(), False),
        ("purchase_token", pa.string(), True),
        ("purchase_time", TS, True),
        ("voided_time", TS, False),
        ("voided_source", pa.int64(), True),
        ("voided_reason", pa.int64(), True),
        ("voided_quantity", pa.int64(), True),
        ("kind", pa.string(), True),
    ]
)
"""The raw ``voided_purchases`` pull: one row per voided order as the API reports it."""
REVIEWS_SCHEMA: Final[pa.Schema] = schema_of(
    [
        ("review_id", pa.string(), False),
        ("package_name", pa.string(), False),
        ("author_name", pa.string(), True),
        ("rating", pa.int64(), True),
        ("text", pa.string(), True),
        ("reviewer_language", pa.string(), True),
        ("device", pa.string(), True),
        ("android_os_version", pa.int64(), True),
        ("app_version_code", pa.int64(), True),
        ("app_version_name", pa.string(), True),
        ("last_modified_at", TS, True),
        ("reply_text", pa.string(), True),
        ("reply_last_modified_at", TS, True),
    ]
)
"""The raw ``reviews`` pull: one row per review the API returned."""
RAW_SCHEMAS: Final[Mapping[str, pa.Schema]] = {
    **{family.stream: BUCKET_SCHEMA for family in BUCKET_FAMILIES},
    VITALS_STREAM: VITALS_SCHEMA,
    VOIDED_STREAM: VOIDED_SCHEMA,
    REVIEWS_STREAM: REVIEWS_SCHEMA,
    BASE_PLAN_PRICES_STREAM: BASE_PLAN_PRICES_SCHEMA,
    RELEASES_STREAM: RELEASES_SCHEMA,
}
"""Every declared stream's raw schema; the warehouse stands in an empty view for a stream without pulls."""
_LINE_PACKAGE: Final = ("package_name", "Package ID", "Product id", "Product ID")
RAW_APP_KEYS: Final[Mapping[str, tuple[str, ...]]] = {
    **{family.stream: ("package_name",) for family in BUCKET_FAMILIES},
    "sales_reports": _LINE_PACKAGE,
    "earnings_reports": _LINE_PACKAGE,
    "subscriptions_financial": ("package_name", "Package Name", "Package name"),
    VITALS_STREAM: ("package_name",),
    VOIDED_STREAM: ("package_name",),
    REVIEWS_STREAM: ("package_name",),
    BASE_PLAN_PRICES_STREAM: ("package_name",),
    RELEASES_STREAM: ("package_name",),
}
"""Where each stream's rows name their app (P14.02): raw columns or ``fields_json`` keys, first non-empty
wins. The raw views expose it as ``store_item_ref``, by which project scope keeps the bound apps' rows.
Account-wide report lines carry the package in ``package_name`` since P14.01; the line's own header
('Package ID', or the older 'Product id' (earnings) / 'Product ID' (sales); Google renamed it in 2025-11)
covers older pulls."""

Row = dict[str, Any]
Cursor = Mapping[str, tuple[str, str | None]]
"""Object name → (generation, MD5) of the generation read last."""


# --- parsing -----------------------------------------------------------------------------------------------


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


def _int(value: object, field: str, where: str) -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise BadResponse(f"{where}: {field} is not an integer")
    try:
        return int(str(value))
    except ValueError:
        raise BadResponse(f"{where}: {field} is not an integer") from None


def _millis(value: object, field: str, where: str) -> datetime | None:
    number = _int(value, field, where)
    return None if number is None else datetime.fromtimestamp(number / 1000, tz=UTC)


def _timestamp(value: object, field: str, where: str) -> datetime | None:
    """A ``google.protobuf.Timestamp`` JSON object (``seconds``, ``nanos``) as an aware UTC datetime."""
    if value is None:
        return None
    if not isinstance(value, Mapping):
        raise BadResponse(f"{where}: {field} is not a timestamp")
    seconds = _int(value.get("seconds"), f"{field}.seconds", where)
    nanos = _int(value.get("nanos"), f"{field}.nanos", where) or 0
    if seconds is None:
        return None
    return datetime.fromtimestamp(seconds, tz=UTC) + timedelta(microseconds=nanos // 1000)


def _text(obj: Mapping[str, Any], key: str) -> str | None:
    value = obj.get(key)
    return None if value is None or value == "" else str(value)


def parse_voided(item: object, package: str) -> Row:
    where = "voided purchase"
    if not isinstance(item, Mapping):
        raise BadResponse(f"{where}: an item is not an object")
    order_id = _text(item, "orderId")
    voided = _millis(item.get("voidedTimeMillis"), "voidedTimeMillis", where)
    if order_id is None or voided is None:
        raise BadResponse(f"{where}: orderId or voidedTimeMillis is missing")
    return {
        "source_date": voided.date(),
        "source_tz": "UTC",
        "package_name": package,
        "order_id": order_id,
        "purchase_token": _text(item, "purchaseToken"),
        "purchase_time": _millis(item.get("purchaseTimeMillis"), "purchaseTimeMillis", where),
        "voided_time": voided,
        "voided_source": _int(item.get("voidedSource"), "voidedSource", where),
        "voided_reason": _int(item.get("voidedReason"), "voidedReason", where),
        "voided_quantity": _int(item.get("voidedQuantity"), "voidedQuantity", where),
        "kind": _text(item, "kind"),
    }


def parse_review(item: object, package: str) -> Row:
    where = "review"
    if not isinstance(item, Mapping) or not _text(item, "reviewId"):
        raise BadResponse(f"{where}: an item without reviewId")
    user: Mapping[str, Any] = {}
    developer: Mapping[str, Any] = {}
    for comment in item.get("comments") or []:
        if not isinstance(comment, Mapping):
            raise BadResponse(f"{where}: a comment is not an object")
        if isinstance(comment.get("userComment"), Mapping) and not user:
            user = comment["userComment"]
        if isinstance(comment.get("developerComment"), Mapping):
            developer = comment["developerComment"]
    rating = _int(user.get("starRating"), "starRating", where)
    if rating is not None and not 1 <= rating <= 5:
        raise BadResponse(f"{where}: starRating is not 1 to 5")
    return {
        "review_id": str(item["reviewId"]),
        "package_name": package,
        "author_name": _text(item, "authorName"),
        "rating": rating,
        "text": _text(user, "text"),
        "reviewer_language": _text(user, "reviewerLanguage"),
        "device": _text(user, "device"),
        "android_os_version": _int(user.get("androidOsVersion"), "androidOsVersion", where),
        "app_version_code": _int(user.get("appVersionCode"), "appVersionCode", where),
        "app_version_name": _text(user, "appVersionName"),
        "last_modified_at": _timestamp(user.get("lastModified"), "lastModified", where),
        "reply_text": _text(developer, "text"),
        "reply_last_modified_at": _timestamp(developer.get("lastModified"), "lastModified", where),
    }


def _skippable(error: ConnectorError) -> bool:
    """Whether a per-app stream skips the app that raised ``error`` and reads the others (P11.40)."""
    if isinstance(error, PermissionMissing):
        return error.optional
    return isinstance(error, RequestRejected)


def unreachable_app(error: ConnectorError) -> str | None:
    """Why Google's answer puts the app out of reach ("suspended", "not found"), ``None`` when it does not
    (P11.71). Only these two answers qualify: any other 403 or 4xx is a permission or request problem the
    owner can fix, so it still skips the app and stops the stream (P11.40)."""
    text = str(error).lower()
    if isinstance(error, PermissionMissing) and SUSPENDED_TEXT in text:
        return "suspended"
    if isinstance(error, RequestRejected) and error.status == 404 and NOT_FOUND_TEXT in text:
        return "not found"
    return None


UNBOUND_FAILED: Final = "bound to no project, its read failed"
"""Why a snapshot left out an app no project binds (P14.04): its failure never holds the stream."""


def _out_of_reach(stream: str, unreachable: Sequence[tuple[str, str]]) -> None:
    """Name the apps out of reach once, in one line of the pull's log; the stream is not stopped for them."""
    if unreachable:
        apps = ", ".join(f"{package} ({why})" for package, why in unreachable)
        log.warning("google_play %s: %d app(s) out of reach, not read: %s", stream, len(unreachable), apps)


def _skipped(stream: str, skipped: Sequence[tuple[str, ConnectorError]], total: int) -> ConnectorError:
    """The error a per-app stream stops with after reading every app it could: the skipped apps and the
    first reason. An optional permission wins over a rejected request, so the stream's hold names what the
    owner can grant (P11.39); the connection is never put on ``auth_error``."""
    ordered = sorted(skipped, key=lambda item: not isinstance(item[1], PermissionMissing))
    package, first = ordered[0]
    text = skipped_text(stream, [p for p, _ in skipped], total, package, str(first))
    if isinstance(first, RequestRejected):
        return RequestRejected(text, first.status, first.body, first.headers)
    permission = first.permission if isinstance(first, PermissionMissing) else None
    return PermissionMissing(text, permission=permission, optional=True)


def _ms_of(span: timedelta) -> int:
    return int(span.total_seconds() * 1000)


def _day_of(epoch_ms: int) -> date:
    """The UTC day of an epoch-ms instant."""
    return datetime.fromtimestamp(epoch_ms / 1000, tz=UTC).date()


def _epoch_ms(day: date) -> int:
    return int(datetime.combine(day, time(0), tzinfo=UTC).timestamp() * 1000)


def month_end(month: date) -> date:
    return (month.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)


# --- results -----------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class BucketResult:
    """What one bucket run wrote; ``objects`` is the caller's cursor (generation and MD5 per object)."""

    records: list[PullRecord]
    objects: dict[str, tuple[str, str | None]]
    downloaded: tuple[str, ...]
    """The objects downloaded by this run (new generation with new content)."""


CAPABILITIES: Final[Sequence[Mapping[str, str]]] = (
    {
        "question_type": "product_page_experiment_results",
        "platform": "android",
        "status": "unavailable",
        "reason": (
            "Store listing experiment results are shown only in Play Console: the Android Publisher API has "
            "no experiments resource and the report bucket has no experiments report. SP-16, P4.15."
        ),
        "evidence": "https://developers.google.com/android-publisher/api-ref/rest",
    },
    {
        "question_type": "custom_product_page_breakdown",
        "platform": "android",
        "status": "unavailable",
        "reason": (
            "The bucket's store performance files break store listing visitors and acquisitions down by "
            "country and by traffic source only, not by custom store listing. SP-16, P4.15."
        ),
        "evidence": "https://support.google.com/googleplay/android-developer/answer/6135870",
    },
)
"""The capability entries of C-05 for ``meta.capabilities`` (SP-16, docs/connectors/google-play.md)."""


# --- connector ---------------------------------------------------------------------------------------------


class GooglePlayConnector:
    """The C-05 connector: bucket, vitals, voided purchases and reviews of one Play developer account."""

    id: str = SOURCE
    API_VERSION: str = API_VERSION
    RAW_SCHEMAS: Mapping[str, pa.Schema] = RAW_SCHEMAS
    RAW_APP_KEYS: Mapping[str, tuple[str, ...]] = RAW_APP_KEYS

    @staticmethod
    def pull_app_ref(stream: str, source_revision: str | None) -> str | None:
        """The app of a pull recorded without ``store_app_ref`` (P14.03): a per-app bucket file's package."""
        return revision_package(stream, source_revision)

    CAPABILITIES: Sequence[Mapping[str, str]] = CAPABILITIES
    personal_fields: frozenset[str] = frozenset({"authorName", "purchaseToken"})
    """Recorded fixtures pseudonymise reviewer names and purchase tokens."""
    listing_selector: str = APP_SELECTOR
    """P11.41: the scheduler's bucket pulls download only the per-app report files of packages bound to a
    project through this connection (``store_app``); a newly bound package gets one history pull of every
    ``file_listing`` stream (``ConnectionPulls._queue_listing_backfill``). Account-wide files (sales,
    earnings, subscription statistics) carry no package and are always read."""
    part_streams: frozenset[str] = frozenset({VITALS_STREAM, VOIDED_STREAM, REVIEWS_STREAM})
    """P14.04: the per-app API streams the scheduler's pulls read only for the packages bound to a project
    through this connection; with none bound they are not planned (``plannable``), and a newly bound package
    gets the vitals history queued (``ConnectionPulls._queue_listing_backfill``)."""

    def plannable(self, stream: str, connection: ConnectionFacts) -> str | None:
        """Why ``stream`` is not scheduled for ``connection`` (P11.52, P14.04), or ``None`` when it is."""
        return bound_part_wait(self.part_streams, APP_SELECTOR, "app", stream, connection)

    optional_permission_streams: frozenset[str] = FINANCE_STREAMS | {
        VOIDED_STREAM,
        REVIEWS_STREAM,
        BASE_PLAN_PRICES_STREAM,
        RELEASES_STREAM,
    }
    """P11.66: the streams whose 403 is one of the ``OPTIONAL_PERMISSIONS`` (P11.40). A connection an older
    version put on ``auth_error`` for a 403 on one of them is tested again by the writer
    (``mia.connectors.stale_auth``, P15.03)."""

    def __init__(
        self,
        credential: Mapping[str, str] | None = None,
        *,
        transport: Transport | None = None,
        spec_path: Path | None = None,
        now: Callable[[], datetime] | None = None,
        package: str | None = None,
    ) -> None:
        self.spec: ConnectorSpec = load_spec(
            spec_path or Path(__file__).with_name("connector.yaml"), API_VERSION
        )
        self.egress_domains: frozenset[str] = self.spec.egress_domains
        self.rate_limit: RateLimitSpec = self.spec.rate_limit
        self.max_window_days: int = self.spec.stream(VOIDED_STREAM).max_window_days
        self._credential = dict(credential) if credential is not None else None
        self._transport = transport
        self._now = now or (lambda: datetime.now(UTC))
        self._tokens: AccessTokens | None = None
        self.package = package or os.environ.get(ENV_PACKAGE, "").strip() or NO_PACKAGE
        """The app ``pull`` (contract suite, ``mia dev record``) reads voided purchases of."""

    @staticmethod
    def contract_api(host: str, status: int = 200, next_host: str | None = None) -> object:
        """The fake Google Play APIs ``connector:contract`` drives this connector with."""
        from mia.connectors.google_play.fake import FakeGooglePlayApi

        return FakeGooglePlayApi(status=status, redirect_host=next_host)

    # --- credential ----------------------------------------------------------------------------------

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
        return AccessTokens(load_service_account(text), self._now)

    def _default_tokens(self) -> AccessTokens:
        if self._credential is not None:
            return self._from_credential(self._credential)
        key_file = os.environ.get(ENV_KEY_FILE, "").strip()
        if key_file:
            return AccessTokens(load_service_account(Path(key_file).read_text(encoding="utf-8")), self._now)
        return AccessTokens(None, self._now, static=DOCS_TOKEN)

    def bucket(self, credential: Mapping[str, str] | None = None) -> str:
        """The report bucket's name (``pubsite_prod_<id>``) from the pasted Cloud Storage URI."""
        chosen = credential if credential is not None else self._credential
        text = (
            str(chosen.get("bucket_uri") or "")
            if chosen is not None
            else os.environ.get(ENV_BUCKET, "") or NO_BUCKET
        ).strip()
        match = _BUCKET.match(text)
        if match is None:
            raise AuthError("the bucket is not a Play Console report bucket (gs://pubsite_prod_<number>)")
        return match.group(1)

    def account_id(self, credential: Mapping[str, str] | None = None) -> str:
        """The developer account number of the bucket's name: the connection's account (V-02)."""
        return self.bucket(credential).rsplit("_", 1)[1]

    def client(self) -> HttpClient:
        """The connection's client: paced by the declared rate limit on the network (T-03)."""
        if self._transport is None:
            return make_client(self.egress_domains, rate_limit=self.rate_limit)
        return make_client(self.egress_domains, self._transport)

    @staticmethod
    @asynccontextmanager
    async def _needs(permission: str) -> AsyncIterator[None]:
        """Re-raise a 403 as ``PermissionMissing`` naming the permission the call needs; one of the
        ``OPTIONAL_PERMISSIONS`` is ``optional``, so it never puts the connection on ``auth_error``."""
        try:
            yield
        except PermissionMissing as exc:
            if exc.permission is not None:
                raise
            raise PermissionMissing(
                f"{exc} (needs the {permission})",
                permission=permission,
                optional=permission in OPTIONAL_PERMISSIONS,
            ) from None

    async def _get(
        self,
        client: HttpClient,
        tokens: AccessTokens,
        url: str,
        params: Mapping[str, str] | None,
        permission: str,
    ) -> Mapping[str, Any]:
        headers = {"Authorization": await tokens.bearer(client), "Accept": "application/json"}
        async with self._needs(permission):
            response = await client.request("GET", url, params=params, headers=headers)
        if response.status == 204 and not response.body:
            return {}
        return _json_object(response.body, url.split("?", 1)[0])

    # --- report bucket ---------------------------------------------------------------------------------

    async def list_objects(
        self,
        client: HttpClient,
        tokens: AccessTokens,
        bucket: str,
        prefix: str,
        *,
        limit: int = LIST_PAGE,
        first_page_only: bool = False,
        permission: str = PERMISSION_BUCKET,
    ) -> list[tuple[str, str, str | None]]:
        """``(name, generation, md5)`` of every object under ``prefix``, following ``nextPageToken``."""
        url = f"{STORAGE_URL}/b/{quote(bucket, safe='')}/o"
        params = {
            "prefix": prefix,
            "maxResults": str(limit),
            "fields": "items(name,generation,md5Hash),nextPageToken",
        }
        out: list[tuple[str, str, str | None]] = []
        while True:
            body = await self._get(client, tokens, url, params, permission)
            items = body.get("items") or []
            if not isinstance(items, list):
                raise BadResponse(f"bucket {bucket}: items is not a list")
            for item in items:
                if not isinstance(item, Mapping) or not _text(item, "name") or not _text(item, "generation"):
                    raise BadResponse(f"bucket {bucket}: an object without name or generation")
                out.append((str(item["name"]), str(item["generation"]), _text(item, "md5Hash")))
            following = body.get("nextPageToken")
            if not following or first_page_only:
                return out
            params = {**params, "pageToken": str(following)}

    async def download(self, client: HttpClient, tokens: AccessTokens, bucket: str, obj: BucketObject) -> str:
        """The text of exactly the listed generation of ``obj``."""
        url = f"{STORAGE_URL}/b/{quote(bucket, safe='')}/o/{quote(obj.name, safe='')}"
        headers = {"Authorization": await tokens.bearer(client)}
        permission = PERMISSION_FINANCE if obj.family.stream in FINANCE_STREAMS else PERMISSION_BUCKET
        async with self._needs(permission):
            response = await client.request(
                "GET", url, params={"alt": "media", "generation": obj.generation}, headers=headers
            )
        return decode_report(response.body, f"{obj.name}#{obj.generation}")

    async def pull_bucket_to_lake(
        self,
        client: HttpClient,
        writer: LakeWriter,
        families: Sequence[BucketFamily] = BUCKET_FAMILIES,
        seen: Cursor | None = None,
        packages: Collection[str] | None = None,
    ) -> BucketResult:
        """One pull per object whose generation changed since ``seen`` and whose content is new (V-08).

        With ``packages`` (P11.41), an object whose name carries a package outside it is neither downloaded
        nor moved in the cursor, so binding the package later downloads its files; an object that names no
        package (an account-wide report) is always read. ``None`` reads every package.
        An object with a new generation but the MD5 already read is not downloaded; its cursor moves on.
        The pull's window is the file's month and its ``source_revision`` ``<object>@<generation>`` (plus
        ``#p<n>`` above parse revision 1, P15.21), so it
        replaces the older generation of the same object, even when it has no data line (V-02). Only the
        writer process calls this (T-01).
        """
        tokens, bucket, account = self._tokens_for(None), self.bucket(), self.account_id()
        cursor: dict[str, tuple[str, str | None]] = dict(seen or {})
        records: list[PullRecord] = []
        downloaded: list[str] = []
        for family in families:
            permission = PERMISSION_FINANCE if family.stream in FINANCE_STREAMS else PERMISSION_BUCKET
            listed = await self.list_objects(client, tokens, bucket, family.prefix, permission=permission)
            for name, generation, md5 in sorted(listed):
                obj = classify(name, generation, md5, family)
                if obj is None:
                    continue
                if packages is not None and obj.package is not None and obj.package not in packages:
                    continue  # P11.41: an app no project binds; its lake files stay as they are (U-04)
                before = cursor.get(name)
                if before is not None and (before[0] == generation or (md5 is not None and before[1] == md5)):
                    cursor[name] = (generation, md5)
                    continue
                rows = object_rows(obj, await self.download(client, tokens, bucket, obj))
                if obj.month is not None:
                    first, last = obj.month, month_end(obj.month)
                else:  # a cumulative file: its first to last line day (today when it has no line)
                    days = [row["source_date"] for row in rows] or [self._now().astimezone(UTC).date()]
                    first, last = min(days), max(days)
                meta = PullMeta(
                    source=SOURCE,
                    stream=family.stream,
                    account_id=account,
                    window_start=first,
                    window_end=last,
                    source_revision=obj.revision,
                    api_version=STORAGE_API_VERSION,
                    store_app_ref=obj.package,
                )
                records.append(
                    writer.write_pull(meta, BUCKET_SCHEMA, [to_bucket_batch(rows)] if rows else [])
                )
                cursor[name] = (generation, md5)
                downloaded.append(name)
        return BucketResult(records, cursor, tuple(downloaded))

    # --- vitals -----------------------------------------------------------------------------------------

    async def vitals(
        self,
        client: HttpClient,
        tokens: AccessTokens,
        package: str,
        metric_set: MetricSet,
        start: date,
        end: date,
    ) -> list[Row]:
        """The daily points of ``[start, end]`` (Pacific days) of one metric set, every page."""
        url = f"{REPORTING_URL}/apps/{quote(package, safe='')}/{metric_set.name}:query"
        rows: list[Row] = []
        page: str | None = None
        while True:
            body = query_body(metric_set, start, end + timedelta(days=1), page)
            headers = {
                "Authorization": await tokens.bearer(client),
                "Accept": "application/json",
                "Content-Type": "application/json",
            }
            async with self._needs(PERMISSION_APPS):
                response = await client.request(
                    "POST", url, headers=headers, content=json.dumps(body, separators=(",", ":")).encode()
                )
            answer = _json_object(response.body, f"{metric_set.name} of {package}")
            rows.extend(
                r for r in vitals_rows(metric_set, package, answer) if start <= r["source_date"] <= end
            )
            following = answer.get("nextPageToken")
            if not following:
                return rows
            page = str(following)

    async def vitals_fresh_until(
        self, client: HttpClient, tokens: AccessTokens, package: str, metric_set: MetricSet
    ) -> date | None:
        """The exclusive end (Pacific day) of the daily points Google computed for an app's metric set."""
        url = f"{REPORTING_URL}/apps/{quote(package, safe='')}/{metric_set.name}"
        body = await self._get(client, tokens, url, None, PERMISSION_APPS)
        return daily_freshness(metric_set, package, body)

    async def pull_vitals_to_lake(
        self,
        client: HttpClient,
        writer: LakeWriter,
        package: str,
        start: date,
        end: date,
        metric_sets: Sequence[MetricSet] = METRIC_SETS,
    ) -> list[PullRecord]:
        """One pull per window chunk of ``[start, end]`` holding every metric set of the app's days.

        The window ends at the last day every metric set of the app has computed (``freshnessInfo``,
        P11.59): Google refuses a later end with HTTP 400, and one pull holds every metric set of its days,
        so the gap scan and the restatement window re-read the days cut off. ``NotPublished`` when none of
        the window is computed yet.
        """
        tokens, account = self._tokens_for(None), self.account_id()
        fresh = [await self.vitals_fresh_until(client, tokens, package, m) for m in metric_sets]
        known = [f for f in fresh if f is not None]
        if known and min(known) <= end:
            last_computed = min(known) - timedelta(days=1)
            if last_computed < start:
                raise NotPublished(
                    f"{VITALS_STREAM} of {package}: Google's daily vitals end before {min(known)} "
                    f"({VITALS_TZ}), the window is {start}..{end}"
                )
            end = last_computed
        window = self.spec.stream(VITALS_STREAM).max_window_days
        records = []
        for first, last in split_window(start, end, window):
            rows: list[Row] = []
            for metric_set in metric_sets:
                rows += await self.vitals(client, tokens, package, metric_set, first, last)
            rows.sort(key=lambda r: (r["source_date"], r["metric_set"], r["dimensions_json"], r["metric"]))
            meta = PullMeta(
                source=SOURCE,
                stream=VITALS_STREAM,
                account_id=account,
                window_start=first,
                window_end=last,
                api_version=REPORTING_API_VERSION,
                store_app_ref=package,
            )
            records.append(writer.write_pull(meta, VITALS_SCHEMA, [to_vitals_batch(rows)] if rows else []))
        return records

    # --- voided purchases --------------------------------------------------------------------------------

    async def voided_purchases(
        self,
        client: HttpClient,
        tokens: AccessTokens,
        package: str,
        start: date,
        end: date,
        *,
        times: tuple[int, int] | None = None,
    ) -> list[Row]:
        """Voided one-time purchases and subscriptions voided in ``[start, end]`` (UTC days), every page;
        ``times`` (epoch ms, both inclusive) replaces the days' bounds when given."""
        url = f"{PUBLISHER_URL}/applications/{quote(package, safe='')}/purchases/voidedpurchases"
        first, last = times or (_epoch_ms(start), _epoch_ms(end + timedelta(days=1)) - 1)
        params = {
            "startTime": str(first),
            "endTime": str(last),
            "maxResults": str(VOIDED_PAGE),
            "type": "1",
        }
        rows: list[Row] = []
        while True:
            body = await self._get(client, tokens, url, params, PERMISSION_FINANCE)
            items = body.get("voidedPurchases") or []
            if not isinstance(items, list):
                raise BadResponse("voided purchases: voidedPurchases is not a list")
            rows += [parse_voided(item, package) for item in items]
            pagination = body.get("tokenPagination")
            following = pagination.get("nextPageToken") if isinstance(pagination, Mapping) else None
            if not following:
                return rows
            params = {**params, "token": str(following)}

    def voided_range(self, today: date | None = None) -> tuple[int, int]:
        """The epoch-ms range a voided purchases pull asks for: ``today`` and the 30 days before it, clamped
        to what the API accepts (P11.40): ``startTime`` no older than now - 30 days (plus ``VOIDED_MARGIN``),
        ``endTime`` not after now."""
        now = self._now().astimezone(UTC)
        end = today or now.date()
        now_ms = int(now.timestamp() * 1000)
        oldest = now_ms - _ms_of(VOIDED_DAYS_SPAN - VOIDED_MARGIN)
        first = max(_epoch_ms(end - timedelta(days=VOIDED_DAYS)), oldest)
        last = min(_epoch_ms(end + timedelta(days=1)) - 1, now_ms)
        return first, last

    async def pull_voided_to_lake(
        self, client: HttpClient, writer: LakeWriter, package: str, today: date | None = None
    ) -> PullRecord:
        """The last 30 days of voided purchases as one pull (keyed_upsert on the order id): every daily
        run reads the whole 30 days again, so a late void inside the overlap is never missed. The pull's
        window is the clamped range's UTC days (``voided_range``)."""
        first, last = self.voided_range(today)
        start, end = _day_of(first), _day_of(last)
        rows = await self.voided_purchases(
            client, self._tokens_for(None), package, start, end, times=(first, last)
        )
        rows.sort(key=lambda r: (r["source_date"], r["order_id"]))
        meta = PullMeta(
            source=SOURCE,
            stream=VOIDED_STREAM,
            account_id=self.account_id(),
            window_start=start,
            window_end=end,
            api_version=API_VERSION,
            store_app_ref=package,
        )
        return writer.write_pull(
            meta, VOIDED_SCHEMA, [pa.RecordBatch.from_pylist(rows, schema=VOIDED_SCHEMA)] if rows else []
        )

    async def pull(self, client: HttpClient, start: date, end: date) -> list[tuple[str, str]]:
        """``(day, order id)`` of every voided purchase of the window (``connector:contract``, ``mia dev
        record``): one request series per window of at most 30 days."""
        tokens, package = self._tokens_for(None), self.package
        out: list[tuple[str, str]] = []
        for first, last in split_window(start, end, self.max_window_days):
            for row in await self.voided_purchases(client, tokens, package, first, last):
                out.append((row["source_date"].isoformat(), str(row["order_id"])))
        return out

    async def live_probe(self, client: HttpClient, start: date, end: date) -> list[tuple[str, str]]:
        """A bounded read for ``mia dev live-check`` and ``mia dev record --probe`` (P4.14).

        The voided purchases of the window (as ``pull``), one listing page of every bucket family (each
        listed name must still match its family's file name pattern, so a renamed report fails here) and
        the app's newest ``installs`` and ``crashes`` overview files, parsed as the bucket pull parses them.
        Reviews and cancellation files carry user text and are listed, never downloaded.
        """
        tokens, package, bucket = self._tokens_for(None), self.package, self.bucket()
        out = await self.pull(client, start, end)
        for family in BUCKET_FAMILIES:
            listed = await self.list_objects(
                client, tokens, bucket, family.prefix, limit=PROBE_OBJECTS, first_page_only=True
            )
            known = [o for n, g, m in listed if (o := classify(n, g, m, family)) is not None]
            if listed and not known:
                raise BadResponse(
                    f"bucket {family.prefix}: no listed object matches the {family.stream} names"
                )
            out += [("", f"{family.stream}:{o.name}") for o in known]
        stats = {f.prefix.split("/")[1]: f for f in BUCKET_FAMILIES if f.daily}
        for report in PROBE_REPORTS:
            family = stats[report]
            prefix = f"{family.prefix}{report}_{package}_"
            listed = await self.list_objects(client, tokens, bucket, prefix, first_page_only=True)
            overviews = [
                o
                for n, g, m in listed
                if (o := classify(n, g, m, family)) is not None and o.dimension == "overview"
            ]
            if overviews:
                newest = max(overviews, key=lambda o: (o.month or date.min, o.name))
                rows = object_rows(newest, await self.download(client, tokens, bucket, newest))
                out += [(row["source_date"].isoformat(), f"{family.stream}:{newest.name}") for row in rows]
        return out

    # --- reviews --------------------------------------------------------------------------------------

    async def reviews(
        self, client: HttpClient, tokens: AccessTokens, package: str, *, first_page_only: bool = False
    ) -> list[Row]:
        """Every review the API returns for the app (the last 7 days), sorted by review id."""
        url = f"{PUBLISHER_URL}/applications/{quote(package, safe='')}/reviews"
        params = {"maxResults": str(REVIEWS_PAGE)}
        found: dict[str, Row] = {}
        while True:
            body = await self._get(client, tokens, url, params, PERMISSION_REVIEWS)
            items = body.get("reviews") or []
            if not isinstance(items, list):
                raise BadResponse("reviews: reviews is not a list")
            for item in items:
                review = parse_review(item, package)
                found.setdefault(str(review["review_id"]), review)
            pagination = body.get("tokenPagination")
            following = pagination.get("nextPageToken") if isinstance(pagination, Mapping) else None
            if not following or first_page_only:
                return [found[k] for k in sorted(found)]
            params = {**params, "token": str(following)}

    async def pull_reviews_to_lake(self, client: HttpClient, writer: LakeWriter, package: str) -> PullRecord:
        """The app's recent reviews as one pull (written only after the last page)."""
        rows = await self.reviews(client, self._tokens_for(None), package)
        meta = PullMeta(
            source=SOURCE, stream=REVIEWS_STREAM, account_id=self.account_id(), api_version=API_VERSION,
            store_app_ref=package,
        )  # fmt: skip
        batch = pa.RecordBatch.from_pylist(rows, schema=REVIEWS_SCHEMA)
        return writer.write_pull(meta, REVIEWS_SCHEMA, [batch] if rows else [])

    # --- prices and releases (P7.12) -------------------------------------------------------------------

    async def _listing(
        self, client: HttpClient, tokens: AccessTokens, path: str, key: str, permission: str
    ) -> list[Mapping[str, Any]]:
        """Every item of a monetization API listing, following ``nextPageToken``."""
        url = f"{PUBLISHER_URL}{path}"
        params = {"pageSize": str(PRODUCTS_PAGE)}
        items: list[Mapping[str, Any]] = []
        while True:
            body = await self._get(client, tokens, url, params, permission)
            page = body.get(key) or []
            if not isinstance(page, list):
                raise BadResponse(f"{path}: {key} is not a list")
            items += page
            following = body.get("nextPageToken")
            if not following:
                return items
            params = {**params, "pageToken": str(following)}

    async def base_plan_prices(self, client: HttpClient, tokens: AccessTokens, package: str) -> list[Row]:
        """Every regional price of the app's subscription base plans, offer phases and one-time products."""
        app = f"/applications/{quote(package, safe='')}"
        rows: list[Row] = []
        for item in await self._listing(client, tokens, f"{app}/subscriptions", "subscriptions",
                                        PERMISSION_MONETIZATION):  # fmt: skip
            rows += subscription_rows(item, package)
        for item in await self._listing(client, tokens, f"{app}/subscriptions/-/basePlans/-/offers",
                                        "subscriptionOffers", PERMISSION_MONETIZATION):  # fmt: skip
            rows += offer_rows(item, package)
        for item in await self._listing(client, tokens, f"{app}/oneTimeProducts", "oneTimeProducts",
                                        PERMISSION_MONETIZATION):  # fmt: skip
            rows += one_time_rows(item, package)
        return rows

    async def releases(self, client: HttpClient, tokens: AccessTokens, package: str) -> list[Row]:
        """Every track release of the app with its version codes, read inside a new edit that is deleted
        afterwards (never committed, so nothing on the app changes)."""
        app = f"{PUBLISHER_URL}/applications/{quote(package, safe='')}"
        headers = {
            "Authorization": await tokens.bearer(client),
            "Accept": "application/json",
            "Content-Type": "application/json",
        }
        async with self._needs(PERMISSION_RELEASES):
            opened = await client.request("POST", f"{app}/edits", headers=headers, content=b"{}")
        edit = _text(_json_object(opened.body, "edit"), "id")
        if edit is None:
            raise BadResponse(f"edit of {package}: the answer names no edit id")
        edit_url = f"{app}/edits/{quote(edit, safe='')}"
        try:
            body = await self._get(client, tokens, f"{edit_url}/tracks", None, PERMISSION_RELEASES)
        finally:
            delete_headers = {"Authorization": await tokens.bearer(client)}
            async with self._needs(PERMISSION_RELEASES):
                await client.request("DELETE", edit_url, headers=delete_headers)
        return release_rows(body, package)

    async def _packages(
        self, client: HttpClient, tokens: AccessTokens, packages: Sequence[str] | None
    ) -> list[str]:
        if packages is not None:
            return sorted(set(packages))
        return [str(app["package_name"]) for app in await self.apps(client, tokens)]

    async def pull_base_plan_prices_to_lake(
        self,
        client: HttpClient,
        writer: LakeWriter,
        packages: Sequence[str] | None = None,
        *,
        bound: Sequence[str] | None = None,
    ) -> PullRecord:
        """The prices of every app the service account sees (or of ``packages``) as one full-snapshot pull,
        written only after the last page read (V-02); an unchanged snapshot writes nothing (V-08). Only the
        writer process calls this (T-01). An app that fails is skipped (``_write_snapshot``)."""
        return await self._snapshot(
            client, writer, packages, self.base_plan_prices, BASE_PLAN_PRICES_STREAM, BASE_PLAN_PRICES_SCHEMA,
            price_key, bound,
        )  # fmt: skip

    async def pull_releases_to_lake(
        self,
        client: HttpClient,
        writer: LakeWriter,
        packages: Sequence[str] | None = None,
        *,
        bound: Sequence[str] | None = None,
    ) -> PullRecord:
        """The track releases of every app (or of ``packages``) as one full-snapshot pull (V-02, V-08)."""
        return await self._snapshot(
            client, writer, packages, self.releases, RELEASES_STREAM, RELEASES_SCHEMA, release_key, bound
        )

    async def _snapshot(
        self,
        client: HttpClient,
        writer: LakeWriter,
        packages: Sequence[str] | None,
        read: Callable[[HttpClient, AccessTokens, str], Any],
        stream: str,
        schema: pa.Schema,
        key: Callable[[Row], Any],
        bound: Sequence[str] | None = None,
    ) -> PullRecord:
        """One full snapshot of ``stream`` over every app (P11.40: per-app isolation).

        An app whose read fails with an optional ``PermissionMissing`` or a ``RequestRejected`` is skipped and
        the other apps are read. A snapshot that skipped an app is written ``complete = false``: it is kept in
        the lake but never published, because the app's absence would read as "its rows ended" in the
        ``hist`` versions (V-02). Then the pull stops naming the skipped apps (``_skipped``); when every app
        failed nothing is written.

        An app Google answers as suspended or not found (``unreachable_app``, P11.71) is out of reach: it is
        named once in the log and left out, and the snapshot of the other apps is complete; when no app was
        readable, the pull stops naming them all.

        P14.04: with ``bound`` (the scheduler's pulls: the packages bound to a project), an app bound to no
        project whose read fails is left out the same way: the snapshot stays complete and the stream is
        never held for it, also when no app is bound or none could be read (review r1); when none could be
        read the snapshot is written incomplete and never published (review r2). hist reads a snapshot
        as the whole account, so the snapshot still covers every app; an app bound to no project reaches no
        project (hist and core take project_id from bindings)."""
        tokens = self._tokens_for(None)
        names = await self._packages(client, tokens, packages)
        mine = None if bound is None else set(bound)
        rows: list[Row] = []
        skipped: list[tuple[str, ConnectorError]] = []
        unreachable: list[tuple[str, ConnectorError]] = []
        for package in names:
            try:
                rows += await read(client, tokens, package)
            except (PermissionMissing, RequestRejected) as exc:
                if unreachable_app(exc) or (mine is not None and package not in mine and _skippable(exc)):
                    unreachable.append((package, exc))
                    continue
                if not _skippable(exc):
                    raise
                skipped.append((package, exc))
        unbound_only = mine is not None and not skipped and all(p not in mine for p, _ in unreachable)
        nothing_read = bool(names) and len(skipped) + len(unreachable) == len(names)
        if nothing_read and not unbound_only:
            raise _skipped(stream, skipped + unreachable, len(names))
        _out_of_reach(stream, [(p, unreachable_app(e) or UNBOUND_FAILED) for p, e in unreachable])
        if nothing_read:
            # review r1: failures of apps bound to no project alone never stop (hold) the stream, also with
            # nothing bound (P14.04 (b)). Review r2: but with no app read the snapshot is not the account, so
            # it is written incomplete (never published; hist keeps the last good versions) and named here
            log.warning(
                "google_play %s: no app of the account could be read; the snapshot is not published",
                stream, extra={"stream": stream, "snapshot_unpublished": True},
            )  # fmt: skip
        record = self._write_snapshot(
            writer, stream, schema, sorted(rows, key=key), complete=not skipped and not nothing_read
        )
        if skipped:
            raise _skipped(stream, skipped, len(names) - len(unreachable))
        return record

    def _write_snapshot(
        self, writer: LakeWriter, stream: str, schema: pa.Schema, rows: list[Row], *, complete: bool = True
    ) -> PullRecord:
        meta = PullMeta(
            source=SOURCE, stream=stream, account_id=self.account_id(), api_version=API_VERSION,
            complete=complete,
        )  # fmt: skip
        batches = [pa.RecordBatch.from_pylist(rows, schema=schema)] if rows else []
        return writer.write_pull(meta, schema, batches)

    # --- the app's scheduler (P11.14) --------------------------------------------------------------------

    gap_streams: frozenset[str] = frozenset({VITALS_STREAM})
    """The day stream the daily gap scan checks: a vitals pull covers exactly the days of its window."""

    def lake_accounts(self, scope: PullScope) -> tuple[str, ...]:
        """The lake account this connection's pulls write: the developer account of the report bucket."""
        return (self.account_id(),)

    def bucket_cursor(self, writer: LakeWriter, family: BucketFamily) -> Cursor:
        """The generation of every object of ``family`` the lake already holds for this account: a scheduled
        bucket pull downloads only objects with a newer generation (V-08). A pull written at a parse
        revision below the family's does not count, so such an object is read once more (P15.21)."""
        account = self.account_id()
        newest: dict[str, str] = {}
        for record in writer.index().pulls:
            if (record.source, record.stream, record.account_id) != (SOURCE, family.stream, account):
                continue
            parts = split_revision(record.source_revision) if record.complete else None
            if parts is None:
                continue
            name, generation, parse = parts
            if parse < family.parse_revision:
                continue
            generation = generation.zfill(GENERATION_DIGITS)
            if generation > newest.get(name, ""):
                newest[name] = generation
        return {name: (generation.lstrip("0") or "0", None) for name, generation in newest.items()}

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
        """The scheduler's pull of one declared stream of the developer account.

        A bucket family downloads the objects whose generation the lake does not hold yet (the window is not
        used: the listing names every file), of the packages ``scope`` binds (P11.41; account-wide files
        and a call without ``scope`` read every package); vitals read ``[start, end]``, voided purchases
        their last 30 days and reviews their last 7 days, for the packages ``scope`` binds (P14.04; a call
        without ``scope`` reads every app the service account sees); prices and releases are full snapshots
        of every app, where an app bound to no project that fails is left out (``_snapshot``). Only the
        writer process calls this (T-01).
        """
        families = {f.stream: f for f in BUCKET_FAMILIES}
        bound = scope.bound(APP_SELECTOR) if scope is not None else None
        if stream in families:
            family = families[stream]
            seen = self.bucket_cursor(writer, family)
            return (await self.pull_bucket_to_lake(client, writer, (family,), seen, bound)).records
        if stream == BASE_PLAN_PRICES_STREAM:
            return [await self.pull_base_plan_prices_to_lake(client, writer, bound=bound)]
        if stream == RELEASES_STREAM:
            return [await self.pull_releases_to_lake(client, writer, bound=bound)]
        if stream not in (VITALS_STREAM, VOIDED_STREAM, REVIEWS_STREAM):
            raise KeyError(f"{SOURCE} has no stream {stream!r}")
        records: list[PullRecord] = []
        if bound is not None and not bound:
            return records  # P14.04: nothing bound, nothing of the account is read (``plannable`` waits)
        names = await self._packages(client, self._tokens_for(None), bound)
        skipped: list[tuple[str, ConnectorError]] = []
        unreachable: list[tuple[str, ConnectorError]] = []
        not_published: list[tuple[str, NotPublished]] = []
        read_until: dict[str, date | None] = {}  # vitals: the last day each app's pulls hold (None: none)
        for package in names:
            # P11.40: one app's optional 403 or rejected request skips only that app
            try:
                if stream == VITALS_STREAM:
                    pulled = await self.pull_vitals_to_lake(client, writer, package, start, end)
                    records += pulled
                    read_until[package] = max((r.window_end for r in pulled if r.window_end), default=None)
                elif stream == VOIDED_STREAM:
                    records.append(await self.pull_voided_to_lake(client, writer, package))
                else:
                    records.append(await self.pull_reviews_to_lake(client, writer, package))
            except NotPublished as exc:
                read_until[package] = None
                # P11.59: an app whose vitals are not computed for the window yet; the restatement window
                # and the gap scan read its days later, so it only makes the job wait when no app had any
                not_published.append((package, exc))
            except (PermissionMissing, RequestRejected) as exc:
                if unreachable_app(exc):  # P11.71: suspended or not found, the app is out of reach
                    unreachable.append((package, exc))
                    continue
                if not _skippable(exc):
                    raise
                skipped.append((package, exc))
        if names and len(unreachable) == len(names):
            raise _skipped(stream, unreachable, len(names))
        _out_of_reach(stream, [(p, unreachable_app(e) or "") for p, e in unreachable])
        reachable = len(names) - len(unreachable)
        if skipped:
            raise _skipped(stream, skipped, reachable)
        if reachable and len(not_published) == reachable:
            raise not_published[0][1]
        if stream == VITALS_STREAM:
            self._wait_for_apps_behind(read_until, start, end)
        return records

    def _wait_for_apps_behind(self, read_until: Mapping[str, date | None], start: date, end: date) -> None:
        """``NotPublished`` when an app's vitals stop before days another app's pull holds and the
        restatement window no longer re-reads them (P11 review r1).

        Every app writes under the developer account, so the gap scan counts a day as covered once any app
        holds it: an app behind the others on days older than the restatement window would never be read
        for them. The job then waits and reads its window again (the other apps' pulls are already written;
        an unchanged re-read writes nothing, V-08). Days the restatement window re-reads, and days no app
        holds, need no wait: the daily pull and the gap scan read them."""
        held = [day for day in read_until.values() if day is not None]
        if not held:
            return
        today = self._now().astimezone(ZoneInfo(VITALS_TZ)).date()
        # the newest day another app holds that the daily pull no longer re-reads
        last_not_reread = min(
            max(held), end, today - timedelta(days=self.spec.stream(VITALS_STREAM).restatement_days)
        )
        behind = sorted(
            package
            for package, until in read_until.items()
            if (start if until is None else until + timedelta(days=1)) <= last_not_reread
        )
        if behind:
            raise NotPublished(
                f"{VITALS_STREAM}: {len(behind)} app(s) behind the others up to {last_not_reread} "
                f"({', '.join(behind[:SKIPPED_SHOWN])}); the days are older than the restatement window, so "
                "the window is read again once Google computes them",
                retry_after=VITALS_BEHIND_WAIT,
            )

    # --- source card ----------------------------------------------------------------------------------

    async def apps(self, client: HttpClient, tokens: AccessTokens) -> list[Row]:
        """Every app the service account sees (Reporting API ``apps:search``), sorted by package name."""
        url = f"{REPORTING_URL}/apps:search"
        params = {"pageSize": str(APPS_PAGE)}
        found: dict[str, Row] = {}
        while True:
            body = await self._get(client, tokens, url, params, PERMISSION_APPS)
            items = body.get("apps") or []
            if not isinstance(items, list):
                raise BadResponse("apps: apps is not a list")
            for item in items:
                if not isinstance(item, Mapping) or not _text(item, "packageName"):
                    raise BadResponse("apps: an app without packageName")
                package = str(item["packageName"])
                found.setdefault(
                    package, {"package_name": package, "display_name": _text(item, "displayName")}
                )
            following = body.get("nextPageToken")
            if not following:
                return [found[k] for k in sorted(found)]
            params = {**params, "pageToken": str(following)}

    async def discover(self, credential: Mapping[str, str]) -> Sequence[DiscoveredPart]:
        """Every app the service account sees as a ``store_app`` binding (its package name)."""
        tokens = self._tokens_for(credential)
        self.bucket(credential)
        return [
            DiscoveredPart(
                selector_type=APP_SELECTOR,
                selector_value=str(app["package_name"]),
                label=f"{app['display_name'] or app['package_name']} ({app['package_name']})",
            )
            for app in await self.apps(self.client(), tokens)
        ]

    async def test_connection(self, credential: Mapping[str, str]) -> ConnectionCheck:
        """The key (the app list), the report bucket (required), then the financial reports (optional)."""
        tokens = self._tokens_for(credential)
        bucket = self.bucket(credential)
        client = self.client()
        apps = await self.apps(client, tokens)
        await self.list_objects(client, tokens, bucket, "stats/", limit=1, first_page_only=True)
        notes = [f"{len(apps)} app(s) visible; the report bucket {bucket} is readable."]
        try:
            await self.list_objects(
                client, tokens, bucket, "sales/", limit=1, first_page_only=True, permission=PERMISSION_FINANCE
            )
        except PermissionMissing:
            notes.append(
                f"Sales and earnings reports are not readable (optional; needs the {PERMISSION_FINANCE})."
            )
        else:
            notes.append("Sales and earnings reports are readable.")
        if apps:
            today = self._now().astimezone(ZoneInfo(VITALS_TZ)).date()
            package = str(apps[0]["package_name"])
            try:
                await self.reviews(client, tokens, package, first_page_only=True)
            except PermissionMissing:
                notes.append(f"Reviews are not readable (optional; needs the {PERMISSION_REVIEWS}).")
            else:
                notes.append("Reviews are readable.")
            await self.vitals(
                client, tokens, package, METRIC_SETS[0], today - timedelta(days=3), today - timedelta(days=3)
            )
            notes.append("Vitals are readable.")
            try:
                await self._get(
                    client, tokens, f"{PUBLISHER_URL}/applications/{quote(package, safe='')}/subscriptions",
                    {"pageSize": "1"}, PERMISSION_MONETIZATION,
                )  # fmt: skip
            except PermissionMissing:
                notes.append(
                    "Subscription and product prices are not readable (optional; needs the "
                    f"{PERMISSION_MONETIZATION})."
                )
            else:
                notes.append("Subscription and product prices are readable.")
        return ConnectionCheck(message=" ".join(notes))
