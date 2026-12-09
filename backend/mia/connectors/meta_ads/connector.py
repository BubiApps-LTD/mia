# SPDX-License-Identifier: AGPL-3.0-only

"""C-09 Meta Ads insights (docs/connectors/meta-ads.md): asynchronous Insights reports of one ad account.

- **Credential:** a system user access token from the user's own Business Manager with ``ads_read`` on the
  ad account (no App Review for one's own accounts) and the ad account ID (``act_<digits>`` or digits). The
  token travels in the ``Authorization`` header, never in a URL MIA builds.
- **Reads** (``insights.py``): one asynchronous report per stream and window: ``POST act_<id>/insights`` →
  ``report_run_id`` → ``GET <run>`` until ``Job Completed`` (the job may take up to an hour; MIA polls with
  growing pauses up to ``poll_timeout`` and then gives the job back as ``NotPublished``) → the paged results
  of ``GET <run>/insights``. Streams: ``campaign_country_daily`` (``country`` breakdown: spend, impressions,
  clicks, the ``mobile_app_install`` claim), ``conversions_daily`` (``action_type`` with the attribution
  windows ``1d_click``, ``7d_click``, ``28d_click``, ``1d_ev``, ``1d_view`` and the account's own setting)
  and ``skan_daily`` (``skan_campaign_id`` by ``skan_conversion_id``), each a ``replace_scope`` of the ad
  account day in the account's time zone. Meta's data does not change after 28 days: 28 restatement days.
- **Chunks:** windows of at most ``max_window_days``; a report Meta refuses as too large ("reduce the amount
  of data", a failed job) is cut into halves by days, then (one day) by campaigns, and the halves are merged
  into the one pull of the window, so an account day is always replaced in full (V-02). The backfill runs
  newest first: the last 30 days, then backward (``backfill_windows``).
- **Rate limits** (``throttle.py``): the Business Use Case, Insights and ad account usage headers of every
  answer pause the connection's request bucket near the limit and while Meta blocks; a throttling error
  (codes 4, 17, 32, 613, 80000-80014) is ``RateLimited`` with Meta's regain time.
- **Entities and history** (``entities.py``, ``live.py``; P4.11): daily full snapshots of the campaigns, ad
  sets and ads (``keyed_upsert``) with budgets, bids, targeting and the Advantage+ facts; the ad account's
  ``activities`` (Meta's change log) by day windows → ``core.ad_change_events``; ``live_get`` of one
  campaign, ad set or ad for the approval engine.
- **Writes** (P9.07, ``writes.py``): the write specs of the action catalog and ``apply_write``, one
  ``POST /<id>`` update sent once with the connection's write credential; legacy Advantage+ campaigns are
  ``manual_required``.
- **T-08:** ``API_VERSION`` pins the Graph/Marketing API version in every URL (docs/deprecations.yaml).
- **Fake API** (``fake.py``): the contract suite and the fixture scenario drive the connector through it.
"""

import asyncio
import json
import os
import re
from collections.abc import Awaitable, Callable, Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Final

import pyarrow as pa

from mia.actions.dispatch import DispatchRejectedError, DispatchRequest
from mia.actions.links import platform_link
from mia.connectors.base import (
    AuthError,
    BadResponse,
    ConnectorError,
    ConnectorSpec,
    HttpClient,
    NotPublished,
    PermissionMissing,
    RateLimited,
    RequestRejected,
    TransientError,
    Transport,
    backfill_windows,
    load_spec,
    make_client,
    split_window,
)
from mia.connectors.base.card import ConnectionCheck, DiscoveredPart
from mia.connectors.base.live import EntityNotFoundError, LiveEntity
from mia.connectors.base.spec import RateLimitSpec
from mia.connectors.meta_ads import writes
from mia.connectors.meta_ads.entities import (
    ACTIVITIES_SCHEMA,
    ACTIVITIES_STREAM,
    ACTIVITY_FIELDS,
    ENTITY_STREAMS,
    EntityStream,
    activity_rows,
    zone,
)
from mia.connectors.meta_ads.insights import (
    CAMPAIGN_COUNTRY_DAILY,
    CAMPAIGN_IDS,
    STREAMS,
    Account,
    InsightsStream,
    required,
)
from mia.connectors.meta_ads.live import CAMPAIGN_FACTS, entity_fields, fields_for, parse_entity
from mia.connectors.meta_ads.throttle import BLOCKED_WAIT, MetaError, Usage, classify, graph_error, usage
from mia.lake.manifest import PullRecord
from mia.lake.writer import LakeWriter, PullMeta

API_VERSION: Final = "v26.0"
"""Graph/Marketing API version (2026-07-29; T-08, docs/deprecations.yaml)."""
SOURCE: Final = "meta_ads"
API_HOST: Final = "graph.facebook.com"
API_URL: Final = f"https://{API_HOST}/{API_VERSION}"

ENV_TOKEN: Final = "MIA_META_ADS_ACCESS_TOKEN"  # noqa: S105 - a variable name
ENV_ACCOUNT: Final = "MIA_META_ADS_AD_ACCOUNT_ID"
"""Where ``mia dev record meta_ads`` (no connection) reads the system user token and the ad account."""
DOCS_TOKEN: Final = "mia-docs-token"  # noqa: S105 - a placeholder only a fake API accepts
NO_ACCOUNT: Final = "100000000000001"
_ACCOUNT: Final = re.compile(r"\A(?:act_)?(\d{1,20})\Z")

PAGE_LIMIT: Final = 500
POLL_FIRST: Final = 2.0
POLL_MAX: Final = 60.0
POLL_TIMEOUT: Final = 3600.0
"""Meta documents up to an hour per job; a job still running then is given back to the scheduler."""
STILL_RUNNING_WAIT: Final = timedelta(minutes=15)
RUNNING: Final = frozenset({"Job Not Started", "Job Started", "Job Running"})
FAILED: Final = frozenset({"Job Failed", "Job Skipped"})
ACCOUNT_STATUS: Final = {1: "active", 2: "disabled", 3: "unsettled", 7: "pending risk review",
                         8: "pending settlement", 9: "in grace period", 100: "pending closure",
                         101: "closed", 201: "any active", 202: "any closed"}  # fmt: skip
READ_PERMISSIONS: Final = ("ads_read", "ads_management")
PERMISSION_READ: Final = (
    "ads_read on this ad account: assign the ad account to the system user (Business settings → System "
    "users → Assign assets) and generate its token with the ads_read permission"
)

RAW_SCHEMAS: Final[Mapping[str, pa.Schema]] = {
    **{s.name: s.schema for s in STREAMS},
    **{s.name: s.schema for s in ENTITY_STREAMS},
    ACTIVITIES_STREAM: ACTIVITIES_SCHEMA,
}
"""Every declared stream's raw schema; the warehouse stands in an empty view for a stream without pulls."""

Row = dict[str, Any]
Sleep = Callable[[float], Awaitable[None]]


class TooMuchData(RequestRejected):
    """Meta refused the report as too large (or the job failed): a smaller report may succeed."""


def account_digits(value: str) -> str:
    """``act_123`` or ``123`` → ``123``; ``AuthError`` otherwise."""
    match = _ACCOUNT.match(value.strip())
    if match is None:
        raise AuthError("the Meta ad account ID is not act_<digits> or digits, e.g. act_123456789012345")
    return match.group(1)


def _short(message: str) -> str:
    return message if len(message) <= 200 else message[:197] + "..."


class MetaAdsConnector:
    """The C-09 insights connector: campaign-level daily reports of one Meta ad account."""

    id: str = SOURCE
    schedulable: bool = False
    """No ``pull_stream_to_lake`` yet: the card says "Not syncing in this version" (P14.08)."""
    API_VERSION: str = API_VERSION
    RAW_SCHEMAS: Mapping[str, pa.Schema] = RAW_SCHEMAS
    secret_fields: frozenset[str] = frozenset({"access_token"})

    def __init__(
        self,
        credential: Mapping[str, str] | None = None,
        *,
        transport: Transport | None = None,
        spec_path: Path | None = None,
        now: Callable[[], datetime] | None = None,
        sleep: Sleep | None = None,
        poll_timeout: float = POLL_TIMEOUT,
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
        self._sleep: Sleep = sleep or asyncio.sleep
        self.poll_timeout = poll_timeout
        self._account: Account | None = None
        self.last_usage: Usage = Usage()

    @staticmethod
    def contract_api(host: str, status: int = 200, next_host: str | None = None) -> object:
        """The fake Graph API ``connector:contract`` drives this connector with."""
        from mia.connectors.meta_ads.fake import FakeMetaApi

        return FakeMetaApi(status=status, next_host=next_host, running_polls=0)

    # --- credential --------------------------------------------------------------------------------------

    def _environment(self) -> dict[str, str] | None:
        token = os.environ.get(ENV_TOKEN, "").strip()
        account = os.environ.get(ENV_ACCOUNT, "").strip()
        return {"access_token": token, "ad_account_id": account} if token else None

    def _chosen(self, credential: Mapping[str, str] | None) -> Mapping[str, str] | None:
        if credential is not None:
            return credential
        return self._credential if self._credential is not None else self._environment()

    def token(self, credential: Mapping[str, str] | None = None) -> str:
        chosen = self._chosen(credential)
        if chosen is None:
            return DOCS_TOKEN
        value = str(chosen.get("access_token") or "").strip()
        if not value:
            raise AuthError("the credential needs the system user access token")
        return value

    def account_id(self, credential: Mapping[str, str] | None = None) -> str:
        """The ad account the connection reads, digits only: the connection's account (V-02)."""
        chosen = self._chosen(credential)
        value = str(chosen.get("ad_account_id") or "") if chosen is not None else NO_ACCOUNT
        if not value.strip():
            raise AuthError("the credential needs the Meta ad account ID")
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
        url: str,
        *,
        params: Mapping[str, str] | None = None,
        token: str | None = None,
    ) -> Mapping[str, Any]:
        """One Graph API call: Meta's error codes mapped to the shared kinds, its usage headers obeyed."""
        headers = {"Authorization": f"Bearer {token or self.token()}", "Accept": "application/json"}
        try:
            response = await client.request(method, url, params=params, headers=headers)
        except (RequestRejected, TransientError) as exc:
            raise self._meta_error(client, exc) from None
        self._obey(client, usage(response.headers))
        body: object = response.body
        if isinstance(body, bytes | bytearray):
            try:
                body = json.loads(body)
            except (UnicodeDecodeError, ValueError):
                raise BadResponse(f"the answer of {method} {API_HOST} is not JSON") from None
        if not isinstance(body, Mapping):
            raise BadResponse(f"the answer of {method} {API_HOST} is not a JSON object")
        return body

    def _obey(self, client: HttpClient, seen: Usage) -> None:
        """Near Meta's limit or while it blocks, hold the connection's next request (the bucket raises
        ``RateLimited`` itself when the wait is longer than the policy's inline wait)."""
        self.last_usage = seen
        wait = seen.wait()
        if wait is not None:
            client.bucket.pause(wait)

    def _meta_error(self, client: HttpClient, exc: RequestRejected | TransientError) -> Exception:
        error = graph_error(exc.body)
        if error is None:
            return exc
        kind = classify(error)
        what = f"Meta error {error.code}" + (f"/{error.subcode}" if error.subcode else "")
        detail = f"{what}: {_short(error.message)}"
        if kind is MetaError.RATE_LIMITED:
            seen = usage(exc.headers)
            self.last_usage = seen
            wait = seen.regain if seen.regain is not None and seen.regain > timedelta(0) else BLOCKED_WAIT
            client.bucket.pause(wait)
            return RateLimited(f"Meta throttles this app or ad account ({detail})", retry_after=wait)
        if kind is MetaError.AUTH:
            return AuthError(
                f"the system user token was rejected ({detail}); generate a new token for the system user "
                "in Business settings and save it here"
            )
        if kind is MetaError.PERMISSION:
            return PermissionMissing(f"{detail} (needs {PERMISSION_READ})", permission="ads_read")
        if kind is MetaError.TOO_MUCH_DATA:
            return TooMuchData(detail, getattr(exc, "status", 500), body=exc.body, headers=exc.headers)
        return exc

    async def pages(
        self, client: HttpClient, url: str, params: Mapping[str, str], token: str | None = None
    ) -> list[Mapping[str, Any]]:
        """Every ``data`` row of a paged edge, following ``paging.next`` to the last page."""
        rows: list[Mapping[str, Any]] = []
        next_url: str | None = url
        query: Mapping[str, str] | None = params
        while next_url:
            page = await self.call(client, "GET", next_url, params=query, token=token)
            data = page.get("data")
            if not isinstance(data, list) or not all(isinstance(r, Mapping) for r in data):
                raise BadResponse(f"{API_HOST}: data is not a list of objects")
            rows += data
            paging = page.get("paging")
            nxt = paging.get("next") if isinstance(paging, Mapping) else None
            next_url, query = (str(nxt), None) if nxt else (None, None)
        return rows

    async def account(
        self, client: HttpClient, credential: Mapping[str, str] | None = None
    ) -> tuple[Account, int | None]:
        """The ad account (name, currency, time zone) and its ``account_status``."""
        digits, token = self.account_id(credential), self.token(credential)
        body = await self.call(
            client,
            "GET",
            f"{API_URL}/act_{digits}",
            params={"fields": "name,currency,timezone_name,account_status"},
            token=token,
        )
        zone = body.get("timezone_name")
        if not isinstance(zone, str) or not zone:
            raise BadResponse(f"ad account act_{digits}: no time zone")
        status = body.get("account_status")
        return (
            Account(
                account_id=digits,
                name=str(body["name"]) if body.get("name") else None,
                currency=str(body["currency"]) if body.get("currency") else None,
                time_zone=zone,
            ),
            status if isinstance(status, int) and not isinstance(status, bool) else None,
        )

    async def account_info(self, client: HttpClient) -> Account:
        """The connection's ad account, read once per connector instance (``source_tz`` of every row)."""
        if self._account is None:
            self._account = (await self.account(client))[0]
        return self._account

    # --- asynchronous reports ------------------------------------------------------------------------

    async def report(
        self,
        client: HttpClient,
        stream: InsightsStream,
        start: date,
        end: date,
        campaigns: Sequence[str] | None = None,
    ) -> list[Mapping[str, Any]]:
        """The result rows of one asynchronous report of ``[start, end]``: start, wait, read every page."""
        started = await self.call(
            client,
            "POST",
            f"{API_URL}/act_{self.account_id()}/insights",
            params=stream.params(start, end, campaigns),
        )
        run = started.get("report_run_id")
        if not isinstance(run, str | int) or isinstance(run, bool) or not str(run).isdigit():
            raise BadResponse("the insights job answer has no report_run_id")
        await self._wait_for(client, str(run))
        return await self.pages(client, f"{API_URL}/{run}/insights", {"limit": str(PAGE_LIMIT)})

    async def _wait_for(self, client: HttpClient, run: str) -> None:
        waited, pause = 0.0, POLL_FIRST
        while True:
            job = await self.call(
                client, "GET", f"{API_URL}/{run}", params={"fields": "async_status,async_percent_completion"}
            )
            status = job.get("async_status")
            percent = job.get("async_percent_completion")
            if status == "Job Completed" and percent in (None, 100):
                return
            if status in FAILED:
                raise TooMuchData(f"insights job {run}: {status}", 500)
            if status not in RUNNING and status != "Job Completed":
                raise BadResponse(f"insights job {run}: unknown async_status {status!r}")
            if waited >= self.poll_timeout:
                raise NotPublished(
                    f"insights job {run} still running after {int(waited)} s", retry_after=STILL_RUNNING_WAIT
                )
            await self._sleep(pause)
            waited += pause
            pause = min(pause * 2, POLL_MAX)

    async def _results(
        self,
        client: HttpClient,
        stream: InsightsStream,
        start: date,
        end: date,
        campaigns: Sequence[str] | None,
    ) -> list[Mapping[str, Any]]:
        try:
            return await self.report(client, stream, start, end, campaigns)
        except TooMuchData as exc:
            if start < end:  # halve the days
                middle = start + timedelta(days=(end - start).days // 2)
                return [
                    *await self._results(client, stream, start, middle, campaigns),
                    *await self._results(client, stream, middle + timedelta(days=1), end, campaigns),
                ]
            if campaigns is None:  # one day: split by the campaigns with delivery that day
                found = await self.report(client, CAMPAIGN_IDS, start, end)
                campaigns = sorted({required(r, "campaign_id") for r in found})
                if len(campaigns) > 1:
                    return await self._results(client, stream, start, end, campaigns)
            elif len(campaigns) > 1:
                half = len(campaigns) // 2
                return [
                    *await self._results(client, stream, start, end, campaigns[:half]),
                    *await self._results(client, stream, start, end, campaigns[half:]),
                ]
            raise TransientError(
                f"Meta cannot report {stream.name} of {start} even for one campaign ({exc})"
            ) from None

    async def read(
        self,
        client: HttpClient,
        stream: InsightsStream,
        start: date,
        end: date,
    ) -> list[Row]:
        """The raw rows of ``stream`` for ``[start, end]`` (one report, cut smaller when Meta asks)."""
        account = await self.account_info(client)
        return stream.rows(await self._results(client, stream, start, end, None), account)

    # --- lake ------------------------------------------------------------------------------------------

    async def _pull(
        self, client: HttpClient, writer: LakeWriter, stream: InsightsStream, first: date, last: date
    ) -> PullRecord:
        rows = await self.read(client, stream, first, last)
        meta = PullMeta(
            source=SOURCE,
            stream=stream.name,
            account_id=self.account_id(),
            window_start=first,
            window_end=last,
            api_version=API_VERSION,
        )
        batches = [pa.RecordBatch.from_pylist(rows, schema=stream.schema)] if rows else []
        return writer.write_pull(meta, stream.schema, batches)

    async def pull_window_to_lake(
        self, client: HttpClient, writer: LakeWriter, stream: InsightsStream, start: date, end: date
    ) -> list[PullRecord]:
        """One pull per window chunk of ``[start, end]`` (oldest first): each replaces the ad account days
        of its window in full, even with no row left (V-02). Days are the ad account's time zone days."""
        window = self.spec.stream(stream.name).max_window_days
        return [await self._pull(client, writer, stream, a, b) for a, b in split_window(start, end, window)]

    def backfill_plan(self, stream: InsightsStream, today: date) -> list[tuple[date, date]]:
        """The history windows of ``stream`` newest first: the last ``max_window_days`` (30) days, then
        backward to Meta's history depth (37 months)."""
        declared = self.spec.stream(stream.name)
        oldest = today - timedelta(days=declared.backfill_depth_days)
        return backfill_windows(oldest, today, declared.max_window_days)

    async def pull_backfill_to_lake(
        self, client: HttpClient, writer: LakeWriter, stream: InsightsStream, start: date, end: date
    ) -> list[PullRecord]:
        """The backfill of ``[start, end]``: one pull per chunk, **newest chunk first** (a new user sees the
        last 30 days within the first pulls; a rate limit stops the backfill with the newest days kept)."""
        window = self.spec.stream(stream.name).max_window_days
        return [
            await self._pull(client, writer, stream, a, b) for a, b in backfill_windows(start, end, window)
        ]

    async def pull(self, client: HttpClient, start: date, end: date) -> list[tuple[str, str]]:
        """``(day, campaign/country)`` of every campaign-country day of the window (``connector:contract``,
        ``mia dev record``): one asynchronous report per window of at most ``max_window_days``."""
        out: list[tuple[str, str]] = []
        for first, last in split_window(start, end, self.max_window_days):
            rows = await self.read(client, CAMPAIGN_COUNTRY_DAILY, first, last)
            out += [
                (r["source_date"].isoformat(), f"{r['campaign_id']}/{r['country_reported'] or '-'}")
                for r in rows
            ]
        return out

    # --- entities and history (P4.11) ---------------------------------------------------------------

    async def read_entities(self, client: HttpClient, stream: EntityStream) -> list[Row]:
        """The raw rows of one entity snapshot: every page of ``act_<id>/<edge>``."""
        account = await self.account_info(client)
        results = await self.pages(
            client, f"{API_URL}/act_{self.account_id()}/{stream.edge}", stream.params()
        )
        return stream.rows(results, account)

    async def pull_snapshot_to_lake(
        self, client: HttpClient, writer: LakeWriter, stream: EntityStream
    ) -> PullRecord:
        """One full snapshot of an entity stream as one pull (``keyed_upsert``; daily and after a write)."""
        if stream not in ENTITY_STREAMS:
            raise ValueError(f"{stream.name} is not an entity stream")
        rows = await self.read_entities(client, stream)
        meta = PullMeta(
            source=SOURCE, stream=stream.name, account_id=self.account_id(), api_version=API_VERSION
        )
        batches = [pa.RecordBatch.from_pylist(rows, schema=stream.schema)] if rows else []
        return writer.write_pull(meta, stream.schema, batches)

    async def read_activities(self, client: HttpClient, start: date, end: date) -> list[Row]:
        """Every activity of the ad account days ``[start, end]`` (the account's time zone), each once."""
        account = await self.account_info(client)
        tz = zone(account.time_zone)
        since = datetime(start.year, start.month, start.day, tzinfo=tz)
        after = end + timedelta(days=1)
        until = datetime(after.year, after.month, after.day, tzinfo=tz)
        results = await self.pages(
            client,
            f"{API_URL}/act_{self.account_id()}/activities",
            {
                "fields": ",".join(ACTIVITY_FIELDS),
                "since": str(int(since.timestamp())),
                "until": str(int(until.timestamp())),
                "limit": str(PAGE_LIMIT),
            },
        )
        return activity_rows(results, account, start, end)

    async def pull_activities_to_lake(
        self, client: HttpClient, writer: LakeWriter, start: date, end: date
    ) -> list[PullRecord]:
        """One pull per window chunk of ``[start, end]`` of the activities: each replaces the ad account
        days of its window in full (V-02). Pulled daily (V-06)."""
        window = self.spec.stream(ACTIVITIES_STREAM).max_window_days
        records = []
        for first, last in split_window(start, end, window):
            rows = await self.read_activities(client, first, last)
            meta = PullMeta(
                source=SOURCE,
                stream=ACTIVITIES_STREAM,
                account_id=self.account_id(),
                window_start=first,
                window_end=last,
                api_version=API_VERSION,
            )
            batches = [pa.RecordBatch.from_pylist(rows, schema=ACTIVITIES_SCHEMA)] if rows else []
            records.append(writer.write_pull(meta, ACTIVITIES_SCHEMA, batches))
        return records

    async def live_get(self, entity: str, client: HttpClient | None = None) -> LiveEntity:
        """The live state of ``campaign/<id>``, ``adset/<id>`` or ``ad/<id>`` of the connection's ad account
        with the fields the write actions touch; ``EntityNotFoundError`` otherwise."""
        kind, entity_id = parse_entity(entity)
        client = client or self.client()
        account = await self.account_info(client)
        try:
            result = await self.call(
                client, "GET", f"{API_URL}/{entity_id}", params={"fields": ",".join(fields_for(kind))}
            )
        except PermissionMissing:
            raise EntityNotFoundError(f"{entity} does not exist or the token cannot read it") from None
        except RequestRejected as exc:
            error = graph_error(exc.body)
            if error is not None and error.code == 100:  # e.g. a field of another object type
                raise EntityNotFoundError(f"{entity} is not a {kind}: {_short(error.message)}") from None
            raise
        owner = str(result.get("account_id") or "").removeprefix("act_")
        if owner != self.account_id() or str(result.get("id") or "") != entity_id:
            raise EntityNotFoundError(f"{entity} is not a {kind} of ad account act_{self.account_id()}")
        campaign = None
        if kind != "campaign":  # the campaign's Advantage+ facts decide whether the API may change it
            campaign = await self.call(
                client,
                "GET",
                f"{API_URL}/{required(result, 'campaign_id')}",
                params={"fields": ",".join(CAMPAIGN_FACTS)},
            )
        fields = entity_fields(kind, result, account.currency, campaign)
        return LiveEntity(f"{kind}/{entity_id}", fields, self._now())

    # --- writes (P9.07) ----------------------------------------------------------------------------------

    async def apply_write(self, request: DispatchRequest, client: HttpClient | None = None) -> None:
        """Send one approved action (P9.07): one ``POST /<id>`` update, sent once (``writes.py``).

        Only ``mia.actions.executor`` reaches it, through the app's dispatcher, with the connection's write
        credential (D-13). The object is read first with that credential (it must belong to the ad account;
        a country change needs its entire targeting); a legacy Advantage+ campaign is ``ManualRequiredError``
        and anything failing before the request is ``DispatchRejectedError``: nothing is sent."""
        writes.check_locked(request)
        client = client or self.client()
        try:
            kind, entity_id = parse_entity(request.entity)
            live = await self.live_get(request.entity, client)
            fields = writes.update_of(request, live.fields)
            headers = {
                "Authorization": f"Bearer {self.token()}",
                "Accept": "application/json",
                "Content-Type": "application/x-www-form-urlencoded",
            }
        except (ConnectorError, EntityNotFoundError, ValueError) as exc:
            raise DispatchRejectedError(f"nothing was sent: {exc}") from None
        if kind != request.entity_kind:
            raise DispatchRejectedError(f"nothing was sent: {request.entity} is not a {request.entity_kind}")
        response = await client.send_once(
            "POST", f"{API_URL}/{entity_id}", headers=headers, content=writes.form(fields)
        )
        writes.check_answer(response)

    # --- source card --------------------------------------------------------------------------------

    async def campaigns(
        self, client: HttpClient, credential: Mapping[str, str] | None = None
    ) -> list[Mapping[str, Any]]:
        """The ad account's campaigns (id, name, objective, status), every page."""
        rows = await self.pages(
            client,
            f"{API_URL}/act_{self.account_id(credential)}/campaigns",
            {"fields": "id,name,objective,effective_status", "limit": "100"},
            token=self.token(credential),
        )
        return sorted(rows, key=lambda r: str(r.get("id") or ""))

    async def discover(self, credential: Mapping[str, str]) -> Sequence[DiscoveredPart]:
        """The ad account (``ad_account``) and each of its campaigns (``campaign``) as binding parts."""
        client = self.client()
        account, _status = await self.account(client, credential)
        parts = [
            DiscoveredPart(
                selector_type="ad_account",
                selector_value=account.account_id,
                label=(
                    f"{account.name or account.account_id} "
                    f"(act_{account.account_id}, {account.currency or '?'})"
                ),
            )
        ]
        for campaign in await self.campaigns(client, credential):
            campaign_id = required(campaign, "id")
            parts.append(
                DiscoveredPart(
                    selector_type="campaign",
                    selector_value=campaign_id,
                    label=f"{campaign.get('name') or campaign_id} ({campaign.get('objective') or '?'})",
                )
            )
        return parts

    async def test_connection(self, credential: Mapping[str, str]) -> ConnectionCheck:
        """The token's granted permissions, the ad account and its campaigns."""
        client = self.client()
        token = self.token(credential)
        granted = {
            str(p.get("permission"))
            for p in await self.pages(client, f"{API_URL}/me/permissions", {}, token=token)
            if p.get("status") == "granted"
        }
        if not granted & set(READ_PERMISSIONS):
            raise PermissionMissing(
                f"the token is not granted ads_read (needs {PERMISSION_READ})", permission="ads_read"
            )
        account, status = await self.account(client, credential)
        campaigns = await self.campaigns(client, credential)
        state = ACCOUNT_STATUS.get(status, f"status {status}") if status is not None else "unknown status"
        tier = (
            f"; Marketing API access tier {self.last_usage.access_tier}"
            if self.last_usage.access_tier
            else ""
        )
        return ConnectionCheck(
            message=(
                f"Ad account {account.name or account.account_id} (act_{account.account_id}, {state}) is "
                f"readable: {len(campaigns)} campaign(s); currency {account.currency}, time zone "
                f"{account.time_zone}{tier}."
            )
        )
