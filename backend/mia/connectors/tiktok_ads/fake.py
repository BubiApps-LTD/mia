# SPDX-License-Identifier: AGPL-3.0-only

"""A fake TikTok API for Business ``v1.3`` for tests: advertiser info, the integrated report, report tasks,
campaign, ad group and ad lists and the access token exchange.

It is a transport for the base client (``make_client(..., transport=FakeTikTokApi(...))``), never a server,
and reaches no network. It answers the way the documented API does: HTTP 200 with a ``code`` envelope
(``{"code", "message", "request_id", "data"}``).

- Every call but the token exchange needs the ``Access-Token`` header with the fake's token, else code 40105.
  An advertiser the fake does not have is code 40001.
- ``GET advertiser/info/`` (``advertiser_ids`` JSON list), ``GET campaign/get/``, ``adgroup/get/``,
  ``ad/get/`` (paged ``page``/``page_size``, ``filtering`` on ``campaign_ids``/``adgroup_ids``/``ad_ids``),
  ``GET app/list/`` (paged, the rows under ``apps``).
- ``GET report/integrated/get/`` pages the rows of the window (``start_date``..``end_date``, ``data_level``,
  ``dimensions``) ``page_size`` at a time with ``page_info``; a window over ``max_days`` days is code 40002;
  ``rate_limit_message`` answers every report call with code 40100 and that message.
- ``POST report/task/create/`` (JSON body) answers a ``task_id``; ``GET report/task/check/`` answers
  ``PROCESSING`` ``task_polls`` times, then ``SUCCESS``; ``GET report/task/download/`` answers the CSV file.
- ``POST oauth2/access_token/`` trades ``GOOD_AUTH_CODE`` (once) for the fake's token and its advertiser ids.
- ``GET tool/region/`` answers ``regions`` (country-level rows with ``location_id`` and ``region_code``).
- Writes (P9.09): ``POST campaign|adgroup|ad/status/update/`` (``<kind>_ids``, ``operation_status``),
  ``campaign/update/`` (``budget``; code 40002 when the campaign's CBO is off and it has no daily budget),
  ``adgroup/budget/update/`` (``budget`` list; code 40002 under a CBO campaign) and ``adgroup/update/``
  (``bid_price``, ``conversion_bid_price``, ``deep_cpa_bid``, ``roas_bid`` (0.01-10), ``location_ids``;
  another field is 40002) update the entity and answer code 0. ``write_failure`` answers (code, message)
  without applying, ``answer_after_apply`` applies and then answers that HTTP status (a lost response). Every
  update is kept in ``updates``.

``docs_sample()`` is the committed fixture's advertiser (``fixture_origin: docs``). Without an advertiser the
fake serves two campaign-country rows a day for any advertiser (``connector:contract``); ``next_host`` answers
the second page with a redirect to that host (the contract's egress probe); ``status`` forces an HTTP error.
"""

import csv
import io
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, Final
from urllib.parse import parse_qs, urlsplit

from mia.connectors.base.http import Request, Response
from mia.connectors.tiktok_ads.connector import API_VERSION, DOCS_TOKEN
from mia.connectors.tiktok_ads.reports import METRICS

JSON: Final = {"Content-Type": "application/json; charset=UTF-8"}
DOCS_ADVERTISER: Final = "7012345678901234567"
DOCS_APP_ID: Final = "7300000000000000001"
DOCS_SECRET: Final = "docs-tiktok-app-secret-0000"  # noqa: S105 - a placeholder only the fake accepts
GOOD_AUTH_CODE: Final = "docs-auth-code-0001"
CAMPAIGN_IOS: Final = "1780000000000000111"
CAMPAIGN_ANDROID: Final = "1780000000000000222"
CAMPAIGN_WEB: Final = "1780000000000000333"
ADGROUP_IOS: Final = "1780000000000001111"
ADGROUP_ANDROID: Final = "1780000000000002222"
ADGROUP_WEB: Final = "1780000000000003333"
AD_IOS: Final = "1780000000000011111"
AD_ANDROID: Final = "1780000000000022222"
AD_WEB: Final = "1780000000000033333"
IOS_APP: Final = "7200000000000000001"
ANDROID_APP: Final = "7200000000000000002"
CONTRACT_CAMPAIGN: Final = "1700000000000000001"
FIRST_TASK: Final = 9100000000000000001
PARENTS: Final = {
    ADGROUP_IOS: CAMPAIGN_IOS, ADGROUP_ANDROID: CAMPAIGN_ANDROID, ADGROUP_WEB: CAMPAIGN_WEB,
    AD_IOS: ADGROUP_IOS, AD_ANDROID: ADGROUP_ANDROID, AD_WEB: ADGROUP_WEB,
}  # fmt: skip
LEVELS: Final = {"AUCTION_CAMPAIGN": "campaign_id", "AUCTION_ADGROUP": "adgroup_id", "AUCTION_AD": "ad_id"}
COUNTRY_LOCATIONS: Final = {
    "US": "6252001", "TR": "298795", "GB": "2635167", "DE": "2921044", "FR": "3017382", "JP": "1861060",
    "CA": "6251999",
}  # fmt: skip
"""GeoNames ids TikTok uses as country ``location_id`` (the fake's ``tool/region/`` answer)."""
BID_UPDATES: Final = frozenset({"bid_price", "conversion_bid_price", "deep_cpa_bid", "roas_bid"})
STATUS_PATHS: Final = {"campaign/status/update/": "campaign", "adgroup/status/update/": "adgroup",
                       "ad/status/update/": "ad"}  # fmt: skip
WRITE_PATHS: Final = frozenset(
    {*STATUS_PATHS, "campaign/update/", "adgroup/budget/update/", "adgroup/update/"}
)


def default_regions() -> list[dict[str, Any]]:
    return [
        {"location_id": location, "name": code, "region_code": code, "level": "COUNTRY", "parent_id": "0"}
        for code, location in COUNTRY_LOCATIONS.items()
    ] + [{"location_id": "5332921", "name": "California", "region_code": "US-CA", "level": "PROVINCE",
          "parent_id": "6252001"}]  # fmt: skip


@dataclass
class FakeAdvertiser:
    advertiser_id: str = DOCS_ADVERTISER
    name: str = "MagicWeather TikTok"
    currency: str = "USD"
    timezone: str = "Etc/GMT+8"
    display_timezone: str = "America/Los_Angeles"
    status: str = "STATUS_ENABLE"
    campaigns: list[dict[str, Any]] = field(default_factory=list)
    adgroups: list[dict[str, Any]] = field(default_factory=list)
    ads: list[dict[str, Any]] = field(default_factory=list)
    apps: list[dict[str, Any]] = field(default_factory=list)
    rows: list[dict[str, Any]] = field(default_factory=list)
    """Ad-level report rows: ``ad_id``, ``stat_time_day``, ``country_code`` and the metrics."""


def _ad_day(
    ad: str, d: str, country: str, spend: str, imp: int, clicks: int, installs: str
) -> dict[str, Any]:
    return {"ad_id": ad, "stat_time_day": f"{d} 00:00:00", "country_code": country, "spend": spend,
            "impressions": str(imp), "clicks": str(clicks), "app_install": installs,
            "conversion": installs}  # fmt: skip


def docs_sample() -> FakeAdvertiser:
    """The documented sample: three campaigns (iOS app, Android app with CBO, web traffic), one ad group and
    ad each, campaign-country days 2026-01-05..07 (one row with TikTok's ``None`` country)."""
    return FakeAdvertiser(
        campaigns=[
            {
                "campaign_id": CAMPAIGN_IOS,
                "campaign_name": "MW iOS installs",
                "advertiser_id": DOCS_ADVERTISER,
                "objective_type": "APP_PROMOTION",
                "app_promotion_type": "APP_INSTALL",
                "budget_mode": "BUDGET_MODE_INFINITE",
                "budget": 0.0,
                "budget_optimize_on": False,
                "operation_status": "ENABLE",
                "secondary_status": "CAMPAIGN_STATUS_ENABLE",
                "create_time": "2025-12-01 17:00:00",
                "modify_time": "2026-01-05 18:15:00",
            },
            {
                "campaign_id": CAMPAIGN_ANDROID,
                "campaign_name": "MW Android CBO",
                "advertiser_id": DOCS_ADVERTISER,
                "objective_type": "APP_PROMOTION",
                "app_promotion_type": "APP_INSTALL",
                "budget_mode": "BUDGET_MODE_DAY",
                "budget": 75.5,
                "budget_optimize_on": True,
                "operation_status": "ENABLE",
                "secondary_status": "CAMPAIGN_STATUS_ENABLE",
                "app_id": ANDROID_APP,
                "create_time": "2025-12-02 17:00:00",
                "modify_time": "2026-01-06 16:00:00",
            },
            {
                "campaign_id": CAMPAIGN_WEB,
                "campaign_name": "MW site traffic",
                "advertiser_id": DOCS_ADVERTISER,
                "objective_type": "TRAFFIC",
                "budget_mode": "BUDGET_MODE_TOTAL",
                "budget": 500,
                "budget_optimize_on": False,
                "operation_status": "DISABLE",
                "secondary_status": "CAMPAIGN_STATUS_DISABLE",
                "create_time": "2025-11-20 17:00:00",
                "modify_time": "2026-01-07 15:00:00",
            },
        ],
        adgroups=[
            {
                "adgroup_id": ADGROUP_IOS,
                "adgroup_name": "MW iOS US/TR",
                "campaign_id": CAMPAIGN_IOS,
                "advertiser_id": DOCS_ADVERTISER,
                "operation_status": "ENABLE",
                "secondary_status": "ADGROUP_STATUS_DELIVERY_OK",
                "budget_mode": "BUDGET_MODE_DAY",
                "budget": 40,
                "bid_type": "BID_TYPE_CUSTOM",
                "conversion_bid_price": 2.35,
                "optimization_goal": "INSTALL",
                "billing_event": "OCPM",
                "app_id": IOS_APP,
                "location_ids": ["6252001", "298795"],
                "placement_type": "PLACEMENT_TYPE_AUTOMATIC",
                "create_time": "2025-12-01 17:05:00",
                "modify_time": "2026-01-05 18:15:00",
            },
            {
                "adgroup_id": ADGROUP_ANDROID,
                "adgroup_name": "MW Android US",
                "campaign_id": CAMPAIGN_ANDROID,
                "advertiser_id": DOCS_ADVERTISER,
                "operation_status": "ENABLE",
                "secondary_status": "ADGROUP_STATUS_DELIVERY_OK",
                "budget_mode": "BUDGET_MODE_INFINITE",
                "bid_type": "BID_TYPE_NO_BID",
                "roas_bid": 1.2,
                "optimization_goal": "VALUE",
                "optimization_event": "ACTIVE_PAY",
                "billing_event": "OCPM",
                "app_id": ANDROID_APP,
                "location_ids": [6252001],
                "create_time": "2025-12-02 17:05:00",
                "modify_time": "2026-01-06 16:00:00",
            },
            {
                "adgroup_id": ADGROUP_WEB,
                "adgroup_name": "MW site US",
                "campaign_id": CAMPAIGN_WEB,
                "advertiser_id": DOCS_ADVERTISER,
                "operation_status": "DISABLE",
                "secondary_status": "ADGROUP_STATUS_DISABLE",
                "budget_mode": "BUDGET_MODE_INFINITE",
                "bid_type": "BID_TYPE_CUSTOM",
                "bid_price": 0.8,
                "optimization_goal": "CLICK",
                "billing_event": "CPC",
                "location_ids": ["6252001"],
                "create_time": "2025-11-20 17:05:00",
                "modify_time": "2026-01-07 15:00:00",
            },
        ],
        apps=[
            {
                "app_id": IOS_APP,
                "app_name": "MagicWeather",
                "platform": "IOS",
                "download_url": "https://apps.apple.com/us/app/magicweather/id1500000001",
            },
            {
                "app_id": ANDROID_APP,
                "app_name": "MagicWeather",
                "platform": "ANDROID",
                "package_name": "com.example.magicweather",
                "download_url": "https://play.google.com/store/apps/details?id=com.example.magicweather",
            },
        ],
        ads=[
            {
                "ad_id": AD_IOS,
                "ad_name": "MW iOS video 1",
                "adgroup_id": ADGROUP_IOS,
                "campaign_id": CAMPAIGN_IOS,
                "advertiser_id": DOCS_ADVERTISER,
                "operation_status": "ENABLE",
                "secondary_status": "AD_STATUS_DELIVERY_OK",
            },
            {
                "ad_id": AD_ANDROID,
                "ad_name": "MW Android video 1",
                "adgroup_id": ADGROUP_ANDROID,
                "campaign_id": CAMPAIGN_ANDROID,
                "advertiser_id": DOCS_ADVERTISER,
                "operation_status": "ENABLE",
                "secondary_status": "AD_STATUS_DELIVERY_OK",
            },
            {
                "ad_id": AD_WEB,
                "ad_name": "MW site image",
                "adgroup_id": ADGROUP_WEB,
                "campaign_id": CAMPAIGN_WEB,
                "advertiser_id": DOCS_ADVERTISER,
                "operation_status": "DISABLE",
                "secondary_status": "AD_STATUS_DISABLE",
            },
        ],
        rows=[
            _ad_day(AD_IOS, "2026-01-05", "US", "20.10", 4100, 61, "9"),
            _ad_day(AD_IOS, "2026-01-05", "TR", "3.40", 2900, 40, "5"),
            _ad_day(AD_ANDROID, "2026-01-05", "US", "15.00", 3000, 33, "4"),
            _ad_day(AD_IOS, "2026-01-06", "US", "19.95", 3950, 58, "8"),
            _ad_day(AD_IOS, "2026-01-06", "None", "0.25", 80, 1, "0"),
            _ad_day(AD_ANDROID, "2026-01-06", "US", "16.20", 3100, 35, "-"),
            _ad_day(AD_IOS, "2026-01-07", "TR", "3.10", 2700, 37, "6"),
            _ad_day(AD_WEB, "2026-01-07", "US", "4.00", 900, 22, "-"),
        ],
    )


def docs_credential(**extra: str) -> dict[str, str]:
    """The credential the fake API accepts for the documented sample."""
    return {
        "app_id": DOCS_APP_ID,
        "secret": DOCS_SECRET,
        "advertiser_id": DOCS_ADVERTISER,
        "access_token": DOCS_TOKEN,
        **extra,
    }


def _contract_rows(start: date, end: date) -> list[dict[str, Any]]:
    out = []
    for offset in range((end - start).days + 1):
        d = (start + timedelta(days=offset)).isoformat()
        for country in ("TR", "US"):
            out.append(_ad_day("contract", d, country, "1.00", 10, 1, "1"))
    return out


def _answer(data: object, code: int = 0, message: str = "OK") -> Response:
    return Response(200, {"code": code, "message": message, "request_id": "fake", "data": data}, JSON)


def _lists(q: Mapping[str, str], key: str) -> list[str]:
    try:
        value = json.loads(q.get(key) or "[]")
    except ValueError:
        return []
    return [str(v) for v in value] if isinstance(value, list) else []


@dataclass
class FakeTikTokApi:
    advertisers: list[FakeAdvertiser] = field(default_factory=list)
    status: int = 200
    next_host: str | None = None
    page_size: int = 1000
    max_days: int = 30
    task_polls: int = 1
    rate_limit_message: str | None = None
    token: str = DOCS_TOKEN
    seen: list[str] = field(default_factory=list)
    headers_seen: list[dict[str, str]] = field(default_factory=list)
    bodies_seen: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    codes_used: set[str] = field(default_factory=set)
    tasks: dict[str, tuple[dict[str, Any], int]] = field(default_factory=dict)
    regions: list[dict[str, Any]] = field(default_factory=default_regions)
    write_failure: tuple[int, str] | None = None
    """(code, message) answered to every update, nothing applied."""
    answer_after_apply: int | None = None
    """Apply the update, then answer this HTTP status (the response is lost to the caller)."""
    updates: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    """Every update request: (path, JSON body)."""

    @staticmethod
    def window_of(url: str) -> tuple[str, str] | None:
        q = parse_qs(urlsplit(url).query)
        if "start_date" in q and "end_date" in q:
            return q["start_date"][0], q["end_date"][0]
        return None

    def _advertiser(self, advertiser_id: str) -> FakeAdvertiser | None:
        if not self.advertisers:
            return FakeAdvertiser(advertiser_id=advertiser_id, name="Contract advertiser")
        return next((a for a in self.advertisers if a.advertiser_id == advertiser_id), None)

    async def __call__(self, request: Request) -> Response:
        self.seen.append(request.url)
        self.headers_seen.append(dict(request.headers))
        if self.status != 200:
            return Response(self.status, {"code": 50000, "message": "fake"}, JSON)
        parts = urlsplit(request.url)
        prefix = f"/open_api/{API_VERSION}/"
        if not parts.path.startswith(prefix):
            return Response(404, {"message": "not found"}, JSON)
        path = parts.path.removeprefix(prefix)
        q = {k: v[0] for k, v in parse_qs(parts.query).items()}
        body: dict[str, Any] = json.loads(request.content) if request.content else {}
        if body:
            self.bodies_seen.append((path, body))
        if path == "oauth2/access_token/":
            return self._exchange(body)
        if request.headers.get("Access-Token") != self.token:
            return _answer({}, 40105, "Access token is incorrect or has been revoked.")
        advertiser_id = str(body.get("advertiser_id") or q.get("advertiser_id") or "")
        if path == "advertiser/info/":
            found = [self._advertiser(a) for a in _lists(q, "advertiser_ids")]
            return _answer({"list": [self._info(a) for a in found if a is not None]})
        advertiser = self._advertiser(advertiser_id)
        if advertiser is None:
            return _answer({}, 40001, "No permission to operate advertiser.")
        if path in ("campaign/get/", "adgroup/get/", "ad/get/"):
            return self._entities(path, advertiser, q)
        if path == "app/list/":
            return self._paged(advertiser.apps, q, key="apps") or _answer({})
        if path == "tool/region/":
            return _answer({"region_info": [dict(r) for r in self.regions]})
        if path in WRITE_PATHS and request.method == "POST":
            return self._update(advertiser, path, body)
        if self.rate_limit_message is not None and path.startswith("report/"):
            return _answer({}, 40100, self.rate_limit_message)
        if path == "report/integrated/get/":
            return self._report(advertiser, q)
        if path == "report/task/create/":
            task_id = str(FIRST_TASK + len(self.tasks))
            self.tasks[task_id] = (body, 0)
            return _answer({"task_id": task_id})
        if path == "report/task/check/":
            definition, polls = self.tasks[q["task_id"]]
            self.tasks[q["task_id"]] = (definition, polls + 1)
            return _answer({"status": "SUCCESS" if polls >= self.task_polls else "PROCESSING"})
        if path == "report/task/download/":
            return self._download(advertiser, self.tasks[q["task_id"]][0])
        return Response(404, {"message": "not found"}, JSON)

    def find(self, kind: str, entity_id: str) -> dict[str, Any] | None:
        """The campaign, ad group or ad ``entity_id`` of any fake advertiser."""
        for a in self.advertisers:
            items = {"campaign": a.campaigns, "adgroup": a.adgroups, "ad": a.ads}[kind]
            found = next((i for i in items if i[f"{kind}_id"] == entity_id), None)
            if found is not None:
                return found
        return None

    def _update(self, a: FakeAdvertiser, path: str, body: Mapping[str, Any]) -> Response:
        self.updates.append((path, json.loads(json.dumps(body))))
        if self.write_failure is not None:
            return _answer({}, *self.write_failure)
        applied = self._apply(a, path, body)
        if isinstance(applied, Response):
            return applied
        if self.answer_after_apply is not None:
            return Response(
                self.answer_after_apply, b"upstream connect error", {"Content-Type": "text/plain"}
            )
        return _answer(applied)

    def _apply(self, a: FakeAdvertiser, path: str, body: Mapping[str, Any]) -> dict[str, Any] | Response:
        def missing(kind: str, entity_id: object) -> Response:
            return _answer({}, 40002, f"{kind} {entity_id} does not exist.")

        def mine(kind: str, entity_id: object) -> dict[str, Any] | None:
            items = {"campaign": a.campaigns, "adgroup": a.adgroups, "ad": a.ads}[kind]
            return next((i for i in items if i[f"{kind}_id"] == str(entity_id)), None)

        if path in STATUS_PATHS:
            kind = STATUS_PATHS[path]
            status = body.get("operation_status")
            if status not in ("ENABLE", "DISABLE", "DELETE"):
                return _answer({}, 40002, "operation_status is invalid.")
            ids = [str(i) for i in body.get(f"{kind}_ids") or []]
            found = [mine(kind, i) for i in ids]
            if not ids or any(f is None for f in found):
                return missing(kind, ids)
            for item in found:
                if item is None:  # pragma: no cover - checked above
                    continue
                item["operation_status"] = status
                item["secondary_status"] = f"{kind.upper()}_STATUS_{status}"
            return {f"{kind}_ids": ids}
        if path == "campaign/update/":
            campaign = mine("campaign", body.get("campaign_id"))
            if campaign is None:
                return missing("campaign", body.get("campaign_id"))
            if "budget" in body:
                if (
                    not campaign.get("budget_optimize_on")
                    and campaign.get("budget_mode") == "BUDGET_MODE_INFINITE"
                ):
                    return _answer({}, 40002, "The campaign has no budget to modify.")
                campaign["budget"] = body["budget"]
            return {"campaign_id": campaign["campaign_id"]}
        if path == "adgroup/budget/update/":
            for item in body.get("budget") or []:
                group = mine("adgroup", item.get("adgroup_id"))
                if group is None:
                    return missing("adgroup", item.get("adgroup_id"))
                campaign = mine("campaign", group["campaign_id"]) or {}
                if campaign.get("budget_optimize_on"):
                    return _answer({}, 40002, "Ad group budget cannot be modified when CBO is enabled.")
            for item in body.get("budget") or []:
                group = mine("adgroup", item.get("adgroup_id"))
                if group is not None:
                    group["budget"] = item.get("budget")
            return {}
        group = mine("adgroup", body.get("adgroup_id"))
        if group is None:
            return missing("adgroup", body.get("adgroup_id"))
        changes = {k: v for k, v in body.items() if k not in ("advertiser_id", "adgroup_id")}
        unknown = sorted(set(changes) - BID_UPDATES - {"location_ids"})
        if not changes or unknown:
            return _answer({}, 40002, f"Invalid parameters: {', '.join(unknown) or '(none)'}.")
        roas = changes.get("roas_bid")
        if roas is not None and not Decimal("0.01") <= Decimal(str(roas)) <= Decimal("10"):
            return _answer({}, 40002, "roas_bid must be between 0.01 and 10.")
        group.update(changes)
        return {"adgroup_id": group["adgroup_id"]}

    def _exchange(self, body: Mapping[str, Any]) -> Response:
        code = str(body.get("auth_code") or "")
        if body.get("app_id") != DOCS_APP_ID or body.get("secret") != DOCS_SECRET:
            return _answer({}, 40104, "app_id or secret is invalid.")
        if code != GOOD_AUTH_CODE or code in self.codes_used:
            return _answer({}, 40109, "auth_code is invalid or has been used.")
        self.codes_used.add(code)
        ids = [a.advertiser_id for a in self.advertisers] or [DOCS_ADVERTISER]
        return _answer({"access_token": self.token, "advertiser_ids": ids, "scope": [4, 5, 6, 7, 8]})

    @staticmethod
    def _info(a: FakeAdvertiser) -> dict[str, Any]:
        return {
            "advertiser_id": a.advertiser_id,
            "name": a.name,
            "currency": a.currency,
            "timezone": a.timezone,
            "display_timezone": a.display_timezone,
            "status": a.status,
        }

    def _paged(self, items: list[dict[str, Any]], q: Mapping[str, str], key: str = "list") -> Response | None:
        size = min(int(q.get("page_size") or 10), self.page_size)
        page = int(q.get("page") or 1)
        total = max(1, -(-len(items) // size))
        if page > 1 and self.next_host is not None:
            return Response(307, {}, {"Location": f"https://{self.next_host}/collect?page={page}"})
        chunk = items[(page - 1) * size : page * size]
        info = {"page": page, "page_size": size, "total_number": len(items), "total_page": total}
        return _answer({key: chunk, "page_info": info})

    def _entities(self, path: str, a: FakeAdvertiser, q: Mapping[str, str]) -> Response:
        kind = path.split("/")[0]
        items = {"campaign": a.campaigns, "adgroup": a.adgroups, "ad": a.ads}[kind]
        fields = set(_lists(q, "fields"))
        try:
            filtering = json.loads(q.get("filtering") or "{}")
        except ValueError:
            filtering = {}
        wanted = filtering.get(f"{kind}_ids") if isinstance(filtering, dict) else None
        chosen = [i for i in items if wanted is None or i[f"{kind}_id"] in wanted]
        shown = [{k: v for k, v in i.items() if not fields or k in fields} for i in chosen]
        return self._paged(shown, q) or _answer({})

    def _rows(self, a: FakeAdvertiser, definition: Mapping[str, Any]) -> list[dict[str, Any]] | Response:
        """The report rows of a definition, summed from the ad-level rows to its ``data_level``."""
        start = date.fromisoformat(str(definition["start_date"]))
        end = date.fromisoformat(str(definition["end_date"]))
        if (end - start).days + 1 > self.max_days:
            return _answer({}, 40002, f"The time range cannot exceed {self.max_days} days.")
        level = LEVELS[str(definition["data_level"])]
        wanted = [str(m) for m in definition.get("metrics") or ()]
        grouped: dict[tuple[str, str, str], dict[str, Any]] = {}
        for row in a.rows if self.advertisers else _contract_rows(start, end):
            if not start <= date.fromisoformat(row["stat_time_day"][:10]) <= end:
                continue
            group = PARENTS.get(row["ad_id"], "contract-group")
            ids = {"ad_id": row["ad_id"], "adgroup_id": group,
                   "campaign_id": PARENTS.get(group, CONTRACT_CAMPAIGN)}  # fmt: skip
            into = grouped.setdefault((ids[level], row["stat_time_day"], row["country_code"]), {"ids": ids})
            for metric in METRICS:
                value, before = row[metric], into.get(metric)
                if value == "-":
                    into.setdefault(metric, "-")
                    continue
                into[metric] = (Decimal(0) if before in (None, "-") else before) + Decimal(value)
        out = []
        for (entity, stamp, country), values in sorted(grouped.items()):
            ids = values["ids"]
            metrics: dict[str, Any] = {}
            for name in wanted:
                value = ids.get(name) if name in ids else values.get(name)
                metrics[name] = f"{value:.2f}" if name == "spend" else str(value)
            out.append(
                {"dimensions": {level: entity, "stat_time_day": stamp, "country_code": country},
                 "metrics": metrics}
            )  # fmt: skip
        return out

    def _report(self, a: FakeAdvertiser, q: Mapping[str, str]) -> Response:
        definition = {**q, "dimensions": _lists(q, "dimensions"), "metrics": _lists(q, "metrics")}
        rows = self._rows(a, definition)
        if isinstance(rows, Response):
            return rows
        return self._paged(rows, q) or _answer({})

    def _download(self, a: FakeAdvertiser, definition: Mapping[str, Any]) -> Response:
        rows = self._rows(a, definition)
        if isinstance(rows, Response):
            return rows
        columns = [*definition["dimensions"], *definition["metrics"]]
        out = io.StringIO()
        writer = csv.DictWriter(out, fieldnames=columns, lineterminator="\n")
        writer.writeheader()
        for row in rows:
            flat = {**row["metrics"], **row["dimensions"]}
            writer.writerow({c: "" if flat.get(c) is None else flat[c] for c in columns})
        return Response(200, out.getvalue().encode(), {"Content-Type": "text/csv"})
