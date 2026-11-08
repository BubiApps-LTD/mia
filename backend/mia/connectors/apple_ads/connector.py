# SPDX-License-Identifier: AGPL-3.0-only

"""C-10 Apple Ads (docs/connectors/apple-ads.md): Apple Ads Platform API 1.0 only (D-14, ADR-0014).

- **Credential:** OAuth client credentials of an API user of the ad account: client ID, team ID, key ID,
  the ES256 private key whose public key the user uploaded, and the ad account ID. MIA signs the client
  secret JWT and trades it for one-hour access tokens (``token.py``), renewing both before they expire; an
  access token Apple refuses (HTTP 401) is traded anew once. Every API call carries ``X-AP-Context:
  adAccountId=<id>``. ``GET /v1/acls`` (``result.acls[].adAccount.id`` and ``roles``) proves the API user
  holds a read-capable role on the ad account; its time zone and currency come from ``GET
  /v1/ad-accounts/{id}`` (``result.timezone``, ``result.currency``), the shape the owner's real account
  answered (P11.19).
- **Reports** (``reports.py``, P11.21 the real shape): ``campaign_country_daily`` and ``search_terms_daily``
  (daily, ad account time zone, country or region, at most 90 days per request; search terms one query per
  campaign with metrics in the window), ``impression_share`` (UTC days, 30 per request, the apps those
  campaigns promote) and ``search_term_popularity`` (weekly, per country the account's campaigns target and
  week); every window is one pull that replaces its account days in full (V-02). Backfill runs newest first.
- **Entities and history** (``entities.py``, ``live.py``): daily snapshots of campaigns, ad groups and
  keywords through ``POST /v1/<entity>/query`` (answers wrapped in ``result``; keywords one query per ad group
  with an ``adGroupId`` filter, P11.20); Apple's audit history by day windows (``POST
  /v1/change-history/query``, then ``GET /v1/change-history/<detailId>`` per changed object for its fields,
  P11.22) → ``core.ad_change_events``;
  ``live_get`` of one campaign, ad group or keyword for the approval engine (``GET /v1/<type>/<id>`` →
  ``result``; an ad group with its keywords and negative keywords, a campaign with its negative keywords, both
  read through the same queries).
- **Scheduler** (P11.22): ``pull_stream_to_lake`` dispatches every declared stream for the app's scheduler
  (``mia.connectors.pulls``: history backfill on the first plan, the daily gap scan of ``gap_streams`` on the
  credential's ad account, ``lake_accounts``).
- **Writes** (P9.08, ``writes.py``): the write specs of the action catalog and ``apply_write``, one request
  per approved action sent once with the connection's write credential (the "API Read & Write" role).
- **Rate limits:** Apple publishes no number. ``Retry-After`` on HTTP 429 is obeyed by the base client;
  ``RateLimit-Remaining: 0`` holds the connection's next request for ``RateLimit-Reset`` seconds.
- **T-08:** ``API_VERSION`` pins the Platform API path version in every URL (docs/deprecations.yaml). There is
  no code path for Campaign Management API v5 (shuts down 2027-01-26).
- **Fake API** (``fake.py``): the contract suite and the fixture scenario drive the connector through it.
"""

import json
import os
import re
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Final

import pyarrow as pa

from mia.actions.dispatch import DispatchRejectedError, DispatchRequest
from mia.actions.links import platform_link
from mia.connectors.apple_ads import writes
from mia.connectors.apple_ads.entities import (
    ADGROUPS,
    AUDIT_PATH,
    AUDIT_SCHEMA,
    AUDIT_STREAM,
    CAMPAIGNS,
    ENTITY_STREAMS,
    EQUALS,
    IS_NULL,
    KEYWORDS,
    NEGATIVES_ENTITY,
    QUERY_PAGE,
    AuditObject,
    EntityStream,
    Filter,
    audit_body,
    audit_rows,
    change_detail,
    countries_of,
    detail_path,
    event_objects,
    event_time,
    id_value,
    promoted_app,
    query_body,
    query_page,
    query_path,
    zone,
)
from mia.connectors.apple_ads.live import ENTITY_PATHS, LiveObject, entity_fields, parse_entity
from mia.connectors.apple_ads.reports import (
    CAMPAIGN_COUNTRY_DAILY,
    PAGE_LIMIT,
    POPULARITY_PAGE,
    POPULARITY_PATH,
    POPULARITY_SCHEMA,
    REPORT_STREAMS,
    Account,
    ReportStream,
    campaigns_request,
    condition,
    items,
    popularity_body,
    popularity_rows,
    popularity_weeks,
    report_page,
    text,
)
from mia.connectors.apple_ads.token import TOKEN_HOST, AccessTokens
from mia.connectors.base import (
    AuthError,
    BadResponse,
    ConnectorError,
    ConnectorSpec,
    HttpClient,
    PermissionMissing,
    RequestRejected,
    TransientError,
    Transport,
    UnknownStream,
    backfill_windows,
    load_spec,
    make_client,
    split_window,
)
from mia.connectors.base.card import ConnectionCheck, DiscoveredPart
from mia.connectors.base.live import EntityNotFoundError, LiveEntity
from mia.connectors.base.scope import PullScope
from mia.connectors.base.spec import RateLimitSpec
from mia.lake.manifest import PullRecord
from mia.lake.writer import LakeWriter, PullMeta

API_VERSION: Final = "v1"
"""Apple Ads Platform API 1.0 (August 2026), path version ``/v1/`` (T-08, docs/deprecations.yaml)."""
SOURCE: Final = "apple_ads"
API_HOST: Final = "api.ads.apple.com"
API_URL: Final = f"https://{API_HOST}/{API_VERSION}"
CONTEXT_HEADER: Final = "X-AP-Context"
POPULARITY_STREAM: Final = "search_term_popularity"
Filters = list[dict[str, Any]]

ENV_PREFIX: Final = "MIA_APPLE_ADS_"
CREDENTIAL_FIELDS: Final = ("client_id", "team_id", "key_id", "private_key", "ad_account_id")
"""``mia dev record apple_ads`` (no connection) reads ``MIA_APPLE_ADS_<FIELD>`` for each field."""
DOCS_TOKEN: Final = "mia-docs-token"  # noqa: S105 - a placeholder only a fake API accepts
NO_ACCOUNT: Final = "4000001"
_ACCOUNT: Final = re.compile(r"\A\d{1,20}\Z")
READ_ROLE: Final = "API Account Read Only"
READ_ROLES: Final = (
    "Admin",
    "API Account Manager",
    "API Campaign Manager",
    "API Account Read Only",
    "Limited Access: API Read & Write",
    "Limited Access: API Read Only",
)
"""Every Apple Ads role that can read through the API. "API Campaign Manager" is missing from Apple's role
table but the owner's real account returns it (P11.19 probe, 2026-11-05)."""
_READ_ROLES: Final = frozenset(" ".join(r.split()).casefold() for r in READ_ROLES)
ACCOUNT_PATH: Final = "ad-accounts"
PERMISSION_READ: Final = (
    "the API user needs a role that can read this ad account (API Account Read Only, Limited Access: API "
    "Read Only or a role above them): Apple Ads → Account Settings → User Management"
)
RATE_REMAINING: Final = "RateLimit-Remaining"
RATE_RESET: Final = "RateLimit-Reset"
DEFAULT_RESET: Final = timedelta(seconds=60)

RAW_SCHEMAS: Final[Mapping[str, pa.Schema]] = {
    **{s.name: s.schema for s in REPORT_STREAMS},
    POPULARITY_STREAM: POPULARITY_SCHEMA,
    **{s.name: s.schema for s in ENTITY_STREAMS},
    AUDIT_STREAM: AUDIT_SCHEMA,
}
"""Every declared stream's raw schema; the warehouse stands in an empty view for a stream without pulls."""

Row = dict[str, Any]


def account_digits(value: str) -> str:
    """The ad account ID (digits); ``AuthError`` otherwise."""
    text_value = value.strip()
    if not _ACCOUNT.match(text_value):
        raise AuthError("the Apple Ads ad account ID is digits, e.g. 1234567 (Account Settings → Overview)")
    return text_value


def _acl_account(acl: Mapping[str, Any]) -> str | None:
    """The ad account ID of one ACL entry (``adAccount.id``)."""
    nested = acl.get("adAccount")
    return text(nested, "id") if isinstance(nested, Mapping) else None


def _roles(acl: Mapping[str, Any]) -> tuple[str, ...]:
    """The role names of one ACL entry (``roles``: names, or objects with a ``name``)."""
    roles = acl.get("roles")
    if not isinstance(roles, list):
        return ()
    names = (r.get("name") if isinstance(r, Mapping) else r for r in roles)
    return tuple(" ".join(n.split()) for n in names if isinstance(n, str) and n.strip())


def _role_key(role: str) -> str:
    return " ".join(role.split()).casefold()


def _header(headers: Mapping[str, str], name: str) -> str | None:
    lowered = name.lower()
    return next((v for k, v in headers.items() if k.lower() == lowered), None)


def paged_out(found: Sequence[object], offset: int, total: int | None, page_size: int, what: str) -> bool:
    """Whether a paged query has every row after a page of ``found`` objects that ends at ``offset``: at
    Apple's ``totalCount`` when the answer names one, else at an empty or short page. An empty page before
    the total is a ``TransientError`` (P11.27): the rows read are short of what Apple advertised, so the
    pull fails and is retried instead of publishing an incomplete ``replace_scope`` window (V-02)."""
    if total is None:
        return not found or len(found) < page_size
    if offset >= total:
        return True
    if not found:
        raise TransientError(f"{what}: an empty page after {offset} of the {total} rows Apple advertised")
    return False


class AppleAdsConnector:
    """The C-10 connector: reports, insights, entities and audit history of one Apple Ads ad account."""

    id: str = SOURCE
    API_VERSION: str = API_VERSION
    RAW_SCHEMAS: Mapping[str, pa.Schema] = RAW_SCHEMAS
    secret_fields: frozenset[str] = frozenset({"private_key", "client_secret", "access_token"})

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
        self.max_window_days: int = self.spec.stream(CAMPAIGN_COUNTRY_DAILY.name).max_window_days
        self._credential = dict(credential) if credential is not None else None
        self._transport = transport
        self._now = now or (lambda: datetime.now(UTC))
        self._tokens: AccessTokens | None = None
        self._card_tokens: tuple[tuple[tuple[str, str], ...], AccessTokens] | None = None
        """The tokens of the credential a card test or discovery was last given (one trade per test)."""
        self._account: Account | None = None

    @staticmethod
    def contract_api(host: str, status: int = 200, next_host: str | None = None) -> object:
        """The fake Apple Ads API ``connector:contract`` drives this connector with."""
        from mia.connectors.apple_ads.fake import FakeAppleAdsApi

        return FakeAppleAdsApi(status=status, redirect_host=next_host)

    # --- credential --------------------------------------------------------------------------------------

    def _environment(self) -> dict[str, str] | None:
        values = {f: os.environ.get(f"{ENV_PREFIX}{f.upper()}", "").strip() for f in CREDENTIAL_FIELDS}
        return values if values["client_id"] else None

    def _chosen(self, credential: Mapping[str, str] | None) -> Mapping[str, str] | None:
        if credential is not None:
            return credential
        return self._credential if self._credential is not None else self._environment()

    def tokens(self, credential: Mapping[str, str] | None = None) -> AccessTokens:
        """The access tokens of ``credential`` (a fresh source) or of the connection (cached)."""
        if credential is not None:
            key = tuple(sorted((k, str(v)) for k, v in credential.items()))
            if self._card_tokens is None or self._card_tokens[0] != key:
                self._card_tokens = (key, AccessTokens.from_credential(credential, self._now))
            return self._card_tokens[1]
        if self._tokens is None:
            chosen = self._chosen(None)
            self._tokens = (
                AccessTokens.from_credential(chosen, self._now)
                if chosen is not None
                else AccessTokens(None, None, None, None, self._now, static=DOCS_TOKEN)
            )
        return self._tokens

    def account_id(self, credential: Mapping[str, str] | None = None) -> str:
        """The ad account the connection reads: the connection's account (V-02)."""
        chosen = self._chosen(credential)
        value = str(chosen.get("ad_account_id") or "") if chosen is not None else NO_ACCOUNT
        if not value.strip():
            raise AuthError("the credential needs the Apple Ads ad account ID")
        return account_digits(value)

    def ui_link(self, entity: str, campaign_id: str) -> str | None:
        """The entity's page in the platform UI for a ``manual_required`` action (P9.10)."""
        return platform_link(SOURCE, self.account_id(), entity, campaign_id)

    def client(self) -> HttpClient:
        """The connection's client: paced by the declared rate limit on the network (T-03)."""
        if self._transport is None:
            return make_client(self.egress_domains, rate_limit=self.rate_limit)
        return make_client(self.egress_domains, self._transport)

    # --- requests ------------------------------------------------------------------------------------

    async def call(
        self,
        client: HttpClient,
        method: str,
        path: str,
        *,
        body: Mapping[str, Any] | None = None,
        params: Mapping[str, str] | None = None,
        credential: Mapping[str, str] | None = None,
        tokens: AccessTokens | None = None,
    ) -> Mapping[str, Any]:
        """One Platform API call with the ad account context; a refused access token is traded anew once."""
        tokens = tokens or self.tokens(credential)
        content = None if body is None else json.dumps(body, separators=(",", ":")).encode("utf-8")
        for attempt in (1, 2):
            headers = {
                "Authorization": await tokens.bearer(client),
                CONTEXT_HEADER: f"adAccountId={self.account_id(credential)}",
                "Accept": "application/json",
            }
            if content is not None:
                headers["Content-Type"] = "application/json"
            try:
                response = await client.request(
                    method, f"{API_URL}/{path}", params=params, headers=headers, content=content
                )
                break
            except PermissionMissing:
                raise PermissionMissing(
                    f"Apple Ads refused {method} /{path} ({PERMISSION_READ})", permission=READ_ROLE
                ) from None
            except AuthError:
                if tokens.static is not None or attempt == 2:
                    raise AuthError(
                        "Apple Ads refused the access token: check that the API user still exists and the "
                        "uploaded public key matches the private key (Account Settings → API)"
                    ) from None
                tokens.forget()
        self._obey(client, response.headers)
        answer: object = response.body
        if isinstance(answer, bytes | bytearray):
            try:
                answer = json.loads(answer)
            except (UnicodeDecodeError, ValueError):
                raise BadResponse(f"the answer of {method} {API_HOST}/{path} is not JSON") from None
        if not isinstance(answer, Mapping):
            raise BadResponse(f"the answer of {method} {API_HOST}/{path} is not a JSON object")
        return answer

    @staticmethod
    def _obey(client: HttpClient, headers: Mapping[str, str]) -> None:
        """At ``RateLimit-Remaining: 0`` hold the next request until Apple's reset (``RateLimit-Reset``)."""
        remaining = _header(headers, RATE_REMAINING)
        if remaining is None or remaining.strip() != "0":
            return
        reset = _header(headers, RATE_RESET)
        try:
            wait = timedelta(seconds=max(0, int(str(reset).strip()))) if reset else DEFAULT_RESET
        except ValueError:
            wait = DEFAULT_RESET
        client.bucket.pause(wait)

    async def query(
        self,
        client: HttpClient,
        entity: str,
        filters: Sequence[Filter] = (),
        credential: Mapping[str, str] | None = None,
    ) -> list[Mapping[str, Any]]:
        """Every object of ``POST /v1/<entity>/query`` (P11.20): filters, an ``id`` sort (``order: ASC``) and
        ``pagination: {offset, pageSize, fetchTotalCount}`` in the body, the page in ``result``. Paging stops
        at Apple's total, or at an empty or short page when the answer names none (``paged_out``)."""
        out: list[Mapping[str, Any]] = []
        path = query_path(entity)
        offset = 0
        while True:
            body = query_body(offset, QUERY_PAGE, filters)
            answer = await self.call(client, "POST", path, body=body, credential=credential)
            found, total = query_page(answer, f"POST /{path}")
            out += found
            offset += len(found)
            if paged_out(found, offset, total, QUERY_PAGE, f"POST /{path}"):
                return out

    async def account(self, client: HttpClient, credential: Mapping[str, str] | None = None) -> Account:
        """The ad account (name, currency, time zone, the API user's roles): the API user's ACL entry for it
        from ``GET /v1/acls`` must name a read-capable role (``READ_ROLES``), then ``GET
        /v1/ad-accounts/{id}`` gives its time zone and currency. Test and discovery both start here, so a
        missing role is the same ``PermissionMissing`` in both."""
        wanted = self.account_id(credential)
        body = await self.call(client, "GET", "acls", credential=credential)
        entry = next((a for a in items(body, "result", "acls") if _acl_account(a) == wanted), None)
        roles = _roles(entry) if entry is not None else ()
        if entry is None or not any(_role_key(r) in _READ_ROLES for r in roles):
            held = f"holds {', '.join(roles)}" if roles else "has no role"
            raise PermissionMissing(
                f"the API user {held} on ad account {wanted} ({PERMISSION_READ})", permission=READ_ROLE
            )
        answer = await self.call(client, "GET", f"{ACCOUNT_PATH}/{wanted}", credential=credential)
        found = answer.get("result")
        if not isinstance(found, Mapping):
            raise BadResponse(f"ad account {wanted}: the answer has no result object")
        if text(found, "id") not in (None, wanted):
            raise BadResponse(f"ad account {wanted}: Apple answered another ad account")
        tz = text(found, "timezone")
        if tz is None:
            raise BadResponse(f"ad account {wanted}: no time zone")
        nested = entry.get("adAccount")
        currency = text(found, "currency")
        return Account(
            account_id=wanted,
            name=text(found, "name") or (text(nested, "name") if isinstance(nested, Mapping) else None),
            currency=currency.upper() if currency else None,
            time_zone=tz,
            roles=roles,
        )

    async def account_info(self, client: HttpClient) -> Account:
        """The connection's ad account, read once per connector instance (``source_tz`` of every row)."""
        if self._account is None:
            self._account = await self.account(client)
        return self._account

    # --- reports -------------------------------------------------------------------------------------

    async def report_query(
        self, client: HttpClient, path: str, body: Callable[[int, int], Mapping[str, Any]], page_size: int
    ) -> list[Mapping[str, Any]]:
        """Every row of a report or insight query (P11.21): ``pagination: {offset, pageSize}`` in the body,
        the rows in ``result.rows``. Paging stops at Apple's ``pagination.totalCount``, or at an empty or
        short page when the answer names none (search term popularity); an empty page short of the total is
        a ``TransientError`` (``paged_out``)."""
        out: list[Mapping[str, Any]] = []
        offset = 0
        while True:
            answer = await self.call(client, "POST", path, body=body(offset, page_size))
            found, total = report_page(answer, f"POST /{path}")
            out += found
            offset += len(found)
            if paged_out(found, offset, total, page_size, f"POST /{path}"):
                return out

    async def report_campaigns(
        self, client: HttpClient, start: date, end: date, *, utc: bool = False
    ) -> list[Mapping[str, Any]]:
        """The metadata of every campaign with metrics in ``[start, end]`` (the campaign report without days
        or countries), in the ad account's time zone or in UTC."""
        request = campaigns_request(start, end, "UTC" if utc else "ORTZ")

        def body(offset: int, size: int) -> dict[str, Any]:
            return {**request, "pagination": {"offset": offset, "pageSize": size}}

        rows = await self.report_query(client, CAMPAIGN_COUNTRY_DAILY.path, body, PAGE_LIMIT)
        out = []
        for row in rows:
            metadata = row.get("metadata")
            if not isinstance(metadata, Mapping) or text(metadata, "id") is None:
                raise BadResponse("an Apple Ads campaign report row without metadata.id")
            out.append(metadata)
        return out

    async def _scopes(
        self, client: HttpClient, stream: ReportStream, start: date, end: date
    ) -> list[Filters]:
        """The filters of each query of a window: one per campaign with metrics in it (``campaign``), one
        naming the apps those campaigns promote (``app``) or one without (the ad account)."""
        if stream.per is None:
            return [[]]
        campaigns = await self.report_campaigns(client, start, end, utc=stream.utc)
        if stream.per == "campaign":
            ids = sorted({str(text(c, "id")) for c in campaigns}, key=lambda i: (len(i), i))
            return [[condition("campaignId", "EQUALS", [i])] for i in ids]
        apps = sorted({a for c in campaigns if (a := text(c, "promotedObjectId")) is not None})
        return [[condition("promotedObjectId", "IN", apps)]] if apps else []

    async def read(self, client: HttpClient, stream: ReportStream, start: date, end: date) -> list[Row]:
        """The raw rows of ``stream`` for ``[start, end]`` (paged queries; at most ``max_days``)."""
        if (end - start).days + 1 > stream.max_days:
            raise ValueError(f"{stream.name}: a window of at most {stream.max_days} days")
        account = await self.account_info(client)
        results: list[Mapping[str, Any]] = []
        for filters in await self._scopes(client, stream, start, end):

            def body(offset: int, size: int, only: Filters = filters) -> dict[str, Any]:
                return stream.body(start, end, offset, size, only)

            results += await self.report_query(client, stream.path, body, PAGE_LIMIT)
        return stream.rows(results, account)

    def _meta(self, stream: str, first: date | None = None, last: date | None = None) -> PullMeta:
        return PullMeta(
            source=SOURCE,
            stream=stream,
            account_id=self.account_id(),
            window_start=first,
            window_end=last,
            api_version=API_VERSION,
        )

    @staticmethod
    def _write(writer: LakeWriter, meta: PullMeta, schema: pa.Schema, rows: list[Row]) -> PullRecord:
        batches = [pa.RecordBatch.from_pylist(rows, schema=schema)] if rows else []
        return writer.write_pull(meta, schema, batches)

    async def pull_window_to_lake(
        self, client: HttpClient, writer: LakeWriter, stream: ReportStream, start: date, end: date
    ) -> list[PullRecord]:
        """One pull per window chunk of ``[start, end]`` (oldest first): each replaces the account days of
        its window in full, even with no row left (V-02)."""
        window = self.spec.stream(stream.name).max_window_days
        return [
            self._write(
                writer, self._meta(stream.name, a, b), stream.schema, await self.read(client, stream, a, b)
            )
            for a, b in split_window(start, end, window)
        ]

    def backfill_plan(self, stream: str, today: date) -> list[tuple[date, date]]:
        """The history windows of ``stream`` newest first, back to its declared history depth."""
        declared = self.spec.stream(stream)
        oldest = today - timedelta(days=declared.backfill_depth_days)
        return backfill_windows(oldest, today, declared.max_window_days)

    async def pull_backfill_to_lake(
        self, client: HttpClient, writer: LakeWriter, stream: ReportStream, start: date, end: date
    ) -> list[PullRecord]:
        """The backfill of ``[start, end]``: one pull per chunk, **newest chunk first**."""
        window = self.spec.stream(stream.name).max_window_days
        return [
            self._write(
                writer, self._meta(stream.name, a, b), stream.schema, await self.read(client, stream, a, b)
            )
            for a, b in backfill_windows(start, end, window)
        ]

    async def pull(self, client: HttpClient, start: date, end: date) -> list[tuple[str, str]]:
        """``(day, campaign/country)`` of every campaign-country day of the window (``connector:contract``,
        ``mia dev record``): one paged report per window of at most ``max_window_days``."""
        out: list[tuple[str, str]] = []
        for first, last in split_window(start, end, self.max_window_days):
            rows = await self.read(client, CAMPAIGN_COUNTRY_DAILY, first, last)
            out += [
                (r["source_date"].isoformat(), f"{r['campaign_id']}/{r['country_reported'] or '-'}")
                for r in rows
            ]
        return out

    # --- search term popularity ----------------------------------------------------------------------

    async def campaign_countries(self, client: HttpClient) -> list[str]:
        """The countries or regions the ad account's campaigns target (where popularity is read)."""
        campaigns = await self.query(client, CAMPAIGNS.entity)
        return sorted({c for campaign in campaigns for c in countries_of(campaign)})

    async def read_popularity(self, client: HttpClient, start: date, end: date) -> list[Row]:
        """Apple's weekly search term popularity of the weeks starting in ``[start, end]`` for every targeted
        country: one query per country and week."""
        results: list[Mapping[str, Any]] = []
        for code in await self.campaign_countries(client):
            for week in popularity_weeks(start, end):

                def body(offset: int, size: int, country: str = code, first: date = week) -> dict[str, Any]:
                    return popularity_body(country, first, offset, size)

                results += await self.report_query(client, POPULARITY_PATH, body, POPULARITY_PAGE)
        return popularity_rows(results)

    async def pull_popularity_to_lake(
        self, client: HttpClient, writer: LakeWriter, start: date, end: date
    ) -> list[PullRecord]:
        """One pull per window chunk: each replaces the weeks starting in its window (V-02)."""
        window = self.spec.stream(POPULARITY_STREAM).max_window_days
        return [
            self._write(
                writer,
                self._meta(POPULARITY_STREAM, a, b),
                POPULARITY_SCHEMA,
                await self.read_popularity(client, a, b),
            )
            for a, b in split_window(start, end, window)
        ]

    # --- entities and audit history ----------------------------------------------------------------

    async def read_entities(self, client: HttpClient, stream: EntityStream) -> list[Row]:
        """Every object of an entity stream; keywords are asked per ad group (an ``adGroupId`` filter: the
        Platform API takes no keyword query without one)."""
        account = await self.account_info(client)
        if not stream.per_adgroup:
            return stream.rows(await self.query(client, stream.entity), account)
        results: list[Mapping[str, Any]] = []
        for adgroup_id in await self.adgroup_ids(client):
            only = [("adGroupId", EQUALS, [id_value(adgroup_id)])]
            results += await self.query(client, stream.entity, only)
        return stream.rows(results, account)

    async def adgroup_ids(self, client: HttpClient) -> list[str]:
        """The IDs of every ad group of the ad account, in order."""
        ids = {text(a, "id") for a in await self.query(client, ADGROUPS.entity)}
        if None in ids:
            raise BadResponse("an Apple Ads ad group without id")
        return sorted((i for i in ids if i is not None), key=lambda i: (len(i), i))

    async def pull_snapshot_to_lake(
        self, client: HttpClient, writer: LakeWriter, stream: EntityStream
    ) -> PullRecord:
        """One full snapshot of an entity stream as one pull (``keyed_upsert``; daily and after a write)."""
        if stream not in ENTITY_STREAMS:
            raise ValueError(f"{stream.name} is not an entity stream")
        return self._write(
            writer, self._meta(stream.name), stream.schema, await self.read_entities(client, stream)
        )

    async def read_audit(self, client: HttpClient, start: date, end: date) -> list[Row]:
        """Every change of the ad account days ``[start, end]`` (the account's time zone): the paged change
        history query of the window, then the changed fields of each changed object (P11.22)."""
        account = await self.account_info(client)
        tz = zone(account.time_zone)
        since = datetime(start.year, start.month, start.day, tzinfo=tz)
        after = end + timedelta(days=1)
        until = datetime(after.year, after.month, after.day, tzinfo=tz)
        events: list[Mapping[str, Any]] = []
        offset = 0
        while True:
            answer = await self.call(
                client, "POST", AUDIT_PATH, body=audit_body(since, until, offset, QUERY_PAGE)
            )
            found, total = query_page(answer, f"POST /{AUDIT_PATH}")
            events += found
            offset += len(found)
            if paged_out(found, offset, total, QUERY_PAGE, f"POST /{AUDIT_PATH}"):
                break
        objects: list[AuditObject] = []
        for event in events:
            if not start <= event_time(event).astimezone(tz).date() <= end:
                continue  # Apple's range is in UTC instants; a day outside the window needs no detail
            for entry in event_objects(event):
                detail_id = str(entry["detailId"])
                answer = await self.call(client, "GET", detail_path(detail_id))
                objects.append(AuditObject(event, entry, change_detail(answer, detail_id)))
        return audit_rows(objects, account, start, end)

    async def pull_audit_to_lake(
        self, client: HttpClient, writer: LakeWriter, start: date, end: date
    ) -> list[PullRecord]:
        """One pull per window chunk of the audit history: each replaces its account days in full."""
        window = self.spec.stream(AUDIT_STREAM).max_window_days
        return [
            self._write(
                writer, self._meta(AUDIT_STREAM, a, b), AUDIT_SCHEMA, await self.read_audit(client, a, b)
            )
            for a, b in split_window(start, end, window)
        ]

    # --- the app's scheduler (P11.22, like the pilot connectors of P11.14) --------------------------------

    gap_streams: frozenset[str] = frozenset({*(s.name for s in REPORT_STREAMS), AUDIT_STREAM})
    """The day streams the daily gap scan checks: each pull covers exactly the account days of its window
    (search term popularity is weekly: a week's pull is dated by its Sunday, so it is not gap-scanned)."""

    def lake_accounts(self, scope: PullScope) -> tuple[str, ...]:
        """The lake account this connection's pulls write: the credential's ad account."""
        return (self.account_id(),)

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
        """The scheduler's pull of one declared stream of the credential's ad account: a report, an insight
        and the audit history over ``[start, end]`` (its declared 180-day history stays inside the 183 days
        Apple answers), an entity stream as a full snapshot. A stream without a pull is ``UnknownStream``.
        Only the writer process calls this (T-01)."""
        reports = {s.name: s for s in REPORT_STREAMS}
        entities = {s.name: s for s in ENTITY_STREAMS}
        if stream in reports:
            return await self.pull_window_to_lake(client, writer, reports[stream], start, end)
        if stream == POPULARITY_STREAM:
            return await self.pull_popularity_to_lake(client, writer, start, end)
        if stream in entities:
            return [await self.pull_snapshot_to_lake(client, writer, entities[stream])]
        if stream == AUDIT_STREAM:
            return await self.pull_audit_to_lake(client, writer, start, end)
        raise UnknownStream(f"{SOURCE} has no stream {stream!r}")

    async def live_object(self, kind: str, entity_id: str, client: HttpClient) -> tuple[Account, LiveObject]:
        """The object of ``kind`` of the connection's ad account as read, with its keywords (an ad group),
        its campaign-level negative keywords (a campaign) or its ad group (a keyword)."""
        account = await self.account_info(client)
        entity = f"{kind}/{entity_id}"
        path = f"{ENTITY_PATHS[kind]}/{entity_id}"
        try:
            body = await self.call(client, "GET", path)
        except RequestRejected as exc:
            if exc.status in (400, 404):
                raise EntityNotFoundError(
                    f"{entity} is not a {kind} of ad account {account.account_id}"
                ) from None
            raise
        result = body.get("result")
        if not isinstance(result, Mapping) or text(result, "id") != entity_id:
            raise EntityNotFoundError(f"{entity} is not a {kind} of ad account {account.account_id}")
        owner = text(result, "adAccountId")
        if owner is not None and owner != account.account_id:
            raise EntityNotFoundError(f"{entity} belongs to another ad account")
        if kind == "campaign":
            # Apple needs an adGroupId condition here; IS_NULL keeps the campaign's own negatives
            parent = [("campaignId", EQUALS, [id_value(entity_id)]), ("adGroupId", IS_NULL, ())]
            negatives = await self.query(client, NEGATIVES_ENTITY, parent)
            campaign_level = [n for n in negatives if n.get("adGroupId") is None]
            return account, LiveObject(result, negatives=campaign_level)
        if kind == "adgroup":
            only = [("adGroupId", EQUALS, [id_value(entity_id)])]
            keywords = await self.query(client, KEYWORDS.entity, only)
            negatives = await self.query(client, NEGATIVES_ENTITY, only)
            return account, LiveObject(result, keywords=keywords, negatives=negatives)
        adgroup_id = text(result, "adGroupId")
        adgroup = None
        if adgroup_id is not None:
            found = (await self.call(client, "GET", f"{ENTITY_PATHS['adgroup']}/{adgroup_id}")).get("result")
            adgroup = found if isinstance(found, Mapping) else None
        return account, LiveObject(result, adgroup=adgroup)

    async def live_get(self, entity: str, client: HttpClient | None = None) -> LiveEntity:
        """The live state of ``campaign/<id>``, ``adgroup/<id>`` or ``keyword/<id>`` of the connection's ad
        account with the fields the write actions touch; ``EntityNotFoundError`` otherwise."""
        kind, entity_id = parse_entity(entity)
        client = client or self.client()
        account, live = await self.live_object(kind, entity_id, client)
        fields = entity_fields(kind, live.result, account.currency, live)
        return LiveEntity(f"{kind}/{entity_id}", fields, self._now())

    # --- writes (P9.08) ----------------------------------------------------------------------------------

    async def apply_write(self, request: DispatchRequest, client: HttpClient | None = None) -> None:
        """Send one approved action (P9.08): one request, sent once (``writes.py``).

        Only ``mia.actions.executor`` reaches it, through the app's dispatcher, with the connection's write
        credential (D-13). The object is read first with that credential (it must belong to the ad account;
        a keyword status change needs the keywords' IDs); anything failing before the request is
        ``DispatchRejectedError``: nothing is sent."""
        client = client or self.client()
        try:
            kind, entity_id = parse_entity(request.entity)
            if kind != request.entity_kind:
                raise DispatchRejectedError(
                    f"nothing was sent: {request.entity} is not a {request.entity_kind}"
                )
            _, live = await self.live_object(kind, entity_id, client)
            method, path, body = writes.request_of(request, kind, entity_id, live)
            tokens = self.tokens()
            headers = {
                "Authorization": await tokens.bearer(client),
                CONTEXT_HEADER: f"adAccountId={self.account_id()}",
                "Accept": "application/json",
                "Content-Type": "application/json",
            }
        except (ConnectorError, EntityNotFoundError, ValueError) as exc:
            raise DispatchRejectedError(f"nothing was sent: {exc}") from None
        content = json.dumps(body, separators=(",", ":")).encode("utf-8")
        response = await client.send_once(method, f"{API_URL}/{path}", headers=headers, content=content)
        writes.check_answer(response)

    # --- source card --------------------------------------------------------------------------------

    async def discover(self, credential: Mapping[str, str]) -> Sequence[DiscoveredPart]:
        """The ad account (``ad_account``) and each of its campaigns (``campaign``) as binding parts."""
        client = self.client()
        account = await self.account(client, credential)
        parts = [
            DiscoveredPart(
                selector_type="ad_account",
                selector_value=account.account_id,
                label=(
                    f"{account.name or account.account_id} ({account.account_id}, {account.currency or '?'})"
                ),
            )
        ]
        campaigns = await self.query(client, CAMPAIGNS.entity, credential=credential)
        for campaign in sorted(campaigns, key=lambda c: str(c.get("id") or "")):
            campaign_id = text(campaign, "id")
            if campaign_id is None:
                raise BadResponse("an Apple Ads campaign without id")
            parts.append(
                DiscoveredPart(
                    selector_type="campaign",
                    selector_value=campaign_id,
                    label=f"{campaign.get('name') or campaign_id} (app {promoted_app(campaign) or '?'})",
                )
            )
        return parts

    async def test_connection(self, credential: Mapping[str, str]) -> ConnectionCheck:
        """The client secret traded for a token, the ad account and the API user's roles, its campaigns."""
        client = self.client()
        tokens = self.tokens(credential)
        await tokens.bearer(client)
        account = await self.account(client, credential)
        campaigns = await self.query(client, CAMPAIGNS.entity, credential=credential)
        roles = ", ".join(account.roles) or "no role named"
        expires = tokens.client_secret_expires_at
        renewal = (
            f" MIA signs the client secret itself and renews it before it expires "
            f"(current one valid until {expires.strftime('%Y-%m-%d %H:%M')} UTC)."
            if expires is not None
            else ""
        )
        return ConnectionCheck(
            message=(
                f"Ad account {account.name or account.account_id} ({account.account_id}) is readable with "
                f"{roles}: {len(campaigns)} campaign(s); currency {account.currency}, time zone "
                f"{account.time_zone}.{renewal}"
            )
        )


__all__ = ["API_VERSION", "RAW_SCHEMAS", "TOKEN_HOST", "AppleAdsConnector"]
