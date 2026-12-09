# SPDX-License-Identifier: AGPL-3.0-only

"""C-12 AdMob (docs/connectors/admob.md): the network and mediation reports of one publisher account.

- **Credential:** the user's own OAuth client (client ID and secret) and the refresh token of the panel's
  "Sign in with Google" flow (``oauth.py``; scopes ``admob.readonly`` and ``admob.report``). AdMob has no
  service-account access (SP-13). An optional publisher ID picks the account when the user reaches several.
- **Reads** (``reports.py``): ``networkReport:generate`` → ``network_daily`` and ``mediationReport:generate``
  → ``mediation_daily``, one request per window of at most ``max_window_days`` account days, each a
  ``replace_scope`` of the account days. An answer AdMob cut at 100,000 rows is never written: its window is
  split until every part fits (V-02). Days are the account's reporting time zone days; earnings stay in
  the reporting currency (micros → amount, V-04).
- **Restatement:** estimated earnings are finalized later; the last 30 days are read again on every pull.
- **Capability:** no user, campaign or install cohort dimension (``CAPABILITIES``, ``meta.capabilities``).
- **Model:** ``core.ad_revenue_daily`` (project from the ``ad_unit`` bindings).
- **Scheduler** (P14.08): ``pull_stream_to_lake`` dispatches both report streams for the app's scheduler
  (``mia.connectors.pulls``: history backfill on the first plan, then the 6-hourly pull re-reading the last
  30 days). Like AppLovin MAX, a pull reads the whole account (the replacement scope is the account day), and
  the ad unit bindings give each row its project at query time. ``lake_accounts`` is the configured
  publisher; without one the account is known only after a call, so the recorded lake accounts count.
- **T-08:** ``API_VERSION`` pins the AdMob API version in every URL (docs/deprecations.yaml).
- **Fake API** (``fake.py``): the contract suite and the fixture scenario drive the connector through it.
"""

import json
import os
import re
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Final
from urllib.parse import quote

import pyarrow as pa

from mia.connectors.admob.oauth import RefreshTokens, authorization_url, exchange_code
from mia.connectors.admob.reports import (
    CAPABILITIES,
    NETWORK_DAILY,
    REPORT_SCHEMA,
    REPORTS,
    AdMobReport,
    Row,
    report_rows,
    request_body,
    sort_key,
    to_batch,
)
from mia.connectors.base import (
    AuthError,
    BadResponse,
    ConnectorSpec,
    HttpClient,
    PermissionMissing,
    Transport,
    UnknownStream,
    load_spec,
    make_client,
    split_window,
)
from mia.connectors.base.card import ConnectionCheck, DiscoveredPart
from mia.connectors.base.scope import PullScope
from mia.connectors.base.spec import RateLimitSpec
from mia.lake.manifest import PullRecord
from mia.lake.writer import LakeWriter, PullMeta

API_VERSION: Final = "v1"
"""AdMob API version (accounts, apps, ad units, network and mediation reports; T-08, deprecations)."""
SOURCE: Final = "admob"
API_HOST: Final = "admob.googleapis.com"
API_URL: Final = f"https://{API_HOST}/{API_VERSION}"
LIST_PAGE: Final = 1000

ENV_CLIENT_ID: Final = "MIA_ADMOB_CLIENT_ID"
ENV_CLIENT_SECRET: Final = "MIA_ADMOB_CLIENT_SECRET"  # noqa: S105 - a variable name
ENV_REFRESH_TOKEN: Final = "MIA_ADMOB_REFRESH_TOKEN"  # noqa: S105 - a variable name
ENV_PUBLISHER: Final = "MIA_ADMOB_PUBLISHER_ID"
"""Where ``mia dev record admob`` (no connection) reads the OAuth client, token and account."""
DOCS_TOKEN: Final = "mia-docs-token"  # noqa: S105 - a placeholder only a fake API accepts
NO_PUBLISHER: Final = "pub-1234567890123456"
_PUBLISHER: Final = re.compile(r"\A(?:accounts/)?(pub-[0-9]{1,20})\Z")

PERMISSION_REPORTS: Final = (
    "access to this AdMob account's reports: the Google user who signed in needs a user role in the AdMob "
    "account that can see reports, and the AdMob API must be enabled in your Google Cloud project"
)

RAW_SCHEMAS: Final[Mapping[str, pa.Schema]] = {report.stream: REPORT_SCHEMA for report in REPORTS}
"""Every declared stream's raw schema; the warehouse stands in an empty view for a stream without pulls."""


def publisher_of(text: str) -> str:
    """``pub-123`` or ``accounts/pub-123`` → ``pub-123``; ``AuthError`` otherwise."""
    match = _PUBLISHER.match(text.strip())
    if match is None:
        raise AuthError(f"{text!r} is not an AdMob publisher ID such as pub-1234567890123456")
    return match.group(1)


def _json(body: object, where: str) -> Mapping[str, Any]:
    if isinstance(body, Mapping):
        return body
    try:
        decoded = json.loads(body) if isinstance(body, bytes | bytearray | str) else None
    except (UnicodeDecodeError, ValueError):
        decoded = None
    if not isinstance(decoded, dict):
        raise BadResponse(f"{where}: the answer is not a JSON object")
    return decoded


@dataclass(frozen=True, slots=True)
class PublisherAccount:
    publisher_id: str
    time_zone: str
    currency: str | None


class AdMobConnector:
    """The C-12 connector: network and mediation reports of one AdMob publisher account."""

    id: str = SOURCE
    API_VERSION: str = API_VERSION
    RAW_SCHEMAS: Mapping[str, pa.Schema] = RAW_SCHEMAS
    CAPABILITIES: Sequence[Mapping[str, str]] = CAPABILITIES
    secret_fields: frozenset[str] = frozenset({"refresh_token", "client_secret", "code", "code_verifier"})

    def __init__(
        self,
        credential: Mapping[str, str] | None = None,
        *,
        transport: Transport | None = None,
        spec_path: Path | None = None,
        now: Callable[[], datetime] | None = None,
        max_report_rows: int | None = None,
    ) -> None:
        self.spec: ConnectorSpec = load_spec(
            spec_path or Path(__file__).with_name("connector.yaml"), API_VERSION
        )
        self.egress_domains: frozenset[str] = self.spec.egress_domains
        self.rate_limit: RateLimitSpec = self.spec.rate_limit
        self.max_window_days: int = self.spec.stream(NETWORK_DAILY.stream).max_window_days
        self._credential = dict(credential) if credential is not None else None
        self._transport = transport
        self._now = now or (lambda: datetime.now(UTC))
        self._tokens: RefreshTokens | None = None
        self._account: PublisherAccount | None = None
        self.max_report_rows = max_report_rows
        """Overrides the 100,000-row cap of a request (tests of the split)."""

    @staticmethod
    def contract_api(host: str, status: int = 200, next_host: str | None = None) -> object:
        """The fake AdMob API ``connector:contract`` drives this connector with."""
        from mia.connectors.admob.fake import FakeAdMobApi

        return FakeAdMobApi(status=status, redirect_host=next_host)

    # --- credential --------------------------------------------------------------------------------------

    def _environment(self) -> dict[str, str] | None:
        values = {
            "client_id": os.environ.get(ENV_CLIENT_ID, "").strip(),
            "client_secret": os.environ.get(ENV_CLIENT_SECRET, "").strip(),
            "refresh_token": os.environ.get(ENV_REFRESH_TOKEN, "").strip(),
            "publisher_id": os.environ.get(ENV_PUBLISHER, "").strip(),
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

    def _publisher_setting(self, credential: Mapping[str, str] | None) -> str | None:
        chosen = self._chosen(credential)
        if chosen is None:
            return NO_PUBLISHER
        value = str(chosen.get("publisher_id") or "").strip()
        return publisher_of(value) if value else None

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

    async def _call(
        self, client: HttpClient, tokens: RefreshTokens, method: str, url: str, body: object = None
    ) -> object:
        headers = {"Authorization": await tokens.bearer(client), "Accept": "application/json"}
        content = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            content = json.dumps(body, separators=(",", ":")).encode("utf-8")
        async with self._needs(PERMISSION_REPORTS):
            response = await client.request(method, url, headers=headers, content=content)
        return response.body

    async def accounts(self, client: HttpClient, tokens: RefreshTokens) -> list[PublisherAccount]:
        """The AdMob accounts the signed-in user reaches (``accounts.list``)."""
        body = _json(await self._call(client, tokens, "GET", f"{API_URL}/accounts"), "AdMob accounts")
        found = body.get("account") or []
        if not isinstance(found, list):
            raise BadResponse("AdMob accounts: account is not a list")
        return [self._account_of(a) for a in found]

    @staticmethod
    def _account_of(raw: object) -> PublisherAccount:
        if not isinstance(raw, Mapping):
            raise BadResponse("AdMob account is not an object")
        publisher = str(raw.get("publisherId") or "").strip() or str(raw.get("name") or "")
        zone = raw.get("reportingTimeZone")
        if not isinstance(zone, str) or not zone:
            raise BadResponse(f"AdMob account {publisher}: no reporting time zone")
        currency = raw.get("currencyCode")
        return PublisherAccount(
            publisher_of(publisher), zone, currency if isinstance(currency, str) else None
        )

    async def account(
        self, client: HttpClient, tokens: RefreshTokens, credential: Mapping[str, str] | None = None
    ) -> PublisherAccount:
        """The account the connection reads: the configured publisher, else the only one the user reaches."""
        if credential is None and self._account is not None:
            return self._account
        wanted = self._publisher_setting(credential)
        if wanted is None:
            reached = await self.accounts(client, tokens)
            if len(reached) != 1:
                ids = ", ".join(a.publisher_id for a in reached) or "none"
                raise AuthError(
                    f"the signed-in Google user reaches {len(reached)} AdMob account(s) ({ids}); "
                    "enter the publisher ID to read"
                )
            found = reached[0]
        else:
            url = f"{API_URL}/accounts/{quote(wanted, safe='')}"
            found = self._account_of(_json(await self._call(client, tokens, "GET", url), f"AdMob {wanted}"))
        if credential is None:
            self._account = found
        return found

    async def generate(
        self,
        client: HttpClient,
        tokens: RefreshTokens,
        account: PublisherAccount,
        report: AdMobReport,
        start: date,
        end: date,
    ) -> list[Row]:
        """Every row of ``report`` for the account days ``[start, end]``; a window whose answer AdMob cut at
        the row cap is split in halves until each part fits (one day still too big is ``BadResponse``)."""
        url = f"{API_URL}/accounts/{quote(account.publisher_id, safe='')}/{report.endpoint}:generate"
        body = request_body(report, start, end)
        if self.max_report_rows is not None:
            body["reportSpec"]["maxReportRows"] = self.max_report_rows
        answer = report_rows(
            report,
            await self._call(client, tokens, "POST", url, body),
            time_zone=account.time_zone,
            account_currency=account.currency,
        )
        if answer.matching_rows <= len(answer.rows):
            return answer.rows
        if start == end:
            raise BadResponse(
                f"AdMob {report.endpoint}: {answer.matching_rows} rows on {start.isoformat()} exceed the "
                "rows one request answers"
            )
        middle = start + timedelta(days=(end - start).days // 2)
        return [
            *await self.generate(client, tokens, account, report, start, middle),
            *await self.generate(client, tokens, account, report, middle + timedelta(days=1), end),
        ]

    # --- lake ------------------------------------------------------------------------------------------

    async def pull_report_to_lake(
        self, client: HttpClient, writer: LakeWriter, report: AdMobReport, start: date, end: date
    ) -> list[PullRecord]:
        """One pull per window chunk of ``[start, end]``: each replaces the account days of its window in
        full, even with no row left (V-02). Only the writer process calls this (T-01)."""
        tokens = self._tokens_for(None)
        account = await self.account(client, tokens)
        window = self.spec.stream(report.stream).max_window_days
        records = []
        for first, last in split_window(start, end, window):
            rows = sorted(await self.generate(client, tokens, account, report, first, last), key=sort_key)
            meta = PullMeta(
                source=SOURCE,
                stream=report.stream,
                account_id=account.publisher_id,
                window_start=first,
                window_end=last,
                api_version=API_VERSION,
            )
            records.append(writer.write_pull(meta, REPORT_SCHEMA, [to_batch(rows)] if rows else []))
        return records

    async def pull_reports_to_lake(
        self, client: HttpClient, writer: LakeWriter, start: date, end: date
    ) -> list[PullRecord]:
        """Both reports for ``[start, end]``."""
        records: list[PullRecord] = []
        for report in REPORTS:
            records += await self.pull_report_to_lake(client, writer, report, start, end)
        return records

    def lake_accounts(self, scope: PullScope | None = None) -> tuple[str, ...]:
        """The lake account this connection's pulls write: the configured publisher, if the credential names
        one (no configured publisher: the account is known only after a call, so none is named here)."""
        chosen = self._chosen(None)
        value = str(chosen.get("publisher_id") or "").strip() if chosen is not None else ""
        return (publisher_of(value),) if value else ()

    async def pull_stream_to_lake(
        self, client: HttpClient, writer: LakeWriter, stream: str, start: date, end: date
    ) -> list[PullRecord]:
        """The pull of one declared stream (the scheduler's handler names the stream of its job, P14.08)."""
        report = next((r for r in REPORTS if r.stream == stream), None)
        if report is None:
            raise UnknownStream(f"{SOURCE} has no stream {stream!r}")
        return await self.pull_report_to_lake(client, writer, report, start, end)

    async def pull(self, client: HttpClient, start: date, end: date) -> list[tuple[str, str]]:
        """``(day, app/ad unit/country/format/platform)`` of every network report row of the window
        (``connector:contract``, ``mia dev record``): one request per window of at most
        ``max_window_days``."""
        tokens = self._tokens_for(None)
        account = await self.account(client, tokens)
        out: list[tuple[str, str]] = []
        for first, last in split_window(start, end, self.max_window_days):
            rows = await self.generate(client, tokens, account, NETWORK_DAILY, first, last)
            out += [
                (
                    r["source_date"].isoformat(),
                    "/".join(
                        str(r[k] or "-") for k in ("app_id", "ad_unit_id", "country", "ad_format", "platform")
                    ),
                )
                for r in sorted(rows, key=sort_key)
            ]
        return out

    # --- source card --------------------------------------------------------------------------------

    async def _list(
        self, client: HttpClient, tokens: RefreshTokens, publisher: str, kind: str
    ) -> list[Mapping[str, Any]]:
        """Every app (``apps``) or ad unit (``adUnits``) of the account, page by page."""
        url = f"{API_URL}/accounts/{quote(publisher, safe='')}/{kind}"
        out: list[Mapping[str, Any]] = []
        token: str | None = None
        while True:
            page_url = f"{url}?pageSize={LIST_PAGE}" + (
                f"&pageToken={quote(token, safe='')}" if token else ""
            )
            body = _json(await self._call(client, tokens, "GET", page_url), f"AdMob {kind}")
            items = body.get(kind) or []
            if not isinstance(items, list) or not all(isinstance(i, Mapping) for i in items):
                raise BadResponse(f"AdMob {kind}: not a list of objects")
            out += items
            nxt = body.get("nextPageToken")
            if not nxt:
                return out
            token = str(nxt)

    @staticmethod
    def _app_label(app: Mapping[str, Any]) -> str:
        linked, manual = app.get("linkedAppInfo") or {}, app.get("manualAppInfo") or {}
        return str(linked.get("displayName") or manual.get("displayName") or app.get("appId") or "?")

    async def discover(self, credential: Mapping[str, str]) -> Sequence[DiscoveredPart]:
        """Each ad unit of the account as an ``ad_unit`` binding part, labelled with its app."""
        tokens, client = self._tokens_for(credential), self.client()
        account = await self.account(client, tokens, credential)
        apps = {
            str(a.get("appId")): a for a in await self._list(client, tokens, account.publisher_id, "apps")
        }
        units = await self._list(client, tokens, account.publisher_id, "adUnits")
        parts = []
        for unit in sorted(units, key=lambda u: str(u.get("adUnitId"))):
            app = apps.get(str(unit.get("appId")))
            app_label = self._app_label(app) if app is not None else str(unit.get("appId") or "?")
            platform = str(app.get("platform") or "?") if app is not None else "?"
            parts.append(
                DiscoveredPart(
                    selector_type="ad_unit",
                    selector_value=str(unit.get("adUnitId")),
                    label=(
                        f"{app_label} ({platform}) / {unit.get('displayName') or unit.get('adUnitId')} "
                        f"({unit.get('adFormat') or '?'})"
                    ),
                )
            )
        return parts

    async def test_connection(self, credential: Mapping[str, str]) -> ConnectionCheck:
        """The refresh token (a token trade), the account, its apps and ad units, and a report read."""
        tokens, client = self._tokens_for(credential), self.client()
        account = await self.account(client, tokens, credential)
        apps = await self._list(client, tokens, account.publisher_id, "apps")
        units = await self._list(client, tokens, account.publisher_id, "adUnits")
        yesterday = self._now().date() - timedelta(days=1)
        await self.generate(client, tokens, account, NETWORK_DAILY, yesterday, yesterday)
        return ConnectionCheck(
            message=(
                f"AdMob account {account.publisher_id} is readable: {len(apps)} app(s), {len(units)} ad "
                f"unit(s); reporting currency {account.currency or '?'}, time zone {account.time_zone}. "
                "Ad revenue by campaign does not come from AdMob."
            )
        )
