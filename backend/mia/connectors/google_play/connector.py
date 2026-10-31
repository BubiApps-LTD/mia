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
  (``source_revision`` = ``<object>@<generation>``, window = the file's month) that replaces the older
  generation of the same object in full. Installs (country files) → ``core.store_installs_daily``, review
  files → ``core.store_reviews``; the other families stay in ``raw``.
- **Vitals** (Play Developer Reporting API ``v1beta1``, ``vitals.py``): daily crash rate, ANR rate and slow
  start rate per app as Google computes them → ``core.store_vitals_daily`` (vendor_computed).
- **Voided purchases** (Android Publisher API ``v3``): the last 30 days, pulled daily with a 30-day overlap
  (``keyed_upsert`` on the order id); raw only.
- **Reviews** (Android Publisher API ``v3``): the reviews of the last 7 days the API returns
  (``keyed_upsert`` on the review id) → ``core.store_reviews``; the bucket's review files are the primary
  source for older reviews.
- **Apps:** the Reporting API's ``apps:search`` lists the apps the service account sees; discovery offers each
  as a ``store_app`` binding (package name).
- **T-08:** ``API_VERSION`` pins the Android Publisher API; the Reporting and Storage APIs have their own
  constants. All three are in ``docs/deprecations.yaml``.
- **Fake API** (``fake.py``): the contract suite and the fixture scenario drive the connector through it.
"""

import json
import os
import re
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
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
from mia.connectors.google_play.bucket import (
    BUCKET_FAMILIES,
    BUCKET_SCHEMA,
    BucketFamily,
    BucketObject,
    classify,
    decode_report,
    object_rows,
    schema_of,
    to_bucket_batch,
)
from mia.connectors.google_play.token import AccessTokens, load_service_account
from mia.connectors.google_play.vitals import (
    METRIC_SETS,
    VITALS_SCHEMA,
    VITALS_TZ,
    MetricSet,
    query_body,
    to_vitals_batch,
    vitals_rows,
)
from mia.lake.manifest import PullRecord
from mia.lake.writer import LakeWriter, PullMeta

API_VERSION: Final = "v3"
"""Android Publisher API version (voided purchases, reviews; T-08, docs/deprecations.yaml)."""
REPORTING_API_VERSION: Final = "v1beta1"
"""Play Developer Reporting API version (vitals, app list)."""
STORAGE_API_VERSION: Final = "v1"
"""Cloud Storage JSON API version (the report bucket)."""

SOURCE: Final = "google_play"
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
VOIDED_PAGE: Final = 1000
REVIEWS_PAGE: Final = 100
APPS_PAGE: Final = 1000
LIST_PAGE: Final = 1000

PERMISSION_APPS: Final = "'View app information' permission (Global) in Play Console"
PERMISSION_BUCKET: Final = (
    "access to the report bucket: invite the service account in Play Console (Users and permissions) "
    "with 'View app information'"
)
PERMISSION_FINANCE: Final = "'View financial data' permission (Global) in Play Console"
PERMISSION_REVIEWS: Final = "'Reply to reviews' permission in Play Console"

ENV_KEY_FILE: Final = "MIA_PLAY_SERVICE_ACCOUNT_FILE"
ENV_BUCKET: Final = "MIA_PLAY_BUCKET"
ENV_PACKAGE: Final = "MIA_PLAY_PACKAGE"
"""Where ``mia dev record google_play`` (no connection) reads the key, the bucket and the app."""
DOCS_TOKEN: Final = "mia-docs-token"  # noqa: S105 - a placeholder only a fake API accepts
"""Sent when no key is configured: only a fake API accepts it (contract suite, documentation fixtures)."""
NO_BUCKET: Final = "pubsite_prod_rev_00000000000000000000"
NO_PACKAGE: Final = "com.example.contract"
_BUCKET: Final = re.compile(r"\A(?:gs://)?(pubsite_prod(?:_rev)?_(\d+))/?\Z")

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
}
"""Every declared stream's raw schema; the warehouse stands in an empty view for a stream without pulls."""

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


# --- connector ---------------------------------------------------------------------------------------------


class GooglePlayConnector:
    """The C-05 connector: bucket, vitals, voided purchases and reviews of one Play developer account."""

    id: str = SOURCE
    API_VERSION: str = API_VERSION
    RAW_SCHEMAS: Mapping[str, pa.Schema] = RAW_SCHEMAS
    personal_fields: frozenset[str] = frozenset({"authorName", "purchaseToken"})
    """Recorded fixtures pseudonymise reviewer names and purchase tokens."""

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
        """The report bucket's name (``pubsite_prod_rev_<id>``) from the pasted Cloud Storage URI."""
        chosen = credential if credential is not None else self._credential
        text = (
            str(chosen.get("bucket_uri") or "")
            if chosen is not None
            else os.environ.get(ENV_BUCKET, "") or NO_BUCKET
        ).strip()
        match = _BUCKET.match(text)
        if match is None:
            raise AuthError("the bucket is not a Play Console report bucket (gs://pubsite_prod_rev_<number>)")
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
        """Re-raise a 403 as ``PermissionMissing`` naming the permission the call needs."""
        try:
            yield
        except PermissionMissing as exc:
            if exc.permission is not None:
                raise
            raise PermissionMissing(f"{exc} (needs the {permission})", permission=permission) from None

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
        permission = (
            PERMISSION_FINANCE
            if obj.family.stream in ("sales_reports", "earnings_reports")
            else (PERMISSION_BUCKET)
        )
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
    ) -> BucketResult:
        """One pull per object whose generation changed since ``seen`` and whose content is new (V-08).

        An object with a new generation but the MD5 already read is not downloaded; its cursor moves on.
        The pull's window is the file's month and its ``source_revision`` ``<object>@<generation>``, so it
        replaces the older generation of the same object, even when it has no data line (V-02). Only the
        writer process calls this (T-01).
        """
        tokens, bucket, account = self._tokens_for(None), self.bucket(), self.account_id()
        cursor: dict[str, tuple[str, str | None]] = dict(seen or {})
        records: list[PullRecord] = []
        downloaded: list[str] = []
        for family in families:
            listed = await self.list_objects(client, tokens, bucket, family.prefix)
            for name, generation, md5 in sorted(listed):
                obj = classify(name, generation, md5, family)
                if obj is None:
                    continue
                before = cursor.get(name)
                if before is not None and (before[0] == generation or (md5 is not None and before[1] == md5)):
                    cursor[name] = (generation, md5)
                    continue
                rows = object_rows(obj, await self.download(client, tokens, bucket, obj))
                meta = PullMeta(
                    source=SOURCE,
                    stream=family.stream,
                    account_id=account,
                    window_start=obj.month,
                    window_end=month_end(obj.month),
                    source_revision=obj.revision,
                    api_version=STORAGE_API_VERSION,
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

    async def pull_vitals_to_lake(
        self,
        client: HttpClient,
        writer: LakeWriter,
        package: str,
        start: date,
        end: date,
        metric_sets: Sequence[MetricSet] = METRIC_SETS,
    ) -> list[PullRecord]:
        """One pull per window chunk of ``[start, end]`` holding every metric set of the app's days."""
        tokens, account = self._tokens_for(None), self.account_id()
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
            )
            records.append(writer.write_pull(meta, VITALS_SCHEMA, [to_vitals_batch(rows)] if rows else []))
        return records

    # --- voided purchases --------------------------------------------------------------------------------

    async def voided_purchases(
        self, client: HttpClient, tokens: AccessTokens, package: str, start: date, end: date
    ) -> list[Row]:
        """Voided one-time purchases and subscriptions voided in ``[start, end]`` (UTC days), every page."""
        url = f"{PUBLISHER_URL}/applications/{quote(package, safe='')}/purchases/voidedpurchases"
        params = {
            "startTime": str(_epoch_ms(start)),
            "endTime": str(_epoch_ms(end + timedelta(days=1)) - 1),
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

    async def pull_voided_to_lake(
        self, client: HttpClient, writer: LakeWriter, package: str, today: date | None = None
    ) -> PullRecord:
        """The last 30 days of voided purchases as one pull (keyed_upsert on the order id): every daily
        run reads the whole 30 days again, so a late void inside the overlap is never missed."""
        end = today or self._now().astimezone(UTC).date()
        start = end - timedelta(days=VOIDED_DAYS)
        rows = await self.voided_purchases(client, self._tokens_for(None), package, start, end)
        rows.sort(key=lambda r: (r["source_date"], r["order_id"]))
        meta = PullMeta(
            source=SOURCE,
            stream=VOIDED_STREAM,
            account_id=self.account_id(),
            window_start=start,
            window_end=end,
            api_version=API_VERSION,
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
            source=SOURCE, stream=REVIEWS_STREAM, account_id=self.account_id(), api_version=API_VERSION
        )
        batch = pa.RecordBatch.from_pylist(rows, schema=REVIEWS_SCHEMA)
        return writer.write_pull(meta, REVIEWS_SCHEMA, [batch] if rows else [])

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
                selector_type="store_app",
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
        return ConnectionCheck(message=" ".join(notes))
