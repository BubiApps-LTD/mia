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
- **Models:** ``core.ad_campaigns``, ``core.ad_perf_campaign_country_daily``, ``core.ad_conversions_daily``,
  ``core.conversion_actions``, ``core.google_asset_perf_daily``; the other streams stay in ``raw``.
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
from mia.connectors.google_ads.gaql import (
    CAMPAIGN_COUNTRY_DAILY,
    CAMPAIGNS,
    CONVERSION_ACTIONS,
    COUNTRIES_QUERY,
    STREAMS,
    GaqlStream,
    country_codes,
    required,
    stream_results,
    text,
)
from mia.connectors.google_ads.oauth import RefreshTokens, authorization_url, exchange_code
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
ENV_CUSTOMER: Final = "MIA_GOOGLE_ADS_CUSTOMER_ID"
ENV_LOGIN_CUSTOMER: Final = "MIA_GOOGLE_ADS_LOGIN_CUSTOMER_ID"
"""Where ``mia dev record google_ads`` (no connection) reads the OAuth client, token and account."""
DOCS_TOKEN: Final = "mia-docs-token"  # noqa: S105 - a placeholder only a fake API accepts
NO_CUSTOMER: Final = "1234567890"
_CUSTOMER: Final = re.compile(r"\A(\d{3})-?(\d{3})-?(\d{4})\Z")

PERMISSION_CUSTOMER: Final = (
    "access to this Google Ads account: the Google user who signed in needs at least Read only access to "
    "it (or to its manager account, entered as the manager account ID)"
)

RAW_SCHEMAS: Final[Mapping[str, pa.Schema]] = {s.name: s.schema for s in STREAMS}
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
    secret_fields: frozenset[str] = frozenset({"refresh_token", "client_secret", "code", "code_verifier"})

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
        self._tokens: RefreshTokens | None = None
        self._countries: dict[str, str] | None = None

    @staticmethod
    def contract_api(host: str, status: int = 200, next_host: str | None = None) -> object:
        """The fake Google Ads API ``connector:contract`` drives this connector with."""
        from mia.connectors.google_ads.fake import FakeGoogleAdsApi

        return FakeGoogleAdsApi(status=status, redirect_host=next_host)

    # --- credential --------------------------------------------------------------------------------------

    def _environment(self) -> dict[str, str] | None:
        values = {
            "client_id": os.environ.get(ENV_CLIENT_ID, "").strip(),
            "client_secret": os.environ.get(ENV_CLIENT_SECRET, "").strip(),
            "refresh_token": os.environ.get(ENV_REFRESH_TOKEN, "").strip(),
            "customer_id": os.environ.get(ENV_CUSTOMER, "").strip(),
            "login_customer_id": os.environ.get(ENV_LOGIN_CUSTOMER, "").strip(),
        }
        return {k: v for k, v in values.items() if v} if values["refresh_token"] else None

    def _chosen(self, credential: Mapping[str, str] | None) -> Mapping[str, str] | None:
        if credential is not None:
            return credential
        return self._credential if self._credential is not None else self._environment()

    def _tokens_for(self, credential: Mapping[str, str] | None) -> RefreshTokens:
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

    def _from_credential(self, credential: Mapping[str, str]) -> RefreshTokens:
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

    async def _headers(self, client: HttpClient, tokens: RefreshTokens, login: str | None) -> dict[str, str]:
        headers = {"Authorization": await tokens.bearer(client), "Accept": "application/json"}
        if login is not None:
            headers["login-customer-id"] = login
        return headers

    async def search(
        self,
        client: HttpClient,
        tokens: RefreshTokens,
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
        self, client: HttpClient, tokens: RefreshTokens, customer: str, login: str | None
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

    # --- source card --------------------------------------------------------------------------------

    async def accessible_customers(self, client: HttpClient, tokens: RefreshTokens) -> list[str]:
        """The accounts the signed-in user reaches directly (``customers:listAccessibleCustomers``)."""
        body = await client.get(
            f"{API_URL}/customers:listAccessibleCustomers", headers=await self._headers(client, tokens, None)
        )
        names = body.get("resourceNames") or []
        if not isinstance(names, list):
            raise BadResponse("listAccessibleCustomers: resourceNames is not a list")
        return sorted(str(n).rsplit("/", 1)[-1] for n in names)

    async def account(
        self, client: HttpClient, tokens: RefreshTokens, customer: str, login: str | None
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
            )
        ]
        parts += [
            DiscoveredPart(
                selector_type="campaign",
                selector_value=str(c["campaign_id"]),
                label=f"{c['campaign_name'] or c['campaign_id']} ({c['promoted_app_ref'] or 'no app'})",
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
