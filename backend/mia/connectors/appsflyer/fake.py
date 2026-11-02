# SPDX-License-Identifier: AGPL-3.0-only

"""A fake AppsFlyer Pull API for tests: aggregate and raw data reports as CSV.

It is a transport for the base client (``make_client(..., transport=FakeAppsFlyerApi(...))``), never a
server, and reaches no network. It answers the way the documented API does:

- ``GET https://hq1.appsflyer.com/api/agg-data/export/app/{app}/{report}/v5?from&to``: the report's CSV
  lines of the UTC days ``[from, to]`` (``Date``, ``Country``, ``Agency/PMD (af_prt)``, ``Media Source
  (pid)``, ``Campaign (c)``, counts, revenue, cost, AppsFlyer's ratios and one event's columns).
- ``GET https://hq1.appsflyer.com/api/raw-data/export/app/{app}/{report}/v5?from&to&timezone=UTC
  &maximum_rows&additional_fields``: the raw lines whose ``Event Time`` lies in ``[from, to]`` (a day
  bound covers the whole day, an ``hh:mm`` bound the whole minute), at most ``maximum_rows`` of them.
- ``GET https://hq1.appsflyer.com/api/skadnetworks/v3/data/app/{app}?start_date&end_date&date_type
  &view_type&modeled_conversion_values``: the SKAN aggregated performance report lines of the install days
  ``[start_date, end_date]`` (``SKAN_HEADER``: the reference page names no columns, so these follow the SKAN
  field names of AppsFlyer's Data Locker until P6.10 records a real answer).
- ``GET https://hq1.appsflyer.com/api/skan-pull-cs-api/v1/conversion-studio-schema/app/{app}``: the app's
  current CV schema as CSV (``CV_SCHEMA_HEADER``: no columns are documented); 404 for an app without one.
- ``Authorization: Bearer <token>``: a wrong token is HTTP 401; an app the account does not have is 404; a
  report the account's package does not include (``denied``) is 403.

``docs_sample()`` is the committed fixture's account (``fixture_origin: docs``): an iOS and an Android app,
the iOS app with every report, the Android app on a package without raw data. Without an account the API
serves two aggregate lines a day for any app and window (``connector:contract``). ``redirect_host``
answers an aggregate request with a redirect to that host (the contract's egress probe); ``status``
forces an HTTP error.
"""

import csv
import io
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Final
from urllib.parse import parse_qs, unquote, urlsplit

from mia.connectors.appsflyer.connector import DOCS_ANDROID_APP, DOCS_APP, DOCS_TOKEN
from mia.connectors.appsflyer.reports import HOST
from mia.connectors.base.http import Request, Response

CSV: Final = {"Content-Type": "text/csv; charset=utf-8"}
TEXT: Final = {"Content-Type": "text/plain; charset=utf-8"}
AGG_HEADER: Final = (
    "Date",
    "Country",
    "Agency/PMD (af_prt)",
    "Media Source (pid)",
    "Campaign (c)",
    "Impressions",
    "Clicks",
    "CTR",
    "Installs",
    "Conversion Rate",
    "Sessions",
    "Loyal Users",
    "Loyal Users/Installs",
    "Total Revenue",
    "Total Cost",
    "ROI",
    "ARPU",
    "Average eCPI",
    "af_purchase (Unique users)",
    "af_purchase (Event counter)",
    "af_purchase (Sales in USD)",
)
RAW_HEADER: Final = (
    "Attributed Touch Type",
    "Attributed Touch Time",
    "Install Time",
    "Event Time",
    "Event Name",
    "Event Value",
    "Event Revenue",
    "Event Revenue Currency",
    "Event Revenue USD",
    "Partner",
    "Media Source",
    "Channel",
    "Campaign",
    "Campaign ID",
    "Adset",
    "Adset ID",
    "Ad",
    "Ad ID",
    "Site ID",
    "Cost Model",
    "Cost Value",
    "Cost Currency",
    "Country Code",
    "City",
    "IP",
    "AppsFlyer ID",
    "Advertising ID",
    "IDFA",
    "IDFV",
    "Customer User ID",
    "Platform",
    "App Version",
    "Is Retargeting",
    "Is Primary Attribution",
    "Attribution Lookback",
    "User Agent",
    "Match Type",
    "Conversion Type",
)
SKAN_HEADER: Final = (
    "Date",
    "Media Source",
    "Campaign",
    "Campaign ID",
    "Country",
    "SKAD Version",
    "SKAD Postback Sequence Index",
    "SKAD Fine Conversion Value",
    "SKAD Coarse Conversion Value",
    "SKAD Source Identifier",
    "SKAD Did Win",
    "SKAD Redownload",
    "SKAD Fidelity Type",
    "Installs",
    "Postbacks",
    "Cost",
    "eCPI",
)
SKAN_REPORT: Final = "skadnetworks_v3"
IDFA_1: Final = "6d92078a-8246-4ba4-ae5b-76104861e7dc"  # Apple's documented example IDFA
IDFV_1: Final = "6f9619ff-8b86-d011-b42d-00cf4fc964ff"
AGG_REPORTS: Final = ("geo_by_date_report", "partners_by_date_report")
RAW_REPORTS: Final = (
    "installs_report",
    "organic_installs_report",
    "in_app_events_report",
    "organic_in_app_events_report",
    "uninstall_events_report",
    "ad_revenue_raw",
)


def agg_line(
    day: str,
    country: str | None,
    source: str,
    campaign: str,
    installs: int,
    revenue: str,
    cost: str,
    agency: str = "",
) -> dict[str, str]:
    """One aggregate line (``country`` None for the partners report); the ratios are AppsFlyer's own."""
    line = {
        "Date": day,
        "Agency/PMD (af_prt)": agency,
        "Media Source (pid)": source,
        "Campaign (c)": campaign,
        "Impressions": str(installs * 100),
        "Clicks": str(installs * 10),
        "CTR": "0.1",
        "Installs": str(installs),
        "Conversion Rate": "0.1",
        "Sessions": str(installs * 3),
        "Loyal Users": str(installs // 2),
        "Loyal Users/Installs": "0.5",
        "Total Revenue": revenue,
        "Total Cost": cost,
        "ROI": "N/A",
        "ARPU": "N/A",
        "Average eCPI": "N/A",
        "af_purchase (Unique users)": "1",
        "af_purchase (Event counter)": "1",
        "af_purchase (Sales in USD)": revenue,
    }
    if country is not None:
        line["Country"] = country
    return line


def skan_line(
    day: str,
    source: str,
    campaign: str,
    campaign_id: str,
    sequence: str,
    fine: str,
    coarse: str,
    postbacks: int,
    *,
    installs: int = 0,
    cost: str = "",
    win: str = "true",
) -> dict[str, str]:
    """One SKAN report line (SKAN 4; empty strings where AppsFlyer leaves a field empty)."""
    return {
        "Date": day,
        "Media Source": source,
        "Campaign": campaign,
        "Campaign ID": campaign_id,
        "Country": "",
        "SKAD Version": "4.0",
        "SKAD Postback Sequence Index": sequence,
        "SKAD Fine Conversion Value": fine,
        "SKAD Coarse Conversion Value": coarse,
        "SKAD Source Identifier": "1234",
        "SKAD Did Win": win,
        "SKAD Redownload": "false",
        "SKAD Fidelity Type": "1",
        "Installs": str(installs) if sequence == "0" else "",
        "Postbacks": str(postbacks),
        "Cost": cost,
        "eCPI": "N/A",
    }


def raw_line(
    event_time: str,
    af_id: str,
    *,
    event: str = "install",
    install_time: str | None = None,
    source: str = "googleadwords_int",
    campaign: str = "Spring Launch",
    campaign_id: str = "2001",
    revenue: str = "",
    currency: str = "",
    platform: str = "ios",
    primary: str = "true",
    conversion: str = "install",
) -> dict[str, str]:
    """One raw line with the documented columns (empty strings where AppsFlyer leaves a field empty)."""
    return {
        "Attributed Touch Type": "click" if source != "organic" else "",
        "Attributed Touch Time": "" if source == "organic" else f"{event_time[:10]} 00:00:00",
        "Install Time": install_time or event_time,
        "Event Time": event_time,
        "Event Name": event,
        "Event Value": '{"af_content_id":"premium"}' if revenue else "",
        "Event Revenue": revenue,
        "Event Revenue Currency": currency,
        "Event Revenue USD": revenue,
        "Partner": "",
        "Media Source": source,
        "Channel": "Search" if source == "googleadwords_int" else "",
        "Campaign": campaign if source != "organic" else "",
        "Campaign ID": campaign_id if source != "organic" else "",
        "Adset": "Adset A" if source != "organic" else "",
        "Adset ID": "3001" if source != "organic" else "",
        "Ad": "Ad A" if source != "organic" else "",
        "Ad ID": "4001" if source != "organic" else "",
        "Site ID": "",
        "Cost Model": "cpi" if source == "googleadwords_int" else "",
        "Cost Value": "1.25" if source == "googleadwords_int" else "",
        "Cost Currency": "USD" if source == "googleadwords_int" else "",
        "Country Code": "TR",
        "City": "Istanbul",
        "IP": "203.0.113.7",
        "AppsFlyer ID": af_id,
        "Advertising ID": "",
        "IDFA": IDFA_1 if platform == "ios" else "",
        "IDFV": IDFV_1 if platform == "ios" else "",
        "Customer User ID": f"cu-{af_id[-4:]}",
        "Platform": platform,
        "App Version": "3.2.0",
        "Is Retargeting": "false",
        "Is Primary Attribution": primary,
        "Attribution Lookback": "7d" if source != "organic" else "",
        "User Agent": "MagicWeather/3.2.0 CFNetwork/1490",
        "Match Type": "id_matching" if source != "organic" else "",
        "Conversion Type": conversion,
    }


CV_SCHEMA_HEADER: Final = (
    "Postback Window", "Fine Conversion Value", "Coarse Conversion Value", "Event Name", "Revenue Range",
)  # fmt: skip
"""Assumed CV schema CSV columns (the reference page documents the answer only as text)."""
CV_SCHEMA_REPORT: Final = "cv_schema"


def cv_line(window: str, fine: str, coarse: str, event: str, revenue: str = "") -> dict[str, str]:
    return dict(zip(CV_SCHEMA_HEADER, (window, fine, coarse, event, revenue), strict=True))


@dataclass
class FakeAppsFlyerAccount:
    token: str = DOCS_TOKEN
    apps: tuple[str, ...] = (DOCS_APP,)
    agg: dict[tuple[str, str], list[dict[str, str]]] = field(default_factory=dict)
    """``(app, report)`` → aggregate lines (``AGG_HEADER`` keys)."""
    raw: dict[tuple[str, str], list[dict[str, str]]] = field(default_factory=dict)
    """``(app, report)`` → raw lines (``RAW_HEADER`` keys)."""
    skan: dict[str, list[dict[str, str]]] = field(default_factory=dict)
    """app → SKAN report lines (``SKAN_HEADER`` keys)."""
    cv_schemas: dict[str, list[dict[str, str]]] = field(default_factory=dict)
    """app → its current CV schema lines (``CV_SCHEMA_HEADER`` keys); an app without an entry answers 404."""
    denied: set[tuple[str, str]] = field(default_factory=set)
    """``(app, report)`` the package does not include: HTTP 403 (SKAN: ``skadnetworks_v3``)."""


def docs_sample() -> FakeAppsFlyerAccount:
    """MagicWeather on iOS (every report) and Android (aggregate only: no raw data in its package)."""
    ios, android = DOCS_APP, DOCS_ANDROID_APP
    a = agg_line
    geo = [
        a("2026-01-05", "TR", "googleadwords_int", "Spring Launch", 12, "18.50", "15.00"),
        a("2026-01-05", "US", "googleadwords_int", "Spring Launch", 4, "9.99", "8.40"),
        a("2026-01-05", "TR", "Facebook Ads", "Meta Broad", 7, "4.99", "6.30", agency="pmd_agency"),
        a("2026-01-05", "TR", "organic", "None", 30, "21.00", "0"),
        a("2026-01-06", "TR", "googleadwords_int", "Spring Launch", 10, "12.00", "13.10"),
        a("2026-01-06", "TR", "organic", "None", 28, "19.50", "0"),
        a("2026-01-07", "TR", "googleadwords_int", "Spring Launch", 9, "0", "11.70"),
    ]
    partners = [
        a("2026-01-05", None, "googleadwords_int", "Spring Launch", 16, "28.49", "23.40"),
        a("2026-01-05", None, "Facebook Ads", "Meta Broad", 7, "4.99", "6.30", agency="pmd_agency"),
        a("2026-01-06", None, "googleadwords_int", "Spring Launch", 10, "12.00", "13.10"),
    ]
    r = raw_line
    installs = [
        r("2026-01-05 09:15:02", "1736000000001-1111111"),
        r("2026-01-05 23:59:40", "1736000000002-2222222", conversion="reinstall"),
        r("2026-01-06 10:00:00", "1736000000003-3333333", source="Facebook Ads", campaign="Meta Broad",
          campaign_id="9001"),
    ]  # fmt: skip
    organic = [r("2026-01-05 11:30:00", "1736000000004-4444444", source="organic", primary="")]
    events = [
        r("2026-01-05 12:00:00", "1736000000001-1111111", event="af_purchase",
          install_time="2026-01-05 09:15:02", revenue="9.99", currency="USD"),
        r("2026-01-06 08:00:00", "1736000000003-3333333", event="af_purchase", source="Facebook Ads",
          install_time="2026-01-06 07:00:00", campaign="Meta Broad", campaign_id="9001", revenue="49.99",
          currency="TRY"),
    ]  # fmt: skip
    uninstalls = [
        r(
            "2026-01-06 18:00:00",
            "1736000000002-2222222",
            event="uninstall",
            install_time="2026-01-05 23:59:40",
        )
    ]
    s = skan_line
    skan = [
        s("2026-01-05", "googleadwords_int", "Spring Launch", "2001", "0", "24", "high", 6, installs=6,
          cost="15.00"),
        s("2026-01-05", "googleadwords_int", "Spring Launch", "2001", "1", "", "medium", 2),
        s("2026-01-05", "Facebook Ads", "Meta Broad", "9001", "0", "3", "low", 4, installs=4, win="false"),
        s("2026-01-06", "googleadwords_int", "Spring Launch", "2001", "0", "0", "", 5, installs=5),
    ]  # fmt: skip
    return FakeAppsFlyerAccount(
        apps=(ios, android),
        agg={
            (ios, "geo_by_date_report"): geo,
            (ios, "partners_by_date_report"): partners,
            (android, "geo_by_date_report"): [a("2026-01-05", "DE", "organic", "None", 5, "1.00", "0")],
            (android, "partners_by_date_report"): [],
        },
        raw={
            (ios, "installs_report"): installs,
            (ios, "organic_installs_report"): organic,
            (ios, "in_app_events_report"): events,
            (ios, "organic_in_app_events_report"): [],
            (ios, "uninstall_events_report"): uninstalls,
            (ios, "ad_revenue_raw"): [],
        },
        skan={ios: skan},
        cv_schemas={
            ios: [
                cv_line("1", "0", "low", "af_app_opened"),
                cv_line("1", "24", "high", "af_purchase", "0.99-4.99"),
                cv_line("2", "", "medium", "af_purchase"),
            ]
        },
        denied={(android, report) for report in RAW_REPORTS},
    )


def zero_plan() -> FakeAppsFlyerAccount:
    """An account on the free Zero plan: every report of every app is refused."""
    account = docs_sample()
    account.denied = {
        (app, report)
        for app in account.apps
        for report in (*AGG_REPORTS, *RAW_REPORTS, SKAN_REPORT, CV_SCHEMA_REPORT)
    }
    return account


def _csv(header: Sequence[str], lines: Sequence[Mapping[str, str]]) -> Response:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(header)
    for line in lines:
        writer.writerow([line.get(h, "") for h in header])
    return Response(200, out.getvalue().encode("utf-8"), CSV)


def _bound(text: str, *, closing: bool) -> datetime:
    """A ``from``/``to`` value as a moment: a day bound covers the day, an ``hh:mm`` bound the minute."""
    if len(text) == 10:
        start = datetime.fromisoformat(text)
        return start + timedelta(days=1) if closing else start
    moment = datetime.strptime(text, "%Y-%m-%d %H:%M")  # noqa: DTZ007 - compared with naive UTC times
    return moment + timedelta(minutes=1) if closing else moment


@dataclass
class FakeAppsFlyerApi:
    status: int = 200
    redirect_host: str | None = None
    account: FakeAppsFlyerAccount | None = field(default_factory=docs_sample)
    seen: list[str] = field(default_factory=list)
    headers_seen: list[dict[str, str]] = field(default_factory=list)
    requests: list[tuple[str, str, str, str]] = field(default_factory=list)
    """Every report request: ``(app, report, from, to)``."""

    @staticmethod
    def window_of(url: str) -> tuple[str, str] | None:
        q = parse_qs(urlsplit(url).query)
        if "from" not in q or "to" not in q or "/agg-data/" not in url:
            return None
        return q["from"][0], q["to"][0]

    async def __call__(self, request: Request) -> Response:
        url = request.url
        self.seen.append(url)
        self.headers_seen.append(dict(request.headers))
        if self.status != 200:
            return Response(self.status, b"fake error", TEXT)
        parts = urlsplit(url)
        if parts.hostname != HOST or request.method != "GET":
            return Response(404, b"Not Found", TEXT)
        token = self.account.token if self.account is not None else DOCS_TOKEN
        if request.headers.get("Authorization") != f"Bearer {token}":
            return Response(401, b"Unauthorized", TEXT)
        segments = [unquote(s) for s in parts.path.split("/")]
        if (
            segments[1:5] == ["api", "skadnetworks", "v3", "data"]
            and len(segments) == 7
            and segments[5] == "app"
        ):
            return self._skan(segments[6], parts.query)
        if (
            segments[1:6] == ["api", "skan-pull-cs-api", "v1", "conversion-studio-schema", "app"]
            and len(segments) == 7
        ):
            return self._cv_schema(segments[6])
        # ['', 'api', 'agg-data'|'raw-data', 'export', 'app', <app>, <report>, 'v5']
        if len(segments) != 8 or segments[1:5] not in (
            ["api", "agg-data", "export", "app"],
            ["api", "raw-data", "export", "app"],
        ):
            return Response(404, b"Not Found", TEXT)
        kind, app, report, version = segments[2], segments[5], segments[6], segments[7]
        if version != "v5":
            return Response(404, b"Not Found", TEXT)
        q = {k: v[0] for k, v in parse_qs(parts.query, keep_blank_values=True).items()}
        self.requests.append((app, report, q.get("from", ""), q.get("to", "")))
        if self.account is not None and app not in self.account.apps:
            return Response(404, b"App not found", TEXT)
        if self.account is not None and (app, report) in self.account.denied:
            return Response(403, b"Your current subscription package doesn't include this report", TEXT)
        if kind == "agg-data":
            if self.redirect_host is not None:
                return Response(
                    307, b"", {"Location": f"https://{self.redirect_host}{parts.path}?{parts.query}"}
                )
            return self._aggregate(app, report, q)
        return self._raw(app, report, q)

    def _aggregate(self, app: str, report: str, q: Mapping[str, str]) -> Response:
        first, last = date.fromisoformat(q["from"]), date.fromisoformat(q["to"])
        if self.account is None:
            lines = []
            day = first
            while day <= last:
                for i in range(2):
                    lines.append(
                        agg_line(day.isoformat(), "US", f"network_{i}", f"Campaign {i}", 3, "1.00", "0.50")
                    )
                day += timedelta(days=1)
        else:
            lines = [
                line
                for line in self.account.agg.get((app, report), [])
                if first <= date.fromisoformat(line["Date"]) <= last
            ]
        header = (
            AGG_HEADER if report == "geo_by_date_report" else tuple(h for h in AGG_HEADER if h != "Country")
        )
        return _csv(header, lines)

    def _skan(self, app: str, query: str) -> Response:
        q = {k: v[0] for k, v in parse_qs(query, keep_blank_values=True).items()}
        self.requests.append((app, SKAN_REPORT, q.get("start_date", ""), q.get("end_date", "")))
        if self.account is not None and app not in self.account.apps:
            return Response(404, b"App not found", TEXT)
        if self.account is not None and (app, SKAN_REPORT) in self.account.denied:
            return Response(403, b"Your current subscription package doesn't include this report", TEXT)
        if not app.startswith("id"):
            return Response(400, b"SKAN reports exist only for iOS apps", TEXT)
        first, last = date.fromisoformat(q["start_date"]), date.fromisoformat(q["end_date"])
        if (last - first).days > 89:
            return Response(400, b"The date range is at most 90 days", TEXT)
        lines = [] if self.account is None else self.account.skan.get(app, [])
        kept = [line for line in lines if first <= date.fromisoformat(line["Date"]) <= last]
        return _csv(SKAN_HEADER, kept)

    def _cv_schema(self, app: str) -> Response:
        self.requests.append((app, CV_SCHEMA_REPORT, "", ""))
        if self.account is not None and (app, CV_SCHEMA_REPORT) in self.account.denied:
            return Response(403, b"No permission", TEXT)
        lines = None if self.account is None else self.account.cv_schemas.get(app)
        if lines is None:
            return Response(404, b"Not found", TEXT)
        return _csv(CV_SCHEMA_HEADER, lines)

    def _raw(self, app: str, report: str, q: Mapping[str, str]) -> Response:
        start, end = _bound(q["from"], closing=False), _bound(q["to"], closing=True)
        limit = int(q.get("maximum_rows", "200000"))
        lines = [] if self.account is None else self.account.raw.get((app, report), [])
        kept = [line for line in lines if start <= datetime.fromisoformat(line["Event Time"]) < end]
        kept.sort(key=lambda line: line["Event Time"])
        return _csv(RAW_HEADER, kept[:limit])
