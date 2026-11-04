# SPDX-License-Identifier: AGPL-3.0-only

"""SP-04 spike: does the GA4 default report set with its correction window fit the property quota?

Question (spikes SP-04, docs/connectors/ga4.md): do 20 apps x the default report set x a 14-day correction
fit into the daily quota? Success: under 40 % of the daily quota per property. Fallback: shrink the report
set, or cut the correction to 7 days.

Arithmetic first (``pull_plan``, ``project``): the requests of one scheduled pull come from the connector's
own ``connector.yaml`` (each default report's restatement window, split into ``max_window_days`` chunks
exactly as the scheduler does), and the pulls per day from its schedule (every 12 hours = 2). GA4 counts its
quota per property, and MIA's report set runs per property (no app dimension), so the per-property share is
what one property's report set costs; an app is a data stream of a property, so 20 apps on 20 properties
cost 20 independent shares and 20 apps on one property cost one report set over more data.

The trial (``probe``, ``python -m spikes.sp04 probe``) runs one scheduled pull's requests on the real
property through the connector's own ``run_report`` (paging, quota guard) behind the P4.19 read-only guard
(runReport is a read POST; nothing else can leave), once with the 14-day and once with the 7-day correction,
and sums the tokens GA4 reports as consumed (``returnPropertyQuota``). It prints only counts and token sums,
never the property id, a dimension value or a metric value. The key and the property come from
``MIA_GA4_SERVICE_ACCOUNT_FILE`` and ``MIA_GA4_PROPERTY``. ``tests/spikes/test_sp04_ga4.py`` keeps the plan
and the projection honest.
"""

import argparse
import asyncio
import json
import math
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any, Final

from mia.connectors.base import Request, Transport, make_client
from mia.connectors.base.http import HttpxTransport, ResponseLike
from mia.connectors.base.readonly import ReadOnlyTransport
from mia.connectors.base.windows import pull_window, split_window
from mia.connectors.ga4.connector import Ga4Connector
from mia.connectors.ga4.reports import COHORT_DAYS, DEFAULT_REPORTS, QuotaReserve, ReportDef

# --- documented limits (GA4 Data API quotas, standard property, read 2026-11-04) ---------------------------

TOKENS_PER_DAY: Final = 200_000
TOKENS_PER_HOUR: Final = 40_000
TOKENS_PER_PROJECT_PER_HOUR: Final = 14_000
"""Per Google Cloud project and property: every property MIA reads with one key shares nothing."""
TARGET_SHARE: Final = 0.40
"""SP-04's success line: under 40 % of the daily quota per property."""
APPS: Final = 20
CORRECTIONS: Final = (14, 7)
"""The blueprint's 14-day correction and the fallback's 7 days."""
TOOL_DAILY_TOKENS: Final = 10_000
"""``source_query_ga4``'s own daily share per property (P5.02, provisional until this spike)."""

QUOTA_FIELDS: Final = ("tokensPerDay", "tokensPerHour", "tokensPerProjectPerHour")

MEASURED: Final = {14: 96, 7: 35}
"""Daily tokens one steady-state pull consumed on the PX v4 property (``probe``, 2026-11-04), by correction
days: 14 days = 11 requests, 10,050 rows (cohort report 88 tokens, the four day reports 8); 7 days =
10 requests, 6,099 rows. No answer was thresholded or sampled. These are the first, uncached runs: the same
probe repeated minutes later consumed 14 and 12 tokens (GA4 charges less for a repeated identical query), so
the uncached figure is the one projected."""


@dataclass(frozen=True, slots=True)
class PlannedRequest:
    report: ReportDef
    start: date
    end: date


def restatement_for(report: ReportDef, correction_days: int) -> int:
    """A report's re-read depth at ``correction_days``: the cohort report adds its 30 cohort days."""
    return correction_days + (COHORT_DAYS if report.cohort else 0)


def pull_plan(connector: Ga4Connector, today: date, correction_days: int = 14) -> list[PlannedRequest]:
    """The request series of one scheduled pull after a successful one (the steady state), per report.

    The window is the scheduler's ``pull_window`` from the stream's declared restatement (or the correction
    under test), split into ``max_window_days`` chunks; each chunk is one ``runReport`` series (one request
    unless it has more than 250,000 rows).
    """
    out: list[PlannedRequest] = []
    for report in DEFAULT_REPORTS:
        stream = connector.spec.stream(report.stream)
        lag = stream.schedule.publication_lag_days
        window = pull_window(
            today - timedelta(days=lag),
            restatement_days=restatement_for(report, correction_days),
            backfill_depth_days=stream.backfill_depth_days,
            today=today,
            publication_lag_days=lag,
        )
        if window is None:
            continue
        out += [PlannedRequest(report, a, b) for a, b in split_window(*window, stream.max_window_days)]
    return out


def pulls_per_day(connector: Ga4Connector) -> int:
    """Scheduled pulls a day: the most frequent default report's schedule (``every: 12h`` = 2)."""
    every = min(connector.spec.stream(r.stream).schedule.every for r in DEFAULT_REPORTS)
    return max(1, math.ceil(timedelta(days=1) / every))


def project(tokens_per_pull: int, pulls: int, *, apps: int = APPS) -> dict[str, Any]:
    """The daily share of the scheduled pulls, per property, against SP-04's line.

    ``one_app_per_property``: the share each property pays (20 apps on 20 properties pay it 20 times, each
    from its own quota). ``all_apps_in_one_property``: a conservative bound that scales the measured cost
    linearly with the number of apps, as if each app added the measured property's volume to one property.
    The hourly check compares one pull with the hourly per-project budget left after the reserve.
    """
    daily = tokens_per_pull * pulls
    reserve = QuotaReserve()
    hourly_left = min(
        TOKENS_PER_HOUR - reserve.tokens_per_hour,
        TOKENS_PER_PROJECT_PER_HOUR - reserve.tokens_per_project_per_hour,
    )
    return {
        "tokens_per_pull": tokens_per_pull,
        "pulls_per_day": pulls,
        "tokens_per_day": daily,
        "one_app_per_property": {
            "share_of_daily_quota": round(daily / TOKENS_PER_DAY, 4),
            "fits": daily < TARGET_SHARE * TOKENS_PER_DAY,
        },
        "all_apps_in_one_property": {
            "apps": apps,
            "share_of_daily_quota": round(daily * apps / TOKENS_PER_DAY, 4),
            "fits": daily * apps < TARGET_SHARE * TOKENS_PER_DAY,
        },
        "pull_fits_one_hour": tokens_per_pull <= hourly_left,
        "left_for_tool_and_user": TOKENS_PER_DAY - daily - TOOL_DAILY_TOKENS,
    }


# --- trial on the real property ----------------------------------------------------------------------------


@dataclass
class QuotaMeter:
    """A transport wrapper that sums what every runReport answer reports as consumed (counts only)."""

    inner: Transport
    requests: int = 0
    rows: int = 0
    consumed: dict[str, int] = field(default_factory=lambda: dict.fromkeys(QUOTA_FIELDS, 0))
    thresholded: int = 0
    sampled: int = 0
    remaining_daily: int | None = None

    async def __call__(self, request: Request) -> ResponseLike:
        response = await self.inner(request)
        if not request.url.split("?", 1)[0].endswith(":runReport") or response.status != 200:
            return response
        body = response.body
        try:
            answer = body if isinstance(body, Mapping) else json.loads(body or b"{}")
        except ValueError:
            return response
        if not isinstance(answer, Mapping):
            return response
        self.requests += 1
        rows = answer.get("rows")
        self.rows += len(rows) if isinstance(rows, list) else 0
        meta = answer.get("metadata")
        if isinstance(meta, Mapping):
            self.thresholded += meta.get("subjectToThresholding") is True
            self.sampled += bool(meta.get("samplingMetadatas"))
        quota = answer.get("propertyQuota")
        if isinstance(quota, Mapping):
            for key in QUOTA_FIELDS:
                status = quota.get(key)
                if isinstance(status, Mapping):
                    self.consumed[key] += int(status.get("consumed") or 0)
                    if key == "tokensPerDay" and status.get("remaining") is not None:
                        self.remaining_daily = int(status["remaining"])
        return response

    def take(self) -> dict[str, Any]:
        out = {
            "requests": self.requests,
            "rows": self.rows,
            "consumed": dict(self.consumed),
            "thresholded_answers": self.thresholded,
            "sampled_answers": self.sampled,
        }
        self.requests = self.rows = self.thresholded = self.sampled = 0
        self.consumed = dict.fromkeys(QUOTA_FIELDS, 0)
        return out


async def probe(
    transport: Transport | None,
    *,
    credential: Mapping[str, str] | None = None,
    property_id: str | None = None,
    today: date | None = None,
) -> dict[str, Any]:
    """One steady-state scheduled pull per correction, measured on the property; read calls only."""
    guarded = ReadOnlyTransport(transport or HttpxTransport(), "ga4")
    meter = QuotaMeter(guarded)
    connector = Ga4Connector(credential, transport=meter, property_id=property_id)
    client = make_client(
        connector.egress_domains, meter, rate_limit=connector.rate_limit if transport is None else None
    )
    tokens = connector._tokens_for(None)
    day = today or datetime.now(UTC).date()
    pulls = pulls_per_day(connector)
    corrections: dict[str, Any] = {}
    for correction in CORRECTIONS:
        by_report: dict[str, Any] = {}
        for planned in pull_plan(connector, day, correction):
            await connector.run_report(
                client, tokens, connector.property_id, planned.report, planned.start, planned.end
            )
            seen = meter.take()
            entry = by_report.setdefault(
                planned.report.report_def_id,
                {
                    "windows": 0,
                    "requests": 0,
                    "rows": 0,
                    "tokens": 0,
                    "thresholded_answers": 0,
                    "sampled_answers": 0,
                },
            )
            entry["windows"] += 1
            entry["requests"] += seen["requests"]
            entry["rows"] += seen["rows"]
            entry["tokens"] += seen["consumed"]["tokensPerDay"]
            entry["thresholded_answers"] += seen["thresholded_answers"]
            entry["sampled_answers"] += seen["sampled_answers"]
        per_pull = sum(r["tokens"] for r in by_report.values())
        corrections[f"{correction}_days"] = {"reports": by_report, **project(per_pull, pulls)}
    return {
        "today": day.isoformat(),
        "corrections": corrections,
        "remaining_daily_after_probe": meter.remaining_daily,
        "refused_by_guard": list(guarded.refused),
    }


def main(argv: Sequence[str] | None = None) -> int:
    import os

    from mia.connectors.ga4.connector import ENV_KEY_FILE, ENV_PROPERTY

    parser = argparse.ArgumentParser(prog="python -m spikes.sp04")
    parser.add_subparsers(dest="command", required=True).add_parser("probe", help="read-only trial")
    parser.parse_args(argv)
    for name in (ENV_KEY_FILE, ENV_PROPERTY):
        if not os.environ.get(name, "").strip():
            print(f"{name} is not set", file=sys.stderr)
            return 2
    print(json.dumps(asyncio.run(probe(None)), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
