# SPDX-License-Identifier: AGPL-3.0-only

"""C-08 Google Ads read (docs/connectors/google-ads.md): App campaigns through GAQL ``searchStream``.

- **Credential:** the user's own OAuth client (client ID and secret), the refresh token the panel's
  "Sign in with Google" flow stores (loopback or public-URL redirect with PKCE, ``oauth.py``), the Google Ads
  customer ID to read and, for an account reached through a manager account, the manager's ID
  (``login-customer-id``). No developer token is sent.
- **Reads** (``gaql.py``): one ``googleAds:searchStream`` request per stream and window, App campaigns only.
  Snapshots ``campaigns``, ``ad_groups``, ``conversion_actions`` (``keyed_upsert``); day streams
  ``campaign_country_daily`` (cost, impressions, clicks by ``segments.geo_target_country``),
  ``conversions_daily`` (per conversion action, Conversions and All conversions), ``conversion_lag_daily``,
  ``skan_daily`` (SKAdNetwork postback segments) and ``asset_perf_daily`` (``ad_group_ad_asset_view``), each
  a ``replace_scope`` of the account day in the account's time zone.
- **History** (P4.09, ``history.py``, ``live.py``): ``change_events`` (``change_event``, 30 days at Google,
  pulled daily, one row per change and field) → ``core.ad_change_events``; the attribution lookback from
  the conversion actions' click-through windows re-reads the conversion day streams older than the
  restatement window (``pull_attribution_to_lake``); a deep reconciliation re-reads every day stream of the
  last 90 days once every 30 days (``pull_deep_reconcile_to_lake``); ``live_get`` reads an App campaign or
  ad group live for the approval engine.
- **Writes** (P9.06, ``writes.py``): the write specs of the action catalog and ``apply_write``, one atomic
  ``<resource>:mutate`` request sent once with the connection's write credential (D-13).
- **Models:** ``core.ad_campaigns``, ``core.ad_perf_campaign_country_daily``, ``core.ad_conversions_daily``,
  ``core.conversion_actions``, ``core.google_asset_perf_daily``, ``core.ad_change_events``; the other streams
  stay in ``raw``.
- **T-08:** ``API_VERSION`` pins the Google Ads API major version in every URL (docs/deprecations.yaml).
- **Fake API** (``fake.py``): the contract suite and the fixture scenario drive the connector through it.
"""

import json
import os
import re
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Final

import pyarrow as pa

from mia.actions.dispatch import DispatchRejectedError, DispatchRequest
from mia.actions.links import platform_link
from mia.connectors.base import (
    AuthError,
    BadResponse,
    ConnectorSpec,
    HttpClient,
    PermissionMissing,
    Transport,
    attribution_window,
    deep_reconcile_window,
    load_spec,
    make_client,
    split_window,
)
from mia.connectors.base.card import ConnectionCheck, DiscoveredPart
from mia.connectors.base.errors import ConnectorError
from mia.connectors.base.scope import PullScope
from mia.connectors.base.spec import RateLimitSpec
from mia.connectors.google_ads import writes
from mia.connectors.google_ads.gaql import (
    CAMPAIGN_COUNTRY_DAILY,
    CAMPAIGNS,
    CONVERSION_ACTIONS,
    COUNTRIES_QUERY,
    DATED_STREAMS,
    STREAMS,
    GaqlStream,
    country_codes,
    required,
    stream_results,
    text,
)
from mia.connectors.google_ads.history import (
    CHANGE_EVENT_LIMIT,
    CHANGE_EVENTS_SCHEMA,
    CHANGE_EVENTS_STREAM,
    change_bounds,
    change_event_query,
    change_rows,
    change_window,
    local_moment,
    local_now,
    lookback_days,
    sort_rows,
)
from mia.connectors.google_ads.live import (
    EntityNotFoundError,
    LiveEntity,
    ad_fields,
    ad_group_fields,
    ad_group_query,
    ad_query,
    campaign_fields,
    campaign_query,
    locations_query,
    parse_entity,
)
from mia.connectors.google_ads.oauth import (
    SCOPE,
    RefreshTokens,
    TokenProvider,
    authorization_url,
    exchange_code,
)
from mia.connectors.google_play.token import AccessTokens, load_service_account
from mia.lake.manifest import PullRecord
from mia.lake.writer import LakeWriter, PullMeta

API_VERSION: Final = "v26"
"""Google Ads API major version (v26.1 is served under ``/v26``; T-08, docs/deprecations.yaml)."""
SOURCE: Final = "google_ads"
API_HOST: Final = "googleads.googleapis.com"
API_URL: Final = f"https://{API_HOST}/{API_VERSION}"

ENV_CLIENT_ID: Final = "MIA_GOOGLE_ADS_CLIENT_ID"
ENV_CLIENT_SECRET: Final = "MIA_GOOGLE_ADS_CLIENT_SECRET"  # noqa: S105 - a variable name
ENV_REFRESH_TOKEN: Final = "MIA_GOOGLE_ADS_REFRESH_TOKEN"  # noqa: S105 - a variable name
ENV_SERVICE_ACCOUNT: Final = "MIA_GOOGLE_ADS_SERVICE_ACCOUNT_FILE"
ENV_CUSTOMER: Final = "MIA_GOOGLE_ADS_CUSTOMER_ID"
ENV_LOGIN_CUSTOMER: Final = "MIA_GOOGLE_ADS_LOGIN_CUSTOMER_ID"
"""Where ``mia dev record google_ads`` (no connection) reads the credential and account."""
DOCS_TOKEN: Final = "mia-docs-token"  # noqa: S105 - a placeholder only a fake API accepts
NO_CUSTOMER: Final = "1234567890"
_CUSTOMER: Final = re.compile(r"\A(\d{3})-?(\d{3})-?(\d{4})\Z")

PERMISSION_CUSTOMER: Final = (
    "access to this Google Ads account: the Google user who signed in needs at least Read only access to "
    "it (or to its manager account, entered as the manager account ID)"
)

RAW_SCHEMAS: Final[Mapping[str, pa.Schema]] = {
    **{s.name: s.schema for s in STREAMS},
    CHANGE_EVENTS_STREAM: CHANGE_EVENTS_SCHEMA,
}
"""Every declared stream's raw schema; the warehouse stands in an empty view for a stream without pulls."""

Row = dict[str, Any]


def customer_digits(value: str, what: str = "customer ID") -> str:
    """``123-456-7890`` or ``1234567890`` → ``1234567890``; ``AuthError`` otherwise."""
    match = _CUSTOMER.match(value.strip())
    if match is None:
        raise AuthError(f"the Google Ads {what} is not a 10-digit ID such as 123-456-7890")
    return "".join(match.groups())


class GoogleAdsConnector:
    """The C-08 read connector: App campaigns, conversions, SKAN and assets of one Google Ads account."""

    id: str = SOURCE
    API_VERSION: str = API_VERSION
    RAW_SCHEMAS: Mapping[str, pa.Schema] = RAW_SCHEMAS
    secret_fields: frozenset[str] = frozenset(
        {"refresh_token", "client_secret", "code", "code_verifier", "service_account_json", "assertion"}
    )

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
        self._tokens: TokenProvider | None = None
        self._countries: dict[str, str] | None = None
        self._time_zone: str | None = None
        self._app_campaigns: frozenset[str] | None = None
        self.change_event_limit: int = CHANGE_EVENT_LIMIT

    @staticmethod
    def contract_api(host: str, status: int = 200, next_host: str | None = None) -> object:
        """The fake Google Ads API ``connector:contract`` drives this connector with."""
        from mia.connectors.google_ads.fake import FakeGoogleAdsApi

        return FakeGoogleAdsApi(status=status, redirect_host=next_host)

    # --- credential --------------------------------------------------------------------------------------

    def _environment(self) -> dict[str, str] | None:
        customer = os.environ.get(ENV_CUSTOMER, "").strip()
        login = os.environ.get(ENV_LOGIN_CUSTOMER, "").strip()
        sa_path = os.environ.get(ENV_SERVICE_ACCOUNT, "").strip()
        if sa_path:
            try:
                sa_json = Path(sa_path).read_text(encoding="utf-8")
            except OSError as exc:
                raise AuthError(f"cannot read {ENV_SERVICE_ACCOUNT}: {exc.strerror or exc}") from None
            values = {"service_account_json": sa_json, "customer_id": customer, "login_customer_id": login}
            return {k: v for k, v in values.items() if v}
        values = {
            "client_id": os.environ.get(ENV_CLIENT_ID, "").strip(),
            "client_secret": os.environ.get(ENV_CLIENT_SECRET, "").strip(),
            "refresh_token": os.environ.get(ENV_REFRESH_TOKEN, "").strip(),
            "customer_id": customer,
            "login_customer_id": login,
        }
        return {k: v for k, v in values.items() if v} if values["refresh_token"] else None

    def _chosen(self, credential: Mapping[str, str] | None) -> Mapping[str, str] | None:
        if credential is not None:
            return credential
        return self._credential if self._credential is not None else self._environment()

    def _tokens_for(self, credential: Mapping[str, str] | None) -> TokenProvider:
        if credential is not None:
            return self._from_credential(credential)
        if self._tokens is None:
            chosen = self._chosen(None)
            self._tokens = (
                self._from_credential(chosen)
                if chosen is not None
                else RefreshTokens(None, None, None, self._now, static=DOCS_TOKEN)
            )
        return self._tokens

    def _from_credential(self, credential: Mapping[str, str]) -> TokenProvider:
        sa_json = str(credential.get("service_account_json") or "").strip()
        if sa_json:
            return AccessTokens(load_service_account(sa_json), self._now, scopes=(SCOPE,))
        return RefreshTokens(
            str(credential.get("client_id") or "").strip() or None,
            str(credential.get("client_secret") or "").strip() or None,
            str(credential.get("refresh_token") or "").strip() or None,
            self._now,
        )

    def customer_id(self, credential: Mapping[str, str] | None = None) -> str:
        """The Google Ads account the connection reads, digits only: the connection's account (V-02)."""
        chosen = self._chosen(credential)
        value = str(chosen.get("customer_id") or "") if chosen is not None else NO_CUSTOMER
        if not value.strip():
            raise AuthError("the credential needs the Google Ads customer ID")
        return customer_digits(value)

    def login_customer_id(self, credential: Mapping[str, str] | None = None) -> str | None:
        chosen = self._chosen(credential)
        value = str(chosen.get("login_customer_id") or "").strip() if chosen is not None else ""
        return customer_digits(value, "manager account ID") if value else None

    def ui_link(self, entity: str, campaign_id: str) -> str | None:
        """The entity's page in the platform UI for a ``manual_required`` action (P9.10)."""
        return platform_link(SOURCE, self.customer_id(), entity, campaign_id)

    def client(self) -> HttpClient:
        """The connection's client: paced by the declared rate limit on the network (T-03)."""
        if self._transport is None:
            return make_client(self.egress_domains, rate_limit=self.rate_limit)
        return make_client(self.egress_domains, self._transport)

    # --- user OAuth (panel) --------------------------------------------------------------------------

    def authorization_url(
        self, credential: Mapping[str, str], redirect_uri: str, state: str, code_challenge: str
    ) -> str:
        client_id = str(credential.get("client_id") or "").strip()
        if not client_id:
            raise AuthError("the credential needs the OAuth client ID")
        return authorization_url(client_id, redirect_uri, state, code_challenge)

    async def complete_authorization(
        self, credential: Mapping[str, str], code: str, redirect_uri: str, code_verifier: str
    ) -> Mapping[str, str]:
        """The refresh token for the code Google redirected back with: the field the panel stores."""
        client_id = str(credential.get("client_id") or "").strip()
        secret = str(credential.get("client_secret") or "").strip()
        if not client_id or not secret:
            raise AuthError("the credential needs the OAuth client ID and client secret")
        refresh = await exchange_code(self.client(), client_id, secret, code, redirect_uri, code_verifier)
        return {"refresh_token": refresh}

    # --- requests ------------------------------------------------------------------------------------

    @staticmethod
    @asynccontextmanager
    async def _needs(permission: str) -> AsyncIterator[None]:
        try:
            yield
        except PermissionMissing as exc:
            if exc.permission is not None:
                raise
            raise PermissionMissing(f"{exc} (needs {permission})", permission=permission) from None

    async def _headers(self, client: HttpClient, tokens: TokenProvider, login: str | None) -> dict[str, str]:
        headers = {"Authorization": await tokens.bearer(client), "Accept": "application/json"}
        if login is not None:
            headers["login-customer-id"] = login
        return headers

    async def search(
        self,
        client: HttpClient,
        tokens: TokenProvider,
        customer: str,
        query: str,
        login: str | None = None,
    ) -> list[Mapping[str, Any]]:
        """Every result row of one GAQL query (``searchStream`` answers all rows at once)."""
        headers = {**await self._headers(client, tokens, login), "Content-Type": "application/json"}
        url = f"{API_URL}/customers/{customer}/googleAds:searchStream"
        async with self._needs(PERMISSION_CUSTOMER):
            response = await client.request(
                "POST", url, headers=headers, content=json.dumps({"query": query}).encode("utf-8")
            )
        return stream_results(response.body, f"searchStream of customer {customer}")

    async def countries(
        self, client: HttpClient, tokens: TokenProvider, customer: str, login: str | None
    ) -> dict[str, str]:
        """Google's country constants (resource → ISO code), read once per connector instance."""
        if self._countries is None:
            self._countries = country_codes(
                await self.search(client, tokens, customer, COUNTRIES_QUERY, login)
            )
        return self._countries

    async def read(
        self,
        client: HttpClient,
        stream: GaqlStream,
        start: date | None = None,
        end: date | None = None,
        *,
        countries: Mapping[str, str] | None = None,
    ) -> list[Row]:
        """The raw rows of ``stream`` (of ``[start, end]`` for a day stream) for the connection's account."""
        tokens, customer, login = self._tokens_for(None), self.customer_id(), self.login_customer_id()
        if countries is None:
            countries = (
                await self.countries(client, tokens, customer, login)
                if stream is CAMPAIGN_COUNTRY_DAILY
                else {}
            )
        results = await self.search(client, tokens, customer, stream.query(start, end), login)
        return stream.rows(results, countries)

    # --- lake ------------------------------------------------------------------------------------------

    def _batch(self, stream: GaqlStream, rows: list[Row]) -> list[pa.RecordBatch]:
        return [pa.RecordBatch.from_pylist(rows, schema=stream.schema)] if rows else []

    async def pull_snapshot_to_lake(
        self, client: HttpClient, writer: LakeWriter, stream: GaqlStream
    ) -> PullRecord:
        """One full snapshot of an entity stream as one pull (``keyed_upsert``; the writer calls this)."""
        if stream.dated:
            raise ValueError(f"{stream.name} is a day stream")
        rows = await self.read(client, stream)
        meta = PullMeta(
            source=SOURCE, stream=stream.name, account_id=self.customer_id(), api_version=API_VERSION
        )
        return writer.write_pull(meta, stream.schema, self._batch(stream, rows))

    async def pull_window_to_lake(
        self, client: HttpClient, writer: LakeWriter, stream: GaqlStream, start: date, end: date
    ) -> list[PullRecord]:
        """One pull per window chunk of ``[start, end]``: each replaces the account days of its window in
        full, even with no row left (V-02). Days are the account's own time zone days."""
        if not stream.dated:
            raise ValueError(f"{stream.name} is a snapshot stream")
        window = self.spec.stream(stream.name).max_window_days
        records = []
        for first, last in split_window(start, end, window):
            rows = await self.read(client, stream, first, last)
            meta = PullMeta(
                source=SOURCE,
                stream=stream.name,
                account_id=self.customer_id(),
                window_start=first,
                window_end=last,
                api_version=API_VERSION,
            )
            records.append(writer.write_pull(meta, stream.schema, self._batch(stream, rows)))
        return records

    async def pull(self, client: HttpClient, start: date, end: date) -> list[tuple[str, str]]:
        """``(day, campaign/country)`` of every campaign-country day of the window (``connector:contract``,
        ``mia dev record``): one ``searchStream`` request per window of at most ``max_window_days``."""
        out: list[tuple[str, str]] = []
        for first, last in split_window(start, end, self.max_window_days):
            rows = await self.read(client, CAMPAIGN_COUNTRY_DAILY, first, last, countries={})
            out += [
                (r["source_date"].isoformat(), f"{r['campaign_id']}/{r['geo_target_country'] or '-'}")
                for r in rows
            ]
        return out

    # --- history (P4.09) -----------------------------------------------------------------------------

    def _session(self) -> tuple[TokenProvider, str, str | None]:
        return self._tokens_for(None), self.customer_id(), self.login_customer_id()

    async def time_zone(self, client: HttpClient) -> str:
        """The account's time zone (``change_date_time`` is local to it), read once per connector instance."""
        if self._time_zone is None:
            tokens, customer, login = self._session()
            zone = (await self.account(client, tokens, customer, login))["time_zone"]
            if not zone:
                raise BadResponse(f"customer {customer}: no time zone")
            self._time_zone = zone
        return self._time_zone

    async def app_campaigns(self, client: HttpClient) -> frozenset[str]:
        """The account's App campaign ids, read once per connector instance (change events filter)."""
        if self._app_campaigns is None:
            rows = await self.read(client, CAMPAIGNS)
            self._app_campaigns = frozenset(str(r["campaign_id"]) for r in rows)
        return self._app_campaigns

    async def read_change_events(self, client: HttpClient, start: date, end: date) -> list[Row]:
        """Every change of ``[start, end]`` (account days): time-ordered pages of at most
        ``change_event_limit``, each continued from the last change time of a full page."""
        tokens, customer, login = self._session()
        tz_name = await self.time_zone(client)
        now = self._now()
        now_local = local_now(now, tz_name)
        clamped = change_window(start, end, now, tz_name)
        if clamped is None:
            return []  # wholly outside Google's 30 days (or after local today): nothing to ask for
        campaigns = await self.app_campaigns(client)
        since, until = change_bounds(*clamped, now_local)
        seen: dict[str, list[Row]] = {}
        while True:
            query = change_event_query(since, until, self.change_event_limit)
            results = await self.search(client, tokens, customer, query, login)
            for result in results:
                name = required(result, "change_event.resource_name")
                if name not in seen:
                    seen[name] = change_rows(result, tz_name, campaigns)
            if len(results) < self.change_event_limit:
                break
            last = local_moment(required(results[-1], "change_event.change_date_time"))
            if last <= since:
                raise BadResponse(
                    f"change_event: more than {self.change_event_limit} changes at {last.isoformat(' ')}; "
                    "the window cannot be read in full"
                )
            since = last
        return sort_rows([row for rows in seen.values() for row in rows])

    async def pull_change_events_to_lake(
        self, client: HttpClient, writer: LakeWriter, start: date, end: date
    ) -> list[PullRecord]:
        """One pull per window chunk of ``[start, end]`` of the change history: each replaces the account
        days of its window in full (V-02). Google keeps 30 days: pull at least daily (V-06)."""
        window = self.spec.stream(CHANGE_EVENTS_STREAM).max_window_days
        # P11.42: clamp at execution time in the account's time zone, so a window built from the UTC date at
        # enqueue (or one that waited in the queue) never starts beyond Google's 30 days; the clamped window
        # is what the pull records
        clamped = change_window(start, end, self._now(), await self.time_zone(client))
        if clamped is None:
            return []
        records = []
        for first, last in split_window(*clamped, window):
            rows = await self.read_change_events(client, first, last)
            meta = PullMeta(
                source=SOURCE,
                stream=CHANGE_EVENTS_STREAM,
                account_id=self.customer_id(),
                window_start=first,
                window_end=last,
                api_version=API_VERSION,
            )
            batches = [pa.RecordBatch.from_pylist(rows, schema=CHANGE_EVENTS_SCHEMA)] if rows else []
            records.append(writer.write_pull(meta, CHANGE_EVENTS_SCHEMA, batches))
        return records

    def attribution_streams(self) -> tuple[GaqlStream, ...]:
        """The day streams whose conversions mature under the conversion actions' lookback windows."""
        return tuple(
            s for s in DATED_STREAMS if self.spec.stream(s.name).attribution_lookback_days is not None
        )

    async def attribution_lookback(self, client: HttpClient) -> int:
        """Days conversions keep maturing: the longest click-through window of the account's conversion
        actions that are not removed (at most 90), the declared value when none reports one."""
        declared = max(
            self.spec.stream(s.name).attribution_lookback_days or 0 for s in self.attribution_streams()
        )
        return lookback_days(await self.read(client, CONVERSION_ACTIONS), declared)

    async def pull_attribution_to_lake(
        self, client: HttpClient, writer: LakeWriter, today: date
    ) -> list[PullRecord]:
        """Re-read the conversion day streams older than the restatement window and inside the lookback
        (once a day; the newest pull of an account day replaces it, an unchanged one writes no file)."""
        lookback = await self.attribution_lookback(client)
        records: list[PullRecord] = []
        for stream in self.attribution_streams():
            declared = self.spec.stream(stream.name)
            window = attribution_window(
                lookback,
                restatement_days=declared.restatement_days,
                backfill_depth_days=declared.backfill_depth_days,
                today=today,
            )
            if window is not None:
                records += await self.pull_window_to_lake(client, writer, stream, *window)
        return records

    async def pull_deep_reconcile_to_lake(
        self, client: HttpClient, writer: LakeWriter, today: date, last_reconciled: date | None
    ) -> list[PullRecord]:
        """The monthly deep reconciliation: every day stream's last ``depth_days`` read again when
        ``every_days`` passed since ``last_reconciled`` (none when it is not due)."""
        records: list[PullRecord] = []
        for stream in DATED_STREAMS:
            declared = self.spec.stream(stream.name)
            window = deep_reconcile_window(
                last_reconciled,
                every_days=declared.deep_reconcile.every_days,
                depth_days=declared.deep_reconcile.depth_days,
                backfill_depth_days=declared.backfill_depth_days,
                today=today,
                publication_lag_days=declared.schedule.publication_lag_days,
            )
            if window is not None:
                records += await self.pull_window_to_lake(client, writer, stream, *window)
        return records

    async def live_get(self, entity: str, client: HttpClient | None = None) -> LiveEntity:
        """The live state of ``campaign/<id>``, ``ad_group/<id>`` or ``ad/<id>`` (an App campaign of the
        account, one of its ad groups or ads) with the fields the write actions touch;
        ``EntityNotFoundError`` otherwise."""
        kind, entity_id = parse_entity(entity)
        client = client or self.client()
        tokens, customer, login = self._session()
        if kind == "ad":
            results = await self.search(client, tokens, customer, ad_query(entity_id), login)
            if not results:
                raise EntityNotFoundError(f"{entity} is not an ad of an App campaign of {customer}")
            return LiveEntity(f"{kind}/{entity_id}", ad_fields(results[0]), self._now())
        if kind == "ad_group":
            results = await self.search(client, tokens, customer, ad_group_query(entity_id), login)
            if not results:
                raise EntityNotFoundError(f"{entity} is not an ad group of an App campaign of {customer}")
            return LiveEntity(f"{kind}/{entity_id}", ad_group_fields(results[0]), self._now())
        results = await self.search(client, tokens, customer, campaign_query(entity_id), login)
        if not results:
            raise EntityNotFoundError(f"{entity} is not an App campaign of {customer}")
        locations = await self.search(client, tokens, customer, locations_query(entity_id), login)
        countries = await self.countries(client, tokens, customer, login)
        return LiveEntity(
            f"{kind}/{entity_id}", campaign_fields(results[0], locations, countries), self._now()
        )

    async def apply_write(self, request: DispatchRequest, client: HttpClient | None = None) -> None:
        """Send one approved action (P9.06): one atomic mutate request, sent once (``writes.py``).

        Only ``mia.actions.executor`` reaches it, through the app's dispatcher, with the connection's write
        credential (D-13). Anything that fails before the request is sent is ``DispatchRejectedError``."""
        client = client or self.client()
        try:
            tokens, customer, login = self._session()
            geo = None
            if request.action_type == "targeting_countries":
                geo = writes.countries_by_code(await self.countries(client, tokens, customer, login))
            mutate = writes.mutate_of(customer, request, geo)
            headers = {**await self._headers(client, tokens, login), "Content-Type": "application/json"}
        except ConnectorError as exc:
            raise DispatchRejectedError(f"nothing was sent: {exc}") from None
        body = json.dumps({"operations": mutate.operations}).encode("utf-8")
        url = f"{API_URL}/customers/{customer}/{mutate.service}:mutate"
        response = await client.send_once("POST", url, headers=headers, content=body)
        writes.check_answer(response, len(mutate.operations))

    # --- the app's scheduler (P11.14) --------------------------------------------------------------------

    gap_streams: frozenset[str] = frozenset({*(s.name for s in DATED_STREAMS), CHANGE_EVENTS_STREAM})
    """The day streams the daily gap scan checks: each pull covers exactly the account days of its window."""

    def lake_accounts(self, scope: PullScope) -> tuple[str, ...]:
        """The lake account this connection's pulls write: the credential's customer ID."""
        return (self.customer_id(),)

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
        """The scheduler's pull of one declared stream of the credential's account: an entity stream as a
        full snapshot, a day stream and the change history over ``[start, end]``. Only the writer process
        calls this (T-01)."""
        if stream == CHANGE_EVENTS_STREAM:
            return await self.pull_change_events_to_lake(client, writer, start, end)
        found = next((s for s in STREAMS if s.name == stream), None)
        if found is None:
            raise KeyError(f"{SOURCE} has no stream {stream!r}")
        if found.dated:
            return await self.pull_window_to_lake(client, writer, found, start, end)
        return [await self.pull_snapshot_to_lake(client, writer, found)]

    # --- source card --------------------------------------------------------------------------------

    async def accessible_customers(self, client: HttpClient, tokens: TokenProvider) -> list[str]:
        """The accounts the signed-in user reaches directly (``customers:listAccessibleCustomers``)."""
        body = await client.get(
            f"{API_URL}/customers:listAccessibleCustomers", headers=await self._headers(client, tokens, None)
        )
        names = body.get("resourceNames") or []
        if not isinstance(names, list):
            raise BadResponse("listAccessibleCustomers: resourceNames is not a list")
        return sorted(str(n).rsplit("/", 1)[-1] for n in names)

    async def account(
        self, client: HttpClient, tokens: TokenProvider, customer: str, login: str | None
    ) -> Row:
        query = (
            "SELECT customer.id, customer.descriptive_name, customer.currency_code, customer.time_zone, "
            "customer.manager FROM customer"
        )
        results = await self.search(client, tokens, customer, query, login)
        if not results:
            raise BadResponse(f"customer {customer}: no customer row")
        first = results[0]
        return {
            "customer_id": required(first, "customer.id"),
            "name": text(first, "customer.descriptive_name"),
            "currency": text(first, "customer.currency_code"),
            "time_zone": text(first, "customer.time_zone"),
            "manager": bool((first.get("customer") or {}).get("manager")),
        }

    async def discover(self, credential: Mapping[str, str]) -> Sequence[DiscoveredPart]:
        """The account (``ad_account``) and each of its App campaigns (``campaign``) as binding parts."""
        tokens, customer = self._tokens_for(credential), self.customer_id(credential)
        login = self.login_customer_id(credential)
        client = self.client()
        account = await self.account(client, tokens, customer, login)
        campaigns = CAMPAIGNS.rows(await self.search(client, tokens, customer, CAMPAIGNS.query(), login), {})
        parts = [
            DiscoveredPart(
                selector_type="ad_account",
                selector_value=customer,
                label=f"{account['name'] or customer} ({customer}, {account['currency'] or '?'})",
                name=account["name"] or None,
                detail=account["currency"] or None,
            )
        ]
        parts += [
            DiscoveredPart(
                selector_type="campaign",
                selector_value=str(c["campaign_id"]),
                label=f"{c['campaign_name'] or c['campaign_id']} ({c['promoted_app_ref'] or 'no app'})",
                name=c["campaign_name"] or None,
            )
            for c in campaigns
        ]
        return parts

    async def test_connection(self, credential: Mapping[str, str]) -> ConnectionCheck:
        """The refresh token (a token trade), the account, its App campaigns and conversion actions."""
        tokens, customer = self._tokens_for(credential), self.customer_id(credential)
        login = self.login_customer_id(credential)
        client = self.client()
        account = await self.account(client, tokens, customer, login)
        if account["manager"]:
            raise AuthError(
                f"{customer} is a manager account; enter the advertising account's ID as the customer ID "
                "and the manager's ID as the manager account ID"
            )
        campaigns = await self.search(client, tokens, customer, CAMPAIGNS.query(), login)
        actions = await self.search(client, tokens, customer, CONVERSION_ACTIONS.query(), login)
        name = account["name"] or customer
        return ConnectionCheck(
            message=(
                f"Account {name} ({customer}) is readable: {len(campaigns)} App campaign(s), "
                f"{len(actions)} conversion action(s); currency {account['currency']}, "
                f"time zone {account['time_zone']}."
            )
        )
