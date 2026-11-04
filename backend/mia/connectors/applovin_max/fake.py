# SPDX-License-Identifier: AGPL-3.0-only

"""A fake AppLovin MAX reporting API for tests: Revenue Reporting, User-Level Ad Revenue and its CSV files.

It is a transport for the base client (``make_client(..., transport=FakeMaxApi(...))``), never a server, and
reaches no network. It answers the way the documented APIs do:

- ``GET https://r.applovin.com/maxReport?api_key&start&end&columns&format=json&sort_<c>&limit&offset``: the
  rows of the UTC days ``[start, end]`` with the asked columns (dimension-only requests answer each distinct
  combination once), sorted by the ``sort_`` parameters, ``limit`` rows from ``offset``, as
  ``{"code": 200, "results": [...], "count": n}``.
- ``GET https://r.applovin.com/max/userAdRevenueReport?api_key&date&platform&application&aggregated=true``:
  ``{"status": 200, "ad_revenue_report_url": <presigned CSV link>}``; the link (on
  ``storage.googleapis.com/applovin-externalreports/``, as a real account answers, P5.10) serves the
  aggregated CSV (Ad Unit ID, Waterfall, Placement, IDFA, IDFV, User ID, Revenue, Impressions) of that app
  and day as ``application/octet-stream``, a header only when the app had no user that day.
- A wrong ``api_key`` is HTTP 401; with ``today`` set, a day older than ``retention_days`` before it is HTTP
  400 (AppLovin serves only the last 45 days, V-06) and the day's request is recorded in ``refused``; a day
  in ``outage`` answers the User-Level request with HTTP 404 (an incident at the source).

``docs_sample()`` is the committed fixture's account (``fixture_origin: docs``). Without an account the
Revenue Reporting API serves two rows a day for any window (``connector:contract``). ``redirect_host``
answers ``maxReport`` with a redirect to that host (the contract's egress probe); ``status`` forces an HTTP
error.
"""

import csv
import io
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any, Final
from urllib.parse import parse_qs, quote, urlsplit

from mia.connectors.applovin_max.connector import API_HOST, DOCS_KEY
from mia.connectors.base.http import Request, Response

JSON: Final = {"Content-Type": "application/json; charset=utf-8"}
CSV: Final = {"Content-Type": "application/octet-stream"}
CSV_HOST: Final = "storage.googleapis.com"
CSV_PREFIX: Final = "/applovin-externalreports"
METRICS: Final = frozenset({"impressions", "estimated_revenue", "ecpm", "requests", "attempts", "responses"})
LINE_COLUMNS: Final = ("Ad Unit ID", "Placement", "IDFA", "IDFV", "User ID", "Impressions", "Revenue")
"""The order of a ``FakeMaxAccount.users`` line."""
CSV_HEADER: Final = (
    "Ad Unit ID",
    "Waterfall",
    "Placement",
    "IDFA",
    "IDFV",
    "User ID",
    "Revenue",
    "Impressions",
)
"""The header of a real account's aggregated CSV (P5.10)."""
WATERFALL: Final = "Default Waterfall"

WEATHER_ANDROID: Final = ("com.example.magicweather", "android", "MagicWeather")
WEATHER_IOS: Final = ("com.example.magicweather.ios", "ios", "MagicWeather iOS")
SKY_ANDROID: Final = ("com.example.pocketsky", "android", "PocketSky")
WEATHER_BANNER: Final = "a1b2c3d4e5f60001"
WEATHER_REWARDED: Final = "a1b2c3d4e5f60002"
WEATHER_IOS_INTER: Final = "a1b2c3d4e5f60003"
SKY_BANNER: Final = "a1b2c3d4e5f60004"
_UNIT_NAMES: Final = {
    WEATHER_BANNER: "Home banner",
    WEATHER_REWARDED: "Extra forecast",
    WEATHER_IOS_INTER: "Between screens",
    SKY_BANNER: "Sky banner",
}
GAID_1: Final = "38400000-8cf0-11bd-b23e-10b96e40000d"  # Google's documented example advertising ID
IDFA_ZERO: Final = "00000000-0000-0000-0000-000000000000"  # iOS without tracking consent
IDFV_1: Final = "6f9619ff-8b86-d011-b42d-00cf4fc964ff"


def _rev(
    day: str,
    app: tuple[str, str, str],
    unit: str,
    fmt: str,
    network: str,
    country: str,
    impressions: int,
    revenue: str,
    ecpm: str,
) -> dict[str, Any]:
    package, platform, name = app
    return {
        "day": day,
        "application": name,
        "package_name": package,
        "platform": platform,
        "country": country,
        "ad_format": fmt,
        "network": network,
        "max_ad_unit_id": unit,
        "max_ad_unit": _UNIT_NAMES.get(unit, unit),
        "impressions": str(impressions),
        "estimated_revenue": revenue,
        "ecpm": ecpm,
    }


@dataclass
class FakeMaxAccount:
    report_key: str = DOCS_KEY
    revenue: list[dict[str, Any]] = field(default_factory=list)
    """Revenue Reporting rows at full grain (every ``REVENUE_COLUMNS`` key, values as strings)."""
    users: dict[tuple[str, str, str], list[tuple[str, ...]]] = field(default_factory=dict)
    """``(day, package name, platform)`` → the aggregated CSV lines (``LINE_COLUMNS`` order)."""


def docs_sample() -> FakeMaxAccount:
    """The documented sample account: MagicWeather's Android and iOS apps and PocketSky's Android app."""
    wa, wi, sa, r = WEATHER_ANDROID, WEATHER_IOS, SKY_ANDROID, _rev
    alx, fb, adm = "APPLOVIN_EXCHANGE", "FACEBOOK_NETWORK", "ADMOB_BIDDING"
    revenue = [
        r("2026-01-05", wa, WEATHER_BANNER, "BANNER", alx, "tr", 900, "1.250000", "1.388889"),
        r("2026-01-05", wa, WEATHER_REWARDED, "REWARD", alx, "tr", 120, "3.400000", "28.333333"),
        r("2026-01-05", wa, WEATHER_REWARDED, "REWARD", fb, "tr", 80, "2.050000", "25.625000"),
        r("2026-01-05", wi, WEATHER_IOS_INTER, "INTER", adm, "us", 210, "5.120000", "24.380952"),
        r("2026-01-05", sa, SKY_BANNER, "BANNER", alx, "de", 300, "0.410000", "1.366667"),
        r("2026-01-06", wa, WEATHER_BANNER, "BANNER", alx, "tr", 850, "1.100000", "1.294118"),
        r("2026-01-06", wi, WEATHER_IOS_INTER, "INTER", adm, "us", 190, "4.800000", "25.263158"),
        r("2026-01-07", wa, WEATHER_BANNER, "BANNER", alx, "tr", 800, "0.980000", "1.225000"),
    ]  # fmt: skip
    users: dict[tuple[str, str, str], list[tuple[str, ...]]] = {
        ("2026-01-05", wa[0], wa[1]): [
            (WEATHER_BANNER, "home", GAID_1, "", "u-1001", "600", "0.840000"),
            (WEATHER_BANNER, "home", "", "", "u-1002", "300", "0.410000"),
            (WEATHER_REWARDED, "forecast", GAID_1, "", "u-1001", "200", "5.450000"),
        ],
        ("2026-01-05", wi[0], wi[1]): [
            (WEATHER_IOS_INTER, "", IDFA_ZERO, IDFV_1, "u-2001", "210", "5.120000"),
        ],
        ("2026-01-05", sa[0], sa[1]): [
            (SKY_BANNER, "", "", "", "", "300", "0.410000"),
        ],
        ("2026-01-06", wa[0], wa[1]): [
            (WEATHER_BANNER, "home", GAID_1, "", "u-1001", "850", "1.100000"),
        ],
        ("2026-01-06", wi[0], wi[1]): [
            (WEATHER_IOS_INTER, "", IDFA_ZERO, IDFV_1, "u-2001", "190", "4.800000"),
        ],
        ("2026-01-07", wa[0], wa[1]): [
            (WEATHER_BANNER, "home", GAID_1, "", "u-1001", "800", "0.980000"),
        ],
    }
    return FakeMaxAccount(revenue=revenue, users=users)


def restate(account: FakeMaxAccount, day: str, unit: str, revenue: str | None) -> None:
    """AppLovin settles the estimated revenue of ``unit`` on ``day`` (``None`` drops its rows)."""
    kept = []
    for row in account.revenue:
        if row["day"] == day and row["max_ad_unit_id"] == unit:
            if revenue is None:
                continue
            row = {**row, "estimated_revenue": revenue}
        kept.append(row)
    account.revenue = kept


def extend(account: FakeMaxAccount, first: date, last: date) -> None:
    """Copy the sample's 2026-01-05 rows onto every day of ``[first, last]`` (the recovery scenario)."""
    template = [r for r in account.revenue if r["day"] == "2026-01-05"]
    users = {k: v for k, v in account.users.items() if k[0] == "2026-01-05"}
    day = first
    while day <= last:
        text = day.isoformat()
        account.revenue += [{**r, "day": text} for r in template]
        for (_, package, platform), lines in users.items():
            account.users[(text, package, platform)] = list(lines)
        day += timedelta(days=1)


def _error(status: int, message: str) -> Response:
    return Response(status, {"code": status, "message": message}, JSON)


@dataclass
class FakeMaxApi:
    status: int = 200
    redirect_host: str | None = None
    account: FakeMaxAccount | None = None
    today: date | None = None
    retention_days: int | None = 45
    seen: list[str] = field(default_factory=list)
    headers_seen: list[dict[str, str]] = field(default_factory=list)
    reports: list[dict[str, Any]] = field(default_factory=list)
    """Every ``maxReport`` request: ``start``, ``end``, ``columns``, ``limit``, ``offset``."""
    user_reports: list[tuple[str, str, str]] = field(default_factory=list)
    """Every ``userAdRevenueReport`` request: ``(date, application, platform)``."""
    refused: list[str] = field(default_factory=list)
    """Every day asked although it was older than the retention window."""
    outage: set[date] = field(default_factory=set)
    """Days whose User-Level report AppLovin does not serve now (HTTP 404, an incident at the source)."""

    @staticmethod
    def window_of(url: str) -> tuple[str, str] | None:
        q = parse_qs(urlsplit(url).query)
        return (q["start"][0], q["end"][0]) if "start" in q and "end" in q else None

    def _expired(self, day: date) -> bool:
        if self.today is None or self.retention_days is None:
            return False
        return day < self.today - timedelta(days=self.retention_days)

    async def __call__(self, request: Request) -> Response:
        url = request.url
        self.seen.append(url)
        self.headers_seen.append(dict(request.headers))
        if self.status != 200:
            return Response(self.status, b"fake error", {"Content-Type": "text/plain"})
        parts = urlsplit(url)
        q = {k: v[0] for k, v in parse_qs(parts.query, keep_blank_values=True).items()}
        if parts.hostname == CSV_HOST and parts.path.startswith(f"{CSV_PREFIX}/"):
            return self._csv(parts.path.removeprefix(CSV_PREFIX))
        if parts.hostname != API_HOST or request.method != "GET":
            return _error(404, "Not Found")
        if q.get("api_key") != (self.account.report_key if self.account else DOCS_KEY):
            return _error(401, "Invalid API key")
        if parts.path == "/maxReport":
            if self.redirect_host is not None:
                return Response(
                    307, b"", {"Location": f"https://{self.redirect_host}{parts.path}?{parts.query}"}
                )
            return self._report(q)
        if parts.path == "/max/userAdRevenueReport":
            return self._user_report(q)
        return _error(404, "Not Found")

    def _report(self, q: Mapping[str, str]) -> Response:
        start, end = date.fromisoformat(q["start"]), date.fromisoformat(q["end"])
        if self._expired(start):
            self.refused.append(start.isoformat())
            return _error(400, "start must be within the last 45 days")
        columns = q["columns"].split(",")
        limit, offset = int(q.get("limit", "100000")), int(q.get("offset", "0"))
        self.reports.append(
            {"start": start, "end": end, "columns": columns, "limit": limit, "offset": offset}
        )
        rows = [{c: r.get(c) for c in columns} for r in self._rows(start, end)]
        if not METRICS & set(columns):
            distinct = {json.dumps(r, sort_keys=True): r for r in rows}
            rows = list(distinct.values())
        for name in reversed([k.removeprefix("sort_") for k in q if k.startswith("sort_")]):
            rows.sort(key=lambda r: str(r.get(name) or ""), reverse=q[f"sort_{name}"] == "DESC")
        page = rows[offset : offset + limit]
        return Response(200, json.dumps({"code": 200, "results": page, "count": len(page)}).encode(), JSON)

    def _rows(self, start: date, end: date) -> list[dict[str, Any]]:
        if self.account is not None:
            return [r for r in self.account.revenue if start <= date.fromisoformat(r["day"]) <= end]
        out, day = [], start
        while day <= end:
            for i in range(2):
                app = (f"com.example.app{i}", "android", f"App {i}")
                out.append(_rev(day.isoformat(), app, f"unit{i:012d}", "BANNER", "APPLOVIN_EXCHANGE", "us",
                                10, "0.010000", "1.000000"))  # fmt: skip
            day += timedelta(days=1)
        return out

    def _user_report(self, q: Mapping[str, str]) -> Response:
        day = date.fromisoformat(q["date"])
        if self._expired(day):
            self.refused.append(day.isoformat())
            return _error(400, "date must be within the last 45 days")
        app, platform = q.get("application", ""), q.get("platform", "")
        self.user_reports.append((day.isoformat(), app, platform))
        if day in self.outage:
            return _error(404, "the report is not available")
        path = f"/max/{day.isoformat()}/{quote(app, safe='')}-{platform}.csv"
        link = f"https://{CSV_HOST}{CSV_PREFIX}{path}?X-Goog-Expires=3600&X-Goog-SignedHeaders=host"
        return Response(200, {"status": 200, "ad_revenue_report_url": link}, JSON)

    def _csv(self, path: str) -> Response:
        name = path.removeprefix("/max/")
        day, _, rest = name.partition("/")
        stem = rest.removesuffix(".csv")
        app, _, platform = stem.rpartition("-")
        lines = (self.account.users if self.account else {}).get((day, app, platform), [])
        out = io.StringIO()
        writer = csv.writer(out, lineterminator="\n")
        writer.writerow(CSV_HEADER)
        for line in lines:
            cells = {**dict(zip(LINE_COLUMNS, line, strict=True)), "Waterfall": WATERFALL}
            writer.writerow([cells[c] for c in CSV_HEADER])
        return Response(200, out.getvalue().encode("utf-8"), CSV)
