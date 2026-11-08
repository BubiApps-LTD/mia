# SPDX-License-Identifier: AGPL-3.0-only

"""C-14 AppsFlyer (docs/connectors/appsflyer.md): the Aggregate and Raw Data Pull APIs of named apps.

One connection is a V2 API token and the AppsFlyer app IDs of the project's apps (the token sees every app
of the account, so the connection names what it may read, U-09). Every pull reads one app: the app ID is the
pull's account and the ``mmp_app`` binding that gives the rows their project.

- **Plan detection** (ADR-0030): AppsFlyer publishes no machine-readable plan matrix and its free Zero
  plan measures no attribution, so access is tested, never guessed. ``detect_access`` makes one small call
  per app and stream (one UTC day for an aggregate report, one hour for a raw report): 200 → ``available``,
  403 → ``plan_or_permission``; 401 stops with ``AuthError``. ``plan_access`` writes the answers (append,
  newest row wins) and ``meta.capabilities`` turns them into ``plan_detection`` rows. A data pull refused
  with 403 records the refusal the same way and skips that app's stream instead of failing the job, and a
  stream this instance already saw refused is not asked again: the streams the account cannot reach are
  disabled, and the daily test enables them again after an upgrade.
- **Aggregate streams** (``agg_geo_by_date``, ``agg_partners_by_date``): one request per app and window of
  at most 31 UTC days; each pull replaces its app days in full (``replace_scope``), the last 14 days are
  read again on every pull.
- **Raw streams** (installs, organic installs, in-app events, organic in-app events, uninstalls, ad
  revenue): one request per app and UTC day with ``maximum_rows`` 1,000,000. An answer with as many lines
  as the limit may be cut, so the day is asked again hour by hour (V-06); an hour that still reaches the
  limit stops the pull and nothing of the day is written (V-02).
- **SKAN** (``skan_daily``, ``skan.py``, P6.08): the SKAN aggregated performance report of each iOS app,
  one request per window of at most 31 install days, one raw row per line and measure; replace_scope per app
  day, the last 40 days read again (postbacks keep arriving for weeks after the install).
- **CV schema** (``cv_schema``, ``cv_schema.py``, P6.11): the SKAN conversion value schema each iOS app has
  now (the advertiser CV schema API), one snapshot pull a day (``append``); 404 (no schema) is an empty
  snapshot. ``hist.conversion_value_schemas`` turns the snapshots into versions.
- **Errors:** 401 bad token, 403 plan or permission (above), 404 unknown app ID, 429 waits
  (``RateLimited``), 5xx after the client's retries is ``TransientError``.
"""

import logging
import os
import re
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Final

import pyarrow as pa

from mia.connectors.appsflyer.cv_schema import (
    CV_SCHEMA,
    CV_SCHEMA_API_VERSION,
    CV_SCHEMA_SCHEMA,
    cv_schema_rows,
    cv_schema_url,
)
from mia.connectors.appsflyer.reports import (
    ACCESS_AVAILABLE,
    ACCESS_SCHEMA,
    AGG_GEO,
    AGGREGATE_REPORTS,
    AGGREGATE_SCHEMA,
    API_VERSION,
    APP_ID,
    DATA_STREAMS,
    INSTALLS,
    MAX_ROWS,
    PLAN_ACCESS,
    RAW_REPORTS,
    RAW_SCHEMA,
    SKAN_DAILY,
    Row,
    access_row,
    aggregate_rows,
    aggregate_url,
    hour_bounds,
    raw_key,
    raw_rows,
    raw_url,
    to_batch,
)
from mia.connectors.appsflyer.skan import SKAN_API_VERSION, SKAN_SCHEMA, is_ios_app, skan_rows, skan_url
from mia.connectors.base import (
    AuthError,
    BadResponse,
    ConnectorSpec,
    HttpClient,
    PermissionMissing,
    RequestRejected,
    Transport,
    load_spec,
    make_client,
    split_window,
)
from mia.connectors.base.card import ConnectionCheck, DiscoveredPart
from mia.connectors.base.scope import PullScope
from mia.connectors.base.spec import RateLimitSpec
from mia.lake.manifest import PullRecord
from mia.lake.writer import LakeWriter, PullMeta

log = logging.getLogger(__name__)

SOURCE: Final = "appsflyer"
SELECTOR_TYPE: Final = "mmp_app"
PERMISSION: Final = "a package that includes this report, and a token user with access to the app"
ENV_TOKEN: Final = "MIA_APPSFLYER_API_TOKEN"  # noqa: S105 - an environment variable name
ENV_APPS: Final = "MIA_APPSFLYER_APP_IDS"
DOCS_TOKEN: Final = "af-docs-token-not-a-real-token-0000"  # noqa: S105 - a fake's own token
"""A placeholder token only a fake API accepts (the contract suite and the docs fixture)."""
DOCS_APP: Final = "id1234567890"
DOCS_ANDROID_APP: Final = "com.example.magicweather"

RAW_SCHEMAS: Final[Mapping[str, pa.Schema]] = {
    **dict.fromkeys(AGGREGATE_REPORTS, AGGREGATE_SCHEMA),
    **dict.fromkeys(RAW_REPORTS, RAW_SCHEMA),
    SKAN_DAILY: SKAN_SCHEMA,
    CV_SCHEMA: CV_SCHEMA_SCHEMA,
    PLAN_ACCESS: ACCESS_SCHEMA,
}
"""Every declared stream's raw schema; the warehouse stands in an empty view for a stream without pulls."""

_EVIDENCE_PLANS: Final = "https://support.appsflyer.com/hc/en-us/articles/115000136303"
_EVIDENCE_RAW: Final = "https://dev.appsflyer.com/hc/reference/get_app-id-installs-report-v5"
_EVIDENCE_AMM: Final = "https://support.appsflyer.com/hc/en-us/articles/207033826"
_EVIDENCE_CV: Final = "https://dev.appsflyer.com/hc/reference/skan-pull-cs-api-get"
_EVIDENCE_SKAN: Final = "https://dev.appsflyer.com/hc/reference/skan-agg-performance-report-api-get"

CAPABILITIES: Final[Sequence[Mapping[str, str]]] = (
    {
        "question_type": "mmp_campaign_attribution",
        "status": "available",
        "reason": (
            "AppsFlyer's aggregate report answered for an app of this connection: installs, revenue and cost "
            "per day, media source, campaign and country as AppsFlyer attributes them "
            "(core.mmp_aggregate_daily)."
        ),
        "evidence": _EVIDENCE_PLANS,
        "plan": AGG_GEO,
    },
    {
        "question_type": "mmp_campaign_attribution",
        "status": "unavailable",
        "reason": (
            "AppsFlyer refused the aggregate report (403) for an app of this connection: the package "
            "does not include attribution (the free Zero plan measures only clicks and impressions) or "
            "the token's user cannot see the app."
        ),
        "evidence": _EVIDENCE_PLANS,
        "plan": f"{AGG_GEO}:denied",
    },
    {
        "question_type": "user_level_attribution",
        "status": "available",
        "reason": (
            "AppsFlyer's raw installs report answered for an app of this connection: one row per attributed "
            "install with media source, campaign and the device IDs the SDK sent (core.mmp_installs)."
        ),
        "evidence": _EVIDENCE_RAW,
        "plan": INSTALLS,
    },
    {
        "question_type": "user_level_attribution",
        "status": "unavailable",
        "reason": (
            "AppsFlyer refused the raw installs report (403) for an app of this connection: raw data is "
            "accessible only when the package includes it."
        ),
        "evidence": _EVIDENCE_RAW,
        "plan": f"{INSTALLS}:denied",
    },
    {
        "question_type": "skan_attribution",
        "status": "available",
        "reason": (
            "AppsFlyer's SKAN aggregated performance report answered for an iOS app of this connection: "
            "postbacks as AppsFlyer counted them per install day, media source, campaign and postback "
            "(core.ad_apple_attribution_daily, source appsflyer)."
        ),
        "evidence": _EVIDENCE_SKAN,
        "platform": "ios",
        "plan": SKAN_DAILY,
    },
    {
        "question_type": "skan_attribution",
        "status": "unavailable",
        "reason": (
            "AppsFlyer refused the SKAN aggregated performance report (403) for an iOS app of this "
            "connection: the package does not include it, or the token's user cannot see the app."
        ),
        "evidence": _EVIDENCE_SKAN,
        "platform": "ios",
        "plan": f"{SKAN_DAILY}:denied",
    },
    {
        "question_type": "skan_conversion_value_schema",
        "status": "available",
        "reason": (
            "AppsFlyer's CV schema API answered for an iOS app of this connection: the conversion value "
            "schema the app has now, one snapshot a day (hist.conversion_value_schemas, source appsflyer); "
            "AppsFlyer keeps no schema history, so versions are dated by the snapshots."
        ),
        "evidence": _EVIDENCE_CV,
        "platform": "ios",
        "plan": CV_SCHEMA,
    },
    {
        "question_type": "skan_conversion_value_schema",
        "status": "unavailable",
        "reason": (
            "AppsFlyer refused the CV schema API (403) for an iOS app of this connection: the package does "
            "not include it, or the token's user cannot see the app."
        ),
        "evidence": _EVIDENCE_CV,
        "platform": "ios",
        "plan": f"{CV_SCHEMA}:denied",
    },
    {
        "question_type": "meta_user_level_attribution",
        "status": "restricted",
        "reason": (
            "Meta-attributed rows carry campaign details only for installs after an admin of the "
            "advertiser's Meta app accepted the Advanced Mobile Measurement terms; MIA keeps those fields "
            "hidden from agents (meta_amm_fields) until the legal review (M-12)."
        ),
        "evidence": _EVIDENCE_AMM,
    },
    {
        "question_type": "aak_attribution",
        "status": "unavailable",
        "reason": "AppsFlyer documents no AdAttributionKit fields in its Pull API reports (ADR-0030).",
        "evidence": _EVIDENCE_SKAN,
        "platform": "ios",
    },
)
"""The capability entries of C-14; ``plan`` entries apply when ``plan_access`` detected that plan label."""


def _split_apps(text: str) -> tuple[str, ...]:
    apps = tuple(dict.fromkeys(a for a in re.split(r"[\s,]+", text.strip()) if a))
    bad = [a for a in apps if not APP_ID.fullmatch(a)]
    if bad:
        raise AuthError(f"not an AppsFlyer app ID: {', '.join(bad)} (iOS id123456789, Android package name)")
    return apps


class AppsFlyerConnector:
    """The C-14 connector: AppsFlyer's Pull APIs for the apps of one connection."""

    id: str = SOURCE
    API_VERSION: str = API_VERSION
    RAW_SCHEMAS: Mapping[str, pa.Schema] = RAW_SCHEMAS
    CAPABILITIES: Sequence[Mapping[str, str]] = CAPABILITIES
    secret_fields: frozenset[str] = frozenset({"api_token"})
    personal_fields: frozenset[str] = frozenset(
        {"AppsFlyer ID", "IMEI", "OAID", "Amazon Fire ID", "User Agent", "IP", "Customer User ID"}
    )

    def __init__(
        self,
        credential: Mapping[str, str] | None = None,
        *,
        transport: Transport | None = None,
        spec_path: Path | None = None,
        now: Callable[[], datetime] | None = None,
        row_limit: int = MAX_ROWS,
    ) -> None:
        self.spec: ConnectorSpec = load_spec(
            spec_path or Path(__file__).with_name("connector.yaml"), API_VERSION
        )
        self.egress_domains: frozenset[str] = self.spec.egress_domains
        self.rate_limit: RateLimitSpec = self.spec.rate_limit
        self.max_window_days: int = self.spec.stream(AGG_GEO).max_window_days
        self._credential = dict(credential) if credential is not None else None
        self._transport = transport
        self._now = now or (lambda: datetime.now(UTC))
        self.row_limit = row_limit
        self.denied: set[tuple[str, str]] = set()
        """``(app, stream)`` pairs AppsFlyer refused with 403 in this instance: not asked again."""

    @staticmethod
    def contract_api(host: str, status: int = 200, next_host: str | None = None) -> object:
        """The fake Pull API ``connector:contract`` drives this connector with."""
        from mia.connectors.appsflyer.fake import FakeAppsFlyerApi

        return FakeAppsFlyerApi(status=status, redirect_host=next_host, account=None)

    # --- credential ------------------------------------------------------------------------------------

    def _chosen(self, credential: Mapping[str, str] | None) -> Mapping[str, str]:
        if credential is not None:
            return credential
        if self._credential is not None:
            return self._credential
        token = os.environ.get(ENV_TOKEN, "").strip()
        if token:  # ``mia dev record appsflyer`` without a connection
            return {"api_token": token, "app_ids": os.environ.get(ENV_APPS, "").strip()}
        return {"api_token": DOCS_TOKEN, "app_ids": DOCS_APP}

    def api_token(self, credential: Mapping[str, str] | None = None) -> str:
        token = str(self._chosen(credential).get("api_token") or "").strip()
        if not token:
            raise AuthError("the credential needs the AppsFlyer V2 API token")
        return token

    def app_ids(self, credential: Mapping[str, str] | None = None) -> tuple[str, ...]:
        apps = _split_apps(str(self._chosen(credential).get("app_ids") or ""))
        if not apps:
            raise AuthError("the credential names no AppsFlyer app ID")
        return apps

    def client(self) -> HttpClient:
        """The connection's client: paced by the declared rate limit on the network (T-03)."""
        if self._transport is None:
            return make_client(self.egress_domains, rate_limit=self.rate_limit)
        return make_client(self.egress_domains, self._transport)

    # --- requests --------------------------------------------------------------------------------------

    async def _csv(self, client: HttpClient, url: str, credential: Mapping[str, str] | None = None) -> object:
        headers = {"Authorization": f"Bearer {self.api_token(credential)}", "Accept": "text/csv"}
        try:
            response = await client.request("GET", url, headers=headers)
        except PermissionMissing as exc:
            raise PermissionMissing(f"{exc} (needs {PERMISSION})", permission=PERMISSION) from None
        return response.body

    async def aggregate(
        self, client: HttpClient, app: str, stream: str, first: date, last: date
    ) -> list[Row]:
        """The raw rows of one aggregate report for ``app`` and the UTC days ``[first, last]``."""
        return aggregate_rows(await self._csv(client, aggregate_url(app, stream, first, last)), app, stream)

    async def raw_day(self, client: HttpClient, app: str, stream: str, day: date) -> list[Row]:
        """Every raw line of ``app``'s UTC ``day``; asked hour by hour when the day reaches the row limit."""
        answer = raw_rows(
            await self._csv(client, raw_url(app, stream, day, day, self.row_limit)), app, stream
        )
        if answer.lines < self.row_limit:
            return sorted((r for r in answer.rows if r["source_date"] == day), key=raw_key)
        log.info(
            "appsflyer %s %s %s reached %d lines: reading it hour by hour", app, stream, day, self.row_limit
        )
        rows: list[Row] = []
        for hour in range(24):
            start, end = hour_bounds(day, hour)
            part = raw_rows(
                await self._csv(client, raw_url(app, stream, start, end, self.row_limit)), app, stream
            )
            if part.lines >= self.row_limit:
                raise BadResponse(
                    f"AppsFlyer {stream} of {app} reached {self.row_limit} lines in the hour from "
                    f"{start:%Y-%m-%d %H:%M} UTC; the day is not written (V-02)"
                )
            rows += [r for r in part.rows if start <= r["event_time"] < end]
        return sorted(rows, key=raw_key)

    async def probe(
        self, client: HttpClient, app: str, stream: str, credential: Mapping[str, str] | None
    ) -> int:
        """One stream's test call for ``app``: 200, or 403 when AppsFlyer refuses it (other errors raise)."""
        yesterday = self._now().date() - timedelta(days=1)
        if stream == CV_SCHEMA:
            try:
                await self.cv_schema(client, app, credential)
            except PermissionMissing:
                return 403
            return 200
        if stream == SKAN_DAILY:
            url = skan_url(app, yesterday, yesterday)
        elif stream in AGGREGATE_REPORTS:
            url = aggregate_url(app, stream, yesterday, yesterday)
        else:
            url = raw_url(app, stream, *hour_bounds(yesterday, 0), self.row_limit)
        try:
            await self._csv(client, url, credential)
        except PermissionMissing:
            return 403
        return 200

    async def detect_access(
        self, client: HttpClient, credential: Mapping[str, str] | None = None
    ) -> dict[str, list[Row]]:
        """App → one ``plan_access`` row per data stream (ADR-0030); refused streams join ``denied``."""
        out: dict[str, list[Row]] = {}
        for app in self.app_ids(credential):
            rows = []
            for stream in self.streams_of(app):
                status = await self.probe(client, app, stream, credential)
                detail = None if status == 200 else f"HTTP 403: AppsFlyer refused {stream} ({PERMISSION})"
                rows.append(access_row(app, stream, status, self._now(), detail))
                if status == 200:
                    self.denied.discard((app, stream))
                else:
                    self.denied.add((app, stream))
            out[app] = rows
        return out

    @staticmethod
    def streams_of(app: str) -> tuple[str, ...]:
        """The data streams of ``app``: SKAN and the CV schema only for an iOS app."""
        ios = (CV_SCHEMA,) if is_ios_app(app) else ()
        return tuple(s for s in DATA_STREAMS if s != SKAN_DAILY or is_ios_app(app)) + ios

    async def cv_schema(
        self, client: HttpClient, app: str, credential: Mapping[str, str] | None = None
    ) -> list[Row]:
        """The raw ``cv_schema`` rows of ``app``'s current schema; none when AppsFlyer has none (404)."""
        try:
            body = await self._csv(client, cv_schema_url(app), credential)
        except RequestRejected as exc:
            if exc.status == 404:
                return []
            raise
        return cv_schema_rows(body, app)

    async def skan(self, client: HttpClient, app: str, first: date, last: date) -> list[Row]:
        """The raw ``skan_daily`` rows of ``app`` for the install days ``[first, last]``."""
        return skan_rows(await self._csv(client, skan_url(app, first, last)), app)

    # --- lake ------------------------------------------------------------------------------------------

    def _meta(self, stream: str, app: str, first: date | None = None, last: date | None = None) -> PullMeta:
        return PullMeta(
            source=SOURCE,
            stream=stream,
            account_id=app,
            window_start=first,
            window_end=last,
            api_version={SKAN_DAILY: SKAN_API_VERSION, CV_SCHEMA: CV_SCHEMA_API_VERSION}.get(
                stream, API_VERSION
            ),
        )

    def _write_access(self, writer: LakeWriter, app: str, rows: Sequence[Row]) -> PullRecord:
        return writer.write_pull(self._meta(PLAN_ACCESS, app), ACCESS_SCHEMA, [to_batch(rows, ACCESS_SCHEMA)])

    def _refused(self, writer: LakeWriter, app: str, stream: str, exc: PermissionMissing) -> PullRecord:
        """A data pull AppsFlyer refused: the stream is disabled for ``app`` and the refusal recorded."""
        self.denied.add((app, stream))
        log.warning(
            "appsflyer %s refused %s: stream disabled until a test call answers (%s)", app, stream, exc
        )
        row = access_row(
            app, stream, 403, self._now(), f"HTTP 403: AppsFlyer refused {stream} ({PERMISSION})"
        )
        return self._write_access(writer, app, [row])

    async def pull_access_to_lake(self, client: HttpClient, writer: LakeWriter) -> list[PullRecord]:
        """One ``plan_access`` pull per app: the answer of every stream's test call."""
        found = await self.detect_access(client)
        return [self._write_access(writer, app, rows) for app, rows in found.items()]

    def lake_accounts(self, scope: PullScope | None = None) -> tuple[str, ...]:
        """The lake accounts this connection's pulls write: its credential's AppsFlyer apps."""
        return self.app_ids()

    async def pull_stream_to_lake(
        self, client: HttpClient, writer: LakeWriter, stream: str, start: date, end: date
    ) -> list[PullRecord]:
        """The pulls of one stream for every app of the connection; each data pull replaces its app days
        in full and is written only after every request of it was read (V-02). A stream AppsFlyer refuses
        (403) is recorded in ``plan_access`` and skipped for that app. Only the writer process calls this
        (T-01)."""
        if stream == PLAN_ACCESS:
            return await self.pull_access_to_lake(client, writer)
        if stream == CV_SCHEMA:
            return await self.pull_cv_schemas_to_lake(client, writer)
        if stream not in DATA_STREAMS:
            raise KeyError(f"{SOURCE} has no stream {stream!r}")
        aggregate = stream in AGGREGATE_REPORTS
        schema = RAW_SCHEMAS[stream]
        records: list[PullRecord] = []
        for app in self.app_ids():
            if (app, stream) in self.denied or stream not in self.streams_of(app):
                continue
            for first, last in split_window(start, end, self.spec.stream(stream).max_window_days):
                try:
                    if stream == SKAN_DAILY:
                        rows = await self.skan(client, app, first, last)
                    elif aggregate:
                        rows = await self.aggregate(client, app, stream, first, last)
                    else:
                        rows = await self.raw_day(client, app, stream, first)
                except PermissionMissing as exc:
                    records.append(self._refused(writer, app, stream, exc))
                    break
                batches = [to_batch(rows, schema)] if rows else []
                records.append(writer.write_pull(self._meta(stream, app, first, last), schema, batches))
        return records

    async def pull_cv_schemas_to_lake(self, client: HttpClient, writer: LakeWriter) -> list[PullRecord]:
        """One ``cv_schema`` snapshot pull per iOS app not refused (an empty one when it has no schema)."""
        records: list[PullRecord] = []
        for app in self.app_ids():
            if (app, CV_SCHEMA) in self.denied or CV_SCHEMA not in self.streams_of(app):
                continue
            try:
                rows = await self.cv_schema(client, app)
            except PermissionMissing as exc:
                records.append(self._refused(writer, app, CV_SCHEMA, exc))
                continue
            batches = [to_batch(rows, CV_SCHEMA_SCHEMA)] if rows else []
            records.append(writer.write_pull(self._meta(CV_SCHEMA, app), CV_SCHEMA_SCHEMA, batches))
        return records

    async def pull(self, client: HttpClient, start: date, end: date) -> list[tuple[str, str]]:
        """``(day, app/country/agency/media source/campaign)`` of every ``geo_by_date_report`` line of the
        window (``connector:contract``, ``mia dev record``): one request per app and window of at most 31
        days."""
        out: list[tuple[str, str]] = []
        for app in self.app_ids():
            for first, last in split_window(start, end, self.max_window_days):
                for r in await self.aggregate(client, app, AGG_GEO, first, last):
                    key = "/".join(
                        str(r[k] or "-") for k in ("country", "agency", "media_source", "campaign")
                    )
                    out.append((r["source_date"].isoformat(), f"{app}/{key}"))
        return out

    # --- source card -----------------------------------------------------------------------------------

    async def discover(self, credential: Mapping[str, str]) -> Sequence[DiscoveredPart]:
        """Each app ID of the credential as an ``mmp_app`` binding part."""
        return [
            DiscoveredPart(selector_type=SELECTOR_TYPE, selector_value=app, label=f"AppsFlyer app {app}")
            for app in self.app_ids(credential)
        ]

    async def test_connection(self, credential: Mapping[str, str]) -> ConnectionCheck:
        """The plan test of every app and stream: names the readable and the refused streams; fails when
        AppsFlyer refuses every stream of every app (the free Zero plan, or a token without access)."""
        found = await self.detect_access(self.client(), credential)
        parts = []
        readable = 0
        for app, rows in found.items():
            ok = [r["checked_stream"] for r in rows if r["access"] == ACCESS_AVAILABLE]
            refused = [r["checked_stream"] for r in rows if r["access"] != ACCESS_AVAILABLE]
            readable += len(ok)
            text = f"{app}: reads {', '.join(ok) or 'nothing'}"
            if refused:
                text += f"; not in the package or not allowed: {', '.join(refused)}"
            parts.append(text)
        if readable == 0:
            raise PermissionMissing(
                "AppsFlyer refused every report of every app: the free Zero plan measures no attribution, or "
                "the token's user cannot see these apps",
                permission=PERMISSION,
            )
        return ConnectionCheck(
            message=(
                f"AppsFlyer token works for {len(found)} app(s). "
                + ". ".join(parts)
                + ". Refused reports are skipped and tested again every day."
            )
        )
