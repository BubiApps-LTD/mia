# SPDX-License-Identifier: AGPL-3.0-only

"""SP-06 and SP-16 spikes: App Store Connect Analytics Reports depth, Finance parameters, product pages.

Questions (spikes SP-06 and SP-16, docs/connectors/app-store-connect.md):

- **SP-06:** how far back do Analytics Reports go, how often do instances arrive, when does Apple stop a
  request for inactivity, and which parameters does the Finance report take?
- **SP-16:** are custom product pages and Product Page Optimization (PPO) results available in the API or in
  the Analytics Reports? (Google Play store listing experiments and Apple Ads product page references are
  answered from the docs and the Play bucket listing; see the connector docs.)

The documented answers are the constants below (Apple's Analytics Reports and App Store Connect API pages,
read 2026-11-04). ``python -m spikes.sp06 probe`` checks them on the real team with **GET requests only**
(owner accounts are read-only, TODO P4): every request passes the P4.19 read-only guard, so the probe can
never create an Analytics Reports request. It lists the apps, each app's existing report requests, their
reports and instances per granularity (processing date range, count and largest gap), the host of the
newest instance's segment URLs, the custom product pages and the PPO experiments, and prints only counts,
dates, states and host names (never an app id, a name or a URL). The key comes from ``MIA_ASC_ISSUER_ID``,
``MIA_ASC_KEY_ID`` and ``MIA_ASC_PRIVATE_KEY_FILE``. A question that needs a write (a report request) or a
missing credential (the vendor number) is reported in ``not_run`` with the reason.
``tests/spikes/test_sp06_asc.py`` keeps the probe and the declared capabilities honest.
"""

import argparse
import asyncio
import json
import sys
from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import date
from itertools import pairwise
from typing import Any, Final
from urllib.parse import quote, urljoin, urlsplit

from mia.connectors.app_store_connect.connector import (
    BASE_URL,
    ENV_ISSUER,
    ENV_KEY_FILE,
    ENV_KEY_ID,
    ENV_VENDOR,
    ORIGIN,
    AppStoreConnectConnector,
)
from mia.connectors.app_store_connect.token import TokenSource
from mia.connectors.base import ConnectorError, HttpClient, Transport, make_client
from mia.connectors.base.http import HttpxTransport
from mia.connectors.base.readonly import ReadOnlyTransport

# --- documented answers (Apple docs, read 2026-11-04) ------------------------------------------------------

HISTORY_START: Final = date(2024, 1, 1)
"""Analytics Reports "History: On request, data is available beginning from January 1, 2024" (App Downloads,
App Store Discovery and Engagement). A ONE_TIME_SNAPSHOT "goes back as far as is available"."""
GRANULARITIES: Final = ("DAILY", "WEEKLY", "MONTHLY")
"""Daily every day; weekly on Fridays for the previous Monday-Sunday; monthly on the 5th of the next month."""
COMPLETENESS_DAYS: Final = {"App Downloads": 2, "App Store Discovery and Engagement": 3}
"""A day's rows are final this many days after the Date; earlier instances carry partial rows."""
INACTIVITY_RULE: Final = (
    "If you don't retrieve data for a long time, a report request changes to stoppedDueToInactivity; a new "
    "request is needed to resume. Apple publishes no number of days."
)
FIRST_REPORT_DELAY_DAYS: Final = (1, 2)
"""The first request generates in 1-2 days; ONGOING instances then arrive daily."""
FINANCE_PARAMETERS: Final = {
    "filter[vendorNumber]": "required: the vendor number of Payments and Financial Reports",
    "filter[reportType]": "FINANCIAL (MIA) or FINANCE_DETAIL",
    "filter[regionCode]": "a region code of Apple's financial report regions; ZZ = consolidated (MIA)",
    "filter[reportDate]": "the Apple fiscal month, YYYY-MM",
}
"""``GET /v1/financeReports``; needs the Finance (or Admin) role."""
DETAILED_ONLY_FIELDS: Final = {
    "App Downloads": ("Source Info", "Campaign", "Page Title"),
    "App Store Discovery and Engagement": ("Page Title", "Source Info", "Campaign"),
}
"""Fields only the Detailed variant carries. ``Page Title`` names the custom product page (or in-app event
page) a line came from; MIA pulls the Standard variants, so it has no product page breakdown."""
STANDARD_REPORTS: Final = ("App Store Discovery and Engagement Standard", "App Downloads Standard")
"""The two reports MIA pulls (P4.06)."""
PROBED_REPORTS: Final = (
    *STANDARD_REPORTS,
    "App Store Discovery and Engagement Detailed",
    "App Downloads Detailed",
)

NO_REQUEST: Final = (
    "the team has no Analytics Reports request; creating one (POST /v1/analyticsReportRequests) is a write "
    "on the owner's account and needs the owner's permission"
)
NO_VENDOR: Final = f"{ENV_VENDOR} is not set (the vendor number is part of M22)"

# --- read-only probe ---------------------------------------------------------------------------------------


def _quota(headers: Mapping[str, str]) -> int | None:
    """The hourly limit from ``X-Rate-Limit: user-hour-lim:3600;user-hour-rem:3598;``."""
    for name, value in headers.items():
        if name.lower() == "x-rate-limit":
            for part in value.split(";"):
                key, _, number = part.partition(":")
                if key.strip() == "user-hour-lim" and number.strip().isdigit():
                    return int(number)
    return None


def _gap_days(days: Sequence[date]) -> int | None:
    ordered = sorted(set(days))
    return max(((b - a).days for a, b in pairwise(ordered)), default=None)


class _Reader:
    """GET-only JSON:API reader that keeps the hourly quota it saw."""

    def __init__(self, client: HttpClient, tokens: TokenSource) -> None:
        self.client = client
        self.tokens = tokens
        self.quota: int | None = None

    async def pages(self, path: str, params: Mapping[str, str]) -> list[Mapping[str, Any]]:
        url: str | None = f"{BASE_URL}{path}"
        query: Mapping[str, str] | None = params
        items: list[Mapping[str, Any]] = []
        while url is not None:
            headers = {"Authorization": self.tokens.bearer(), "Accept": "application/json"}
            response = await self.client.request("GET", url, params=query, headers=headers)
            self.quota = _quota(response.headers) or self.quota
            raw = response.body
            body: Mapping[str, Any] = raw if isinstance(raw, Mapping) else json.loads(raw or b"{}")
            data = body.get("data")
            items += [i for i in data if isinstance(i, Mapping)] if isinstance(data, list) else []
            links = body.get("links")
            following = links.get("next") if isinstance(links, Mapping) else None
            url = urljoin(ORIGIN, following) if isinstance(following, str) and following else None
            query = None
        return items


def _attrs(item: Mapping[str, Any]) -> Mapping[str, Any]:
    attrs = item.get("attributes")
    return attrs if isinstance(attrs, Mapping) else {}


async def probe(transport: Transport | None, tokens: TokenSource, *, vendor: str = "") -> dict[str, Any]:
    """Aggregate answers for SP-06 and SP-16 from the team's existing state; GET requests only."""
    connector = AppStoreConnectConnector()
    guarded = ReadOnlyTransport(transport or HttpxTransport(), connector.id)
    client = make_client(
        connector.egress_domains, guarded, rate_limit=connector.rate_limit if transport is None else None
    )
    read = _Reader(client, tokens)
    apps = await read.pages("/apps", {"limit": "200", "fields[apps]": "name"})

    requests: Counter[str] = Counter()
    apps_with_requests = 0
    instances: dict[str, dict[str, list[date]]] = {}
    segment_hosts: set[str] = set()
    pages_total = pages_visible = 0
    experiments: Counter[str] = Counter()
    optional_errors: Counter[str] = Counter()
    for app in apps:
        app_path = f"/apps/{quote(str(app.get('id')), safe='')}"
        found = await read.pages(
            f"{app_path}/analyticsReportRequests",
            {"limit": "200", "fields[analyticsReportRequests]": "accessType,stoppedDueToInactivity"},
        )
        apps_with_requests += bool(found)
        for request in found:
            a = _attrs(request)
            requests[f"{a.get('accessType')}{' stopped' if a.get('stoppedDueToInactivity') else ''}"] += 1
            reports = await read.pages(
                f"/analyticsReportRequests/{quote(str(request.get('id')), safe='')}/reports", {"limit": "200"}
            )
            for report in reports:
                name = str(_attrs(report).get("name"))
                if name not in PROBED_REPORTS:
                    continue
                for granularity in GRANULARITIES:
                    listed = await read.pages(
                        f"/analyticsReports/{quote(str(report.get('id')), safe='')}/instances",
                        {"filter[granularity]": granularity, "limit": "200"},
                    )
                    days = instances.setdefault(name, {}).setdefault(granularity, [])
                    dated = [(date.fromisoformat(str(_attrs(i).get("processingDate"))), i) for i in listed]
                    days += [d for d, _ in dated]
                    if granularity == "DAILY" and dated:
                        newest = max(dated, key=lambda pair: pair[0])[1]
                        segments = await read.pages(
                            f"/analyticsReportInstances/{quote(str(newest.get('id')), safe='')}/segments",
                            {"limit": "200"},
                        )
                        segment_hosts |= {
                            urlsplit(str(_attrs(s).get("url"))).hostname or "" for s in segments
                        } - {""}
        try:
            pages = await read.pages(f"{app_path}/appCustomProductPages", {"limit": "200"})
            pages_total += len(pages)
            pages_visible += sum(bool(_attrs(p).get("visible")) for p in pages)
        except ConnectorError as exc:
            optional_errors[f"appCustomProductPages {type(exc).__name__}"] += 1
        try:
            for experiment in await read.pages(f"{app_path}/appStoreVersionExperimentsV2", {"limit": "200"}):
                experiments[str(_attrs(experiment).get("state"))] += 1
        except ConnectorError as exc:
            optional_errors[f"appStoreVersionExperimentsV2 {type(exc).__name__}"] += 1

    depth = {
        name: {
            g: {
                "instances": len(days),
                "first_processing_date": min(days).isoformat(),
                "last_processing_date": max(days).isoformat(),
                "largest_gap_days": _gap_days(days),
            }
            for g, days in by_granularity.items()
            if days
        }
        for name, by_granularity in sorted(instances.items())
    }
    not_run: dict[str, str] = {}
    if not apps_with_requests:
        for question in ("history_depth", "instance_frequency", "inactivity_stop", "segment_host"):
            not_run[question] = NO_REQUEST
    if not vendor:
        not_run["finance_parameters"] = NO_VENDOR
    return {
        "apps": len(apps),
        "apps_with_requests": apps_with_requests,
        "requests": dict(sorted(requests.items())),
        "instances": depth,
        "segment_hosts": sorted(segment_hosts),
        "custom_product_pages": {"total": pages_total, "visible": pages_visible},
        "ppo_experiments_by_state": dict(sorted(experiments.items())),
        "optional_errors": dict(sorted(optional_errors.items())),
        "hourly_quota": read.quota,
        "refused_by_guard": list(guarded.refused),
        "not_run": not_run,
    }


def main(argv: Sequence[str] | None = None) -> int:
    import os
    from pathlib import Path

    parser = argparse.ArgumentParser(prog="python -m spikes.sp06")
    parser.add_subparsers(dest="command", required=True).add_parser("probe", help="read-only probe")
    parser.parse_args(argv)
    key_file = os.environ.get(ENV_KEY_FILE, "").strip()
    if not key_file:
        print(f"{ENV_KEY_FILE} is not set", file=sys.stderr)
        return 2
    tokens = TokenSource.from_credential(
        {
            "issuer_id": os.environ.get(ENV_ISSUER, ""),
            "key_id": os.environ.get(ENV_KEY_ID, ""),
            "private_key": Path(key_file).read_text(encoding="utf-8"),
        }
    )
    result = asyncio.run(probe(None, tokens, vendor=os.environ.get(ENV_VENDOR, "").strip()))
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
