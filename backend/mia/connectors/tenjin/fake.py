# SPDX-License-Identifier: AGPL-3.0-only

"""A fake Tenjin Reporting Metrics API for tests.

``FakeTenjinApi`` is a transport for the base client (never a server, no network). It answers the way the
documented API does (https://api-docs.tenjin.com/reporting-metrics-api):

- ``GET https://api.tenjin.com/v2/reports/spend?…``, ``/v2/reports/ad_revenue?…`` and the SKAN reports
  ``/v2/reports/{skan_ad_network,sk_ad_network,skan_apple}?…``: a JSON:API document
  ``{"data": [{"id", "type": "report", "attributes"}], "links": {"self", "next"?}, "meta": {...}}`` of the
  rows of ``app_ids`` and the days ``start_date``..``end_date``, grouped by ``group_by`` with the asked
  ``metrics`` (a metric Tenjin does not know is left out), ``page_size`` rows a page at most (and never
  more than ``per_page``); ``omit_blank_rows`` drops rows whose metrics are all zero; ``granularity``
  ``monthly`` rolls days up to the first day of their month.
- ``Authorization: Bearer <token>``: a wrong token is 401; ``expired`` answers 498; an app the account
  does not have is 400; a report the plan does not open (``denied``: ``(app, path)`` pairs, ``*`` for every
  app) is 403.

``docs_sample()`` is the committed fixture's account (``fixture_origin: docs``): MagicWeather with spend,
ad revenue and cohort rows, and a second app on a plan without API access. Without an account the API
serves two rows a day for any app and window (``connector:contract``). ``next_host`` points the next-page
link at that host (the contract's egress probe); ``status`` forces an HTTP error. Every value is synthetic.
"""

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any, Final
from urllib.parse import parse_qs, urlencode, urlsplit

from mia.connectors.base.http import Request, Response
from mia.connectors.tenjin.connector import DOCS_APP, DOCS_OTHER_APP, DOCS_TOKEN
from mia.connectors.tenjin.reports import (
    AD_REVENUE_METRICS,
    AD_REVENUE_PATH,
    API_VERSION,
    COHORT_METRICS,
    HOST,
    SKAN_METRICS,
    SPEND_METRICS,
    SPEND_PATH,
)

JSON: Final = {"Content-Type": "application/json"}
TEXT: Final = {"Content-Type": "text/plain; charset=utf-8"}
_ID_KEYS: Final = ("date", "app_id", "campaign_id", "country")
SKAN_PATHS: Final = tuple(
    f"/{API_VERSION}/reports/{r}" for r in ("skan_ad_network", "sk_ad_network", "skan_apple")
)
_SKAN_KNOWN: Final = frozenset({*SKAN_METRICS, "conversion_value_total", "conversion_value_avg"})
_KNOWN: Final = {
    SPEND_PATH: frozenset({*SPEND_METRICS, *COHORT_METRICS, "cpi", "ctr"}),
    AD_REVENUE_PATH: frozenset({*AD_REVENUE_METRICS, "ecpm"}),
    **dict.fromkeys(SKAN_PATHS, _SKAN_KNOWN),
}
_SKAN_DIMENSIONS: Final = {
    "conversion_value": ("conversion_value",),
    "fidelity_type": ("fidelity_type",),
    "sk_ad_network": ("sk_ad_network_id",),
    "sk_campaign": ("sk_campaign_id",),
    "sk_source_app": ("sk_source_app_id",),
}
_NETWORKS: Final = {
    900011: ("Network One", "network_one"),
    900012: ("Network Two", "network_two"),
    0: ("Organic", "organic"),
}
_CAMPAIGNS: Final = {
    "751bed7c-9433-4108-88f5-50cba7ad8ce6": ("Spring Launch", 900011),
    "a1f0c3d2-5b4e-4a69-8d7c-2e1f0a9b8c7d": ("Broad iOS", 900012),
    "00000000-0000-4000-8000-000000000000": ("Organic", 0),
}
_APP_INFO: Final = {
    DOCS_APP: ("MagicWeather", "ios", "com.example.magicweather", "2000000001"),
    DOCS_OTHER_APP: ("Other", "android", "com.example.other", "com.example.other"),
}


def spend_row(
    day: str, campaign: str, country: str, spend: str, installs: int, tracked: int
) -> dict[str, Any]:
    """One spend fact of the docs sample (a campaign, its channel and a country)."""
    return {
        "date": day,
        "campaign_id": campaign,
        "ad_network_id": _CAMPAIGNS[campaign][1],
        "country": country,
        "spend": float(spend),
        "impressions": installs * 120,
        "clicks": installs * 6,
        "installs": installs,
        "tracked_impressions": installs * 110,
        "tracked_clicks": installs * 5,
        "tracked_installs": tracked,
        "cpi": round(float(spend) / installs, 6) if installs else 0.0,
    }


def cohort_values(tracked: int, revenue: str) -> dict[str, Any]:
    """Tenjin's cohort metrics of a spend fact (synthetic values; MIA never computes them)."""
    total = float(revenue)
    values: dict[str, Any] = {}
    for n in (0, 1, 3, 7, 14, 30):
        share = min(1.0, (n + 1) / 31)
        values[f"users_{n}d"] = max(0, tracked - n)
        values[f"sessions_{n}d"] = tracked * (n + 1)
        values[f"revenues_{n}d"] = round(total * share * 0.7, 4)
        values[f"pubrev_{n}d"] = round(total * share * 0.3, 4)
        values[f"total_rev_{n}d"] = round(total * share, 4)
        values[f"retention_{n}d"] = round(max(0, tracked - n) / tracked, 6) if tracked else 0.0
        values[f"roas_{n}d"] = 0.42 + n / 100
    return values


def skan_row(
    day: str,
    campaign: str,
    cv: int | None,
    fidelity: int,
    network: str,
    sk_campaign: str,
    counts: tuple[int, ...],
) -> dict[str, Any]:
    """One SKAN postback fact of the docs sample; ``counts`` follow ``SKAN_METRICS``."""
    return {
        "date": day,
        "campaign_id": campaign,
        "ad_network_id": _CAMPAIGNS[campaign][1],
        "conversion_value": cv,
        "fidelity_type": fidelity,
        "sk_ad_network_id": network,
        "sk_campaign_id": sk_campaign,
        "sk_source_app_id": "1234567890",
        **dict(zip(SKAN_METRICS, counts, strict=True)),
        "conversion_value_total": (cv or 0) * counts[0],
    }


def ad_revenue_row(day: str, network: int, country: str, revenue: str, impressions: int) -> dict[str, Any]:
    return {
        "date": day,
        "ad_network_id": network,
        "country": country,
        "ad_revenue": float(revenue),
        "impressions": impressions,
        "clicks": impressions // 50,
        "ecpm": round(float(revenue) * 1000 / impressions, 6) if impressions else 0.0,
    }


@dataclass
class FakeTenjinAccount:
    token: str = DOCS_TOKEN
    spend: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    """App id → spend facts (``spend_row`` keys plus cohort metrics)."""
    ad_revenue: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    skan: dict[str, dict[str, list[dict[str, Any]]]] = field(default_factory=dict)
    """SKAN report path → app id → postback facts (``skan_row``)."""
    denied: set[tuple[str, str]] = field(default_factory=set)
    """``(app id or *, path)`` the plan does not open to the API: HTTP 403."""


def docs_sample() -> FakeTenjinAccount:
    """MagicWeather (every report) and a second app on a plan without Reporting Metrics API access."""
    spring, broad, organic = list(_CAMPAIGNS)

    def fact(
        day: str, campaign: str, country: str, spend: str, installs: int, tracked: int, rev: str
    ) -> dict[str, Any]:
        return {**spend_row(day, campaign, country, spend, installs, tracked), **cohort_values(tracked, rev)}

    return FakeTenjinAccount(
        spend={
            DOCS_APP: [
                fact("2026-01-05", spring, "TR", "15.0", 12, 11, "18.5"),
                fact("2026-01-05", spring, "US", "8.4", 4, 4, "9.99"),
                fact("2026-01-05", broad, "TR", "6.3", 7, 6, "4.99"),
                fact("2026-01-05", organic, "TR", "0", 0, 30, "21.0"),
                fact("2026-01-06", spring, "TR", "13.1", 10, 9, "12.0"),
                fact("2026-01-06", organic, "TR", "0", 0, 28, "19.5"),
                fact("2026-01-07", spring, "TR", "11.7", 9, 9, "0"),
            ],
            DOCS_OTHER_APP: [fact("2026-01-05", organic, "DE", "0", 0, 5, "1.0")],
        },
        ad_revenue={
            DOCS_APP: [
                ad_revenue_row("2026-01-05", 900011, "TR", "3.25", 2600),
                ad_revenue_row("2026-01-05", 900012, "US", "1.10", 700),
                ad_revenue_row("2026-01-06", 900011, "TR", "2.80", 2300),
            ],
            DOCS_OTHER_APP: [],
        },
        skan={
            SKAN_PATHS[0]: {
                DOCS_APP: [
                    skan_row("2026-01-05", spring, 12, 1, "net1.skadnetwork", "17", (5, 4, 1, 2, 2, 0)),
                    skan_row("2026-01-05", spring, None, 0, "net1.skadnetwork", "17", (3, 3, 0, 0, 0, 0)),
                    skan_row("2026-01-06", broad, 40, 1, "net2.skadnetwork", "1203", (2, 2, 0, 1, 1, 0)),
                ],
                DOCS_OTHER_APP: [],
            },
            SKAN_PATHS[1]: {DOCS_APP: [], DOCS_OTHER_APP: []},
            SKAN_PATHS[2]: {
                DOCS_APP: [
                    skan_row("2026-01-05", spring, 12, 1, "net1.skadnetwork", "17", (6, 5, 1, 0, 0, 0))
                ],
                DOCS_OTHER_APP: [],
            },
        },
        denied={(DOCS_OTHER_APP, SPEND_PATH), (DOCS_OTHER_APP, AD_REVENUE_PATH), (DOCS_APP, SKAN_PATHS[1])},
    )


def _days(first: date, last: date) -> list[date]:
    return [first + timedelta(days=i) for i in range((last - first).days + 1)]


@dataclass
class FakeTenjinApi:
    status: int = 200
    next_host: str | None = None
    account: FakeTenjinAccount | None = field(default_factory=docs_sample)
    page_size: int = 1000
    expired: bool = False
    seen: list[str] = field(default_factory=list)
    headers_seen: list[dict[str, str]] = field(default_factory=list)
    requests: list[tuple[str, str, str, str]] = field(default_factory=list)
    """Every report request: ``(path, app, start_date, end_date)``."""

    host: str = HOST

    @staticmethod
    def window_of(url: str) -> tuple[str, str] | None:
        q = parse_qs(urlsplit(url).query)
        if "start_date" not in q or "end_date" not in q:
            return None
        return q["start_date"][0], q["end_date"][0]

    async def __call__(self, request: Request) -> Response:
        url = request.url
        self.seen.append(url)
        self.headers_seen.append(dict(request.headers))
        if self.status != 200:
            return Response(self.status, b'{"error": "fake"}', JSON)
        parts = urlsplit(url)
        if parts.hostname != HOST or request.method != "GET" or parts.path not in _KNOWN:
            return Response(404, b"Not Found", TEXT)
        token = self.account.token if self.account is not None else DOCS_TOKEN
        if request.headers.get("Authorization") != f"Bearer {token}":
            return Response(401, b'{"error": "Missing or invalid credentials"}', JSON)
        if self.expired:
            return Response(498, b'{"error": "Expired token"}', JSON)
        q = {k: v[0] for k, v in parse_qs(parts.query).items()}
        app = q.get("app_ids", "")
        self.requests.append((parts.path, app, q.get("start_date", ""), q.get("end_date", "")))
        if not app or not q.get("start_date") or not q.get("end_date"):
            return Response(400, b'{"error": "missing parameter"}', JSON)
        if self.account is not None:
            if app not in self.account.spend:
                return Response(400, b'{"error": "App not found"}', JSON)
            if (app, parts.path) in self.account.denied or ("*", parts.path) in self.account.denied:
                return Response(403, b'{"error": "Your role does not allow this request"}', JSON)
        first, last = date.fromisoformat(q["start_date"]), date.fromisoformat(q["end_date"])
        group_by = [g for g in q.get("group_by", "app").split(",") if g]
        metrics = [m for m in q.get("metrics", "").split(",") if m in _KNOWN[parts.path]]
        source = self._source(parts.path, app, first, last)
        rows = self._grouped(source, app, group_by, metrics, q.get("granularity", "daily"))
        if q.get("omit_blank_rows") == "true":
            rows = [r for r in rows if any(r.get(m) for m in metrics)]
        per_page = min(int(q.get("per_page", "100")), self.page_size)
        number = int(q.get("page", "1"))
        shown = rows[(number - 1) * per_page : number * per_page]
        links = {"self": url}
        if number * per_page < len(rows):
            nxt = {**q, "page": str(number + 1)}
            links["next"] = f"https://{self.next_host or HOST}{parts.path}?{urlencode(nxt)}"
        body = {
            "data": [
                {"id": ",".join(str(v) for k, v in r.items() if k in _ID_KEYS), "type": "report",
                 "attributes": r}
                for r in shown
            ],
            "links": links,
            "meta": {"count": len(rows), "per_page": per_page, "start_date": q["start_date"],
                     "end_date": q["end_date"], "metrics": metrics},
        }  # fmt: skip
        return Response(200, json.dumps(body).encode(), JSON)

    def _source(self, path: str, app: str, first: date, last: date) -> list[dict[str, Any]]:
        if path in SKAN_PATHS:
            if self.account is None:
                return [
                    skan_row(
                        d.isoformat(),
                        next(iter(_CAMPAIGNS)),
                        1,
                        1,
                        "net1.skadnetwork",
                        "1",
                        (1, 1, 0, 0, 0, 0),
                    )
                    for d in _days(first, last)
                ]
            facts_of = self.account.skan.get(path, {}).get(app, [])
            return [r for r in facts_of if first <= date.fromisoformat(r["date"]) <= last]
        if self.account is None:
            campaigns = list(_CAMPAIGNS)
            return [
                {**spend_row(d.isoformat(), campaigns[i], "US", "0.5", 3, 3), **cohort_values(3, "1.0")}
                if path == SPEND_PATH
                else ad_revenue_row(d.isoformat(), 900011 + i, "US", "0.5", 100)
                for d in _days(first, last)
                for i in range(2)
            ]
        facts = self.account.spend if path == SPEND_PATH else self.account.ad_revenue
        return [r for r in facts.get(app, []) if first <= date.fromisoformat(r["date"]) <= last]

    @staticmethod
    def _grouped(
        source: Sequence[Mapping[str, Any]],
        app: str,
        group_by: Sequence[str],
        metrics: Sequence[str],
        granularity: str,
    ) -> list[dict[str, Any]]:
        """The rows grouped by period and ``group_by`` with the attributes Tenjin adds (Tenjin sums its
        metrics per group; the fake only ever groups facts that differ in a dimension it drops)."""
        groups: dict[tuple[Any, ...], dict[str, Any]] = {}
        for fact in source:
            day = date.fromisoformat(fact["date"])
            period = day.replace(day=1) if granularity == "monthly" else day
            attributes: dict[str, Any] = {"date": period.isoformat(), "app_id": app}
            key: list[Any] = [period]
            if "campaign" in group_by:
                name, network = _CAMPAIGNS[fact["campaign_id"]]
                attributes.update(
                    campaign_id=fact["campaign_id"], name=name, ad_network_id=network,
                    ad_network_name=_NETWORKS[network][0], icon_url="",
                )  # fmt: skip
                key.append(fact["campaign_id"])
            elif "channel" in group_by:
                network = fact["ad_network_id"]
                attributes.update(ad_network_id=network, ad_network_name=_NETWORKS[network][0])
                key.append(network)
            if "country" in group_by:
                attributes["country"] = fact["country"]
                key.append(fact["country"])
            for dimension, columns in _SKAN_DIMENSIONS.items():
                if dimension in group_by:
                    for column in columns:
                        attributes[column] = fact.get(column)
                        key.append(fact.get(column))
            name, platform, bundle, store = _APP_INFO.get(app, ("App", "ios", "com.example.app", "1"))
            attributes.update(app_name=name, platform=platform, bundle_id=bundle, store_id=store)
            group = groups.setdefault(tuple(key), {**attributes, **dict.fromkeys(metrics, 0)})
            for m in metrics:
                group[m] = group[m] + fact.get(m, 0)
        return [groups[k] for k in sorted(groups, key=lambda k: tuple(str(v) for v in k))]
