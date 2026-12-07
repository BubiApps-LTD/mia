# SPDX-License-Identifier: AGPL-3.0-only

"""C-11 TikTok Ads (docs/connectors/tiktok-ads.md): the integrated report of one advertiser.

- **Credential** (``auth.type: oauth2_user``): the user's own TikTok API for Business developer app (app ID
  and secret) and the advertiser ID. "Sign in with TikTok" sends the browser to TikTok's advertiser
  authorization page (``authorization_url``); TikTok redirects back with a one-hour, single-use
  ``auth_code``, which ``complete_authorization`` trades once (``POST oauth2/access_token/``, the secret in
  the JSON body, never in a URL) for the **permanent** access token. The token does not expire; the
  advertiser can revoke it, which makes the next call an ``AuthError``. TikTok has no PKCE: the panel's
  one-time ``state`` binds the sign-in. The token travels in the ``Access-Token`` header.
- **Reads** (``reports.py``): ``GET report/integrated/get/`` (``report_type=AUDIENCE``, ``stat_time_day`` and
  ``country_code``) per stream and window of at most 30 days, paged 1,000 rows at a time. A report over
  ``SYNC_PAGE_LIMIT`` pages runs as an asynchronous report task instead (``report/task/create/`` → poll
  ``report/task/check/`` → ``report/task/download/``, a CSV file); a task still running after
  ``poll_timeout`` is ``NotPublished``. Every window is one pull that replaces the advertiser days of its
  window in full (V-02); the backfill runs newest window first.
- **Errors:** TikTok answers HTTP 200 with a ``code``: 0 is success; 40100 (too many requests) is
  ``RateLimited`` that pauses the connection's bucket 5 minutes, or until 00:00 UTC when TikTok names the
  daily limit; 40001 is ``PermissionMissing``; 401xx (token missing, expired, invalid or revoked) is
  ``AuthError``; 5xxxx is ``TransientError``; anything else ``RequestRejected``.
- **Entities** (``entities.py``): daily snapshots of the campaigns and ad groups (``keyed_upsert``) and
  ``live_get`` of one campaign, ad group or ad for the approval engine; an ad group also carries its
  campaign's CBO flag and its countries as ISO codes (``tool/region/`` maps them to ``location_ids``).
- **Writes** (P9.09, ``writes.py``): the write specs of the action catalog and ``apply_write``, one
  ``POST`` to TikTok's status, budget or ad group update endpoint sent once with the connection's write
  credential; the budget follows the CBO rule.
- **T-08:** ``API_VERSION`` pins the API for Business version in every URL (docs/deprecations.yaml).
- **Fake API** (``fake.py``): the contract suite and the fixture scenario drive the connector through it.
"""

import asyncio
import json
import os
import re
from collections.abc import Awaitable, Callable, Mapping, Sequence
from datetime import UTC, date, datetime, time, timedelta
from enum import Enum
from pathlib import Path
from typing import Any, Final
from urllib.parse import urlencode
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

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
from mia.connectors.tiktok_ads import writes
from mia.connectors.tiktok_ads.entities import (
    ADGROUPS,
    APPS,
    CAMPAIGN_FACTS,
    CAMPAIGNS,
    ENTITY_STREAMS,
    LIVE_READ,
    EntityStream,
    adgroup_row,
    app_row,
    campaign_apps,
    campaign_row,
    country_locations,
    entity_fields,
    parse_entity,
)
from mia.connectors.tiktok_ads.reports import (
    CAMPAIGN_COUNTRY_DAILY,
    STREAMS,
    Advertiser,
    ReportStream,
    as_json,
    csv_rows,
    flatten,
    required,
    text,
)
from mia.lake.manifest import PullRecord
from mia.lake.writer import LakeWriter, PullMeta

API_VERSION: Final = "v1.3"
"""TikTok API for Business version (T-08, docs/deprecations.yaml)."""
SOURCE: Final = "tiktok_ads"
API_HOST: Final = "business-api.tiktok.com"
API_URL: Final = f"https://{API_HOST}/open_api/{API_VERSION}"
AUTHORIZATION_URL: Final = f"https://{API_HOST}/portal/auth"
"""Opened by the user's browser only; MIA itself never calls it."""
TOKEN_URL: Final = f"{API_URL}/oauth2/access_token/"

ENV_TOKEN: Final = "MIA_TIKTOK_ADS_ACCESS_TOKEN"  # noqa: S105 - a variable name
ENV_ADVERTISER: Final = "MIA_TIKTOK_ADS_ADVERTISER_ID"
"""Where ``mia dev record tiktok_ads`` (no connection) reads the access token and the advertiser."""
DOCS_TOKEN: Final = "mia-docs-tiktok-token"  # noqa: S105 - a placeholder only a fake API accepts
NO_ADVERTISER: Final = "7000000000000000001"
_DIGITS: Final = re.compile(r"\A\d{6,25}\Z")

SYNC_PAGE_LIMIT: Final = 20
"""A report of more pages (20,000 rows) runs as an asynchronous report task."""
POLL_FIRST: Final = 2.0
POLL_MAX: Final = 60.0
POLL_TIMEOUT: Final = 1800.0
STILL_RUNNING_WAIT: Final = timedelta(minutes=15)
TASK_RUNNING: Final = frozenset({"QUEUING", "PROCESSING"})
TASK_FAILED: Final = frozenset({"FAILED", "CANCELED"})
MINUTE_LIMIT_WAIT: Final = timedelta(minutes=5)
ENTITY_PAGE_SIZE: Final = 1000
REGION_PATH: Final = "tool/region/"
REGION_PLACEMENTS: Final = ("PLACEMENT_TIKTOK",)

OK: Final = 0
RATE_LIMITED: Final = 40100
NO_PERMISSION: Final = 40001
PERMISSION_READ: Final = (
    "read access to this advertiser: sign in with a TikTok for Business user who can read the ad account "
    "and grant the developer app's Ad Account, Campaign, Ad Group, Ad, App Management and Reporting read "
    "scopes"
)

RAW_SCHEMAS: Final[Mapping[str, pa.Schema]] = {
    **{s.name: s.schema for s in STREAMS},
    **{s.name: s.schema for s in ENTITY_STREAMS},
}
"""Every declared stream's raw schema; the warehouse stands in an empty view for a stream without pulls."""

Row = dict[str, Any]
Sleep = Callable[[float], Awaitable[None]]


class TikTokError(Enum):
    RATE_LIMITED = "rate_limited"
    AUTH = "auth"
    PERMISSION = "permission"
    TRANSIENT = "transient"
    REJECTED = "rejected"


def classify(code: int) -> TikTokError:
    """TikTok's ``code`` (non-zero) → the shared error kind."""
    if code == RATE_LIMITED:
        return TikTokError.RATE_LIMITED
    if code == NO_PERMISSION:
        return TikTokError.PERMISSION
    if 40100 < code < 40200:
        return TikTokError.AUTH
    if 50000 <= code < 60000:
        return TikTokError.TRANSIENT
    return TikTokError.REJECTED


def rate_limit_wait(message: str, now: datetime) -> timedelta:
    """5 minutes at the per-second or per-minute limit; until the next 00:00 UTC at the daily limit."""
    lowered = message.lower()
    if "day" in lowered or "daily" in lowered or "qpd" in lowered:
        midnight = datetime.combine(now.astimezone(UTC).date() + timedelta(days=1), time(), UTC)
        return max(midnight - now, timedelta(seconds=1))
    return MINUTE_LIMIT_WAIT


def advertiser_digits(value: str) -> str:
    text = value.strip()
    if not _DIGITS.match(text):
        raise AuthError("the TikTok advertiser ID is not digits, e.g. 7012345678901234567")
    return text


def _short(message: str) -> str:
    return message if len(message) <= 200 else message[:197] + "..."


def _zone(name: str) -> str:
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        raise BadResponse(f"the advertiser time zone {name!r} is not an IANA time zone") from None
    return name


def _decode(body: object, what: str) -> Mapping[str, Any]:
    if isinstance(body, bytes | bytearray):
        try:
            body = json.loads(body)
        except (UnicodeDecodeError, ValueError):
            raise BadResponse(f"the answer of {what} is not JSON") from None
    if not isinstance(body, Mapping):
        raise BadResponse(f"the answer of {what} is not a JSON object")
    return body


class TikTokAdsConnector:
    """The C-11 connector: integrated reports and entities of one TikTok advertiser."""

    id: str = SOURCE
    schedulable: bool = False
    """No ``pull_stream_to_lake`` yet: the card says "Not syncing in this version" (P14.08)."""
    API_VERSION: str = API_VERSION
    RAW_SCHEMAS: Mapping[str, pa.Schema] = RAW_SCHEMAS
    secret_fields: frozenset[str] = frozenset({"access_token", "secret", "auth_code"})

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
        self._advertiser: Advertiser | None = None

    @staticmethod
    def contract_api(host: str, status: int = 200, next_host: str | None = None) -> object:
        """The fake API ``connector:contract`` drives this connector with."""
        from mia.connectors.tiktok_ads.fake import FakeTikTokApi

        return FakeTikTokApi(status=status, next_host=next_host, page_size=3)

    # --- credential --------------------------------------------------------------------------------------

    def _environment(self) -> dict[str, str] | None:
        token = os.environ.get(ENV_TOKEN, "").strip()
        advertiser = os.environ.get(ENV_ADVERTISER, "").strip()
        return {"access_token": token, "advertiser_id": advertiser} if token else None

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
            raise AuthError(
                'no access token yet: save the connection, then use "Sign in with TikTok" (or paste the '
                "long-term access token of the same developer app)"
            )
        return value

    def advertiser_id(self, credential: Mapping[str, str] | None = None) -> str:
        """The advertiser the connection reads: the connection's account (V-02)."""
        chosen = self._chosen(credential)
        value = str(chosen.get("advertiser_id") or "") if chosen is not None else NO_ADVERTISER
        if not value.strip():
            raise AuthError("the credential needs the TikTok advertiser ID")
        return advertiser_digits(value)

    def ui_link(self, entity: str, campaign_id: str) -> str | None:
        """The entity's page in the platform UI for a ``manual_required`` action (P9.10)."""
        return platform_link(SOURCE, self.advertiser_id(), entity, campaign_id)

    def client(self) -> HttpClient:
        """The connection's client: paced by the declared rate limit on the network (T-03)."""
        if self._transport is None:
            return make_client(self.egress_domains, rate_limit=self.rate_limit)
        return make_client(self.egress_domains, self._transport)

    # --- advertiser authorization (oauth2_user) ----------------------------------------------------------

    def authorization_url(
        self, credential: Mapping[str, str], redirect_uri: str, state: str, code_challenge: str
    ) -> str:
        """TikTok's advertiser authorization page for the developer app. TikTok takes no PKCE challenge:
        the one-time ``state`` the panel keeps binds the sign-in."""
        app_id = str(credential.get("app_id") or "").strip()
        if not app_id:
            raise AuthError("the credential needs the developer app ID")
        query = {"app_id": app_id, "state": state, "redirect_uri": redirect_uri}
        return f"{AUTHORIZATION_URL}?{urlencode(query)}"

    async def complete_authorization(
        self, credential: Mapping[str, str], code: str, redirect_uri: str, code_verifier: str
    ) -> Mapping[str, str]:
        """The permanent access token for the ``auth_code`` TikTok redirected back with (used once)."""
        app_id = str(credential.get("app_id") or "").strip()
        secret = str(credential.get("secret") or "").strip()
        if not app_id or not secret:
            raise AuthError("the credential needs the developer app ID and secret")
        advertiser = self.advertiser_id(credential)
        body = json.dumps({"app_id": app_id, "secret": secret, "auth_code": code}).encode()
        client = self.client()
        try:
            response = await client.request(
                "POST", TOKEN_URL, headers={"Content-Type": "application/json"}, content=body
            )
        except RequestRejected as exc:
            raise AuthError(f"TikTok refused the authorization code (HTTP {exc.status})") from None
        answer = _decode(response.body, "oauth2/access_token")
        code_value = answer.get("code")
        if code_value != OK:
            kind = classify(code_value) if isinstance(code_value, int) else TikTokError.REJECTED
            detail = f"TikTok code {code_value}: {_short(str(answer.get('message') or ''))}"
            if kind is TikTokError.RATE_LIMITED:
                raise RateLimited(detail, retry_after=MINUTE_LIMIT_WAIT)
            if kind is TikTokError.TRANSIENT:
                raise TransientError(detail)
            raise AuthError(
                f"TikTok refused the authorization code ({detail}); it is valid for one hour and only once: "
                "check the app ID and secret and sign in again"
            )
        data = answer.get("data")
        token = data.get("access_token") if isinstance(data, Mapping) else None
        if not isinstance(token, str) or not token:
            raise BadResponse("the TikTok token answer has no access_token")
        granted = data.get("advertiser_ids") if isinstance(data, Mapping) else None
        if isinstance(granted, list) and advertiser not in {str(a) for a in granted}:
            raise PermissionMissing(
                f"the sign-in did not authorize advertiser {advertiser}: select it on TikTok's authorization "
                "page",
                permission="advertiser authorization",
            )
        return {"access_token": token}

    # --- requests ------------------------------------------------------------------------------------

    async def call(
        self,
        client: HttpClient,
        method: str,
        path: str,
        *,
        params: Mapping[str, str] | None = None,
        payload: Mapping[str, Any] | None = None,
        token: str | None = None,
    ) -> Mapping[str, Any]:
        """One API call: TikTok's envelope checked and its ``code`` mapped to the shared error kinds."""
        headers = {"Access-Token": token or self.token(), "Accept": "application/json"}
        content = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            content = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        response = await client.request(
            method, f"{API_URL}/{path}", params=params, headers=headers, content=content
        )
        answer = _decode(response.body, f"{method} {path}")
        code = answer.get("code")
        if code == OK:
            data = answer.get("data")
            if not isinstance(data, Mapping):
                raise BadResponse(f"{path}: data is not an object")
            return data
        if not isinstance(code, int) or isinstance(code, bool):
            raise BadResponse(f"{path}: the answer has no code")
        raise self._error(client, code, str(answer.get("message") or ""))

    def _error(self, client: HttpClient, code: int, message: str) -> Exception:
        kind = classify(code)
        detail = f"TikTok code {code}: {_short(message)}"
        if kind is TikTokError.RATE_LIMITED:
            wait = rate_limit_wait(message, self._now())
            client.bucket.pause(wait)
            return RateLimited(f"TikTok throttles this developer app ({detail})", retry_after=wait)
        if kind is TikTokError.AUTH:
            return AuthError(
                f"the access token was rejected ({detail}); the advertiser may have revoked it: use "
                '"Sign in with TikTok" again'
            )
        if kind is TikTokError.PERMISSION:
            return PermissionMissing(f"{detail} (needs {PERMISSION_READ})", permission="advertiser read")
        if kind is TikTokError.TRANSIENT:
            return TransientError(detail)
        return RequestRejected(detail, 400)

    async def listing(
        self, client: HttpClient, path: str, params: Mapping[str, str], token: str | None = None
    ) -> list[Mapping[str, Any]]:
        """Every ``list`` row of a paged list endpoint, page by page to ``page_info.total_page``."""
        rows: list[Mapping[str, Any]] = []
        page = 1
        while True:
            data = await self.call(
                client,
                "GET",
                path,
                params={**params, "page": str(page), "page_size": str(ENTITY_PAGE_SIZE)},
                token=token,
            )
            items, total = self._page(data, path)
            rows += items
            if page >= total:
                return rows
            page += 1

    @staticmethod
    def _page(data: Mapping[str, Any], path: str) -> tuple[list[Mapping[str, Any]], int]:
        items = data.get("list")
        if items is None:
            items = data.get("apps")  # app/list/ names its rows apps
        if items is None:
            items = []
        if not isinstance(items, list) or not all(isinstance(r, Mapping) for r in items):
            raise BadResponse(f"{path}: list is not a list of objects")
        info = data.get("page_info")
        total = info.get("total_page") if isinstance(info, Mapping) else None
        if not isinstance(total, int) or isinstance(total, bool) or total < 0:
            raise BadResponse(f"{path}: page_info.total_page is missing")
        return items, total

    async def advertiser(
        self, client: HttpClient, credential: Mapping[str, str] | None = None
    ) -> tuple[Advertiser, str | None]:
        """The advertiser (name, currency, time zone) and its ``status``."""
        advertiser_id, token = self.advertiser_id(credential), self.token(credential)
        data = await self.call(
            client,
            "GET",
            "advertiser/info/",
            params={
                "advertiser_ids": as_json([advertiser_id]),
                "fields": as_json(
                    ["advertiser_id", "name", "currency", "timezone", "display_timezone", "status"]
                ),
            },
            token=token,
        )
        items = data.get("list")
        found = [
            r for r in (items if isinstance(items, list) else [])
            if isinstance(r, Mapping) and str(r.get("advertiser_id")) == advertiser_id
        ]  # fmt: skip
        if not found:
            raise PermissionMissing(
                f"advertiser {advertiser_id} is not readable with this token (needs {PERMISSION_READ})",
                permission="advertiser read",
            )
        info = found[0]
        zone = info.get("display_timezone") or info.get("timezone")
        if not isinstance(zone, str) or not zone:
            raise BadResponse(f"advertiser {advertiser_id}: no time zone")
        status = info.get("status")
        return (
            Advertiser(
                advertiser_id=advertiser_id,
                name=str(info["name"]) if info.get("name") else None,
                currency=str(info["currency"]) if info.get("currency") else None,
                time_zone=_zone(zone),
            ),
            str(status) if status else None,
        )

    async def advertiser_info(self, client: HttpClient) -> Advertiser:
        """The connection's advertiser, read once per connector instance (``source_tz`` of every row)."""
        if self._advertiser is None:
            self._advertiser = (await self.advertiser(client))[0]
        return self._advertiser

    # --- reports -------------------------------------------------------------------------------------

    async def report(
        self, client: HttpClient, stream: ReportStream, start: date, end: date
    ) -> list[Mapping[str, Any]]:
        """The flat result rows of ``[start, end]``: the synchronous pages, or the report task when the
        report is larger than ``SYNC_PAGE_LIMIT`` pages."""
        advertiser_id = self.advertiser_id()
        rows: list[Mapping[str, Any]] = []
        page = 1
        while True:
            data = await self.call(
                client,
                "GET",
                "report/integrated/get/",
                params=stream.params(advertiser_id, start, end, page),
            )
            items, total = self._page(data, "report/integrated/get/")
            if total > SYNC_PAGE_LIMIT:
                return await self.report_task(client, stream, start, end)
            rows += [flatten(item) for item in items]
            if page >= total:
                return rows
            page += 1

    async def report_task(
        self, client: HttpClient, stream: ReportStream, start: date, end: date
    ) -> list[Mapping[str, Any]]:
        """One asynchronous report task: create, wait for ``SUCCESS``, download the CSV file."""
        advertiser_id = self.advertiser_id()
        created = await self.call(
            client, "POST", "report/task/create/", payload=stream.query(advertiser_id, start, end)
        )
        task = created.get("task_id")
        if not isinstance(task, str | int) or isinstance(task, bool) or not str(task):
            raise BadResponse("the report task answer has no task_id")
        task_params = {"advertiser_id": advertiser_id, "task_id": str(task)}
        waited, pause = 0.0, POLL_FIRST
        while True:
            check = await self.call(client, "GET", "report/task/check/", params=task_params)
            status = check.get("status")
            if status == "SUCCESS":
                break
            if status in TASK_FAILED:
                raise TransientError(f"report task {task}: {status}")
            if status not in TASK_RUNNING:
                raise BadResponse(f"report task {task}: unknown status {status!r}")
            if waited >= self.poll_timeout:
                raise NotPublished(
                    f"report task {task} still running after {int(waited)} s", retry_after=STILL_RUNNING_WAIT
                )
            await self._sleep(pause)
            waited += pause
            pause = min(pause * 2, POLL_MAX)
        response = await client.request(
            "GET",
            f"{API_URL}/report/task/download/",
            params=task_params,
            headers={"Access-Token": self.token(), "Accept": "text/csv"},
        )
        body = response.body
        if isinstance(body, bytes | bytearray) and body.lstrip()[:1] == b"{":
            body = _decode(body, "report/task/download")
        if isinstance(body, Mapping):  # an error envelope instead of the file
            code = body.get("code")
            if isinstance(code, int) and not isinstance(code, bool) and code != OK:
                raise self._error(client, code, str(body.get("message") or ""))
            raise BadResponse("the report task download is not a file")
        return csv_rows(body)

    async def read(self, client: HttpClient, stream: ReportStream, start: date, end: date) -> list[Row]:
        """The raw rows of ``stream`` for ``[start, end]``."""
        advertiser = await self.advertiser_info(client)
        return stream.rows(await self.report(client, stream, start, end), advertiser)

    # --- lake ------------------------------------------------------------------------------------------

    async def _pull(
        self, client: HttpClient, writer: LakeWriter, stream: ReportStream, first: date, last: date
    ) -> PullRecord:
        rows = await self.read(client, stream, first, last)
        meta = PullMeta(
            source=SOURCE,
            stream=stream.name,
            account_id=self.advertiser_id(),
            window_start=first,
            window_end=last,
            api_version=API_VERSION,
        )
        batches = [pa.RecordBatch.from_pylist(rows, schema=stream.schema)] if rows else []
        return writer.write_pull(meta, stream.schema, batches)

    async def pull_window_to_lake(
        self, client: HttpClient, writer: LakeWriter, stream: ReportStream, start: date, end: date
    ) -> list[PullRecord]:
        """One pull per window chunk of ``[start, end]`` (oldest first): each replaces the advertiser days
        of its window in full, even with no row left (V-02)."""
        window = self.spec.stream(stream.name).max_window_days
        return [await self._pull(client, writer, stream, a, b) for a, b in split_window(start, end, window)]

    def backfill_plan(self, stream: ReportStream, today: date) -> list[tuple[date, date]]:
        """The history windows of ``stream`` newest first: the last 30 days, then backward."""
        declared = self.spec.stream(stream.name)
        oldest = today - timedelta(days=declared.backfill_depth_days)
        return backfill_windows(oldest, today, declared.max_window_days)

    async def pull_backfill_to_lake(
        self, client: HttpClient, writer: LakeWriter, stream: ReportStream, start: date, end: date
    ) -> list[PullRecord]:
        """The backfill of ``[start, end]``: one pull per chunk, newest chunk first."""
        window = self.spec.stream(stream.name).max_window_days
        return [
            await self._pull(client, writer, stream, a, b) for a, b in backfill_windows(start, end, window)
        ]

    async def pull(self, client: HttpClient, start: date, end: date) -> list[tuple[str, str]]:
        """``(day, campaign/country)`` of every campaign-country day of the window (``connector:contract``,
        ``mia dev record``): one report per window of at most ``max_window_days``."""
        out: list[tuple[str, str]] = []
        for first, last in split_window(start, end, self.max_window_days):
            rows = await self.read(client, CAMPAIGN_COUNTRY_DAILY, first, last)
            out += [
                (r["source_date"].isoformat(), f"{r['campaign_id']}/{r['country_reported'] or '-'}")
                for r in rows
            ]
        return out

    # --- entities ----------------------------------------------------------------------------------------

    async def _list(self, client: HttpClient, stream: EntityStream) -> list[Mapping[str, Any]]:
        params = {"advertiser_id": self.advertiser_id()}
        if stream is not APPS:  # app/list/ answers its fixed fields
            params["fields"] = as_json(list(stream.fields))
        return await self.listing(client, stream.path, params)

    async def read_entities(self, client: HttpClient, stream: EntityStream) -> list[Row]:
        """The raw rows of one entity snapshot (campaigns carry the app_id of their ad groups)."""
        advertiser = await self.advertiser_info(client)
        if stream is APPS:
            rows = [app_row(r, advertiser) for r in await self._list(client, APPS)]
        elif stream is ADGROUPS:
            rows = [adgroup_row(r, advertiser) for r in await self._list(client, ADGROUPS)]
        elif stream is CAMPAIGNS:
            apps = campaign_apps(await self._list(client, ADGROUPS))
            rows = [campaign_row(r, advertiser, apps) for r in await self._list(client, CAMPAIGNS)]
        else:
            raise ValueError(f"{stream.name} is not an entity stream")
        return sorted(rows, key=lambda r: str(r[stream.key]))

    async def pull_snapshot_to_lake(
        self, client: HttpClient, writer: LakeWriter, stream: EntityStream
    ) -> PullRecord:
        """One full snapshot of an entity stream as one pull (``keyed_upsert``; daily and after a write)."""
        rows = await self.read_entities(client, stream)
        meta = PullMeta(
            source=SOURCE, stream=stream.name, account_id=self.advertiser_id(), api_version=API_VERSION
        )
        batches = [pa.RecordBatch.from_pylist(rows, schema=stream.schema)] if rows else []
        return writer.write_pull(meta, stream.schema, batches)

    async def live_get(self, entity: str, client: HttpClient | None = None) -> LiveEntity:
        """The live state of ``campaign/<id>``, ``adgroup/<id>`` or ``ad/<id>`` of the connection's
        advertiser with the fields the write actions touch; ``EntityNotFoundError`` otherwise."""
        kind, entity_id = parse_entity(entity)
        client = client or self.client()
        advertiser = await self.advertiser_info(client)
        path, fields, key = LIVE_READ[kind]
        try:
            data = await self.call(
                client,
                "GET",
                path,
                params={
                    "advertiser_id": advertiser.advertiser_id,
                    "fields": as_json(list(fields)),
                    "filtering": as_json({key: [entity_id]}),
                },
            )
        except PermissionMissing:
            raise EntityNotFoundError(f"{entity} does not exist or the token cannot read it") from None
        items, _total = self._page(data, path)
        found = [r for r in items if str(r.get(f"{kind}_id") or "") == entity_id]
        if not found:
            raise EntityNotFoundError(f"{entity} is not a {kind} of advertiser {advertiser.advertiser_id}")
        campaign: Mapping[str, Any] | None = None
        countries: Mapping[str, str] | None = None
        if kind == "adgroup":  # the campaign's CBO flag and the countries TikTok offers the ad group
            campaign = await self._campaign_facts(
                client, advertiser.advertiser_id, required(found[0], "campaign_id")
            )
            countries = await self.countries(
                client, advertiser.advertiser_id, text(campaign, "objective_type")
            )
        live = entity_fields(kind, found[0], advertiser.currency, campaign, countries)
        return LiveEntity(f"{kind}/{entity_id}", live, self._now())

    async def _campaign_facts(
        self, client: HttpClient, advertiser_id: str, campaign_id: str
    ) -> Mapping[str, Any]:
        data = await self.call(
            client,
            "GET",
            CAMPAIGNS.path,
            params={
                "advertiser_id": advertiser_id,
                "fields": as_json(list(CAMPAIGN_FACTS)),
                "filtering": as_json({"campaign_ids": [campaign_id]}),
            },
        )
        items, _total = self._page(data, CAMPAIGNS.path)
        found = [r for r in items if str(r.get("campaign_id") or "") == campaign_id]
        if not found:
            raise BadResponse(f"the campaign {campaign_id} of an ad group is not readable")
        return found[0]

    async def countries(
        self, client: HttpClient, advertiser_id: str, objective: str | None
    ) -> dict[str, str]:
        """ISO country → ``location_id`` of the countries ``tool/region/`` offers for TikTok placements and
        the campaign ``objective`` (what a ``targeting_countries`` action may add)."""
        params = {
            "advertiser_id": advertiser_id,
            "placements": as_json(list(REGION_PLACEMENTS)),
            "level_range": "TO_COUNTRY",
        }
        if objective:
            params["objective_type"] = objective
        data = await self.call(client, "GET", REGION_PATH, params=params)
        regions = data.get("region_info")
        if not isinstance(regions, list) or not all(isinstance(r, Mapping) for r in regions):
            raise BadResponse(f"{REGION_PATH}: region_info is not a list of objects")
        return country_locations(regions)

    # --- writes (P9.09) ----------------------------------------------------------------------------------

    async def apply_write(self, request: DispatchRequest, client: HttpClient | None = None) -> None:
        """Send one approved action (P9.09): one ``POST`` to TikTok's update endpoint, sent once
        (``writes.py``).

        Only ``mia.actions.executor`` reaches it, through the app's dispatcher, with the connection's write
        credential (D-13). The entity is read first with that credential (it must belong to the advertiser);
        anything failing before the request is ``DispatchRejectedError``: nothing is sent."""
        client = client or self.client()
        try:
            kind, entity_id = parse_entity(request.entity)
            if kind != request.entity_kind:
                raise ValueError(f"{request.entity} is not a {request.entity_kind}")
            await self.live_get(request.entity, client)
            path, body = writes.update_of(request, self.advertiser_id(), entity_id)
            headers = {
                "Access-Token": self.token(),
                "Accept": "application/json",
                "Content-Type": "application/json",
            }
        except (ConnectorError, EntityNotFoundError, ValueError) as exc:
            raise DispatchRejectedError(f"nothing was sent: {exc}") from None
        content = json.dumps(body, sort_keys=True, separators=(",", ":")).encode()
        response = await client.send_once("POST", f"{API_URL}/{path}", headers=headers, content=content)
        writes.check_answer(response)

    # --- source card --------------------------------------------------------------------------------

    async def campaigns(
        self, client: HttpClient, credential: Mapping[str, str] | None = None
    ) -> list[Mapping[str, Any]]:
        """The advertiser's campaigns (id, name, objective, status), every page."""
        rows = await self.listing(
            client,
            CAMPAIGNS.path,
            {
                "advertiser_id": self.advertiser_id(credential),
                "fields": as_json(["campaign_id", "campaign_name", "objective_type", "operation_status"]),
            },
            token=self.token(credential),
        )
        return sorted(rows, key=lambda r: str(r.get("campaign_id") or ""))

    async def discover(self, credential: Mapping[str, str]) -> Sequence[DiscoveredPart]:
        """The advertiser (``ad_account``) and each of its campaigns (``campaign``) as binding parts."""
        client = self.client()
        advertiser, _status = await self.advertiser(client, credential)
        parts = [
            DiscoveredPart(
                selector_type="ad_account",
                selector_value=advertiser.advertiser_id,
                label=(
                    f"{advertiser.name or advertiser.advertiser_id} "
                    f"({advertiser.advertiser_id}, {advertiser.currency or '?'})"
                ),
            )
        ]
        for campaign in await self.campaigns(client, credential):
            campaign_id = required(campaign, "campaign_id")
            parts.append(
                DiscoveredPart(
                    selector_type="campaign",
                    selector_value=campaign_id,
                    label=f"{campaign.get('campaign_name') or campaign_id} "
                    f"({campaign.get('objective_type') or '?'})",
                )
            )
        return parts

    async def test_connection(self, credential: Mapping[str, str]) -> ConnectionCheck:
        """The advertiser and its campaigns with the saved token."""
        client = self.client()
        advertiser, status = await self.advertiser(client, credential)
        campaigns = await self.campaigns(client, credential)
        return ConnectionCheck(
            message=(
                f"Advertiser {advertiser.name or advertiser.advertiser_id} ({advertiser.advertiser_id}, "
                f"{status or 'unknown status'}) is readable: {len(campaigns)} campaign(s); currency "
                f"{advertiser.currency}, time zone {advertiser.time_zone}."
            )
        )
