# SPDX-License-Identifier: AGPL-3.0-only
# ruff: noqa: E501 - the documented sample is laid out one object per line group (fmt: skip)

"""A fake Apple Ads Platform API ``v1`` and Apple ID token endpoint for tests.

It is a transport for the base client (``make_client(..., transport=FakeAppleAdsApi(...))``), never a server,
and reaches no network. It answers the way the documented API does:

- ``POST appleid.apple.com/auth/oauth2/token`` (form ``grant_type=client_credentials``, ``client_id``,
  ``client_secret``, ``scope=searchadsorg``) checks the client secret JWT against the uploaded public key of
  the client (``alg=ES256``, ``kid``, ``sub``, ``iss``, ``aud=https://appleid.apple.com``, not expired, less
  than 180 days) and issues a one-hour access token; anything else is HTTP 400 ``invalid_client``.
  ``revoke()`` makes every issued token stale (HTTP 401 on its next use).
- Every API call needs ``Authorization: Bearer <issued token>`` (or ``DOCS_TOKEN``: no credential), else HTTP
  401, and ``X-AP-Context: adAccountId=<id>`` of an account the fake has, else HTTP 403.
- ``GET /v1/acls`` (``{"result": {"acls": [{"roles", "adAccount": {"id", "name", "orgId"}}]}}``) and ``GET
  /v1/ad-accounts/<id>`` (``{"result": {"id", "name", "currency", "timezone", ...}}``), the shape of the
  owner's real account (P11.19). Entities the way the real account answered (P11.20): ``POST
  /v1/campaigns|adgroups|keywords|negative-keywords/query`` with ``filters`` (``{field, operator EQUALS|IN,
  value}`` or ``{field, operator IS_NULL}``), ``sorting`` (``{field, order}``) and ``pagination: {offset,
  pageSize, fetchTotalCount}``, answered ``{"result": [...], "pagination": {"offset", "pageSize",
  "totalCount"}}``; ``sortOrder`` or ``values`` is HTTP 400 ``REQUEST_UNRECOGNIZED_PROPERTY`` (the P11.24
  probe), a keyword or negative keyword query without an ``adGroupId`` condition HTTP 400, ``GET /v1/campaigns`` (any list GET) HTTP 404. ``GET
  /v1/<type>/<id>`` answers ``{"result": {...}}`` (HTTP 404 for an id of another account or type).
- Reports and insights the way the real account answered (P11.21): ``POST /v1/reports/apps/campaigns/query``
  and ``/searchterms/query`` take ``timeRange`` (``start``, ``end``, ``timeZone``, optional ``granularity``
  ``DAILY``, at most 90 days), ``groupBy`` (``countryOrRegion`` or none), ``filters`` (``{field, operator,
  value}``), ``sorting`` (``{field, order}``) and ``pagination: {offset, pageSize}``; an unknown field (the
  v5 ``startTime``/``selector``) is HTTP 400. They answer ``{"result": {"rows": [...]}, "pagination":
  {"offset", "pageSize", "totalCount"}}`` (``result`` is ``{}`` without rows); a row is ``metadata`` (a
  campaign row is the campaign: ``id``, ``promotedObjectId``; a search term row names ``campaignId``,
  ``adGroupId`` and a ``keyword`` object), ``totalMetrics`` and, with ``DAILY``, ``granularMetrics`` with
  every day of the window (a day without metrics carries only its ``date``). Search terms need exactly one
  ``campaignId`` ``EQUALS`` filter, take only ``ORTZ`` and no sort; campaigns sort by ``id`` only. ``POST
  /v1/insights/apps/impression-share/query`` (UTC, ``DAILY``, at most 30 days, a ``promotedObjectId``
  filter required, rows with ``day``) and ``POST /v1/insights/apps/search-term-popularity/query``
  (``WEEKLY_SUN_SAT``, rows whose ``week`` Sunday is in the range, optional fields only when asked for in
  ``fields``, no ``totalCount``). The change history (P11.22): ``POST /v1/change-history/query`` needs an
  ``eventTime`` ``BETWEEN`` (UTC, both ends inclusive) and an ``entityType`` filter of one domain, answers the
  events newest first unless sorted ``ASC`` (``metas`` with ``detailId`` and the object's meta, no fields)
  with ``pagination.totalCount``; ``GET /v1/change-history/<detailId>`` answers the object's changed fields
  (``details[].changes[]`` with ``oldValues``/``newValues`` lists).
- Entities carry the fields the owner's real account answered (P11.25): a campaign ``promotedObjectId``,
  ``dailyBudget: {value: {amount, currency}}`` and ``targeting.countryOrRegion.include``, an ad group a
  ``bidStrategy`` object (``bidStrategyType``, ``bid``), a keyword ``bid``. Campaign-level negative keywords
  have no ``adGroupId``.
- Writes (P9.08, Platform API shape P11.23, field names P11.26): ``PUT /v1/campaigns/<id>`` (``status``,
  ``dailyBudget: {value: {amount, currency}}``, ``targeting: {countryOrRegion: {include}}``), ``PUT
  /v1/adgroups/<id>`` (``status``, ``bidStrategy: {bidStrategyType: MANUAL_CPT, bid}``; another strategy
  type is HTTP 400), ``PUT /v1/keywords/<id>`` (``status``, ``bid``), the fields themselves merged into the
  object (a ``campaign`` wrapper, the legacy ``dailyBudgetAmount``, ``countriesOrRegions``,
  ``defaultBidAmount`` and ``bidAmount`` or any other field is HTTP 400); a campaign or ad group ``status``
  write also sets the derived ``servingStatus`` and ``displayStatus`` the way the seeded records hold them
  (``PAUSED`` gives ``NOT_RUNNING``/``PAUSED``, ``ENABLED`` gives ``RUNNING``/``RUNNING``, P24.89); ``POST /v1/keywords|negative-keywords/bulk-create`` (``data`` names ``campaignId`` and,
  for a keyword or an ad group's negative keyword, ``adGroupId``) and ``.../bulk-update`` (``data`` ``{id,
  status}``), ``{"items": [{"correlationId", "data"}]}``; the v5 nested paths (``/adgroups/<id>/keywords``)
  are HTTP 404 and a ``{"data": [...]}`` body HTTP 400; a created keyword's bid is ``bid``. A bulk create answers ``{"result": [{correlationId,
  data | error}]}``, an ``error`` per refused item (``refuse_texts`` or a keyword the parent has), so a bulk
  call can apply only in part; a bulk update applies all or nothing. A wrong status or currency is HTTP 400; ``write_failure`` forces an error without applying, ``answer_after_apply`` applies
  and then answers that HTTP status (a lost response). Every write is kept in ``writes``.
- ``rate_remaining`` adds ``RateLimit-Remaining``/``RateLimit-Reset`` to every answer.

``docs_sample()`` is the committed fixture's account (``fixture_origin: docs``). Without an account the fake
serves two campaign-country rows a day for any ad account (``connector:contract``); ``redirect_host``
answers every request with a redirect to that host (the contract's egress probe); ``status`` forces an HTTP
error.
"""

import base64
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any, Final
from urllib.parse import parse_qs, urlsplit

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

from mia.connectors.apple_ads.connector import API_HOST, API_VERSION, CONTEXT_HEADER, DOCS_TOKEN, NO_ACCOUNT
from mia.connectors.apple_ads.token import AUDIENCE, TOKEN_HOST
from mia.connectors.base.http import Request, Response

JSON: Final = {"Content-Type": "application/json"}
KEYWORDS: Final = "keywords"
NEGATIVES: Final = "negative-keywords"
BULK: Final = ("bulk-create", "bulk-update")
ENTITY_QUERIES: Final = ("campaigns", "adgroups", KEYWORDS, NEGATIVES)
ENTITY_FILTER_KEYS: Final = frozenset({"field", "operator", "value"})
DOCS_ACCOUNT: Final = NO_ACCOUNT
CAMPAIGN_IOS: Final = "1100000001"
CAMPAIGN_SKY: Final = "1100000003"
ADGROUP_IOS: Final = "1200000001"
ADGROUP_SKY: Final = "1200000003"
KEYWORD_WEATHER: Final = "1300000001"
KEYWORD_RADAR: Final = "1300000002"
NEGATIVE_FREE: Final = "1400000001"
NEGATIVE_NEWS: Final = "1400000002"
ADAM_WEATHER: Final = "1500000001"
ADAM_SKY: Final = "1500000003"
CONTRACT_CAMPAIGN: Final = "1100000999"
USER_OWNER: Final = "7000000001"
USER_API: Final = "7000000002"
USER_OTHER: Final = "7000000003"
AUDIT_QUERY: Final = "change-history/query"
AUDIT_DOMAIN: Final = frozenset({"CAMPAIGN", "ADGROUP", "KEYWORD", "NEGATIVEKEYWORD", "AD", "CREATIVE", "PRODUCTPAGE",
                                 "ADACCOUNT"})  # fmt: skip
AUDIT_OTHER_DOMAINS: Final = frozenset({"BUDGETORDER", "ORG", "USER"})
DOCS_CLIENT_ID: Final = "SEARCHADS.11111111-2222-3333-4444-555555555555"
DOCS_TEAM_ID: Final = "SEARCHADS.11111111-2222-3333-4444-555555555555"
DOCS_KEY_ID: Final = "66666666-7777-8888-9999-000000000000"
CONTRACT_ADAM: Final = "1500000999"
REPORT_MAX_DAYS: Final = 90
SHARE_MAX_DAYS: Final = 30
REPORT_QUERIES: Final = ("reports/apps/campaigns/query", "reports/apps/searchterms/query")
SHARE_QUERY: Final = "insights/apps/impression-share/query"
POPULARITY_QUERY: Final = "insights/apps/search-term-popularity/query"
SEARCH_TERM_KEYS: Final = frozenset({"campaignId", "adGroupId", "keywordId", "keyword", "matchType", "searchTermText",
                                     "searchTermSource", "countryOrRegion"})  # fmt: skip
REPORT_FIELDS: Final = frozenset(
    {"timeRange", "filters", "sorting", "pagination", "fields", "groupBy", "options"}
)
SHARE_FIELDS: Final = frozenset({"timeRange", "filters", "sorting", "pagination", "options", "fields"})
POPULARITY_FIELDS: Final = frozenset({"timeRange", "filters", "sorting", "pagination", "fields"})
MAX_SECRET_LIFETIME: Final = timedelta(days=180)


def _change(field: str, old: object, new: object) -> dict[str, Any]:
    """One changed field of a change history detail: Apple lists the values (none when there was none)."""

    def values(value: object) -> list[object]:
        return [] if value is None else value if isinstance(value, list) else [value]

    return {"field": field, "oldValues": values(old), "newValues": values(new)}


def _merge(obj: dict[str, Any], changes: Mapping[str, Any]) -> None:
    """An update's fields merged into the object: a nested object changes only the keys it names."""
    for name, value in changes.items():
        if isinstance(value, Mapping) and isinstance(obj.get(name), dict) and "amount" not in value:
            _merge(obj[name], value)
        else:
            obj[name] = value


def _usd(amount: str) -> dict[str, str]:
    return {"amount": amount, "currency": "USD"}


@dataclass
class FakeAccount:
    account_id: str = DOCS_ACCOUNT
    name: str = "MagicWeather Apple Ads"
    currency: str = "USD"
    time_zone: str = "America/Los_Angeles"
    roles: list[str] = field(default_factory=lambda: ["API Account Read Only"])
    campaigns: list[dict[str, Any]] = field(default_factory=list)
    adgroups: list[dict[str, Any]] = field(default_factory=list)
    keywords: list[dict[str, Any]] = field(default_factory=list)
    negatives: list[dict[str, Any]] = field(default_factory=list)
    """Negative keywords: ``campaignId`` and, at ad group level, ``adGroupId``."""
    perf: list[dict[str, Any]] = field(default_factory=list)
    """Campaign-country days: ``campaignId``, ``countryOrRegion``, ``date`` and the day's metrics."""
    search_terms: list[dict[str, Any]] = field(default_factory=list)
    impression_share: list[dict[str, Any]] = field(default_factory=list)
    popularity: list[dict[str, Any]] = field(default_factory=list)
    audit: list[dict[str, Any]] = field(default_factory=list)


def docs_sample() -> FakeAccount:
    """The documented sample: two campaigns (MagicWeather, PocketSky), report days 2026-01-05..07."""
    return FakeAccount(
        campaigns=[
            {"id": int(CAMPAIGN_IOS), "adAccountId": int(DOCS_ACCOUNT), "name": "MW US search",
             "promotedObjectId": int(ADAM_WEATHER), "dailyBudget": {"value": _usd("50")}, "budgetAmount": None,
             "targeting": {"countryOrRegion": {"include": ["US", "TR"]}}, "status": "ENABLED", "servingStatus": "RUNNING",
             "displayStatus": "RUNNING", "adChannelType": "SEARCH", "supplySources": ["APPSTORE_SEARCH_RESULTS"],
             "billingEvent": "TAPS", "paymentModel": "LOC", "deleted": False,
             "startTime": "2025-12-01T00:00:00.000", "modificationTime": "2026-01-05T18:15:00.000"},
            {"id": int(CAMPAIGN_SKY), "adAccountId": int(DOCS_ACCOUNT), "name": "PocketSky GB",
             "promotedObjectId": int(ADAM_SKY), "dailyBudget": {"value": _usd("10")},
             "targeting": {"countryOrRegion": {"include": ["GB"]}},
             "status": "PAUSED", "servingStatus": "NOT_RUNNING", "displayStatus": "PAUSED",
             "adChannelType": "SEARCH", "supplySources": ["APPSTORE_SEARCH_RESULTS"], "billingEvent": "TAPS",
             "paymentModel": "LOC", "deleted": False, "startTime": "2025-11-20T00:00:00.000",
             "modificationTime": "2026-01-07T07:30:00.000"},
        ],
        adgroups=[
            {"id": int(ADGROUP_IOS), "campaignId": int(CAMPAIGN_IOS), "adAccountId": int(DOCS_ACCOUNT),
             "name": "MW exact", "status": "ENABLED", "servingStatus": "RUNNING", "displayStatus": "RUNNING",
             "bidStrategy": {"bidStrategyType": "MANUAL_CPT", "bid": _usd("1.50")}, "automatedKeywordsOptIn": False,
             "pricingModel": "CPC", "targetingDimensions": {"deviceClass": {"included": ["IPHONE"]}},
             "deleted": False, "modificationTime": "2026-01-02T10:00:00.000"},
            {"id": int(ADGROUP_SKY), "campaignId": int(CAMPAIGN_SKY), "adAccountId": int(DOCS_ACCOUNT),
             "name": "PocketSky discovery", "status": "PAUSED", "servingStatus": "NOT_RUNNING",
             "displayStatus": "PAUSED", "bidStrategy": {"bidStrategyType": "MAX_CONVERSIONS", "bid": _usd("1.00")},
             "cpaGoal": _usd("4.00"), "automatedKeywordsOptIn": True, "pricingModel": "CPC",
             "deleted": False, "modificationTime": "2026-01-07T07:30:00.000"},
        ],
        keywords=[
            {"id": int(KEYWORD_WEATHER), "adGroupId": int(ADGROUP_IOS), "campaignId": int(CAMPAIGN_IOS),
             "adAccountId": int(DOCS_ACCOUNT), "text": "weather app", "matchType": "EXACT",
             "status": "ACTIVE", "bid": _usd("2.10"), "deleted": False,
             "modificationTime": "2026-01-06T16:00:00.000"},
            {"id": int(KEYWORD_RADAR), "adGroupId": int(ADGROUP_IOS), "campaignId": int(CAMPAIGN_IOS),
             "adAccountId": int(DOCS_ACCOUNT), "text": "rain radar", "matchType": "BROAD",
             "status": "PAUSED", "deleted": False, "modificationTime": "2026-01-07T15:00:00.000"},
        ],
        negatives=[
            {"id": int(NEGATIVE_FREE), "campaignId": int(CAMPAIGN_IOS), "adAccountId": int(DOCS_ACCOUNT),
             "text": "free weather", "matchType": "BROAD", "status": "ACTIVE", "deleted": False},
            {"id": int(NEGATIVE_NEWS), "campaignId": int(CAMPAIGN_IOS), "adGroupId": int(ADGROUP_IOS),
             "adAccountId": int(DOCS_ACCOUNT), "text": "weather news", "matchType": "EXACT",
             "status": "ACTIVE", "deleted": False},
        ],
        perf=[
            {"campaignId": int(CAMPAIGN_IOS), "countryOrRegion": "US", "date": "2026-01-05", "impressions": 1200,
             "taps": 60, "totalInstalls": 20, "tapInstalls": 18, "viewInstalls": 2, "totalNewDownloads": 17,
             "totalRedownloads": 3, "localSpend": _usd("30.50")},
            {"campaignId": int(CAMPAIGN_IOS), "countryOrRegion": "TR", "date": "2026-01-05", "impressions": 200,
             "taps": 5, "totalInstalls": 1, "tapInstalls": 1, "viewInstalls": 0, "localSpend": _usd("1.25")},
            {"campaignId": int(CAMPAIGN_IOS), "countryOrRegion": "US", "date": "2026-01-06", "impressions": 1100,
             "taps": 55, "totalInstalls": 18, "tapInstalls": 17, "viewInstalls": 1, "localSpend": _usd("28.00")},
            {"campaignId": int(CAMPAIGN_SKY), "countryOrRegion": "GB", "date": "2026-01-06", "impressions": 300,
             "taps": 9, "totalInstalls": 2, "tapInstalls": 2, "viewInstalls": 0, "localSpend": _usd("4.10")},
            {"campaignId": int(CAMPAIGN_IOS), "countryOrRegion": "US", "date": "2026-01-07", "impressions": 900,
             "taps": 40, "localSpend": _usd("20.00")},
        ],
        search_terms=[
            {"campaignId": int(CAMPAIGN_IOS), "adGroupId": int(ADGROUP_IOS), "keywordId": int(KEYWORD_WEATHER),
             "keyword": "weather app", "matchType": "EXACT", "searchTermText": "weather app",
             "searchTermSource": "TARGETED", "countryOrRegion": "US", "date": "2026-01-05",
             "impressions": 800, "taps": 40, "totalInstalls": 15, "tapInstalls": 14, "viewInstalls": 1,
             "localSpend": _usd("21.00")},
            {"campaignId": int(CAMPAIGN_IOS), "adGroupId": int(ADGROUP_IOS), "keywordId": int(KEYWORD_WEATHER),
             "keyword": "weather app", "matchType": "EXACT", "searchTermText": None,
             "searchTermSource": "TARGETED", "countryOrRegion": "US", "date": "2026-01-05",
             "impressions": 400, "taps": 20, "totalInstalls": 5, "tapInstalls": 4, "viewInstalls": 1,
             "localSpend": _usd("9.50")},
            {"campaignId": int(CAMPAIGN_SKY), "adGroupId": int(ADGROUP_SKY), "keywordId": None,
             "searchTermText": "sky map", "searchTermSource": "AUTO", "countryOrRegion": "GB",
             "date": "2026-01-06", "impressions": 300, "taps": 9, "totalInstalls": 2, "tapInstalls": 2,
             "viewInstalls": 0, "localSpend": _usd("4.10")},
        ],
        impression_share=[
            {"day": "2026-01-05", "promotedObjectId": ADAM_WEATHER, "appName": "MagicWeather",
             "countryOrRegion": "US", "searchTerm": "weather app", "lowImpressionShare": 0.21,
             "highImpressionShare": 0.21, "rank": 1, "searchPopularity1to5": 4},
            {"day": "2026-01-05", "promotedObjectId": ADAM_SKY, "appName": "PocketSky", "countryOrRegion": "GB",
             "searchTerm": "sky map", "lowImpressionShare": 0.05, "highImpressionShare": 0.05, "rank": 6,
             "searchPopularity1to5": 2},
            {"day": "2026-01-06", "promotedObjectId": ADAM_WEATHER, "appName": "MagicWeather",
             "countryOrRegion": "US", "searchTerm": "rain radar", "lowImpressionShare": 0.91,
             "highImpressionShare": 1, "rank": 2, "searchPopularity1to5": 3},
        ],
        popularity=[
            {"week": "2026-01-04", "countryOrRegion": "US", "genre": "PRODUCTIVITY_UTILITIES",
             "searchTerm": "weather app", "rankInGenre": 1, "searchPopularityInGenre": 97,
             "searchPopularity1to5": 5, "searchPopularity1to100": 88},
            {"week": "2026-01-04", "countryOrRegion": "US", "genre": "PRODUCTIVITY_UTILITIES",
             "searchTerm": "rain radar", "rankInGenre": 2, "searchPopularityInGenre": 70,
             "searchPopularity1to5": 4, "searchPopularity1to100": 61},
            {"week": "2026-01-04", "countryOrRegion": "TR", "genre": "PRODUCTIVITY_UTILITIES",
             "searchTerm": "hava durumu", "rankInGenre": 1, "searchPopularityInGenre": 99,
             "searchPopularity1to5": 5, "searchPopularity1to100": 90},
            {"week": "2026-01-04", "countryOrRegion": "GB", "genre": "EDUCATION", "searchTerm": "sky map",
             "rankInGenre": 3, "searchPopularityInGenre": 52, "searchPopularity1to5": 3,
             "searchPopularity1to100": 40},
            {"week": "2026-01-11", "countryOrRegion": "US", "genre": "PRODUCTIVITY_UTILITIES",
             "searchTerm": "weather app", "rankInGenre": 1, "searchPopularityInGenre": 96,
             "searchPopularity1to5": 5, "searchPopularity1to100": 87},
        ],
        audit=[
            # the change history in the real shape (P11.22): one event per transaction and entity type, each
            # changed object with its current meta and (served only by its detail) its changed fields
            {"transactionId": "0a000001-0000-4000-8000-000000000001", "eventTime": "2026-01-05T18:15:00.000",
             "userType": "CUSTOMER", "modifiedBy": USER_OWNER, "eventType": "UPDATE", "entityType": "Campaign",
             "metas": [{"id": CAMPAIGN_IOS, "meta": {"name": "MagicWeather US", "status": "ENABLED",
                                                     "campaignId": CAMPAIGN_IOS, "adAccountId": DOCS_ACCOUNT},
                        "changes": [_change("dailyBudget.value.amount", "40.0", "50.0")]}]},
            {"transactionId": "0a000001-0000-4000-8000-000000000002", "eventTime": "2026-01-06T16:00:00.000",
             "userType": "CUSTOMER", "modifiedBy": USER_API, "eventType": "UPDATE", "entityType": "Keyword",
             "metas": [
                 {"id": KEYWORD_WEATHER, "meta": {"text": "weather app", "campaignId": CAMPAIGN_IOS,
                                                  "adGroupId": ADGROUP_IOS, "adAccountId": DOCS_ACCOUNT},
                  "changes": [_change("bidAmount.amount", "1.8", "2.1")]},
                 {"id": KEYWORD_RADAR, "meta": {"text": "rain radar", "campaignId": CAMPAIGN_IOS,
                                                "adGroupId": ADGROUP_IOS, "adAccountId": DOCS_ACCOUNT},
                  "changes": [_change("status", "ENABLED", "PAUSED")]},
             ]},
            {"transactionId": "0a000001-0000-4000-8000-000000000003", "eventTime": "2026-01-07T07:30:00.000",
             "userType": "CUSTOMER", "modifiedBy": USER_OTHER, "eventType": "UPDATE", "entityType": "AdGroup",
             "metas": [{"id": ADGROUP_SKY, "meta": {"name": "Sky", "campaignId": CAMPAIGN_SKY,
                                                    "adGroupId": ADGROUP_SKY, "adAccountId": DOCS_ACCOUNT},
                        "changes": [_change("status", "ENABLED", "PAUSED"),
                                    _change("bidStrategy.bidStrategyType", "MANUAL_CPT", "MAX_CONVERSIONS")]}]},
            {"transactionId": "0a000001-0000-4000-8000-000000000004", "eventTime": "2026-01-07T15:00:00.000",
             "userType": "CUSTOMER", "modifiedBy": USER_API, "eventType": "CREATE",
             "entityType": "NegativeKeyword",
             "metas": [{"id": NEGATIVE_FREE, "meta": {"text": "free weather", "campaignId": CAMPAIGN_IOS,
                                                      "adGroupId": "0", "adAccountId": DOCS_ACCOUNT},
                        "changes": [_change("text", None, "free weather"),
                                    _change("targeting.countryOrRegion.include", None, ["TR", "US"])]}]},
            {"transactionId": "0a000001-0000-4000-8000-000000000005", "eventTime": "2026-01-09T10:00:00.000",
             "userType": "CUSTOMER", "modifiedBy": USER_OWNER, "eventType": "DELETE", "entityType": "Ad",
             "metas": [{"id": "1600000001", "meta": {"campaignId": CAMPAIGN_IOS, "adGroupId": ADGROUP_IOS,
                                                     "adAccountId": DOCS_ACCOUNT},
                        "changes": []}]},
        ],
    )  # fmt: skip


def docs_key() -> ec.EllipticCurvePrivateKey:
    """A fixed test key (P-256) for the documented sample's API user; never a real key."""
    return ec.derive_private_key(0x5EED_A991_E0AD_5000_0001, ec.SECP256R1())


def docs_credential(**extra: str) -> dict[str, str]:
    from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat

    pem = docs_key().private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()).decode("ascii")
    return {
        "client_id": DOCS_CLIENT_ID,
        "team_id": DOCS_TEAM_ID,
        "key_id": DOCS_KEY_ID,
        "private_key": pem,
        "ad_account_id": DOCS_ACCOUNT,
        **extra,
    }


def _days_of(start: date, end: date) -> list[date]:
    return [start + timedelta(days=n) for n in range((end - start).days + 1)]


def _sort_key(value: object) -> tuple[int, int, str]:
    """IDs sort as numbers, anything else as text after them."""
    if isinstance(value, int) and not isinstance(value, bool):
        return 0, value, ""
    return 1, 0, str(value)


def _error(status: int, code: str, message: str) -> Response:
    return Response(
        status, {"error": {"errors": [{"messageCode": code, "message": message, "field": ""}]}}, JSON
    )


def _bulk_items(body: Mapping[str, Any]) -> list[tuple[str, dict[str, Any]]] | Response:
    """A Platform API bulk body ``{"items": [{"correlationId", "data"}]}`` (P11.23) as (correlation ID,
    data) pairs; anything else (the v5 ``{"data": [...]}``, a missing or repeated correlation ID) HTTP 400."""
    items = body.get("items")
    if set(body) != {"items"} or not isinstance(items, list) or not items:
        return _error(400, "INVALID_BODY", "A bulk request is {items: [{correlationId, data}]}")
    out: list[tuple[str, dict[str, Any]]] = []
    for item in items:
        if (
            not isinstance(item, Mapping)
            or set(item) != {"correlationId", "data"}
            or not isinstance(item["correlationId"], str)
            or not item["correlationId"]
            or not isinstance(item["data"], dict)
        ):
            return _error(400, "INVALID_BODY", "A bulk item is {correlationId, data}")
        out.append((item["correlationId"], item["data"]))
    if len({c for c, _ in out}) != len(out):
        return _error(400, "INVALID_BODY", "A correlationId is repeated")
    return out


def _unb64(part: str) -> bytes:
    return base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))


@dataclass
class FakeAppleAdsApi:
    accounts: list[FakeAccount] = field(default_factory=list)
    status: int = 200
    redirect_host: str | None = None
    page_size: int = 2
    rate_remaining: int | None = None
    rate_reset: int = 30
    public_keys: dict[str, tuple[str, str, ec.EllipticCurvePublicKey]] = field(default_factory=dict)
    """client_id → (team_id, key_id, the uploaded public key); the documented API user by default."""
    issued: set[str] = field(default_factory=set)
    token_requests: int = 0
    secrets_seen: list[dict[str, Any]] = field(default_factory=list)
    """The decoded header and claims of every client secret the token endpoint checked."""
    seen: list[str] = field(default_factory=list)
    headers_seen: list[dict[str, str]] = field(default_factory=list)
    bodies_seen: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    now: datetime | None = None
    """The token endpoint's clock for ``exp``; None: the secret's own ``iat``."""
    write_failure: tuple[int, str, str] | None = None
    """(HTTP status, messageCode, message) answered to every write, nothing applied."""
    answer_after_apply: int | None = None
    """Apply the write, then answer this HTTP status (the response is lost to the caller)."""
    refuse_texts: frozenset[str] = frozenset()
    """Keyword texts a bulk create refuses item by item (a bulk call applied in part)."""
    writes: list[tuple[str, str, dict[str, Any]]] = field(default_factory=list)
    """Every write request: (method, path, JSON body)."""
    next_id: int = 1700000001
    serve_until: int | None = None
    """A page at or past this offset answers no objects while ``totalCount`` still counts every row (a
    short read the connector must not publish as complete, P11.27); None: every page is served."""

    def __post_init__(self) -> None:
        if not self.public_keys:
            self.public_keys[DOCS_CLIENT_ID] = (DOCS_TEAM_ID, DOCS_KEY_ID, docs_key().public_key())

    @staticmethod
    def window_of(url: str) -> tuple[str, str] | None:
        return None  # the window travels in the JSON body, not in the URL

    def revoke(self) -> None:
        """Every issued access token expires (Apple answers HTTP 401 on its next use)."""
        self.issued.clear()

    def account(self, account_id: str) -> FakeAccount | None:
        if not self.accounts:  # the contract: any ad account
            return FakeAccount(account_id=account_id, name="Contract account", campaigns=[])
        return next((a for a in self.accounts if a.account_id == account_id), None)

    def _headers(self) -> dict[str, str]:
        if self.rate_remaining is None:
            return dict(JSON)
        return {**JSON, "RateLimit-Limit": "100", "RateLimit-Remaining": str(self.rate_remaining),
                "RateLimit-Reset": str(self.rate_reset)}  # fmt: skip

    def _ok(self, body: Mapping[str, Any]) -> Response:
        return Response(200, dict(body), self._headers())

    async def __call__(self, request: Request) -> Response:
        self.seen.append(request.url)
        self.headers_seen.append(dict(request.headers))
        parts = urlsplit(request.url)
        if self.redirect_host is not None:
            return Response(307, {}, {"Location": f"https://{self.redirect_host}{parts.path}"})
        if self.status != 200:
            return _error(self.status, "FAKE", "forced status")
        if parts.hostname == TOKEN_HOST:
            return self._token(request)
        auth = request.headers.get("Authorization", "")
        token = auth.removeprefix("Bearer ")
        if not auth.startswith("Bearer ") or (token not in self.issued and token != DOCS_TOKEN):
            return _error(401, "UNAUTHORIZED", "Invalid or expired access token")
        context = request.headers.get(CONTEXT_HEADER, "")
        account = (
            self.account(context.removeprefix("adAccountId=")) if context.startswith("adAccountId=") else None
        )
        if account is None:
            return _error(403, "FORBIDDEN", "The API user has no access to this ad account")
        prefix = f"/{API_VERSION}/"
        if parts.hostname != API_HOST or not parts.path.startswith(prefix):
            return _error(404, "NOT_FOUND", "Unknown path")
        path = parts.path[len(prefix) :].split("/")
        query = {k: v[0] for k, v in parse_qs(parts.query).items()}
        if request.method == "GET":
            return self._get(account, path, query)
        body = json.loads(request.content or b"{}")
        if (
            request.method == "PUT"
            or path[-1] in BULK
            or (len(path) == 3 and path[-1] in (KEYWORDS, NEGATIVES))
        ):
            return self._write(account, request.method, path, body)
        self.bodies_seen.append(("/".join(path), body))
        if len(path) == 2 and path[1] == "query" and path[0] in ENTITY_QUERIES:
            return self._entity_query(account, path[0], body)
        return self._query(account, "/".join(path), body)

    # --- the token endpoint ------------------------------------------------------------------------------

    def _token(self, request: Request) -> Response:
        self.token_requests += 1
        form = {k: v[0] for k, v in parse_qs((request.content or b"").decode("ascii")).items()}
        refused = Response(400, {"error": "invalid_client"}, JSON)
        known = self.public_keys.get(form.get("client_id", ""))
        if (
            form.get("grant_type") != "client_credentials"
            or form.get("scope") != "searchadsorg"
            or known is None
        ):
            return refused
        team, key_id, public = known
        try:
            header_part, claims_part, signature_part = form.get("client_secret", "").split(".")
            header, claims = json.loads(_unb64(header_part)), json.loads(_unb64(claims_part))
            raw = _unb64(signature_part)
            signature = encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big"))
            public.verify(signature, f"{header_part}.{claims_part}".encode(), ec.ECDSA(hashes.SHA256()))
        except (ValueError, InvalidSignature):
            return refused
        self.secrets_seen.append({"header": header, "claims": claims})
        moment = int(self.now.timestamp()) if self.now is not None else int(claims.get("iat", 0))
        lifetime = int(claims.get("exp", 0)) - int(claims.get("iat", 0))
        if (
            header.get("alg") != "ES256"
            or header.get("kid") != key_id
            or claims.get("sub") != form["client_id"]
            or claims.get("iss") != team
            or claims.get("aud") != AUDIENCE
            or not 0 < lifetime < MAX_SECRET_LIFETIME.total_seconds()
            or int(claims.get("exp", 0)) <= moment
        ):
            return refused
        token = f"fake-access-{len(self.issued) + self.token_requests}"
        self.issued.add(token)
        return self._ok({"access_token": token, "token_type": "Bearer", "expires_in": 3600})

    # --- lists and objects -------------------------------------------------------------------------------

    def _get(self, account: FakeAccount, path: list[str], query: dict[str, str]) -> Response:
        if path == ["acls"]:
            accounts = self.accounts or [account]
            return self._ok({"result": {"acls": [
                {"roles": list(a.roles),
                 "adAccount": {"id": int(a.account_id), "name": a.name, "orgId": int(a.account_id)}}
                for a in accounts
            ]}})  # fmt: skip
        if len(path) == 2 and path[0] == "ad-accounts":
            accounts = self.accounts or [account]
            found_account = next((a for a in accounts if a.account_id == path[1]), None)
            if found_account is None:
                return _error(404, "NOT_FOUND", f"No ad account with id {path[1]}")
            return self._ok({"result": {
                "id": int(found_account.account_id), "name": found_account.name,
                "orgId": int(found_account.account_id), "currency": found_account.currency,
                "timezone": found_account.time_zone, "paymentModel": "LOC",
            }})  # fmt: skip
        if len(path) == 2 and path[0] == "change-history":
            return self._change_detail(account, path[1])
        lists = {"campaigns": account.campaigns, "adgroups": account.adgroups, "keywords": account.keywords}
        if len(path) == 2 and path[0] in lists:  # a list GET (one segment) is 404, like the real API
            found = next((o for o in lists[path[0]] if str(o["id"]) == path[1]), None)
            if found is None:
                return _error(404, "NOT_FOUND", f"No {path[0][:-1]} with id {path[1]}")
            return self._ok({"result": found})
        return _error(404, "NOT_FOUND", "Unknown path")

    # --- writes (P9.08) -------------------------------------------------------------------------------------

    @staticmethod
    def _find(account: FakeAccount, kind: str, object_id: str) -> dict[str, Any] | None:
        lists = {"campaigns": account.campaigns, "adgroups": account.adgroups, "keywords": account.keywords}
        return next((o for o in lists.get(kind, []) if str(o["id"]) == object_id), None)

    @staticmethod
    def _children(account: FakeAccount, kind: str, object_id: str, child: str) -> list[dict[str, Any]]:
        if child == KEYWORDS:
            return [k for k in account.keywords if kind == "adgroups" and str(k["adGroupId"]) == object_id]
        if kind == "campaigns":
            return [n for n in account.negatives
                    if str(n["campaignId"]) == object_id and n.get("adGroupId") is None]  # fmt: skip
        return [n for n in account.negatives if str(n.get("adGroupId")) == object_id]

    def find(self, kind: str, object_id: str) -> dict[str, Any]:
        """The object of ``kind`` (``campaigns``, ``adgroups``, ``keywords``) in any fake account."""
        for account in self.accounts:
            found = self._find(account, kind, object_id)
            if found is not None:
                return found
        raise KeyError(object_id)

    def _write(self, account: FakeAccount, method: str, path: list[str], body: dict[str, Any]) -> Response:
        self.writes.append((method, "/".join(path), body))
        if self.write_failure is not None:
            status, code, message = self.write_failure
            return _error(status, code, message)
        if method == "POST" and len(path) == 2 and path[0] in (KEYWORDS, NEGATIVES) and path[1] in BULK:
            items = _bulk_items(body)
            if isinstance(items, Response):
                answer = items
            elif path[1] == "bulk-create":
                answer = self._create(account, path[0], items)
            else:
                answer = self._bulk_update(account, path[0], items)
        elif method == "PUT" and len(path) == 2 and path[0] in ("campaigns", "adgroups", KEYWORDS):
            obj = self._find(account, path[0], path[1])
            if obj is None:
                return _error(404, "NOT_FOUND", f"No object at {'/'.join(path)}")
            answer = self._update(account, path[0], obj, body)
        else:  # the Campaign Management v5 nested keyword paths are not the Platform API's
            answer = _error(404, "NOT_FOUND", "Unknown path")
        if answer.status == 200 and self.answer_after_apply is not None:
            return Response(
                self.answer_after_apply, b"upstream connect error", {"Content-Type": "text/plain"}
            )
        return answer

    def _money_ok(self, account: FakeAccount, value: object) -> bool:
        return (isinstance(value, Mapping) and value.get("currency") == account.currency
                and isinstance(value.get("amount"), str) and float(value["amount"]) > 0)  # fmt: skip

    def _update(self, account: FakeAccount, kind: str, obj: dict[str, Any], body: dict[str, Any]) -> Response:
        """``PUT /v1/<type>/<id>`` with the changed fields themselves (P11.23: no ``campaign`` wrapper)."""
        if kind == "campaigns":
            allowed, statuses = {"status", "dailyBudget", "targeting"}, ("ENABLED", "PAUSED")
        elif kind == "adgroups":
            allowed, statuses = {"status", "bidStrategy"}, ("ENABLED", "PAUSED")
        else:
            allowed, statuses = {"status", "bid"}, ("ACTIVE", "PAUSED")
        if not body or set(body) - allowed:
            return _error(400, "INVALID_ATTRIBUTE", f"Unrecognized field {sorted(set(body) - allowed)}")
        if "status" in body and body["status"] not in statuses:
            return _error(400, "INVALID_STATUS", f"Invalid status {body['status']}")
        refused = self._update_refusal(account, obj, body)
        if refused is not None:
            return _error(400, *refused)
        _merge(obj, body)
        if kind in ("campaigns", "adgroups") and "status" in body:  # the derived statuses follow (P24.89)
            paused = body["status"] == "PAUSED"
            obj["servingStatus"] = "NOT_RUNNING" if paused else "RUNNING"
            obj["displayStatus"] = "PAUSED" if paused else "RUNNING"
        return self._ok({"result": obj})

    def _update_refusal(
        self, account: FakeAccount, obj: Mapping[str, Any], body: Mapping[str, Any]
    ) -> tuple[str, str] | None:
        """(code, message) when an update's ``dailyBudget``, ``targeting``, ``bidStrategy`` or ``bid`` is not
        the Platform API's shape; None when it is."""
        money = f"must be a positive amount in {account.currency}"
        budget = body.get("dailyBudget")
        if "dailyBudget" in body and (
            not isinstance(budget, Mapping) or set(budget) != {"value"}
            or not self._money_ok(account, budget["value"])
        ):  # fmt: skip
            return "INVALID_AMOUNT", f"dailyBudget.value {money}"
        if "targeting" in body:
            targeting = body["targeting"]
            found = targeting.get("countryOrRegion") if isinstance(targeting, Mapping) else None
            shape = isinstance(found, Mapping) and set(found) == {"include"}
            if not shape or set(targeting) != {"countryOrRegion"}:
                return "INVALID_ATTRIBUTE", "targeting takes countryOrRegion.include"
            include = found["include"]  # type: ignore[index]
            if not isinstance(include, list) or not include:
                return "INVALID_COUNTRIES", "A campaign needs a country or region"
        if "bidStrategy" in body:
            strategy = body["bidStrategy"]
            current = obj.get("bidStrategy")
            if not isinstance(strategy, Mapping) or set(strategy) - {"bidStrategyType", "bid"}:
                return "INVALID_ATTRIBUTE", "bidStrategy takes bidStrategyType and bid"
            if strategy.get("bidStrategyType") != (current or {}).get("bidStrategyType"):
                return "INVALID_BID_STRATEGY", "The fake does not change the bid strategy type"
            if not self._money_ok(account, strategy.get("bid")):
                return "INVALID_AMOUNT", f"bidStrategy.bid {money}"
        if "bid" in body and not self._money_ok(account, body["bid"]):
            return "INVALID_AMOUNT", f"bid {money}"
        return None

    def _parent_of(
        self, account: FakeAccount, child: str, data: Mapping[str, Any]
    ) -> tuple[dict[str, Any], list[dict[str, Any]]] | None:
        """The parent a created keyword names (``campaignId``, ``adGroupId``) and its keywords of ``child``."""
        campaign = self._find(account, "campaigns", str(data.get("campaignId")))
        if campaign is None:
            return None
        if data.get("adGroupId") is None:
            if child == KEYWORDS:
                return None
            return campaign, self._children(account, "campaigns", str(campaign["id"]), child)
        group = self._find(account, "adgroups", str(data.get("adGroupId")))
        if group is None or str(group["campaignId"]) != str(campaign["id"]):
            return None
        return group, self._children(account, "adgroups", str(group["id"]), child)

    def _create(self, account: FakeAccount, child: str, items: list[tuple[str, dict[str, Any]]]) -> Response:
        """``POST /v1/keywords|negative-keywords/bulk-create``: each item created or refused on its own."""
        allowed = {"campaignId", "adGroupId", "text", "matchType", "status"}
        if child == KEYWORDS:
            allowed.add("bid")
        answered: list[dict[str, Any]] = []
        for correlation, data in items:
            if set(data) - allowed:
                return _error(400, "INVALID_ATTRIBUTE", f"Unrecognized field {sorted(set(data) - allowed)}")
            found = self._parent_of(account, child, data)
            if found is None:
                return _error(400, "INVALID_PARENT", "campaignId (and for a keyword adGroupId) must name it")
            parent, rows = found
            if "bid" in data and not self._money_ok(account, data["bid"]):
                return _error(400, "INVALID_AMOUNT", "bid must be a positive amount")
            text, match = data.get("text"), data.get("matchType")
            exists = any(r["text"].lower() == str(text).lower() and r["matchType"] == match for r in rows)
            if text in self.refuse_texts or exists or match not in ("EXACT", "BROAD"):
                answered.append({"correlationId": correlation, "error": {"errors": [
                    {"messageCode": "INVALID_KEYWORD", "message": f"{text} was not created", "field": "text"}
                ]}})  # fmt: skip
                continue
            row: dict[str, Any] = {"id": self.next_id, "campaignId": parent.get("campaignId", parent["id"]),
                                   "adAccountId": int(account.account_id), "text": text, "matchType": match,
                                   "status": data.get("status", "ACTIVE"), "deleted": False}  # fmt: skip
            if data.get("adGroupId") is not None:
                row["adGroupId"] = parent["id"]
            if "bid" in data:
                row["bid"] = data["bid"]
            self.next_id += 1
            (account.keywords if child == KEYWORDS else account.negatives).append(row)
            answered.append({"correlationId": correlation, "data": row})
        return self._ok({"result": answered})

    def _bulk_update(
        self, account: FakeAccount, child: str, items: list[tuple[str, dict[str, Any]]]
    ) -> Response:
        """``POST /v1/keywords|negative-keywords/bulk-update`` of ``{id, status}``: all or nothing."""
        rows = {str(r["id"]): r for r in (account.keywords if child == KEYWORDS else account.negatives)}
        for _, data in items:
            known = set(data) == {"id", "status"} and str(data["id"]) in rows
            if not known or data["status"] not in ("ACTIVE", "PAUSED"):
                return _error(400, "INVALID_KEYWORD", f"Keyword {data.get('id')} cannot be updated")
        for _, data in items:
            rows[str(data["id"])]["status"] = data["status"]
        return self._ok({"result": [{"correlationId": c, "data": rows[str(d["id"])]} for c, d in items]})

    # --- entity queries (P11.20) -------------------------------------------------------------------------

    def _entity_query(self, account: FakeAccount, entity: str, body: Mapping[str, Any]) -> Response:
        rows: list[dict[str, Any]] = {
            "campaigns": account.campaigns, "adgroups": account.adgroups,
            "keywords": account.keywords, NEGATIVES: account.negatives,
        }[entity]  # fmt: skip
        page = body.get("pagination")
        if set(body) - {"filters", "sorting", "pagination"} or not isinstance(page, Mapping):
            return _error(400, "INVALID_BODY", "A query is {filters, sorting, pagination}")
        offset, size = page.get("offset"), page.get("pageSize")
        if not isinstance(offset, int) or not isinstance(size, int) or offset < 0 or not 0 < size <= 1000:
            return _error(400, "INVALID_PAGINATION", "pagination needs offset and a pageSize of 1-1000")
        filters = body.get("filters") or []
        sorting = body.get("sorting") or []
        if not isinstance(filters, list) or not isinstance(sorting, list):
            return _error(400, "INVALID_BODY", "filters and sorting are lists")
        for part, keys in ((filters, ENTITY_FILTER_KEYS), (sorting, frozenset({"field", "order"}))):
            for item in part:
                if not isinstance(item, Mapping):
                    return _error(400, "INVALID_BODY", "A filter or sort is an object")
                unknown = sorted(set(item) - keys)
                if unknown:  # the real account refused sortOrder and values this way (P11.24 probe)
                    return _error(400, "REQUEST_UNRECOGNIZED_PROPERTY", f"Unrecognized field [{unknown[0]}]")
        for condition in filters:
            operator, values = condition.get("operator"), condition.get("value")
            name = str(condition.get("field"))
            if operator == "IS_NULL" and values is None:
                rows = [r for r in rows if r.get(name) is None]
                continue
            if operator not in ("EQUALS", "IN") or not isinstance(values, list) or not values:
                return _error(400, "INVALID_FILTER", "A filter is {field, operator EQUALS|IN|IS_NULL, value}")
            wanted = {str(v) for v in values}
            rows = [r for r in rows if str(r.get(name)) in wanted]
        if entity in (KEYWORDS, NEGATIVES) and not any(c.get("field") == "adGroupId" for c in filters):
            message = "adGroupId condition is required"
            return _error(400, "INVALID_FILTER", message)
        for order in reversed(sorting):
            if order.get("order") not in ("ASC", "DESC"):
                return _error(400, "INVALID_SORTING", "A sort is {field, order ASC|DESC}")
            key = str(order.get("field"))
            rows = sorted(rows, key=lambda r: _sort_key(r.get(key)), reverse=order.get("order") == "DESC")
        served = self._page(rows, offset, size)
        pagination: dict[str, Any] = {"offset": offset, "pageSize": len(served)}
        if page.get("fetchTotalCount") is True:
            pagination["totalCount"] = len(rows)
        return self._ok({"result": served, "pagination": pagination})

    # --- queries ---------------------------------------------------------------------------------------------

    def _query(self, account: FakeAccount, path: str, body: Mapping[str, Any]) -> Response:
        if path == AUDIT_QUERY:
            return self._changes(account, body)
        if path == POPULARITY_QUERY:
            return self._popularity(account, body)
        if path == SHARE_QUERY:
            return self._impression_share(account, body)
        if path in REPORT_QUERIES:
            return self._report(account, path, body)
        return _error(404, "NOT_FOUND", "Unknown path")

    # --- change history (P11.22) ----------------------------------------------------------------------------

    @staticmethod
    def _detail_id(event: Mapping[str, Any], entry: Mapping[str, Any]) -> str:
        return f"{event['entityType']}.{entry['id']}.{event['transactionId']}"

    def _changes(self, account: FakeAccount, body: Mapping[str, Any]) -> Response:
        """``POST /v1/change-history/query``: an ``eventTime`` ``BETWEEN`` (both ends inclusive) and an
        ``entityType`` filter of one domain are required, like on the real API."""
        checked = self._check(body, frozenset({"filters", "sorting", "pagination"}), 5000)
        if isinstance(checked, Response):
            return checked
        offset, size = checked
        filters = {str(c.get("field")): c for c in body.get("filters") or [] if isinstance(c, Mapping)}
        window = filters.get("eventTime", {})
        values = window.get("value")
        if window.get("operator") != "BETWEEN" or not isinstance(values, list) or len(values) != 2:
            return _error(400, "VALIDATION_ERROR", "Event Time Range required")
        since, until = (datetime.fromisoformat(str(v).replace("Z", "+00:00")) for v in values)
        types = filters.get("entityType", {})
        wanted = types.get("value")
        if types.get("operator") not in ("EQUALS", "IN") or not isinstance(wanted, list) or not wanted:
            return _error(400, "VALIDATION_ERROR", "EntityType required")
        names = {str(t) for t in wanted}
        if not names <= AUDIT_DOMAIN | AUDIT_OTHER_DOMAINS:
            return _error(400, "VALIDATION_ERROR", f"Invalid EntityType {sorted(names)[0]}")
        if names & AUDIT_DOMAIN and names & AUDIT_OTHER_DOMAINS:
            return _error(400, "VALIDATION_ERROR", "Entity types should not cross domains")

        def at(event: Mapping[str, Any]) -> datetime:
            return datetime.fromisoformat(str(event["eventTime"])).replace(tzinfo=UTC)

        rows = [
            e for e in account.audit
            if since <= at(e) <= until and str(e["entityType"]).upper() in names
        ]  # fmt: skip
        ascending = any(
            o.get("field") == "eventTime" and o.get("order") == "ASC" for o in body.get("sorting") or []
        )
        rows = sorted(rows, key=at, reverse=not ascending)  # newest first unless asked otherwise
        served = [
            {**{k: v for k, v in e.items() if k != "metas"}, "count": len(e["metas"]), "metas": [
                {e["entityType"]: m["id"], "detailId": self._detail_id(e, m), "meta": m["meta"]}
                for m in e["metas"]
            ]}
            for e in self._page(rows, offset, size)
        ]  # fmt: skip
        pagination = {"offset": offset, "pageSize": size, "totalCount": len(rows)}
        return self._ok({"pagination": pagination, "result": served, "error": None})

    def _change_detail(self, account: FakeAccount, detail_id: str) -> Response:
        """``GET /v1/change-history/<detailId>``: the changed object's fields (old and new values)."""
        for event in account.audit:
            for entry in event["metas"]:
                if self._detail_id(event, entry) == detail_id:
                    detail = {
                        **{k: v for k, v in event.items() if k != "metas"},
                        "detailId": detail_id,
                        "entityId": entry["id"],
                        "entityMetaData": {k: str(v) for k, v in entry["meta"].items()},
                        "details": [{"transactionId": event["transactionId"], "changes": entry["changes"]}],
                    }
                    pagination = {"offset": 0, "pageSize": 1, "totalCount": 1}
                    return self._ok({"pagination": pagination, "result": [detail], "error": None})
        if detail_id.count(".") != 2:
            return _error(400, "BAD_REQUEST", "Bad Detail Id")
        return self._ok(
            {"pagination": {"offset": 0, "pageSize": 1, "totalCount": 0}, "result": [], "error": None}
        )

    # --- reports and insights (P11.21) ---------------------------------------------------------------------

    @staticmethod
    def _check(body: Mapping[str, Any], allowed: frozenset[str], max_page: int) -> tuple[int, int] | Response:
        """The body's ``(offset, pageSize)``, or the HTTP 400 Apple answers to an unknown field (the v5
        ``startTime``/``selector`` shape among them) or a bad pagination."""
        unknown = sorted(set(body) - allowed)
        if unknown:
            return _error(400, "REQUEST_UNRECOGNIZED_PROPERTY", f"Unrecognized field [{unknown[0]}]")
        page = body.get("pagination") or {}
        offset, size = page.get("offset", 0), page.get("pageSize", 100)
        if not isinstance(offset, int) or not isinstance(size, int) or offset < 0 or not 0 < size <= max_page:
            return _error(
                400, "INVALID_PAGINATION", f"pagination needs offset and a pageSize of 1-{max_page}"
            )
        for order in body.get("sorting") or []:
            if set(order) != {"field", "order"} or order.get("order") not in ("ASC", "DESC"):
                return _error(400, "INVALID_SORTING", "A sort is {field, order ASC|DESC}")
        return offset, size

    @staticmethod
    def _range(body: Mapping[str, Any], zones: tuple[str, ...]) -> tuple[date, date, str | None] | Response:
        window = body.get("timeRange")
        if not isinstance(window, Mapping):
            return _error(400, "INVALID_DATE_RANGE", "timeRange is required")
        if window.get("timeZone", "ORTZ") not in zones:
            return _error(400, "INVALID_TIME_ZONE", f"timeZone must be one of {', '.join(zones)}")
        start, end = date.fromisoformat(window["start"]), date.fromisoformat(window["end"])
        if end < start:
            return _error(400, "INVALID_DATE_RANGE", "end is before start")
        return start, end, window.get("granularity")

    @staticmethod
    def _filtered(rows: list[dict[str, Any]], body: Mapping[str, Any], fields: Mapping[str, tuple[str, ...]]
                  ) -> list[dict[str, Any]] | Response:  # fmt: skip
        """``rows`` kept by every ``{field, operator, value}`` filter; ``fields`` maps a filterable field to
        its operators."""
        for condition in body.get("filters") or []:
            name, operator, values = condition.get("field"), condition.get("operator"), condition.get("value")
            if name not in fields or operator not in fields[name]:
                return _error(400, "INVALID_VALUE_FIELD", f"{name} filter does not take {operator}")
            if not isinstance(values, list) or not values:
                return _error(400, "INVALID_VALUE_FIELD", "A filter value is a non-empty list")
            wanted = {str(v) for v in values}
            rows = [r for r in rows if str(r.get(name)) in wanted]
        return rows

    def _page(self, rows: Sequence[Any], offset: int, size: int) -> Sequence[Any]:
        """The objects of one page (at most ``page_size``); none at or past ``serve_until``."""
        if self.serve_until is not None and offset >= self.serve_until:
            return []
        return rows[offset : offset + min(size, self.page_size)]

    def _served(
        self, rows: Sequence[Mapping[str, Any]], offset: int, size: int, *, total: bool = True
    ) -> Response:
        served = list(self._page(rows, offset, size))
        pagination: dict[str, Any] = {"offset": offset, "pageSize": len(served)}
        if total:
            pagination["totalCount"] = len(rows)
        return self._ok({"result": {"rows": served} if served else {}, "pagination": pagination})

    def _report(self, account: FakeAccount, path: str, body: Mapping[str, Any]) -> Response:
        terms = path == "reports/apps/searchterms/query"
        checked = self._check(body, REPORT_FIELDS, 5000)
        if isinstance(checked, Response):
            return checked
        window = self._range(body, ("ORTZ",) if terms else ("ORTZ", "UTC"))
        if isinstance(window, Response):
            return window
        (offset, size), (start, end, granularity) = checked, window
        if granularity not in (None, "DAILY") or (end - start).days + 1 > REPORT_MAX_DAYS:
            return _error(400, "INVALID_DATE_RANGE", "A daily report covers at most 90 days")
        if body.get("groupBy") not in (None, ["countryOrRegion"]):
            return _error(400, "INVALID_GROUP_BY", "The fake groups by countryOrRegion only")
        sortable = () if terms else ("id",)
        if any(o.get("field") not in sortable for o in body.get("sorting") or []):
            return _error(400, "INVALID_FIELD_ATTRIBUTE", "Field is not sortable or does not exist")
        filters = body.get("filters") or []
        if terms and [c.get("field") for c in filters] != ["campaignId"]:
            return _error(400, "INVALID_VALUE_FIELD", "campaignId filter is required for SEARCHTERM reports")
        if terms:
            source = account.search_terms
            keys: tuple[str, ...] = ("campaignId", "adGroupId", "keywordId", "keyword", "matchType",
                                     "searchTermText", "searchTermSource", "countryOrRegion")  # fmt: skip
        else:
            source = account.perf if self.accounts else self._contract_days(start, end)
            keys = ("campaignId", "countryOrRegion") if body.get("groupBy") else ("campaignId",)
        kept = self._filtered(list(source), body, {"campaignId": ("EQUALS",) if terms else ("EQUALS", "IN")})
        if isinstance(kept, Response):
            return kept
        grouped: dict[tuple[Any, ...], list[dict[str, Any]]] = {}
        for day in kept:
            if start <= date.fromisoformat(day["date"]) <= end:
                metrics = {k: v for k, v in day.items() if k == "date" or k not in SEARCH_TERM_KEYS}
                grouped.setdefault(tuple(day.get(k) for k in keys), []).append(metrics)
        rows = []
        for key, days in sorted(grouped.items(), key=lambda kv: tuple(str(v) for v in kv[0])):
            row: dict[str, Any] = {
                "metadata": self._report_metadata(account, dict(zip(keys, key, strict=True)), terms),
                "totalMetrics": self._total(days),
            }
            if granularity:  # every day of the window; a day without metrics carries only its date
                by_day = {d["date"]: d for d in days}
                row["granularMetrics"] = [by_day.get(d.isoformat(), {"date": d.isoformat()})
                                          for d in _days_of(start, end)]  # fmt: skip
            rows.append(row)
        return self._served(rows, offset, size)

    @staticmethod
    def _total(days: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        return {k: sum(int(d.get(k) or 0) for d in days) for k in ("impressions", "taps")}

    def _report_metadata(self, account: FakeAccount, key: Mapping[str, Any], terms: bool) -> dict[str, Any]:
        """A row's metadata the way Apple nests it: a campaign row is the campaign (``id``,
        ``promotedObjectId``, ...); a search term row names its campaign, ad group and ``keyword`` object."""
        if terms:
            keyword = (
                {"id": key["keywordId"], "text": key["keyword"], "matchType": key["matchType"]}
                if key.get("keywordId") is not None
                else None
            )
            return {"campaignId": key["campaignId"], "adGroupId": key["adGroupId"],
                    "adAccountId": int(account.account_id), "searchTermText": key["searchTermText"],
                    "searchTermSource": key["searchTermSource"], "keyword": keyword,
                    "countryOrRegion": key["countryOrRegion"]}  # fmt: skip
        campaign = next((c for c in account.campaigns if c["id"] == key["campaignId"]), {})
        adam = campaign.get("promotedObjectId", CONTRACT_ADAM if not self.accounts else None)
        out = {"id": key["campaignId"], "adAccountId": int(account.account_id), "name": campaign.get("name"),
               "promotedObjectType": "APPSTORE_APP", "promotedObjectId": None if adam is None else str(adam),
               "status": campaign.get("status", "ENABLED")}  # fmt: skip
        if "countryOrRegion" in key:
            out["countryOrRegion"] = key["countryOrRegion"]
        return out

    def _impression_share(self, account: FakeAccount, body: Mapping[str, Any]) -> Response:
        checked = self._check(body, SHARE_FIELDS, 10000)
        if isinstance(checked, Response):
            return checked
        window = self._range(body, ("UTC",))
        if isinstance(window, Response):
            return window
        (offset, size), (start, end, granularity) = checked, window
        if granularity != "DAILY" or (end - start).days + 1 > SHARE_MAX_DAYS:
            return _error(400, "INVALID_DATE_RANGE", "At most 30 days per daily impression share query")
        if "promotedObjectId" not in [c.get("field") for c in body.get("filters") or []]:
            return _error(400, "INVALID_VALUE_FIELD", "A promotedObjectId filter is required")
        if len(body.get("sorting") or []) > 2:
            return _error(400, "INVALID_SORTING", "At most 2 sort fields")
        rows = self._filtered(
            [s for s in account.impression_share if start <= date.fromisoformat(s["day"]) <= end],
            body, {"promotedObjectId": ("IN", "EQUALS"), "countryOrRegion": ("IN", "EQUALS")},
        )  # fmt: skip
        if isinstance(rows, Response):
            return rows
        return self._served(rows, offset, size)

    def _popularity(self, account: FakeAccount, body: Mapping[str, Any]) -> Response:
        checked = self._check(body, POPULARITY_FIELDS, 5000)
        if isinstance(checked, Response):
            return checked
        window = self._range(body, ("UTC",))
        if isinstance(window, Response):
            return window
        (offset, size), (start, end, granularity) = checked, window
        if granularity != "WEEKLY_SUN_SAT":
            return _error(400, "INVALID_GRANULARITY", "The fake serves WEEKLY_SUN_SAT only")
        rows = self._filtered(
            [p for p in account.popularity if start <= date.fromisoformat(p["week"]) <= end],
            body, {"countryOrRegion": ("IN", "EQUALS"), "genre": ("IN", "EQUALS")},
        )  # fmt: skip
        if isinstance(rows, Response):
            return rows
        wanted = set(body.get("fields") or ())
        dimensions = ("week", "countryOrRegion", "genre", "searchTerm")
        rows = sorted(rows, key=lambda p: (p["week"], p["genre"], p["rankInGenre"]))
        served = [{k: v for k, v in p.items() if k in dimensions or k in wanted} for p in rows]
        return self._served(served, offset, size, total=False)  # Apple names no total here

    @staticmethod
    def _contract_days(start: date, end: date) -> list[dict[str, Any]]:
        return [
            {"campaignId": int(CONTRACT_CAMPAIGN), "countryOrRegion": country,
             "date": (start + timedelta(d)).isoformat(), "impressions": 10, "taps": 1,
             "localSpend": _usd("1.00")}
            for d in range((end - start).days + 1)
            for country in ("US", "TR")
        ]  # fmt: skip
