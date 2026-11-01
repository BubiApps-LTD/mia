# SPDX-License-Identifier: AGPL-3.0-only

"""A fake Meta Graph API ``v26.0`` for tests: the Insights async jobs, the ad account and its campaigns.

It is a transport for the base client (``make_client(..., transport=FakeMetaApi(...))``), never a server,
and reaches no network. It answers the way the documented API does:

- Every call needs ``Authorization: Bearer <token>`` with the fake's token, else HTTP 400 ``OAuthException``
  code 190. An ad account the fake does not have is HTTP 400 code 100/33.
- ``GET /v26.0/me/permissions``, ``GET /v26.0/act_<id>`` (name, currency, time zone, status) and
  ``GET /v26.0/act_<id>/campaigns`` (paged).
- ``POST /v26.0/act_<id>/insights`` (parameters in the query string) starts a job and answers
  ``{"report_run_id"}``; ``GET /v26.0/<run>`` answers ``Job Running`` ``running_polls`` times, then ``Job
  Completed`` (or ``Job Failed`` for a job over ``fail_campaigns_over`` campaigns); ``GET
  /v26.0/<run>/insights`` pages the rows of the window (``time_range``, ``filtering`` on ``campaign.id``)
  ``page_size`` at a time with ``paging.next``. The stream is recognised by its parameters (``country``
  breakdown, attribution windows, SKAN breakdowns, or ``campaign_id`` alone).
- ``GET /v26.0/act_<id>/adsets``, ``/ads`` (paged) and ``/activities`` (``since``/``until`` Unix times on
  ``event_time``, paged); ``GET /v26.0/<object id>`` answers a campaign, ad set or ad of a fake account with
  the requested fields that object type has (another type's field is error 100, an unknown id 100/33).
- Writes (P9.07): ``POST /v26.0/<object id>`` with form fields updates a campaign, ad set or ad and answers
  ``{"success": true}``: ``status``, ``daily_budget`` (campaign or ad set), ``bid_amount`` and
  ``bid_constraints`` (ad set, JSON) and ``targeting`` (ad set, JSON, replacing the whole object). A field
  the object type does not take is error 100; ``api_locked`` campaigns (and their ad sets and ads) answer
  error 100 "Advantage+ ... cannot be updated"; ``write_failure`` forces an error without applying,
  ``answer_after_apply`` applies and then answers that HTTP status (a lost response). Every update is kept in
  ``updates``.
- A window longer than ``max_days`` is error 1/99 "Please reduce the amount of data" (HTTP
  ``too_much_status``); ``rate_limit_code`` answers every job start with that throttling error. Every answer
  carries the usage headers with ``usage_pct`` and ``regain_minutes``.

``docs_sample()`` is the committed fixture's account (``fixture_origin: docs``). Without an account the fake
serves two campaign-country rows a day for any ad account (``connector:contract``); ``next_host`` points
the next results page at that host (the contract's egress probe); ``status`` forces an HTTP error.
"""

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Final
from urllib.parse import parse_qs, urlencode, urlsplit

from mia.connectors.base.http import Request, Response
from mia.connectors.meta_ads.connector import API_HOST, API_VERSION, DOCS_TOKEN
from mia.connectors.meta_ads.insights import (
    CAMPAIGN_COUNTRY_DAILY,
    CONVERSIONS_DAILY,
    SKAN_DAILY,
)
from mia.connectors.meta_ads.throttle import ACCOUNT_HEADER, BUC_HEADER, INSIGHTS_HEADER

JSON: Final = {"Content-Type": "application/json; charset=UTF-8"}
DOCS_ACCOUNT: Final = "123456789012345"
CAMPAIGN_IOS: Final = "120210000000000111"
CAMPAIGN_ANDROID: Final = "120210000000000222"
CAMPAIGN_SKY: Final = "120210000000000333"
IOS_STORE_URL: Final = "https://apps.apple.com/app/id1500000001"
ANDROID_STORE_URL: Final = "https://play.google.com/store/apps/details?id=com.example.magicweather"
SKY_STORE_URL: Final = "https://play.google.com/store/apps/details?id=com.example.pocketsky"
CONTRACT_CAMPAIGN: Final = "120200000000000001"
ADSET_IOS: Final = "120210000000001111"
ADSET_ANDROID: Final = "120210000000002222"
ADSET_SKY: Final = "120210000000003333"
AD_IOS: Final = "120210000000011111"
OBJECT_FIELDS: Final = {
    "campaign": frozenset({"id", "name", "account_id", "status", "effective_status", "configured_status",
                           "objective", "buying_type", "bid_strategy", "daily_budget", "lifetime_budget",
                           "spend_cap", "smart_promotion_type", "advantage_state_info", "promoted_object",
                           "special_ad_categories", "is_skadnetwork_attribution", "start_time", "stop_time",
                           "created_time", "updated_time"}),
    "adset": frozenset({"id", "name", "account_id", "campaign_id", "status", "effective_status",
                        "configured_status", "daily_budget", "lifetime_budget", "bid_amount", "bid_strategy",
                        "bid_constraints", "billing_event", "optimization_goal", "promoted_object",
                        "attribution_spec", "targeting", "learning_stage_info", "start_time", "end_time",
                        "created_time", "updated_time"}),
    "ad": frozenset({"id", "name", "account_id", "campaign_id", "adset_id", "status", "effective_status",
                     "configured_status", "creative", "created_time", "updated_time"}),
}  # fmt: skip
"""The fields each Graph object type has (a request for another one is error 100)."""
WRITABLE: Final = {
    "campaign": frozenset({"status", "daily_budget"}),
    "adset": frozenset({"status", "daily_budget", "bid_amount", "bid_constraints", "targeting"}),
    "ad": frozenset({"status"}),
}
"""The update fields the fake takes per object type (the ones MIA writes)."""
JSON_FIELDS: Final = frozenset({"bid_constraints", "targeting"})
CAMPAIGN_IDS_STREAM: Final = "campaign_ids"
FIRST_RUN: Final = 6000000000001


@dataclass
class FakeAccount:
    account_id: str = DOCS_ACCOUNT
    name: str = "MagicWeather Meta"
    currency: str = "USD"
    time_zone: str = "America/Los_Angeles"
    status: int = 1
    campaigns: list[dict[str, Any]] = field(default_factory=list)
    rows: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    """Stream name → Meta insights rows (one campaign day each, with ``date_start``/``date_stop``)."""
    adsets: list[dict[str, Any]] = field(default_factory=list)
    ads: list[dict[str, Any]] = field(default_factory=list)
    activities: list[dict[str, Any]] = field(default_factory=list)


def _day(d: str, **values: Any) -> dict[str, Any]:
    return {"date_start": d, "date_stop": d, **values}


def docs_sample() -> FakeAccount:
    """The documented sample: three campaigns, campaign-country, conversion and SKAN days 2026-01-05..07."""
    install = "mobile_app_install"
    purchase = "app_custom_event.fb_mobile_purchase"
    return FakeAccount(
        campaigns=[
            {"id": CAMPAIGN_IOS, "name": "MW iOS installs", "objective": "OUTCOME_APP_PROMOTION",
             "account_id": DOCS_ACCOUNT, "status": "ACTIVE", "effective_status": "ACTIVE",
             "buying_type": "AUCTION", "bid_strategy": "LOWEST_COST_WITHOUT_CAP", "daily_budget": "5000",
             "smart_promotion_type": "SMART_APP_PROMOTION",
             "advantage_state_info": {"advantage_state": "ADVANTAGE_PLUS_APP",
                                      "advantage_budget_state": "ADVANTAGE_BUDGET_ENABLED"},
             "promoted_object": {"application_id": "910000000000001",
                                 "object_store_url": IOS_STORE_URL},
             "created_time": "2025-12-01T09:00:00-0800", "updated_time": "2026-01-05T10:15:00-0800"},
            {"id": CAMPAIGN_ANDROID, "name": "MW Android purchases", "objective": "OUTCOME_APP_PROMOTION",
             "account_id": DOCS_ACCOUNT, "status": "ACTIVE", "effective_status": "ACTIVE",
             "buying_type": "AUCTION", "smart_promotion_type": "GUIDED_CREATION",
             "advantage_state_info": {"advantage_state": "DISABLED"},
             "created_time": "2025-12-02T09:00:00-0800", "updated_time": "2026-01-06T08:00:00-0800"},
            {"id": CAMPAIGN_SKY, "name": "PocketSky Android", "objective": "OUTCOME_APP_PROMOTION",
             "account_id": DOCS_ACCOUNT, "status": "PAUSED", "effective_status": "PAUSED",
             "created_time": "2025-11-20T09:00:00-0800", "updated_time": "2026-01-07T07:00:00-0800"},
        ],
        adsets=[
            {"id": ADSET_IOS, "name": "MW iOS US", "account_id": DOCS_ACCOUNT, "campaign_id": CAMPAIGN_IOS,
             "status": "ACTIVE", "effective_status": "ACTIVE", "billing_event": "IMPRESSIONS",
             "optimization_goal": "APP_INSTALLS",
             "promoted_object": {"application_id": "910000000000001", "object_store_url": IOS_STORE_URL},
             "targeting": {"geo_locations": {"countries": ["US", "TR"]},
                           "targeting_automation": {"advantage_audience": 1}},
             "learning_stage_info": {"status": "SUCCESS"},
             "created_time": "2025-12-01T09:05:00-0800", "updated_time": "2026-01-05T10:15:00-0800"},
            {"id": ADSET_ANDROID, "name": "MW Android US", "account_id": DOCS_ACCOUNT,
             "campaign_id": CAMPAIGN_ANDROID, "status": "ACTIVE", "effective_status": "ACTIVE",
             "daily_budget": "2550", "bid_amount": "150", "bid_strategy": "LOWEST_COST_WITH_BID_CAP",
             "billing_event": "IMPRESSIONS", "optimization_goal": "OFFSITE_CONVERSIONS",
             "promoted_object": {"application_id": "910000000000002", "object_store_url": ANDROID_STORE_URL,
                                 "custom_event_type": "PURCHASE"},
             "attribution_spec": [{"event_type": "CLICK_THROUGH", "window_days": 7}],
             "targeting": {"geo_locations": {"countries": ["us"]}, "age_min": 18},
             "learning_stage_info": {"status": "LEARNING"},
             "created_time": "2025-12-02T09:05:00-0800", "updated_time": "2026-01-06T08:00:00-0800"},
            {"id": ADSET_SKY, "name": "PocketSky GB", "account_id": DOCS_ACCOUNT, "campaign_id": CAMPAIGN_SKY,
             "status": "PAUSED", "effective_status": "CAMPAIGN_PAUSED", "daily_budget": "1000",
             "bid_strategy": "LOWEST_COST_WITH_MIN_ROAS", "bid_constraints": {"roas_average_floor": 15000},
             "optimization_goal": "VALUE",
             "promoted_object": {"application_id": "910000000000003", "object_store_url": SKY_STORE_URL,
                                 "custom_event_type": "PURCHASE"},
             "targeting": {"geo_locations": {"countries": ["GB"]}},
             "created_time": "2025-11-20T09:05:00-0800", "updated_time": "2026-01-07T07:00:00-0800"},
        ],
        ads=[
            {"id": AD_IOS, "name": "MW iOS video 1", "account_id": DOCS_ACCOUNT, "campaign_id": CAMPAIGN_IOS,
             "adset_id": ADSET_IOS, "status": "ACTIVE", "effective_status": "ACTIVE",
             "creative": {"id": "120210000000099999"},
             "created_time": "2025-12-01T09:10:00-0800", "updated_time": "2025-12-01T09:10:00-0800"},
        ],
        activities=[
            {"event_time": "2026-01-05T18:15:00+0000", "event_type": "update_campaign_budget",
             "translated_event_type": "Campaign budget updated", "object_type": "CAMPAIGN_GROUP",
             "object_id": CAMPAIGN_IOS, "object_name": "MW iOS installs", "actor_id": "100000000000777",
             "actor_name": "Owner Person", "application_id": "119211728144504",
             "application_name": "Ads Manager",
             "extra_data": json.dumps({"old_value": 4000, "new_value": 5000, "currency": "USD"}),
             "date_time_in_timezone": "01/05/2026 at 10:15 AM"},
            {"event_time": "2026-01-06T16:00:00+0000", "event_type": "update_ad_set_bid_amount",
             "translated_event_type": "Ad set bid amount updated", "object_type": "CAMPAIGN",
             "object_id": ADSET_ANDROID, "object_name": "MW Android US", "actor_id": "100000000000777",
             "actor_name": "Owner Person", "application_id": "910000000000999",
             "application_name": "Owner's Marketing API app",
             "extra_data": json.dumps({"old_value": 100, "new_value": 150}),
             "date_time_in_timezone": "01/06/2026 at 8:00 AM"},
            {"event_time": "2026-01-07T07:30:00+0000", "event_type": "update_ad_set_run_status",
             "translated_event_type": "Ad set run status updated", "object_type": "CAMPAIGN",
             "object_id": ADSET_SKY, "object_name": "PocketSky GB", "actor_id": "100000000000888",
             "actor_name": "Other Person", "application_id": "119211728144504",
             "application_name": "Ads Manager",
             "extra_data": json.dumps({"old_value": "Active", "new_value": "Paused"}),
             "date_time_in_timezone": "01/06/2026 at 11:30 PM"},
            {"event_time": "2026-01-07T15:00:00+0000", "event_type": "create_ad",
             "translated_event_type": "Ad created", "object_type": "ADGROUP", "object_id": AD_IOS,
             "object_name": "MW iOS video 1", "actor_id": "100000000000777", "actor_name": "Owner Person",
             "application_id": "119211728144504", "application_name": "Ads Manager",
             "date_time_in_timezone": "01/07/2026 at 7:00 AM"},
        ],
        rows={
            CAMPAIGN_COUNTRY_DAILY.name: [
                _day("2026-01-05", campaign_id=CAMPAIGN_IOS, country="US", account_currency="USD",
                     spend="12.34", impressions="1500", clicks="40",
                     actions=[{"action_type": "link_click", "value": "40"},
                              {"action_type": install, "value": "7"}]),
                _day("2026-01-05", campaign_id=CAMPAIGN_IOS, country="TR", account_currency="USD",
                     spend="1.5", impressions="300"),
                _day("2026-01-06", campaign_id=CAMPAIGN_ANDROID, country="US", account_currency="USD",
                     spend="20.00", impressions="2100", clicks="55",
                     actions=[{"action_type": install, "value": "9"}]),
                _day("2026-01-06", campaign_id=CAMPAIGN_SKY, country="GB", account_currency="USD",
                     spend="3.1", impressions="400", clicks="12",
                     actions=[{"action_type": install, "value": "2"}]),
                _day("2026-01-07", campaign_id=CAMPAIGN_ANDROID, country="unknown", account_currency="USD",
                     spend="0.01", impressions="3"),
            ],
            CONVERSIONS_DAILY.name: [
                _day("2026-01-05", campaign_id=CAMPAIGN_IOS, account_currency="USD",
                     actions=[{"action_type": install, "value": "7", "1d_click": "5", "7d_click": "6",
                               "28d_click": "7", "1d_view": "1"}]),
                _day("2026-01-06", campaign_id=CAMPAIGN_ANDROID, account_currency="USD",
                     actions=[{"action_type": install, "value": "9", "1d_click": "8", "7d_click": "9"},
                              {"action_type": purchase, "value": "2", "7d_click": "2"}],
                     action_values=[{"action_type": purchase, "value": "19.98", "7d_click": "19.98"}]),
                _day("2026-01-06", campaign_id=CAMPAIGN_SKY, account_currency="USD",
                     actions=[{"action_type": install, "value": "2", "1d_click": "2"}]),
            ],
            SKAN_DAILY.name: [
                _day("2026-01-05", campaign_id=CAMPAIGN_IOS, skan_campaign_id="12", skan_conversion_id="3",
                     actions=[{"action_type": install, "value": "4"}]),
                _day("2026-01-06", campaign_id=CAMPAIGN_IOS, skan_campaign_id="12", skan_conversion_id="0",
                     actions=[{"action_type": install, "value": "2"}]),
            ],
        },
    )  # fmt: skip


def docs_credential() -> dict[str, str]:
    return {"access_token": DOCS_TOKEN, "ad_account_id": f"act_{DOCS_ACCOUNT}"}


@dataclass
class Job:
    account: str
    stream: str
    since: date
    until: date
    campaigns: list[str] | None
    polls: int = 0


def _error(status: int, code: int, message: str, subcode: int | None = None) -> Response:
    error: dict[str, Any] = {"message": message, "type": "OAuthException", "code": code,
                             "fbtrace_id": "AfakeTrace"}  # fmt: skip
    if subcode is not None:
        error["error_subcode"] = subcode
    return Response(status, {"error": error}, JSON)


@dataclass
class FakeMetaApi:
    accounts: list[FakeAccount] = field(default_factory=list)
    token: str = DOCS_TOKEN
    status: int = 200
    next_host: str | None = None
    running_polls: int = 1
    page_size: int = 2
    max_days: int | None = None
    too_much_status: int = 400
    fail_campaigns_over: int | None = None
    rate_limit_code: int | None = None
    usage_pct: float = 3.0
    regain_minutes: int = 0
    permissions: tuple[str, ...] = ("ads_read",)
    seen: list[str] = field(default_factory=list)
    headers_seen: list[dict[str, str]] = field(default_factory=list)
    reports: list[tuple[str, str, str, list[str] | None]] = field(default_factory=list)
    """Every job started: (stream, since, until, campaigns)."""
    jobs: dict[str, Job] = field(default_factory=dict)
    api_locked: frozenset[str] = frozenset()
    """Campaign IDs Meta does not let the API update (with their ad sets and ads)."""
    write_failure: tuple[int, int, int | None, str] | None = None
    """(HTTP status, code, subcode, message) answered to every update, nothing applied."""
    answer_after_apply: int | None = None
    """Apply the update, then answer this HTTP status (the response is lost to the caller)."""
    updates: list[tuple[str, dict[str, str]]] = field(default_factory=list)
    """Every update request: (object id, form fields)."""

    @staticmethod
    def window_of(url: str) -> tuple[str, str] | None:
        values = parse_qs(urlsplit(url).query).get("time_range")
        if not values:
            return None
        window = json.loads(values[0])
        return str(window["since"]), str(window["until"])

    def account(self, account_id: str) -> FakeAccount | None:
        if not self.accounts:  # the contract: any ad account
            return FakeAccount(account_id=account_id, name="Contract account")
        return next((a for a in self.accounts if a.account_id == account_id), None)

    def _headers(self, account_id: str | None, regain: int = 0) -> dict[str, str]:
        pct = self.usage_pct
        insights = {"app_id_util_pct": pct, "acc_id_util_pct": pct, "ads_api_access_tier": "standard_access"}
        buc = {account_id or "0": [{"type": "ads_insights", "call_count": pct, "total_cputime": pct,
                                    "total_time": pct, "estimated_time_to_regain_access": regain,
                                    "ads_api_access_tier": "standard_access"}]}  # fmt: skip
        return {
            **JSON,
            INSIGHTS_HEADER: json.dumps(insights),
            BUC_HEADER: json.dumps(buc),
            ACCOUNT_HEADER: json.dumps({"acc_id_util_pct": pct, "reset_time_duration": 0}),
        }

    def _ok(self, body: Mapping[str, Any], account_id: str | None = None) -> Response:
        return Response(200, dict(body), self._headers(account_id))

    async def __call__(self, request: Request) -> Response:
        self.seen.append(request.url)
        self.headers_seen.append(dict(request.headers))
        if self.status != 200:
            return Response(self.status, {"error": "fake"}, JSON)
        parts = urlsplit(request.url)
        query = {k: v[0] for k, v in parse_qs(parts.query).items()}
        if request.headers.get("Authorization") != f"Bearer {self.token}":
            return _error(400, 190, "Error validating access token: the session is invalid.", 460)
        prefix = f"/{API_VERSION}/"
        if not parts.path.startswith(prefix):
            return _error(400, 2635, "Unsupported API version")
        path = parts.path[len(prefix) :].split("/")
        if path == ["me", "permissions"]:
            return self._ok({"data": [{"permission": p, "status": "granted"} for p in self.permissions]})
        if path[0].startswith("act_"):
            return self._account_call(request, path, query)
        if path[0].isdigit() and path[0] in self.jobs:
            return self._job_call(path, query, parts.path)
        if len(path) == 1 and path[0].isdigit() and request.method == "GET":
            return self._object(path[0], query)
        if len(path) == 1 and path[0].isdigit() and request.method == "POST":
            return self._update(path[0], request.content)
        return _error(400, 100, "Unsupported get request.", 33)

    def _account_call(self, request: Request, path: list[str], query: dict[str, str]) -> Response:
        account_id = path[0].removeprefix("act_")
        account = self.account(account_id)
        if account is None or "ads_read" not in self.permissions:
            return _error(400, 100, f"Unsupported get request. Object with ID '{path[0]}' does not exist, "
                          "cannot be loaded due to missing permissions.", 33)  # fmt: skip
        if len(path) == 1 and request.method == "GET":
            return self._ok({"id": path[0], "name": account.name, "currency": account.currency,
                             "timezone_name": account.time_zone, "account_status": account.status},
                            account_id)  # fmt: skip
        if path[1:] == ["campaigns"] and request.method == "GET":
            return self._paged(account.campaigns, query, f"/{API_VERSION}/{path[0]}/campaigns", account_id)
        if path[1:] in (["adsets"], ["ads"]) and request.method == "GET":
            rows = account.adsets if path[1] == "adsets" else account.ads
            return self._paged(rows, query, f"/{API_VERSION}/{path[0]}/{path[1]}", account_id)
        if path[1:] == ["activities"] and request.method == "GET":
            return self._activities(account, query, f"/{API_VERSION}/{path[0]}/activities")
        if path[1:] == ["insights"] and request.method == "POST":
            return self._start(account, query)
        return _error(400, 100, "Unsupported request.")

    def _start(self, account: FakeAccount, query: dict[str, str]) -> Response:
        if self.rate_limit_code is not None:
            refused = _error(400, self.rate_limit_code, "There have been too many calls to this ad-account.",
                             2446079 if self.rate_limit_code == 17 else None)  # fmt: skip
            headers = {**self._headers(account.account_id, self.regain_minutes), **refused.headers}
            return Response(refused.status, refused.body, headers)
        window = json.loads(query["time_range"])
        since, until = date.fromisoformat(window["since"]), date.fromisoformat(window["until"])
        if query.get("time_increment") != "1" or query.get("level") != "campaign":
            return _error(400, 100, "Invalid parameter")
        if self.max_days is not None and (until - since).days + 1 > self.max_days:
            return _error(
                self.too_much_status,
                1,
                "Please reduce the amount of data you're asking for, then retry your request",
                99,
            )
        campaigns = None
        if "filtering" in query:
            [rule] = json.loads(query["filtering"])
            campaigns = [str(c) for c in rule["value"]]
        stream = self._stream(query)
        run = str(FIRST_RUN + len(self.jobs))
        self.jobs[run] = Job(account.account_id, stream, since, until, campaigns)
        self.reports.append((stream, since.isoformat(), until.isoformat(), campaigns))
        return self._ok({"report_run_id": run}, account.account_id)

    @staticmethod
    def _stream(query: Mapping[str, str]) -> str:
        breakdowns = json.loads(query.get("breakdowns", "[]"))
        if "country" in breakdowns:
            return CAMPAIGN_COUNTRY_DAILY.name
        if "skan_conversion_id" in breakdowns:
            return SKAN_DAILY.name
        if "action_attribution_windows" in query:
            return CONVERSIONS_DAILY.name
        return CAMPAIGN_IDS_STREAM

    def _rows(self, job: Job) -> list[dict[str, Any]]:
        account = self.account(job.account)
        if account is None:
            raise LookupError(job.account)
        if not self.accounts:  # the contract: two campaign-country rows a day
            days = [job.since + timedelta(d) for d in range((job.until - job.since).days + 1)]
            source = [_day(d.isoformat(), campaign_id=CONTRACT_CAMPAIGN, country=c, spend="1.00",
                           impressions="10", clicks="1") for d in days for c in ("US", "TR")]  # fmt: skip
        elif job.stream == CAMPAIGN_IDS_STREAM:
            source = [r for rows in account.rows.values() for r in rows]
        else:
            source = account.rows.get(job.stream, [])
        rows = [
            r for r in source
            if job.since.isoformat() <= r["date_start"] <= job.until.isoformat()
            and (job.campaigns is None or r["campaign_id"] in job.campaigns)
        ]  # fmt: skip
        if job.stream == CAMPAIGN_IDS_STREAM:
            ids = sorted({(r["campaign_id"], r["date_start"]) for r in rows})
            return [_day(d, campaign_id=c) for c, d in ids]
        return rows

    def _job_call(self, path: list[str], query: dict[str, str], url_path: str) -> Response:
        job = self.jobs[path[0]]
        if len(path) == 1:
            campaigns = {r["campaign_id"] for r in self._rows(job)}
            failed = (
                self.fail_campaigns_over is not None
                and job.stream != CAMPAIGN_IDS_STREAM
                and len(campaigns) > self.fail_campaigns_over
            )
            job.polls += 1
            if job.polls <= self.running_polls:
                status, percent = "Job Running", 50
            else:
                status, percent = ("Job Failed", 0) if failed else ("Job Completed", 100)
            return self._ok({"id": path[0], "async_status": status, "async_percent_completion": percent},
                            job.account)  # fmt: skip
        if path[1:] == ["insights"]:
            return self._paged(self._rows(job), query, url_path, job.account)
        return _error(400, 100, "Unsupported request.")

    def _activities(self, account: FakeAccount, query: dict[str, str], url_path: str) -> Response:
        since, until = int(query.get("since", "0")), int(query.get("until", str(2**40)))

        def epoch(activity: Mapping[str, Any]) -> float:
            return datetime.strptime(str(activity["event_time"]), "%Y-%m-%dT%H:%M:%S%z").timestamp()

        rows = [a for a in account.activities if since <= epoch(a) <= until]
        kept = {k: v for k, v in query.items() if k in ("since", "until")}
        return self._paged(rows, query, url_path, account.account_id, kept)

    def _object(self, object_id: str, query: dict[str, str]) -> Response:
        for account in self.accounts:
            for kind, objects in (("campaign", account.campaigns), ("adset", account.adsets),
                                  ("ad", account.ads)):  # fmt: skip
                found = next((o for o in objects if o.get("id") == object_id), None)
                if found is None:
                    continue
                wanted = [f for f in query.get("fields", "id").split(",") if f]
                unknown = [f for f in wanted if f not in OBJECT_FIELDS[kind]]
                if unknown:
                    return _error(400, 100, f"(#100) Tried accessing nonexisting field ({unknown[0]})")
                body = {f: found[f] for f in wanted if f in found}
                body["id"] = object_id
                if "account_id" in wanted:
                    body["account_id"] = account.account_id
                return self._ok(body, account.account_id)
        return _error(400, 100, f"Unsupported get request. Object with ID '{object_id}' does not exist, "
                      "cannot be loaded due to missing permissions.", 33)  # fmt: skip

    def find(self, object_id: str) -> tuple[FakeAccount, str, dict[str, Any]] | None:
        """(account, object type, object) of a campaign, ad set or ad id."""
        for account in self.accounts:
            for kind, objects in (("campaign", account.campaigns), ("adset", account.adsets),
                                  ("ad", account.ads)):  # fmt: skip
                found = next((o for o in objects if o.get("id") == object_id), None)
                if found is not None:
                    return account, kind, found
        return None

    def _update(self, object_id: str, content: bytes | None) -> Response:
        fields = {k: v[0] for k, v in parse_qs((content or b"").decode("utf-8")).items()}
        self.updates.append((object_id, fields))
        if self.write_failure is not None:
            status, code, subcode, message = self.write_failure
            return _error(status, code, message, subcode)
        found = self.find(object_id)
        if found is None:
            return _error(400, 100, f"Unsupported post request. Object with ID '{object_id}' does not exist, "
                          "cannot be loaded due to missing permissions.", 33)  # fmt: skip
        account, kind, obj = found
        campaign = object_id if kind == "campaign" else str(obj.get("campaign_id"))
        if campaign in self.api_locked:
            return _error(400, 100, "Advantage+ shopping and app campaigns created before v25.0 cannot be "
                          "updated through the Marketing API.", 3858504)  # fmt: skip
        unknown = sorted(set(fields) - WRITABLE[kind])
        if not fields or unknown:
            return _error(400, 100, f"(#100) Invalid parameter {', '.join(unknown) or '(none)'}")
        values: dict[str, Any] = {}
        for name, value in fields.items():
            if name in JSON_FIELDS:
                try:
                    values[name] = json.loads(value)
                except ValueError:
                    return _error(400, 100, f"(#100) {name} is not valid JSON")
            elif name == "status":
                if value not in ("ACTIVE", "PAUSED", "ARCHIVED", "DELETED"):
                    return _error(400, 100, "(#100) Invalid status")
                values[name] = value
            else:
                if not value.isdigit():
                    return _error(400, 100, f"(#100) {name} must be a whole number")
                values[name] = value
        obj.update(values)
        if "status" in values:
            obj["configured_status"] = values["status"]
            obj["effective_status"] = values["status"]
        if self.answer_after_apply is not None:
            return Response(
                self.answer_after_apply, b"upstream connect error", {"Content-Type": "text/plain"}
            )
        return self._ok({"success": True}, account.account_id)

    def _paged(
        self,
        rows: list[dict[str, Any]],
        query: dict[str, str],
        url_path: str,
        account_id: str,
        kept: Mapping[str, str] | None = None,
    ) -> Response:
        limit = min(int(query.get("limit", "25")), self.page_size)
        offset = int(query.get("after", "0"))
        body: dict[str, Any] = {"data": rows[offset : offset + limit]}
        if offset + limit < len(rows):
            after = {**(kept or {}), "limit": str(limit), "after": str(offset + limit)}
            body["paging"] = {
                "cursors": {"before": str(offset), "after": str(offset + limit)},
                "next": f"https://{self.next_host or API_HOST}{url_path}?{urlencode(after)}",
            }
        return self._ok(body, account_id)
