# SPDX-License-Identifier: AGPL-3.0-only

"""A fake GA4 for tests: token endpoint, Admin API account summaries and Data API ``runReport``.

It is a transport for the base client (``make_client(..., transport=FakeGa4Api(...))``), never a server,
and reaches no network. It answers the way the documented APIs do:

- ``POST https://oauth2.googleapis.com/token``: the JWT bearer grant; the assertion must be RS256 with
  ``aud`` = the token URL, exactly the ``analytics.readonly`` scope and a lifetime of at most one hour
  (signature checked when the fake is given the key's ``public_key``), else HTTP 400 ``invalid_grant``
  (also when ``revoked``). ``DOCS_TOKEN`` is accepted without a trade (no key configured).
- Every other call needs ``Authorization: Bearer <issued token>``, else HTTP 401.
- Admin API ``v1beta``: ``GET /v1beta/accountSummaries`` (``pageSize``, ``pageToken``) and
  ``GET /v1beta/properties/{id}`` (``timeZone``, ``currencyCode``).
- Admin API ``v1alpha`` (P6.08): ``GET /v1alpha/properties/{id}/dataStreams`` (``pageSize``,
  ``pageToken``) lists the property's ``data_streams``; ``GET .../dataStreams/{stream}/
  sKAdNetworkConversionValueSchema`` answers ``skadnetworkConversionValueSchemas`` from ``skan_schemas``.
- Data API ``v1beta``: ``POST /v1beta/properties/{id}:runReport`` with ``dateRanges`` (``date`` as
  ``YYYYMMDD``) or a daily ``firstSessionDate`` ``cohortSpec`` (``cohort`` = the cohort's name,
  ``cohortNthDay`` as four digits), ``orderBys`` by dimension, ``offset``/``limit`` and ``rowCount``,
  ``metadata`` (``timeZone``, ``currencyCode``, ``subjectToThresholding``, ``samplingMetadatas``,
  ``dataLossFromOtherRow``) and, when asked, ``propertyQuota``: every request consumes
  ``tokens_per_request`` of the property's budgets. A property the key cannot read answers 403.

- Data API ``v1alpha``: ``POST /v1alpha/properties/{id}:runFunnelReport`` answers the property's
  ``funnel_rows`` (``funnelStepName`` and the breakdown dimension asked) as ``funnelTable`` with GA4's funnel
  metrics in GA4's recorded shape (P11.73: every metric ``TYPE_INTEGER``, the metric headers listed twice,
  one value per metric in a row; ``funnelVisualization`` with the steps' ``activeUsers``),
  ``propertyQuota`` when asked; a row without a ``date`` dimension matches any range of runReport.

``docs_sample()`` is the committed fixture's property (``fixture_origin: docs``). Without a property
sample, ``runReport`` serves two event rows a day for the asked range, three a page (``connector:contract``).
``redirect_host`` answers runReport with a redirect to that host (the contract's egress probe); ``status``
forces an HTTP error.
"""

import base64
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any, Final
from urllib.parse import parse_qs, urlsplit

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from mia.connectors.base.http import Request, Response
from mia.connectors.ga4.connector import DOCS_TOKEN, SCOPES
from mia.connectors.google_play.fake import docs_credential as play_credential
from mia.connectors.google_play.fake import docs_key
from mia.connectors.google_play.token import TOKEN_URL

JSON: Final = {"Content-Type": "application/json; charset=UTF-8"}
DOCS_PROPERTY: Final = "312345678"
OTHER_PROPERTY: Final = "398765432"
CONTRACT_PAGE: Final = 3
CURRENCY_METRICS: Final = frozenset({"totalRevenue", "totalAdRevenue", "purchaseRevenue"})
QUOTA_LIMITS: Final = {
    "tokensPerDay": 200_000,
    "tokensPerHour": 40_000,
    "tokensPerProjectPerHour": 14_000,
    "concurrentRequests": 10,
    "serverErrorsPerProjectPerHour": 10,
    "potentiallyThresholdedRequestsPerHour": 120,
}

__all__ = ["DOCS_PROPERTY", "FakeGa4Api", "FakeProperty", "docs_credential", "docs_key", "docs_sample"]


@dataclass
class FakeProperty:
    property_id: str
    display_name: str
    time_zone: str = "Europe/Istanbul"
    currency: str = "TRY"
    rows: list[dict[str, dict[str, str]]] = field(default_factory=list)
    """Report rows: ``{"dims": {name: value}, "metrics": {name: value}}``; a request gets the rows that
    have all its dimensions, projected to them (the fake does not aggregate)."""
    thresholded: frozenset[str] = frozenset()
    """Dimensions whose reports GA4 marks ``subjectToThresholding``."""
    sampled: frozenset[str] = frozenset()
    """Dimensions whose reports are sampled."""
    other_loss: frozenset[str] = frozenset()
    """Dimensions whose reports lost rows into ``(other)``."""
    remaining: dict[str, int] = field(default_factory=lambda: dict(QUOTA_LIMITS))
    tokens_per_request: int = 10
    funnel_rows: list[dict[str, dict[str, str]]] = field(default_factory=list)
    """Funnel table rows: ``{"dims": {"funnelStepName": ..., <breakdown>: ...}, "metrics": {...}}``."""
    data_streams: list[dict[str, Any]] = field(default_factory=list)
    """Admin API data streams (``name``, ``type``, ``iosAppStreamData``/``androidAppStreamData``)."""
    skan_schemas: dict[str, dict[str, Any]] = field(default_factory=dict)
    """Data stream id → its SKAdNetworkConversionValueSchema resource."""


def docs_sample() -> list[FakeProperty]:
    """The documented-shape GA4 property of the committed fixture and the scenario."""
    r = []
    for day, event, platform, version, count, users, total in (
        ("20260105", "first_open", "Android", "3.2.1", "14", "14", "14"),
        ("20260105", "session_start", "Android", "3.2.1", "120", "61", "61"),
        ("20260105", "session_start", "iOS", "3.2.0", "88", "40", "40"),
        ("20260106", "session_start", "Android", "3.2.1", "131", "66", "67"),
        ("20260107", "(other)", "Android", "3.2.1", "9", "4", "5"),
    ):
        r.append({"dims": {"date": day, "eventName": event, "platform": platform, "appVersion": version},
                  "metrics": {"eventCount": count, "activeUsers": users, "totalUsers": total}})  # fmt: skip
    for day, country, platform, active, new, revenue, ads in (
        ("20260105", "TR", "Android", "61", "14", "129.990000", "3.418211"),
        ("20260105", "US", "iOS", "40", "9", "0", "1.2"),
        ("20260106", "TR", "Android", "66", "11", "64.99", "2.5"),
    ):
        r.append({"dims": {"date": day, "countryId": country, "platform": platform},
                  "metrics": {"activeUsers": active, "newUsers": new, "totalRevenue": revenue,
                              "totalAdRevenue": ads}})  # fmt: skip
    for day, source, medium, campaign, platform, new, active in (
        ("20260105", "google-play", "organic", "(organic)", "Android", "10", "50"),
        ("20260105", "google", "cpc", "Winter Push", "Android", "4", "11"),
        ("20260106", "google", "cpc", "Winter Push", "Android", "6", "16"),
    ):
        r.append({"dims": {"date": day, "firstUserSource": source, "firstUserMedium": medium,
                           "firstUserCampaignName": campaign, "platform": platform},
                  "metrics": {"newUsers": new, "activeUsers": active}})  # fmt: skip
    for day, campaign, country, new in (
        ("20260105", "Winter Push", "TR", "4"),
        ("20260106", "Winter Push", "TR", "6"),
    ):
        r.append({"dims": {"date": day, "firstUserGoogleAdsCampaignName": campaign, "countryId": country},
                  "metrics": {"newUsers": new}})  # fmt: skip
    for cohort, nth, campaign, active in (
        ("2026-01-05", "0000", "Winter Push", "4"),
        ("2026-01-05", "0001", "Winter Push", "2"),
        ("2026-01-05", "0000", "(organic)", "10"),
        ("2026-01-06", "0000", "Winter Push", "6"),
    ):
        r.append({"dims": {"cohort": cohort, "cohortNthDay": nth, "firstUserCampaignName": campaign},
                  "metrics": {"cohortActiveUsers": active}})  # fmt: skip
    return [
        FakeProperty(
            DOCS_PROPERTY,
            "MagicWeather - GA4",
            rows=r,
            thresholded=frozenset({"firstUserGoogleAdsCampaignName"}),
            sampled=frozenset({"cohort"}),
            other_loss=frozenset({"eventName"}),
        ),
        FakeProperty(OTHER_PROPERTY, "PocketSky - GA4", time_zone="UTC", currency="USD"),
    ]


def skan_sample(property_id: str = DOCS_PROPERTY) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    """An iOS and an Android data stream, and the iOS stream's SKAN schema in the Admin API's shape."""
    base = f"properties/{property_id}/dataStreams"
    streams = [
        {"name": f"{base}/1000000001", "type": "IOS_APP_DATA_STREAM", "displayName": "MagicWeather iOS",
         "iosAppStreamData": {"bundleId": "com.example.magicweather", "firebaseAppId": "1:1:ios:1"}},
        {"name": f"{base}/1000000002", "type": "ANDROID_APP_DATA_STREAM", "displayName": "Weather Android",
         "androidAppStreamData": {"packageName": "com.example.magicweather", "firebaseAppId": "1:1:a:1"}},
    ]  # fmt: skip
    purchase = [{"eventName": "purchase", "minEventCount": "1", "maxEventCount": "1"}]
    schema = {
        "name": f"{base}/1000000001/sKAdNetworkConversionValueSchema/1",
        "applyConversionValues": True,
        "postbackWindowOne": {
            "postbackWindowSettingsEnabled": True,
            "conversionValues": [
                {"displayName": "Opened", "fineValue": 1, "coarseValue": "COARSE_VALUE_LOW",
                 "eventMappings": [{"eventName": "first_open", "minEventCount": "1"}]},
                {"displayName": "Purchased", "fineValue": 24, "coarseValue": "COARSE_VALUE_HIGH",
                 "eventMappings": purchase, "lockEnabled": True},
            ],
        },
        "postbackWindowTwo": {
            "postbackWindowSettingsEnabled": True,
            "conversionValues": [
                {"displayName": "Purchased", "coarseValue": "COARSE_VALUE_HIGH", "eventMappings": purchase},
            ],
        },
    }  # fmt: skip
    return streams, {"1000000001": schema}


def docs_credential(key: rsa.RSAPrivateKey) -> dict[str, str]:
    """A service account key credential (the GA4 card asks for the key only)."""
    return {"service_account_json": play_credential(key)["service_account_json"]}


def _unb64(part: str) -> bytes:
    return base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))


def _error(status: int, message: str, state: str) -> Response:
    return Response(status, {"error": {"code": status, "message": message, "status": state}}, JSON)


def _days(start: str, end: str) -> list[date]:
    first, last = date.fromisoformat(start), date.fromisoformat(end)
    return [first + timedelta(days=i) for i in range((last - first).days + 1)]


@dataclass
class FakeGa4Api:
    status: int = 200
    redirect_host: str | None = None
    properties: list[FakeProperty] | None = None
    public_key: rsa.RSAPublicKey | None = None
    forbidden: frozenset[str] = frozenset()
    """Property ids (or ``admin``) answered with HTTP 403."""
    revoked: bool = False
    seen: list[str] = field(default_factory=list)
    headers_seen: list[dict[str, str]] = field(default_factory=list)
    assertions: list[dict[str, Any]] = field(default_factory=list)
    issued: set[str] = field(default_factory=set)
    queries: list[dict[str, Any]] = field(default_factory=list)

    @staticmethod
    def window_of(url: str) -> tuple[str, str] | None:
        return None  # the window travels in the JSON body, not in the URL

    def prop(self, property_id: str) -> FakeProperty | None:
        return next((p for p in self.properties or [] if p.property_id == property_id), None)

    async def __call__(self, request: Request) -> Response:
        url = request.url
        self.seen.append(url)
        self.headers_seen.append(dict(request.headers))
        if self.status != 200:
            return Response(self.status, b"fake error", {"Content-Type": "text/plain"})
        parts = urlsplit(url)
        q = {k: v[0] for k, v in parse_qs(parts.query).items()}
        if url.split("?", 1)[0] == TOKEN_URL:
            return self._token(request)
        auth = next((v for k, v in request.headers.items() if k.lower() == "authorization"), "")
        token = auth.removeprefix("Bearer ")
        if not auth.startswith("Bearer ") or (token not in self.issued and token != DOCS_TOKEN):
            return _error(401, "Request had invalid authentication credentials.", "UNAUTHENTICATED")
        if parts.hostname == "analyticsadmin.googleapis.com" and parts.path == "/v1beta/accountSummaries":
            return self._summaries(q)
        if parts.hostname == "analyticsadmin.googleapis.com" and parts.path.startswith(
            "/v1alpha/properties/"
        ):
            return self._skan(parts.path.removeprefix("/v1alpha/properties/").split("/"), q)
        if parts.hostname == "analyticsadmin.googleapis.com" and parts.path.startswith("/v1beta/properties/"):
            return self._property(parts.path.removeprefix("/v1beta/properties/"))
        if (
            parts.hostname == "analyticsdata.googleapis.com"
            and parts.path.startswith("/v1alpha/properties/")
            and parts.path.endswith(":runFunnelReport")
            and request.method == "POST"
        ):
            property_id = parts.path.removeprefix("/v1alpha/properties/").removesuffix(":runFunnelReport")
            return self._run_funnel(property_id, json.loads(request.content or b"{}"))
        if (
            parts.hostname == "analyticsdata.googleapis.com"
            and parts.path.startswith("/v1beta/properties/")
            and parts.path.endswith(":runReport")
            and request.method == "POST"
        ):
            if self.redirect_host is not None:
                return Response(307, b"", {"Location": f"https://{self.redirect_host}{parts.path}"})
            property_id = parts.path.removeprefix("/v1beta/properties/").removesuffix(":runReport")
            return self._run_report(property_id, json.loads(request.content or b"{}"))
        return _error(404, "Not Found", "NOT_FOUND")

    # --- token endpoint ---

    def _token(self, request: Request) -> Response:
        form = {k: v[0] for k, v in parse_qs((request.content or b"").decode("ascii")).items()}
        bad = Response(400, {"error": "invalid_grant", "error_description": "Invalid JWT Signature."}, JSON)
        if self.revoked or form.get("grant_type") != "urn:ietf:params:oauth:grant-type:jwt-bearer":
            return bad
        try:
            head_b64, claims_b64, sig_b64 = form.get("assertion", "").split(".")
            header = json.loads(_unb64(head_b64))
            claims = json.loads(_unb64(claims_b64))
            signature = _unb64(sig_b64)
        except ValueError:
            return bad
        self.assertions.append({"header": header, "claims": claims})
        if header.get("alg") != "RS256" or claims.get("aud") != TOKEN_URL:
            return bad
        if str(claims.get("scope", "")).split() != list(SCOPES):
            return bad
        if not isinstance(claims.get("exp"), int) or claims["exp"] - int(claims.get("iat", 0)) > 3600:
            return bad
        if self.public_key is not None:
            try:
                self.public_key.verify(
                    signature, f"{head_b64}.{claims_b64}".encode("ascii"), padding.PKCS1v15(), hashes.SHA256()
                )
            except InvalidSignature:
                return bad
        token = f"ya29.fake-access-{len(self.issued) + 1}"
        self.issued.add(token)
        return Response(200, {"access_token": token, "expires_in": 3599, "token_type": "Bearer"}, JSON)

    # --- Admin API ---

    def _summaries(self, q: Mapping[str, str]) -> Response:
        if "admin" in self.forbidden:
            return _error(403, "The caller does not have permission", "PERMISSION_DENIED")
        props = [p for p in self.properties or [] if p.property_id not in self.forbidden]
        summaries = [
            {
                "name": f"accountSummaries/{200000 + i}",
                "account": f"accounts/{200000 + i}",
                "displayName": f"Account {i + 1}",
                "propertySummaries": [
                    {
                        "property": f"properties/{p.property_id}",
                        "displayName": p.display_name,
                        "propertyType": "PROPERTY_TYPE_ORDINARY",
                        "parent": f"accounts/{200000 + i}",
                    }
                ],
            }
            for i, p in enumerate(props)
        ]
        size, offset = int(q.get("pageSize", "50")), int(q.get("pageToken", "0") or "0")
        body: dict[str, Any] = {"accountSummaries": summaries[offset : offset + size]}
        if offset + size < len(summaries):
            body["nextPageToken"] = str(offset + size)
        return Response(200, body, JSON)

    def _skan(self, path: list[str], q: Mapping[str, str]) -> Response:
        found = self.prop(path[0])
        if found is None or path[0] in self.forbidden or "admin" in self.forbidden:
            return _error(403, "The caller does not have permission", "PERMISSION_DENIED")
        if len(path) == 2 and path[1] == "dataStreams":
            size = int(q.get("pageSize", "200"))
            start = int(q.get("pageToken", "0"))
            page = found.data_streams[start : start + size]
            body: dict[str, Any] = {"dataStreams": page}
            if start + size < len(found.data_streams):
                body["nextPageToken"] = str(start + size)
            return Response(200, body, JSON)
        if len(path) == 4 and path[1] == "dataStreams" and path[3] == "sKAdNetworkConversionValueSchema":
            names = {str(d["name"]).rsplit("/", 1)[-1] for d in found.data_streams}
            if path[2] not in names:
                return _error(404, "Requested entity was not found.", "NOT_FOUND")
            schema = found.skan_schemas.get(path[2])
            return Response(200, {"skadnetworkConversionValueSchemas": [schema]} if schema else {}, JSON)
        return _error(404, "Not Found", "NOT_FOUND")

    def _property(self, property_id: str) -> Response:
        found = self.prop(property_id)
        if found is None or property_id in self.forbidden or "admin" in self.forbidden:
            return _error(403, "The caller does not have permission", "PERMISSION_DENIED")
        body = {
            "name": f"properties/{property_id}",
            "displayName": found.display_name,
            "timeZone": found.time_zone,
            "currencyCode": found.currency,
        }
        return Response(200, body, JSON)

    # --- Data API ---

    def _spend(self, prop: FakeProperty, query: Mapping[str, Any], body: dict[str, Any]) -> None:
        for key in ("tokensPerDay", "tokensPerHour", "tokensPerProjectPerHour"):
            prop.remaining[key] = max(prop.remaining[key] - prop.tokens_per_request, 0)
        if query.get("returnPropertyQuota"):
            body["propertyQuota"] = {
                k: {"consumed": prop.tokens_per_request if k.startswith("tokens") else 0, "remaining": v}
                for k, v in prop.remaining.items()
            }

    def _run_funnel(self, property_id: str, query: dict[str, Any]) -> Response:
        self.queries.append({"property": property_id, "funnel": True, **query})
        found = self.prop(property_id)
        if found is None or property_id in self.forbidden:
            return _error(403, f"No permission for properties/{property_id}", "PERMISSION_DENIED")
        breakdown = query.get("funnelBreakdown", {}).get("breakdownDimension", {}).get("name")
        dims = ["funnelStepName", *([breakdown] if breakdown else [])]
        metrics = [
            "activeUsers",
            "funnelStepCompletionRate",
            "funnelStepAbandonments",
            "funnelStepAbandonmentRate",
        ]
        steps = [s["name"] for s in query.get("funnel", {}).get("steps", [])]
        rows = [
            r for r in found.funnel_rows
            if set(r["dims"]) == set(dims) and r["dims"]["funnelStepName"].split(". ", 1)[-1] in steps
        ][: int(query.get("limit", "10000"))]  # fmt: skip
        # GA4's real answer (recorded 2026-12-04, P11.73): every funnel metric typed TYPE_INTEGER (rates
        # too) and the metric headers listed twice while each row carries one value per metric
        headers = [{"name": m, "type": "TYPE_INTEGER"} for m in metrics] * 2
        table: dict[str, Any] = {
            "dimensionHeaders": [{"name": d} for d in dims],
            "metricHeaders": headers,
            "rows": [
                {
                    "dimensionValues": [{"value": r["dims"][d]} for d in dims],
                    "metricValues": [{"value": r["metrics"].get(m, "0")} for m in metrics],
                }
                for r in rows
            ],
            "metadata": {},
        }
        if found.sampled & {"funnelStepName"}:
            table["metadata"]["samplingMetadatas"] = [
                {"samplesReadCount": "800", "samplingSpaceSize": "9000"}
            ]
        body: dict[str, Any] = {
            "funnelTable": table,
            "funnelVisualization": {
                "dimensionHeaders": [{"name": "funnelStepName"}],
                "metricHeaders": [{"name": "activeUsers", "type": "TYPE_INTEGER"}] * 2,
                "metadata": {},
                "rows": [
                    {
                        "dimensionValues": [{"value": r["dims"]["funnelStepName"]}],
                        "metricValues": [{"value": r["metrics"].get("activeUsers", "0")}],
                    }
                    for r in rows
                    if r["dims"].get(breakdown or "", "RESERVED_TOTAL") == "RESERVED_TOTAL"
                ],
            },
            "kind": "analyticsData#runFunnelReport",
        }
        self._spend(found, query, body)
        return Response(200, body, JSON)

    def _run_report(self, property_id: str, query: dict[str, Any]) -> Response:
        self.queries.append({"property": property_id, **query})
        dims = [d["name"] for d in query.get("dimensions", [])]
        metrics = [m["name"] for m in query.get("metrics", [])]
        offset, limit = int(query.get("offset", "0")), int(query.get("limit", "10000"))
        if self.properties is None:  # the contract: any property, two rows a day
            prop = FakeProperty(property_id, "Contract property", time_zone="UTC", currency="USD")
            [span] = query["dateRanges"]
            rows = [
                {"dims": {"date": d.strftime("%Y%m%d"), "eventName": f"event_{i}", "platform": "Android",
                          "appVersion": "1.0"}, "metrics": {"eventCount": "3", "activeUsers": "2",
                                                     "totalUsers": "2"}}
                for d in _days(span["startDate"], span["endDate"]) for i in range(2)
            ]  # fmt: skip
            limit = min(limit, CONTRACT_PAGE)
        else:
            found = self.prop(property_id)
            if found is None or property_id in self.forbidden:
                return _error(
                    403,
                    f"User does not have sufficient permissions for this property. properties/{property_id}",
                    "PERMISSION_DENIED",
                )
            prop, rows = found, self._select(found, dims, query)
        selected = [
            {
                "dims": {d: r["dims"][d] for d in dims},
                "metrics": {m: r["metrics"].get(m, "0") for m in metrics},
            }
            for r in rows
            if all(d in r["dims"] for d in dims)
        ]
        order = [o["dimension"]["dimensionName"] for o in query.get("orderBys", []) if "dimension" in o]
        selected.sort(key=lambda r: tuple(r["dims"][d] for d in order))
        page = selected[offset : offset + limit]
        body: dict[str, Any] = {
            "dimensionHeaders": [{"name": d} for d in dims],
            "metricHeaders": [
                {"name": m, "type": "TYPE_CURRENCY" if m in CURRENCY_METRICS else "TYPE_INTEGER"}
                for m in metrics
            ],
            "rows": [
                {
                    "dimensionValues": [{"value": r["dims"][d]} for d in dims],
                    "metricValues": [{"value": r["metrics"][m]} for m in metrics],
                }
                for r in page
            ],
            "rowCount": len(selected),
            "metadata": {"currencyCode": prop.currency, "timeZone": prop.time_zone},
            "kind": "analyticsData#runReport",
        }
        if not page:
            del body["rows"]
        meta = body["metadata"]
        if prop.thresholded & set(dims):
            meta["subjectToThresholding"] = True
        if prop.sampled & set(dims):
            meta["samplingMetadatas"] = [{"samplesReadCount": "51000", "samplingSpaceSize": "1200000"}]
        if prop.other_loss & set(dims):
            meta["dataLossFromOtherRow"] = True
        if prop.thresholded & set(dims):
            left = prop.remaining["potentiallyThresholdedRequestsPerHour"]
            prop.remaining["potentiallyThresholdedRequestsPerHour"] = max(left - 1, 0)
        self._spend(prop, query, body)
        return Response(200, body, JSON)

    @staticmethod
    def _select(prop: FakeProperty, dims: list[str], query: Mapping[str, Any]) -> list[dict[str, Any]]:
        if "cohortSpec" in query:
            names = {c["name"] for c in query["cohortSpec"]["cohorts"]}
            last = int(query["cohortSpec"]["cohortsRange"]["endOffset"])
            return [
                r for r in prop.rows
                if set(r["dims"]) == set(dims) and r["dims"].get("cohort") in names
                and int(r["dims"].get("cohortNthDay", "0")) <= last
            ]  # fmt: skip
        [span] = query["dateRanges"]
        days = {d.strftime("%Y%m%d") for d in _days(span["startDate"], span["endDate"])}
        return [
            r for r in prop.rows
            if set(r["dims"]) == set(dims) and ("date" not in r["dims"] or r["dims"]["date"] in days)
        ]  # fmt: skip
