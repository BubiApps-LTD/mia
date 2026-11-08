# SPDX-License-Identifier: AGPL-3.0-only

"""C-16 Tenjin (docs/connectors/tenjin.md): the Reporting Metrics API of the apps one connection names.

One connection is a Tenjin access token with the "Reporting Metrics API" permission and the Tenjin app ids
of the project's apps (the token sees every app of the organization, so the connection names what it may
read, U-09). Every pull reads one app: the app id is the pull's account and the ``mmp_app`` binding that
gives the rows their project.

- **Reports** (``reports.py``): ``spend_daily`` (``/v2/reports/spend`` per campaign and country),
  ``ad_revenue_daily`` (``/v2/reports/ad_revenue`` per channel and country) and ``cohort_daily`` (Tenjin's
  cohort metrics of the spend report, ``vendor_computed``); one pull per app and window of at most 31 UTC
  days, every page of ``links.next`` read before the pull is written (V-02); each pull replaces its app
  days in full (``replace_scope``). The last 7 days (cohorts 37) are read again.
- **SKAN** (P6.11): ``skan_ad_network_daily``, ``sk_ad_network_daily`` and ``skan_apple_daily``, one stream
  per SKAN report, postback counts per day and postback group (``core.ad_apple_attribution_daily``); the
  last 40 days are read again (postbacks arrive up to about 35 days after the install).
- **Plan detection** (ADR-0030): Tenjin publishes no plan-to-API matrix, so access is tested: one one-day
  request per app and data stream (200 → ``available``, 403 → ``plan_or_permission``; 401 and 498, an
  expired token, stop with ``AuthError``). ``plan_access`` keeps the answers and ``meta.capabilities`` turns
  them into ``plan_detection`` rows. A data pull refused with 403 records the refusal and skips that app and
  stream instead of failing the job; a refused pair is not asked again until a test call answers 200.
- **History** (``history_start``): Tenjin publishes no history depth. Two requests per app (tracked installs
  per month since 2014 without blank months, then per day of the earliest month) record the earliest day
  with data; ``pull_stream_to_lake`` never asks before it.
- **Errors:** 401/498 bad or expired token, 403 plan or role (above), 400 a rejected request, 429 waits
  (``X-Retry-After``, ``RateLimited``), 5xx after the client's retries is ``TransientError``.
"""

import logging
import os
import re
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Final

import pyarrow as pa

from mia.connectors.base import (
    AuthError,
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
from mia.connectors.tenjin.reports import (
    ACCESS_AVAILABLE,
    ACCESS_SCHEMA,
    AD_REVENUE_DAILY,
    AD_REVENUE_SCHEMA,
    API_VERSION,
    APP_ID,
    COHORT_DAILY,
    COHORT_SCHEMA,
    DATA_STREAMS,
    HISTORY_FROM,
    HISTORY_SCHEMA,
    HISTORY_START,
    PLAN_ACCESS,
    SKAN_SCHEMA,
    SKAN_STREAMS,
    SPEND_DAILY,
    SPEND_SCHEMA,
    Row,
    access_row,
    ad_revenue_rows,
    cohort_rows,
    earliest_date,
    history_row,
    history_url,
    page,
    probe_url,
    skan_rows,
    spend_rows,
    stream_url,
    to_batch,
)
from mia.lake.manifest import PullRecord
from mia.lake.writer import LakeWriter, PullMeta

log = logging.getLogger(__name__)

SOURCE: Final = "tenjin"
SELECTOR_TYPE: Final = "mmp_app"
PERMISSION: Final = "a Tenjin plan with Reporting Metrics API access, and a token whose role can read the app"
ENV_TOKEN: Final = "MIA_TENJIN_API_TOKEN"  # noqa: S105 - an environment variable name
ENV_APPS: Final = "MIA_TENJIN_APP_IDS"
DOCS_TOKEN: Final = "tenjin-docs-token-not-a-real-token-0000"  # noqa: S105 - a fake's own token
"""A placeholder token only a fake API accepts (the contract suite and the docs fixture)."""
DOCS_APP: Final = "5ca0d40e-a595-430d-bb99-e188ee10d291"
"""The app id of Tenjin's documentation example."""
DOCS_OTHER_APP: Final = "0b5e6c1a-2f3d-4e5f-8a9b-0c1d2e3f4a5b"
EXPIRED_TOKEN_STATUS: Final = 498

RAW_SCHEMAS: Final[Mapping[str, pa.Schema]] = {
    SPEND_DAILY: SPEND_SCHEMA,
    AD_REVENUE_DAILY: AD_REVENUE_SCHEMA,
    COHORT_DAILY: COHORT_SCHEMA,
    **dict.fromkeys(SKAN_STREAMS, SKAN_SCHEMA),
    PLAN_ACCESS: ACCESS_SCHEMA,
    HISTORY_START: HISTORY_SCHEMA,
}
"""Every declared stream's raw schema; the warehouse stands in an empty view for a stream without pulls."""


def _skan(report: str) -> Callable[[Sequence[Mapping[str, object]], str, str], list[Row]]:
    def rows(records: Sequence[Mapping[str, object]], app: str, where: str) -> list[Row]:
        return skan_rows(records, app, where, report=report)

    return rows


_ROWS: Final[Mapping[str, Callable[[Sequence[Mapping[str, object]], str, str], list[Row]]]] = {
    SPEND_DAILY: spend_rows,
    AD_REVENUE_DAILY: ad_revenue_rows,
    COHORT_DAILY: cohort_rows,
    **{stream: _skan(report) for stream, report in SKAN_STREAMS.items()},
}
_SCHEMAS: Final[Mapping[str, pa.Schema]] = {
    SPEND_DAILY: SPEND_SCHEMA,
    AD_REVENUE_DAILY: AD_REVENUE_SCHEMA,
    COHORT_DAILY: COHORT_SCHEMA,
    **dict.fromkeys(SKAN_STREAMS, SKAN_SCHEMA),
}

_EVIDENCE_API: Final = "https://api-docs.tenjin.com/reporting-metrics-api"
_EVIDENCE_METRICS: Final = "https://api-docs.tenjin.com/metric_definitions"
_SKAN_SOURCES: Final = {
    "skan_ad_network": "SKAN postbacks the ad networks reported",
    "sk_ad_network": "SKAN postbacks the ad networks reported (sk_ad_network report)",
    "skan_apple": "SKAN postbacks Apple sent to Tenjin",
}


def _skan_capabilities() -> tuple[Mapping[str, str], ...]:
    entries: list[Mapping[str, str]] = []
    for stream, report in SKAN_STREAMS.items():
        entries.append(
            {
                "question_type": "skan_attribution",
                "status": "available",
                "reason": (
                    f"Tenjin's {report} report answered for an app of this connection: "
                    f"{_SKAN_SOURCES[report]}, counted per day, channel, campaign, conversion value, "
                    "fidelity type, SKAN network, SKAN campaign and source app "
                    f"(core.ad_apple_attribution_daily, source tenjin, report {report})."
                ),
                "evidence": _EVIDENCE_METRICS,
                "platform": "ios",
                "plan": stream,
            }
        )
        entries.append(
            {
                "question_type": "skan_attribution",
                "status": "unavailable",
                "reason": (
                    f"Tenjin refused the {report} report (403) for an app of this connection: the plan "
                    "does not include it, or the token's role cannot read the app."
                ),
                "evidence": _EVIDENCE_METRICS,
                "platform": "ios",
                "plan": f"{stream}:denied",
            }
        )
    return tuple(entries)


CAPABILITIES: Final[Sequence[Mapping[str, str]]] = (
    {
        "question_type": "mmp_campaign_attribution",
        "status": "available",
        "reason": (
            "Tenjin's spend report answered for an app of this connection: spend, network-reported and "
            "Tenjin-tracked impressions, clicks and installs per UTC day, channel, campaign and country "
            "(core.mmp_aggregate_daily, report spend)."
        ),
        "evidence": _EVIDENCE_API,
        "plan": SPEND_DAILY,
    },
    {
        "question_type": "mmp_campaign_attribution",
        "status": "unavailable",
        "reason": (
            "Tenjin refused the spend report (403) for an app of this connection: the plan does not include "
            "Reporting Metrics API access, or the token's role cannot read the app."
        ),
        "evidence": _EVIDENCE_API,
        "plan": f"{SPEND_DAILY}:denied",
    },
    {
        "question_type": "campaign_cohort_ad_revenue",
        "status": "vendor_modeled",
        "reason": (
            "Tenjin's own cohort metrics (N-day retained users, sessions, IAP, ad network and total revenue, "
            "retention and ROAS per install day, campaign and country) are stored as Tenjin computed them "
            "(core.vendor_charts, provider tenjin, vendor_computed); MIA computes no cohort."
        ),
        "evidence": _EVIDENCE_METRICS,
        "plan": COHORT_DAILY,
    },
    {
        "question_type": "campaign_cohort_ad_revenue",
        "status": "unavailable",
        "reason": (
            "Tenjin refused the cohort metrics of the spend report (403) for an app of this connection."
        ),
        "evidence": _EVIDENCE_METRICS,
        "plan": f"{COHORT_DAILY}:denied",
    },
    *_skan_capabilities(),
    {
        "question_type": "user_level_attribution",
        "status": "unavailable",
        "reason": (
            "Tenjin's Reporting Metrics API serves aggregates only; user-level data needs the paid "
            "DataVault, a deferred connector."
        ),
        "evidence": _EVIDENCE_API,
    },
    {
        "question_type": "aak_attribution",
        "status": "unavailable",
        "reason": "Tenjin documents no AdAttributionKit fields in the Reporting Metrics API (ADR-0030).",
        "evidence": _EVIDENCE_API,
        "platform": "ios",
    },
)
"""The capability entries of C-16; ``plan`` entries apply when ``plan_access`` detected that plan label."""


def _split_apps(text: str) -> tuple[str, ...]:
    apps = tuple(dict.fromkeys(a for a in re.split(r"[\s,]+", text.strip().lower()) if a))
    bad = [a for a in apps if not APP_ID.fullmatch(a)]
    if bad:
        raise AuthError(f"not a Tenjin app id: {', '.join(bad)} (a UUID, e.g. {DOCS_APP})")
    return apps


class TenjinConnector:
    """The C-16 connector: Tenjin's Reporting Metrics API for the apps of one connection."""

    id: str = SOURCE
    API_VERSION: str = API_VERSION
    RAW_SCHEMAS: Mapping[str, pa.Schema] = RAW_SCHEMAS
    CAPABILITIES: Sequence[Mapping[str, str]] = CAPABILITIES
    secret_fields: frozenset[str] = frozenset({"api_token"})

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
        self.max_window_days: int = self.spec.stream(SPEND_DAILY).max_window_days
        self._credential = dict(credential) if credential is not None else None
        self._transport = transport
        self._now = now or (lambda: datetime.now(UTC))
        self.denied: set[tuple[str, str]] = set()
        """``(app id, stream)`` pairs Tenjin refused with 403 in this instance: not asked again."""

    @staticmethod
    def contract_api(host: str, status: int = 200, next_host: str | None = None) -> object:
        """The fake Reporting Metrics API ``connector:contract`` drives this connector with."""
        from mia.connectors.tenjin.fake import FakeTenjinApi

        return FakeTenjinApi(status=status, next_host=next_host, account=None, page_size=3)

    # --- credential ------------------------------------------------------------------------------------

    def _chosen(self, credential: Mapping[str, str] | None) -> Mapping[str, str]:
        if credential is not None:
            return credential
        if self._credential is not None:
            return self._credential
        token = os.environ.get(ENV_TOKEN, "").strip()
        if token:  # ``mia dev record tenjin`` without a connection
            return {"api_token": token, "app_ids": os.environ.get(ENV_APPS, "").strip()}
        return {"api_token": DOCS_TOKEN, "app_ids": DOCS_APP}

    def api_token(self, credential: Mapping[str, str] | None = None) -> str:
        token = str(self._chosen(credential).get("api_token") or "").strip()
        if not token:
            raise AuthError("the credential needs the Tenjin access token")
        return token

    def app_ids(self, credential: Mapping[str, str] | None = None) -> tuple[str, ...]:
        apps = _split_apps(str(self._chosen(credential).get("app_ids") or ""))
        if not apps:
            raise AuthError("the credential names no Tenjin app id")
        return apps

    def client(self) -> HttpClient:
        """The connection's client: paced by the declared rate limit on the network (T-03)."""
        if self._transport is None:
            return make_client(self.egress_domains, rate_limit=self.rate_limit)
        return make_client(self.egress_domains, self._transport)

    @staticmethod
    @asynccontextmanager
    async def _errors() -> AsyncIterator[None]:
        """403 names what the call needs; 498 (an expired or badly signed token) is an ``AuthError``."""
        try:
            yield
        except PermissionMissing as exc:
            raise PermissionMissing(f"{exc} (needs {PERMISSION})", permission=PERMISSION) from None
        except RequestRejected as exc:
            if exc.status == EXPIRED_TOKEN_STATUS:
                raise AuthError(f"{exc}: the Tenjin access token expired or is invalid") from None
            raise

    # --- reports ---------------------------------------------------------------------------------------

    async def _get(self, client: HttpClient, url: str, credential: Mapping[str, str] | None = None) -> object:
        headers = {"Authorization": f"Bearer {self.api_token(credential)}"}
        async with self._errors():
            response = await client.request("GET", url, headers=headers)
        return response.body

    async def _records(
        self, client: HttpClient, url: str, where: str, credential: Mapping[str, str] | None = None
    ) -> list[dict[str, object]]:
        """Every page of one request, following ``links.next`` to the last page."""
        records: list[dict[str, object]] = []
        next_url: str | None = url
        while next_url is not None:
            found, next_url = page(await self._get(client, next_url, credential), where)
            records.extend(found)
        return records

    async def report(self, client: HttpClient, stream: str, app: str, first: date, last: date) -> list[Row]:
        """The raw rows of ``stream`` for ``app`` and the UTC days ``[first, last]`` (all pages)."""
        where = f"Tenjin {stream} {app} {first}:{last}"
        records = await self._records(client, stream_url(stream, app, first, last), where)
        return _ROWS[stream](records, app, where)

    async def probe(
        self, client: HttpClient, stream: str, app: str, credential: Mapping[str, str] | None
    ) -> int:
        """``app``'s test call of ``stream`` (yesterday, one day): 200, or 403 when Tenjin refuses it."""
        yesterday = self._now().date() - timedelta(days=1)
        try:
            await self._get(client, probe_url(stream, app, yesterday), credential)
        except PermissionMissing:
            return 403
        return 200

    async def detect_access(
        self, client: HttpClient, credential: Mapping[str, str] | None = None
    ) -> dict[str, list[Row]]:
        """App → its ``plan_access`` rows, one per data stream (ADR-0030); refused pairs join ``denied``."""
        out: dict[str, list[Row]] = {}
        for app in self.app_ids(credential):
            rows: list[Row] = []
            for stream in DATA_STREAMS:
                status = await self.probe(client, stream, app, credential)
                detail = None if status == 200 else f"HTTP 403: Tenjin refused {stream} ({PERMISSION})"
                rows.append(access_row(app, stream, status, self._now(), detail))
                if status == 200:
                    self.denied.discard((app, stream))
                else:
                    self.denied.add((app, stream))
            out[app] = rows
        return out

    async def history_start(self, client: HttpClient, app: str) -> Row:
        """The earliest day with tracked installs Tenjin answers for ``app`` (no history depth is published):
        the earliest non-blank month since 2014, then the earliest non-blank day of that month."""
        asked = (HISTORY_FROM, self._now().date() - timedelta(days=1))
        where = f"Tenjin history of {app}"
        months = await self._records(client, history_url(app, *asked, "monthly"), where)
        month = earliest_date([r for r in months if str(r.get("app_id", "")).lower() == app], where)
        earliest = None
        if month is not None:
            month_end = (month.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
            last = min(month_end, asked[1])
            days = await self._records(client, history_url(app, max(month, asked[0]), last, "daily"), where)
            earliest = earliest_date([r for r in days if str(r.get("app_id", "")).lower() == app], where)
            earliest = earliest or month
        return history_row(app, asked, earliest, self._now())

    # --- lake ------------------------------------------------------------------------------------------

    def _meta(self, stream: str, app: str, first: date | None = None, last: date | None = None) -> PullMeta:
        return PullMeta(
            source=SOURCE,
            stream=stream,
            account_id=app,
            window_start=first,
            window_end=last,
            api_version=API_VERSION,
        )

    def _write_access(self, writer: LakeWriter, app: str, rows: Sequence[Row]) -> PullRecord:
        return writer.write_pull(self._meta(PLAN_ACCESS, app), ACCESS_SCHEMA, [to_batch(rows, ACCESS_SCHEMA)])

    async def pull_access_to_lake(self, client: HttpClient, writer: LakeWriter) -> list[PullRecord]:
        """One ``plan_access`` pull per app: the answers of its test calls."""
        found = await self.detect_access(client)
        return [self._write_access(writer, app, rows) for app, rows in found.items()]

    async def pull_history_to_lake(self, client: HttpClient, writer: LakeWriter) -> list[PullRecord]:
        """One ``history_start`` pull per app whose spend report answers."""
        records = []
        for app in self.app_ids():
            if (app, SPEND_DAILY) in self.denied:
                continue
            row = await self.history_start(client, app)
            batch = to_batch([row], HISTORY_SCHEMA)
            records.append(writer.write_pull(self._meta(HISTORY_START, app), HISTORY_SCHEMA, [batch]))
        return records

    def lake_accounts(self, scope: PullScope | None = None) -> tuple[str, ...]:
        """The lake accounts this connection's pulls write: its credential's Tenjin apps."""
        return self.app_ids()

    async def pull_stream_to_lake(
        self,
        client: HttpClient,
        writer: LakeWriter,
        stream: str,
        start: date,
        end: date,
        history_floor: Mapping[str, date] | None = None,
    ) -> list[PullRecord]:
        """The pulls of one stream for every app of the connection. A data stream writes one pull per app
        and window of at most 31 days, each only after every page was read (V-02), never before the app's
        measured ``history_floor``; a pair Tenjin refuses (403) is recorded in ``plan_access`` and skipped.
        Only the writer process calls this (T-01)."""
        if stream == PLAN_ACCESS:
            return await self.pull_access_to_lake(client, writer)
        if stream == HISTORY_START:
            return await self.pull_history_to_lake(client, writer)
        if stream not in _SCHEMAS:
            raise KeyError(f"{SOURCE} has no stream {stream!r}")
        schema = _SCHEMAS[stream]
        window_days = self.spec.stream(stream).max_window_days
        records: list[PullRecord] = []
        for app in self.app_ids():
            if (app, stream) in self.denied:
                continue
            first_day = max(start, (history_floor or {}).get(app, start))
            if first_day > end:
                continue
            for first, last in split_window(first_day, end, window_days):
                try:
                    rows = await self.report(client, stream, app, first, last)
                except PermissionMissing as exc:
                    records.append(self._refused(writer, stream, app, exc))
                    break
                batches = [to_batch(rows, schema)] if rows else []
                records.append(writer.write_pull(self._meta(stream, app, first, last), schema, batches))
        return records

    def _refused(self, writer: LakeWriter, stream: str, app: str, exc: PermissionMissing) -> PullRecord:
        """A data pull Tenjin refused: the pair is skipped and the refusal recorded."""
        self.denied.add((app, stream))
        log.warning("tenjin %s refused %s: skipped until a test call answers (%s)", app, stream, exc)
        detail = f"HTTP 403: Tenjin refused {stream} ({PERMISSION})"
        return self._write_access(writer, app, [access_row(app, stream, 403, self._now(), detail)])

    async def pull(self, client: HttpClient, start: date, end: date) -> list[tuple[str, str]]:
        """``(day, app/channel/campaign/country)`` of every spend report row of the window
        (``connector:contract``, ``mia dev record``)."""
        out: list[tuple[str, str]] = []
        for app in self.app_ids():
            for first, last in split_window(start, end, self.max_window_days):
                for r in await self.report(client, SPEND_DAILY, app, first, last):
                    key = "/".join(
                        str(r[k] if r[k] is not None else "-")
                        for k in ("ad_network_id", "campaign_id", "country")
                    )
                    out.append((r["source_date"].isoformat(), f"{app}/{key}"))
        return out

    # --- source card -----------------------------------------------------------------------------------

    async def discover(self, credential: Mapping[str, str]) -> Sequence[DiscoveredPart]:
        """Each app id of the credential as an ``mmp_app`` binding part."""
        return [
            DiscoveredPart(selector_type=SELECTOR_TYPE, selector_value=app, label=f"Tenjin app {app}")
            for app in self.app_ids(credential)
        ]

    async def test_connection(self, credential: Mapping[str, str]) -> ConnectionCheck:
        """The plan test of every app and data stream. Fails when Tenjin refuses every stream of every app."""
        found = await self.detect_access(self.client(), credential)
        notes = [f"Tenjin token works for {len(found)} app(s)."]
        readable_any = False
        for app, rows in found.items():
            readable = [r["checked_stream"] for r in rows if r["access"] == ACCESS_AVAILABLE]
            refused = [r["checked_stream"] for r in rows if r["access"] != ACCESS_AVAILABLE]
            readable_any = readable_any or bool(readable)
            if readable:
                notes.append(f"{app}: readable {', '.join(readable)}.")
            if refused:
                notes.append(
                    f"{app}: refused {', '.join(refused)} (not in the plan or not allowed); "
                    "tested again every day."
                )
        if not readable_any:
            refused_all = "Tenjin refused the Reporting Metrics API for every app"
            raise PermissionMissing(refused_all, permission=PERMISSION)
        return ConnectionCheck(message=" ".join(notes))
