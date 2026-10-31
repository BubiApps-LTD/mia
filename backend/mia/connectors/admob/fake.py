# SPDX-License-Identifier: AGPL-3.0-only

"""A fake AdMob API for tests: Google's token endpoint and the AdMob API ``v1``.

It is a transport for the base client (``make_client(..., transport=FakeAdMobApi(...))``), never a server,
and reaches no network. It answers the way the documented API does:

- ``POST https://oauth2.googleapis.com/token``: the Google Ads fake's grants (``authorization_code`` with
  PKCE, ``refresh_token``), answering the AdMob scopes. ``DOCS_TOKEN`` is accepted without a trade.
- Every other call needs ``Authorization: Bearer <issued token>``, else HTTP 401 ``UNAUTHENTICATED``.
- ``GET /v1/accounts``, ``GET /v1/accounts/{pub}``, ``GET /v1/accounts/{pub}/apps|adUnits`` (``pageSize``,
  ``pageToken``; at most ``PAGE`` items a page).
- ``POST /v1/accounts/{pub}/networkReport:generate`` and ``mediationReport:generate``: the rows of the
  ``reportSpec.dateRange`` in dimension order, at most ``maxReportRows`` of them, answered as a JSON array
  of messages (``header``, ``row``…, ``footer`` with ``matchingRowCount`` and ``warnings``). An account in
  ``forbidden`` is HTTP 403 ``PERMISSION_DENIED``.

``docs_sample()`` is the committed fixture's account (``fixture_origin: docs``). Without an account any
publisher is a UTC/USD account whose network report serves two rows a day (``connector:contract``).
``redirect_host`` answers ``generate`` with a redirect to that host (the contract's egress probe); ``status``
forces an HTTP error.
"""

import base64
import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any, Final
from urllib.parse import parse_qs, urlsplit

from mia.connectors.admob.connector import API_VERSION, DOCS_TOKEN, NO_PUBLISHER
from mia.connectors.admob.oauth import SCOPES, TOKEN_URL
from mia.connectors.base.http import Request, Response

JSON: Final = {"Content-Type": "application/json; charset=UTF-8"}
PAGE: Final = 2
DOCS_PUBLISHER: Final = NO_PUBLISHER
DOCS_CLIENT_ID: Final = "123456789012-abcdefghijklmnop.apps.googleusercontent.com"
DOCS_CLIENT_SECRET: Final = "GOCSPX-docs-client-secret"  # noqa: S105 - a fake's own client secret
DOCS_REFRESH_TOKEN: Final = "1//docs-admob-refresh-token"  # noqa: S105 - a fake's own token
WEATHER_ANDROID_APP: Final = f"ca-app-{DOCS_PUBLISHER}~1111111111"
WEATHER_IOS_APP: Final = f"ca-app-{DOCS_PUBLISHER}~2222222222"
SKY_ANDROID_APP: Final = f"ca-app-{DOCS_PUBLISHER}~3333333333"
WEATHER_BANNER: Final = f"ca-app-{DOCS_PUBLISHER}/1000000001"
WEATHER_REWARDED: Final = f"ca-app-{DOCS_PUBLISHER}/1000000002"
WEATHER_IOS_INTERSTITIAL: Final = f"ca-app-{DOCS_PUBLISHER}/2000000001"
SKY_BANNER: Final = f"ca-app-{DOCS_PUBLISHER}/3000000001"
ADMOB_SOURCE: Final = ("5450213213286189855", "AdMob Network")
META_SOURCE: Final = ("10568273599589928883", "Meta Audience Network")
_ACCOUNT: Final = re.compile(
    rf"/{API_VERSION}/accounts/(pub-[0-9]+)(?:/(apps|adUnits)|/(networkReport|mediationReport):generate)?"
)


@dataclass
class FakeAccount:
    publisher_id: str = DOCS_PUBLISHER
    time_zone: str = "America/Los_Angeles"
    currency: str = "USD"
    apps: list[dict[str, Any]] = field(default_factory=list)
    ad_units: list[dict[str, Any]] = field(default_factory=list)
    rows: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    """``networkReport``/``mediationReport`` → flat rows (``DATE`` as YYYY-MM-DD, dimension values, labels
    as ``<DIM>_label``, metrics as ``ESTIMATED_EARNINGS`` micros and integer counts)."""
    delayed_days: set[date] = field(default_factory=set)
    """Days whose answers carry AdMob's ``DATA_DELAYED`` warning."""


def _row(
    day: str,
    app: str,
    unit: str,
    country: str,
    fmt: str,
    platform: str,
    micros: int,
    imps: int,
    clicks: int,
    requests: int,
    matched: int,
    source: tuple[str, str] | None = None,
) -> dict[str, Any]:
    labels = {
        WEATHER_ANDROID_APP: "MagicWeather",
        WEATHER_IOS_APP: "MagicWeather iOS",
        SKY_ANDROID_APP: "PocketSky",
        WEATHER_BANNER: "Home banner",
        WEATHER_REWARDED: "Extra forecast",
        WEATHER_IOS_INTERSTITIAL: "Between screens",
        SKY_BANNER: "Sky banner",
    }
    out = {
        "DATE": day,
        "APP": app,
        "APP_label": labels.get(app),
        "AD_UNIT": unit,
        "AD_UNIT_label": labels.get(unit),
        "COUNTRY": country,
        "FORMAT": fmt,
        "PLATFORM": platform,
        "ESTIMATED_EARNINGS": micros,
        "IMPRESSIONS": imps,
        "CLICKS": clicks,
        "AD_REQUESTS": requests,
        "MATCHED_REQUESTS": matched,
    }
    if source is not None:
        out.update(AD_SOURCE=source[0], AD_SOURCE_label=source[1])
    return out


def docs_sample() -> FakeAccount:
    """The documented sample account: MagicWeather's Android and iOS apps and PocketSky's Android app."""
    wa, wi, sa = WEATHER_ANDROID_APP, WEATHER_IOS_APP, SKY_ANDROID_APP
    network = [
        _row("2026-01-05", wa, WEATHER_BANNER, "TR", "BANNER", "Android", 1_250_000, 900, 4, 1000, 950),
        _row("2026-01-05", wa, WEATHER_REWARDED, "TR", "REWARDED", "Android", 3_400_000, 120, 2, 130, 125),
        _row(
            "2026-01-05",
            wi,
            WEATHER_IOS_INTERSTITIAL,
            "US",
            "INTERSTITIAL",
            "iOS",
            5_120_000,
            210,
            6,
            240,
            230,
        ),
        _row("2026-01-05", sa, SKY_BANNER, "DE", "BANNER", "Android", 410_000, 300, 1, 320, 310),
        _row("2026-01-06", wa, WEATHER_BANNER, "TR", "BANNER", "Android", 1_100_000, 850, 3, 900, 880),
        _row(
            "2026-01-06",
            wi,
            WEATHER_IOS_INTERSTITIAL,
            "US",
            "INTERSTITIAL",
            "iOS",
            4_800_000,
            190,
            5,
            220,
            205,
        ),
        _row("2026-01-07", wa, WEATHER_BANNER, "TR", "BANNER", "Android", 980_000, 800, 2, 870, 840),
    ]
    mediation = [
        _row(
            "2026-01-05",
            wa,
            WEATHER_BANNER,
            "TR",
            "BANNER",
            "Android",
            1_250_000,
            900,
            4,
            1000,
            950,
            ADMOB_SOURCE,
        ),
        _row(
            "2026-01-05",
            wa,
            WEATHER_REWARDED,
            "TR",
            "REWARDED",
            "Android",
            3_400_000,
            120,
            2,
            130,
            125,
            ADMOB_SOURCE,
        ),
        _row(
            "2026-01-05",
            wa,
            WEATHER_REWARDED,
            "TR",
            "REWARDED",
            "Android",
            2_050_000,
            80,
            1,
            90,
            85,
            META_SOURCE,
        ),
        _row(
            "2026-01-05",
            wi,
            WEATHER_IOS_INTERSTITIAL,
            "US",
            "INTERSTITIAL",
            "iOS",
            5_120_000,
            210,
            6,
            240,
            230,
            ADMOB_SOURCE,
        ),
        _row(
            "2026-01-06",
            wa,
            WEATHER_BANNER,
            "TR",
            "BANNER",
            "Android",
            1_100_000,
            850,
            3,
            900,
            880,
            ADMOB_SOURCE,
        ),
        _row(
            "2026-01-06",
            wi,
            WEATHER_IOS_INTERSTITIAL,
            "US",
            "INTERSTITIAL",
            "iOS",
            4_800_000,
            190,
            5,
            220,
            205,
            ADMOB_SOURCE,
        ),
        _row(
            "2026-01-07",
            wa,
            WEATHER_BANNER,
            "TR",
            "BANNER",
            "Android",
            980_000,
            800,
            2,
            870,
            840,
            ADMOB_SOURCE,
        ),
    ]
    apps = [
        {
            "name": f"accounts/{DOCS_PUBLISHER}/apps/1111111111",
            "appId": wa,
            "platform": "ANDROID",
            "linkedAppInfo": {"appStoreId": "com.example.magicweather", "displayName": "MagicWeather"},
        },
        {
            "name": f"accounts/{DOCS_PUBLISHER}/apps/2222222222",
            "appId": wi,
            "platform": "IOS",
            "linkedAppInfo": {"appStoreId": "1500000001", "displayName": "MagicWeather iOS"},
        },
        {
            "name": f"accounts/{DOCS_PUBLISHER}/apps/3333333333",
            "appId": sa,
            "platform": "ANDROID",
            "manualAppInfo": {"displayName": "PocketSky"},
        },
    ]
    units = [
        {
            "name": f"accounts/{DOCS_PUBLISHER}/adUnits/1000000001",
            "adUnitId": WEATHER_BANNER,
            "appId": wa,
            "displayName": "Home banner",
            "adFormat": "BANNER",
        },
        {
            "name": f"accounts/{DOCS_PUBLISHER}/adUnits/1000000002",
            "adUnitId": WEATHER_REWARDED,
            "appId": wa,
            "displayName": "Extra forecast",
            "adFormat": "REWARDED",
        },
        {
            "name": f"accounts/{DOCS_PUBLISHER}/adUnits/2000000001",
            "adUnitId": WEATHER_IOS_INTERSTITIAL,
            "appId": wi,
            "displayName": "Between screens",
            "adFormat": "INTERSTITIAL",
        },
        {
            "name": f"accounts/{DOCS_PUBLISHER}/adUnits/3000000001",
            "adUnitId": SKY_BANNER,
            "appId": sa,
            "displayName": "Sky banner",
            "adFormat": "BANNER",
        },
    ]
    return FakeAccount(
        apps=apps,
        ad_units=units,
        rows={"networkReport": network, "mediationReport": mediation},
        delayed_days={date(2026, 1, 7)},
    )


def restate(account: FakeAccount, day: str, unit: str, micros: int | None) -> None:
    """AdMob finalizes the earnings of ``unit`` on ``day`` (``None`` drops its rows) in both reports."""
    for report, rows in account.rows.items():
        kept = []
        for row in rows:
            if row["DATE"] == day and row["AD_UNIT"] == unit:
                if micros is None:
                    continue
                row = {**row, "ESTIMATED_EARNINGS": micros}
            kept.append(row)
        account.rows[report] = kept


def docs_credential(**extra: str) -> dict[str, str]:
    return {
        "client_id": DOCS_CLIENT_ID,
        "client_secret": DOCS_CLIENT_SECRET,
        "refresh_token": DOCS_REFRESH_TOKEN,
        **extra,
    }


def _error(status: int, code: str, message: str) -> Response:
    return Response(status, {"error": {"code": status, "message": message, "status": code}}, JSON)


def _challenge(verifier: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()


def _day(spec: Mapping[str, Any]) -> date:
    return date(int(spec["year"]), int(spec["month"]), int(spec["day"]))


@dataclass
class FakeAdMobApi:
    status: int = 200
    redirect_host: str | None = None
    accounts: list[FakeAccount] = field(default_factory=list)
    forbidden: frozenset[str] = frozenset()
    revoked: bool = False
    client_id: str = DOCS_CLIENT_ID
    client_secret: str = DOCS_CLIENT_SECRET
    refresh_tokens: set[str] = field(default_factory=lambda: {DOCS_REFRESH_TOKEN})
    codes: dict[str, tuple[str, str]] = field(default_factory=dict)
    seen: list[str] = field(default_factory=list)
    headers_seen: list[dict[str, str]] = field(default_factory=list)
    reports: list[dict[str, Any]] = field(default_factory=list)
    """Every ``generate`` request: ``endpoint``, ``start``, ``end``, ``max_rows``."""
    issued: set[str] = field(default_factory=set)
    grants: list[dict[str, str]] = field(default_factory=list)

    @staticmethod
    def window_of(url: str) -> tuple[str, str] | None:
        return None  # the window travels in the reportSpec body, not in the URL

    def authorize(self, code_challenge: str, redirect_uri: str) -> str:
        code = f"4/fake-admob-code-{len(self.codes) + 1}"
        self.codes[code] = (code_challenge, redirect_uri)
        return code

    def account(self, publisher: str) -> FakeAccount | None:
        if not self.accounts:
            return FakeAccount(publisher_id=publisher, time_zone="UTC", currency="USD")
        return next((a for a in self.accounts if a.publisher_id == publisher), None)

    async def __call__(self, request: Request) -> Response:
        url = request.url
        self.seen.append(url)
        self.headers_seen.append(dict(request.headers))
        if self.status != 200:
            return Response(self.status, b"fake error", {"Content-Type": "text/plain"})
        if url.split("?", 1)[0] == TOKEN_URL:
            return self._token(request)
        headers = {k.lower(): v for k, v in request.headers.items()}
        auth = headers.get("authorization", "")
        token = auth.removeprefix("Bearer ")
        if not auth.startswith("Bearer ") or (token not in self.issued and token != DOCS_TOKEN):
            return _error(401, "UNAUTHENTICATED", "Request is missing required authentication credential.")
        parts = urlsplit(url)
        if parts.path == f"/{API_VERSION}/accounts" and request.method == "GET":
            listed = self.accounts or [FakeAccount(time_zone="UTC")]
            return Response(200, {"account": [self._publisher(a) for a in listed]}, JSON)
        match = _ACCOUNT.fullmatch(parts.path)
        if match is None:
            return _error(404, "NOT_FOUND", "Not Found")
        publisher, listing, endpoint = match.groups()
        if endpoint is not None and self.redirect_host is not None:
            return Response(307, b"", {"Location": f"https://{self.redirect_host}{parts.path}"})
        account = self.account(publisher)
        if account is None or publisher in self.forbidden:
            return _error(403, "PERMISSION_DENIED", "The caller does not have permission")
        if listing is not None and request.method == "GET":
            return self._listing(account, listing, parts.query)
        if endpoint is not None and request.method == "POST":
            return self._report(account, endpoint, json.loads(request.content or b"{}"))
        if listing is None and endpoint is None and request.method == "GET":
            return Response(200, self._publisher(account), JSON)
        return _error(404, "NOT_FOUND", "Not Found")

    @staticmethod
    def _publisher(account: FakeAccount) -> dict[str, Any]:
        return {
            "name": f"accounts/{account.publisher_id}",
            "publisherId": account.publisher_id,
            "reportingTimeZone": account.time_zone,
            "currencyCode": account.currency,
        }

    @staticmethod
    def _listing(account: FakeAccount, kind: str, query: str) -> Response:
        q = {k: v[0] for k, v in parse_qs(query).items()}
        items = account.apps if kind == "apps" else account.ad_units
        size = min(int(q.get("pageSize", PAGE)), PAGE)
        offset = int(q.get("pageToken", "0"))
        body: dict[str, Any] = {kind: items[offset : offset + size]}
        if offset + size < len(items):
            body["nextPageToken"] = str(offset + size)
        return Response(200, body, JSON)

    def _report(self, account: FakeAccount, endpoint: str, body: Mapping[str, Any]) -> Response:
        spec = body["reportSpec"]
        start, end = _day(spec["dateRange"]["startDate"]), _day(spec["dateRange"]["endDate"])
        dims, metrics = list(spec["dimensions"]), list(spec["metrics"])
        max_rows = int(spec.get("maxReportRows") or 100_000)
        self.reports.append({"endpoint": endpoint, "start": start, "end": end, "max_rows": max_rows})
        rows = self._rows(account, endpoint, start, end)
        rows.sort(key=lambda r: tuple(str(r.get(d) or "") for d in dims))
        messages: list[dict[str, Any]] = [
            {
                "header": {
                    "dateRange": spec["dateRange"],
                    "localizationSettings": {"currencyCode": account.currency, "languageCode": "en-US"},
                }
            }
        ]
        for row in rows[:max_rows]:
            dimension_values = {}
            for d in dims:
                value = row.get(d)
                if d == "DATE":
                    value = str(value).replace("-", "")
                entry = {"value": value}
                if row.get(f"{d}_label"):
                    entry["displayLabel"] = row[f"{d}_label"]
                dimension_values[d] = entry
            metric_values = {
                m: (
                    {"microsValue": str(row[m])}
                    if m == "ESTIMATED_EARNINGS"
                    else {"integerValue": str(row[m])}
                )
                for m in metrics
                if row.get(m) is not None
            }
            messages.append({"row": {"dimensionValues": dimension_values, "metricValues": metric_values}})
        footer: dict[str, Any] = {"matchingRowCount": str(len(rows))}
        if any(start <= d <= end for d in account.delayed_days):
            footer["warnings"] = [{"type": "DATA_DELAYED", "description": "Some data is delayed."}]
        messages.append({"footer": footer})
        return Response(200, json.dumps(messages).encode("utf-8"), JSON)

    def _rows(self, account: FakeAccount, endpoint: str, start: date, end: date) -> list[dict[str, Any]]:
        if self.accounts:
            return [
                r for r in account.rows.get(endpoint, []) if start <= date.fromisoformat(r["DATE"]) <= end
            ]
        if endpoint != "networkReport":
            return []
        out, day = [], start
        while day <= end:
            for i in range(2):
                out.append(
                    _row(
                        day.isoformat(),
                        f"ca-app-{account.publisher_id}~{i}",
                        f"ca-app-{account.publisher_id}/{i}",
                        "US",
                        "BANNER",
                        "Android",
                        1_000_000,
                        10,
                        1,
                        12,
                        11,
                    )
                )
            day += timedelta(days=1)
        return out

    # --- token endpoint ---

    def _token(self, request: Request) -> Response:
        form = {k: v[0] for k, v in parse_qs((request.content or b"").decode("ascii")).items()}
        self.grants.append({k: v for k, v in form.items() if k in ("grant_type", "redirect_uri")})
        if form.get("client_id") != self.client_id or form.get("client_secret") != self.client_secret:
            return Response(401, {"error": "invalid_client", "error_description": "Unauthorized"}, JSON)
        bad = Response(400, {"error": "invalid_grant", "error_description": "Bad Request"}, JSON)
        if self.revoked:
            return bad
        grant = form.get("grant_type")
        if grant == "authorization_code":
            consent = self.codes.pop(form.get("code", ""), None)
            if consent is None or consent[1] != form.get("redirect_uri"):
                return bad
            if _challenge(form.get("code_verifier", "")) != consent[0]:
                return bad
            refresh = f"1//fake-admob-refresh-{len(self.refresh_tokens) + 1}"
            self.refresh_tokens.add(refresh)
            return Response(
                200, {**self._access(), "refresh_token": refresh, "scope": " ".join(SCOPES)}, JSON
            )
        if grant == "refresh_token" and form.get("refresh_token") in self.refresh_tokens:
            return Response(200, self._access(), JSON)
        return bad

    def _access(self) -> dict[str, Any]:
        token = f"ya29.fake-admob-access-{len(self.issued) + 1}"
        self.issued.add(token)
        return {"access_token": token, "expires_in": 3599, "token_type": "Bearer"}
