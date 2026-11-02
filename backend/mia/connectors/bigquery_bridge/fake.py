# SPDX-License-Identifier: AGPL-3.0-only

"""A fake BigQuery for tests: token endpoint, BigQuery REST, Storage Read API, Cloud Storage and the GA4
Admin API's property.

It is a transport for the base client (``make_client(..., transport=FakeBigQueryApi(...))``), never a server,
and reaches no network. It answers the way the documented APIs do:

- ``POST https://oauth2.googleapis.com/token``: the JWT bearer grant; the assertion must be RS256 with
  ``aud`` = the token URL, exactly the read scopes or exactly the extract scopes and a lifetime of at most one
  hour (signature checked when the fake is given the key's ``public_key``), else HTTP 400 ``invalid_grant``.
  ``DOCS_TOKEN`` is accepted without a trade (no key configured).
- Every other call needs ``Authorization: Bearer <issued token>``, else HTTP 401, and a token carrying one
  of the scopes the called API's Google service configuration accepts (``ACCEPTED_SCOPES``), else HTTP 403
  ``ACCESS_TOKEN_SCOPE_INSUFFICIENT``: the Storage Read API accepts only ``bigquery`` or ``cloud-platform``
  (not ``bigquery.readonly``), an extract job needs ``bigquery``, Cloud Storage a ``devstorage`` scope and the
  Admin API an ``analytics`` scope.
- BigQuery ``v2``: ``GET /projects``, ``/projects/{p}/datasets``, ``/projects/{p}/datasets/{d}``
  (``defaultTableExpirationMs``), ``…/tables`` and ``…/tables/{t}`` (``numRows``, ``lastModifiedTime``,
  ``expirationTime``; 404 for a missing table), ``maxResults``/``pageToken``; ``POST /projects/{p}/jobs`` (an
  extract job: Parquet files into the fake bucket, ``RUNNING`` for ``running_polls`` polls, then ``DONE``)
  and ``GET /projects/{p}/jobs/{id}``.
- Storage Read API ``v1``: ``POST /v1/projects/{p}/datasets/{d}/tables/{t}`` creates an Arrow read session
  (``selectedFields`` honoured, at most ``maxStreamCount`` streams, none for an empty table) and
  ``GET /v1/{stream}?offset=N`` answers a JSON array of ``ReadRowsResponse`` with serialized record batches,
  at most ``rows_per_answer`` rows per call, and ``stats.progress.atResponseEnd`` below 1 until the stream's
  last row. ``storage_forbidden`` answers the session with 403 (the API not enabled).
- Cloud Storage ``v1``: object listing by ``prefix`` and ``alt=media`` downloads of the extract files.
- Admin API ``v1beta``: ``GET /v1beta/properties/{id}`` (``timeZone``).

The fake's Arrow schema is the export's as BigQuery has it today: it has a field MIA does not pin
(``session_traffic_source_last_click``) and a nested one (``device.web_info``); a dataset marked ``legacy``
lacks the newer ``collected_traffic_source``, ``publisher`` and ``is_active_user`` fields.

``docs_sample()`` is the committed fixture's dataset (``fixture_origin: docs``). Without datasets, any
``events_YYYYMMDD`` table has two events (``connector:contract``). ``redirect_host`` answers ReadRows with a
redirect to that host (the contract's egress probe); ``status`` forces an HTTP error.
"""

import base64
import io
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any, Final
from urllib.parse import parse_qs, unquote, urlsplit

import pyarrow as pa
import pyarrow.parquet as pq
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from mia.connectors.base.http import Request, Response
from mia.connectors.bigquery_bridge.connector import DOCS_TOKEN, EXTRACT_SCOPES, READ_SCOPES
from mia.connectors.bigquery_bridge.events import EXPORT_COLUMNS
from mia.connectors.google_play.fake import docs_credential as play_credential
from mia.connectors.google_play.fake import docs_key
from mia.connectors.google_play.token import TOKEN_URL

JSON: Final = {"Content-Type": "application/json; charset=UTF-8"}
DOCS_PROJECT: Final = "magicweather-prod"
DOCS_DATASET: Final = "analytics_312345678"
OTHER_DATASET: Final = "analytics_398765432"
DOCS_BUCKET: Final = "magicweather-mia-exports"
LOCATION: Final = "US"
_AUTH: Final = "https://www.googleapis.com/auth/"
ACCEPTED_SCOPES: Final[Mapping[str, frozenset[str]]] = {
    "storage_read": frozenset({f"{_AUTH}bigquery", f"{_AUTH}cloud-platform"}),
    "bigquery_read": frozenset(
        {
            f"{_AUTH}bigquery",
            f"{_AUTH}bigquery.readonly",
            f"{_AUTH}cloud-platform",
            f"{_AUTH}cloud-platform.read-only",
        }
    ),
    "bigquery_job": frozenset({f"{_AUTH}bigquery", f"{_AUTH}cloud-platform"}),
    "gcs_read": frozenset(
        {
            f"{_AUTH}devstorage.read_only",
            f"{_AUTH}devstorage.read_write",
            f"{_AUTH}devstorage.full_control",
            f"{_AUTH}cloud-platform",
            f"{_AUTH}cloud-platform.read-only",
        }
    ),
    "admin_read": frozenset({f"{_AUTH}analytics.readonly", f"{_AUTH}analytics.edit"}),
}
"""The OAuth scopes each called API accepts (Google's service configurations, e.g.
``google/cloud/bigquery/storage/v1/bigquerystorage_v1.yaml``: ``BigQueryRead.*`` takes ``bigquery`` or
``cloud-platform`` only); a token needs at least one of them."""
LAST_MODIFIED_BASE: Final = 1_767_650_000_000
"""A table's ``lastModifiedTime`` (epoch ms) is this plus its revision."""

__all__ = [
    "DOCS_DATASET",
    "DOCS_PROJECT",
    "FakeBigQueryApi",
    "FakeDataset",
    "docs_credential",
    "docs_key",
    "docs_sample",
    "export_schema",
]

_SESSION_TABLE = re.compile(r"\A/v1/projects/([^/]+)/datasets/([^/]+)/tables/([^/]+)\Z")
_STREAM = re.compile(r"\A/v1/(projects/[^/]+/locations/[^/]+/sessions/[^/]+/streams/[^/]+)\Z")
_DAY_TABLE = re.compile(r"/tables/events_([0-9]{8})(?:$|[/?])")


def export_schema(legacy: bool = False) -> pa.Schema:
    """The GA4 export's Arrow schema as the fake's BigQuery has it (more than MIA pins, see the module)."""
    fields = []
    for column in EXPORT_COLUMNS:
        if legacy and column.name in ("collected_traffic_source", "publisher", "is_active_user"):
            continue
        if column.name == "device":
            web = pa.struct([pa.field(n, pa.string()) for n in ("browser", "browser_version", "hostname")])
            fields.append(pa.field("device", pa.struct([*column.type, pa.field("web_info", web)])))
        else:
            fields.append(column)
    last_click = pa.struct([pa.field("manual_campaign", pa.struct([pa.field("source", pa.string())]))])
    fields.append(pa.field("session_traffic_source_last_click", last_click))
    return pa.schema(fields)


@dataclass
class FakeDataset:
    project: str
    dataset: str
    time_zone: str = "Europe/Istanbul"
    tables: dict[date, list[dict[str, Any]]] = field(default_factory=dict)
    """Export rows per table day (``events_YYYYMMDD``), as the export's JSON-like records."""
    revisions: dict[date, int] = field(default_factory=dict)
    """A table's revision (bumped by a restatement); ``lastModifiedTime`` follows it."""
    expiration_ms: int | None = None
    """The dataset's ``defaultTableExpirationMs`` (the sandbox: 60 days)."""
    legacy: bool = False

    @property
    def property_id(self) -> str:
        return self.dataset.removeprefix("analytics_")


def _event(
    day: date, seconds: int, name: str, pseudo: str, params: list[tuple[str, str, Any]], **extra: Any
) -> dict[str, Any]:
    stamp = (
        int(datetime(day.year, day.month, day.day, tzinfo=UTC).timestamp() * 1_000_000) + seconds * 1_000_000
    )
    typed = []
    for key, kind, value in params:
        slot = {"string_value": None, "int_value": None, "float_value": None, "double_value": None}
        slot[f"{kind}_value"] = value
        typed.append({"key": key, "value": slot})
    return {
        "event_date": f"{day:%Y%m%d}",
        "event_timestamp": stamp,
        "event_name": name,
        "event_params": typed,
        "user_pseudo_id": pseudo,
        "platform": extra.pop("platform", "ANDROID"),
        "stream_id": extra.pop("stream_id", "4180000001"),
        "app_info": extra.pop(
            "app_info",
            {
                "id": "com.magicweather.app",
                "version": "3.2.1",
                "install_store": "com.android.vending",
                "firebase_app_id": "1:100000000001:android:0a1b2c3d4e5f",
                "install_source": None,
            },
        ),
        "geo": extra.pop("geo", {"country": "Turkey", "continent": "Asia", "city": "Istanbul"}),
        "device": extra.pop(
            "device",
            {
                "category": "mobile",
                "mobile_brand_name": "Google",
                "operating_system": "Android",
                "operating_system_version": "Android 15",
                "language": "tr-tr",
                "time_zone_offset_seconds": 10800,
                "advertising_id": None,
                "is_limited_ad_tracking": "Yes",
                "web_info": {"browser": None, "browser_version": None, "hostname": None},
            },
        ),
        "traffic_source": extra.pop(
            "traffic_source", {"name": "Winter Push", "medium": "cpc", "source": "google"}
        ),
        "user_properties": extra.pop("user_properties", []),
        "is_active_user": True,
        **extra,
    }


def docs_sample() -> list[FakeDataset]:
    """The documented-shape GA4 export of the committed fixture and the scenario (three days)."""
    d5, d6, d7 = date(2026, 1, 5), date(2026, 1, 6), date(2026, 1, 7)
    plan = {"string_value": "free", "int_value": None, "float_value": None, "double_value": None,
            "set_timestamp_micros": 1767571200000000}  # fmt: skip
    tier = [{"key": "plan", "value": plan}]
    ios = {
        "platform": "IOS",
        "stream_id": "4180000002",
        "app_info": {"id": "com.magicweather.ios", "version": "3.2.0", "install_store": None,
                     "firebase_app_id": "1:100000000001:ios:9f8e7d6c5b4a", "install_source": None},
        "device": {"category": "mobile", "mobile_brand_name": "Apple", "operating_system": "iOS",
                   "operating_system_version": "iOS 19.1", "language": "en-us",
                   "time_zone_offset_seconds": -18000,
                   "vendor_id": "6D0F6F3A-0000-4000-8000-00000000A001", "is_limited_ad_tracking": "No"},
        "geo": {"country": "United States", "continent": "Americas", "city": "Austin"},
        "traffic_source": {"name": "(direct)", "medium": "(none)", "source": "(direct)"},
    }  # fmt: skip
    rows = {
        d5: [
            _event(d5, 3600, "first_open", "pseudo-a1", [("ga_session_id", "int", 1767574800)],
                   user_properties=tier, user_first_touch_timestamp=1767574800000000),
            _event(d5, 3605, "session_start", "pseudo-a1", [("ga_session_id", "int", 1767574800),
                                                             ("engaged_session_event", "int", 1)]),
            _event(d5, 7200, "in_app_purchase", "pseudo-a1",
                   [("product_id", "string", "pro_monthly"), ("value", "double", 129.99),
                    ("currency", "string", "TRY")], event_value_in_usd=3.78, user_id="customer-42"),
            _event(d5, 9000, "session_start", "pseudo-b2", [("ga_session_id", "int", 1767580200)], **ios),
        ],
        d6: [
            _event(d6, 600, "session_start", "pseudo-a1", [("ga_session_id", "int", 1767658200)]),
            _event(d6, 900, "ad_impression", "pseudo-a1",
                   [("ad_format", "string", "banner"), ("value", "double", 0.0021)],
                   publisher={"ad_revenue_in_usd": 0.0021, "ad_format": "banner",
                              "ad_source_name": "AdMob Network",
                              "ad_unit_id": "ca-app-pub-1/2"}),
        ],
        d7: [
            _event(d7, 1200, "session_start", "pseudo-b2", [("ga_session_id", "int", 1767745200)], **ios),
        ],
    }  # fmt: skip
    return [
        FakeDataset(DOCS_PROJECT, DOCS_DATASET, tables=rows, expiration_ms=60 * 86_400_000),
        FakeDataset(DOCS_PROJECT, OTHER_DATASET, time_zone="UTC"),
    ]


def docs_credential(key: rsa.RSAPrivateKey, **settings: str) -> dict[str, str]:
    """A service account key credential plus the optional settings (``extract_bucket``, time zone)."""
    return {"service_account_json": play_credential(key)["service_account_json"], **settings}


def _unb64(part: str) -> bytes:
    return base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))


def _error(status: int, message: str, state: str) -> Response:
    return Response(status, {"error": {"code": status, "message": message, "status": state}}, JSON)


def _api_of(host: str | None, path: str, method: str) -> str | None:
    """Which ``ACCEPTED_SCOPES`` entry a call is checked against; ``None`` for an unknown endpoint."""
    if host == "bigquerystorage.googleapis.com":
        return "storage_read"
    if host == "bigquery.googleapis.com":
        return "bigquery_job" if method == "POST" else "bigquery_read"
    if host == "storage.googleapis.com":
        return "gcs_read"
    if host == "analyticsadmin.googleapis.com":
        return "admin_read"
    return None


def _scope_error() -> Response:
    body = {
        "error": {
            "code": 403,
            "message": "Request had insufficient authentication scopes.",
            "status": "PERMISSION_DENIED",
            "details": [{"reason": "ACCESS_TOKEN_SCOPE_INSUFFICIENT"}],
        }
    }
    return Response(403, body, JSON)


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


@dataclass
class _Session:
    table: pa.Table
    streams: list[tuple[int, int]]
    """``(first row, row count)`` of each stream in ``table``."""


@dataclass
class FakeBigQueryApi:
    status: int = 200
    redirect_host: str | None = None
    datasets: list[FakeDataset] | None = None
    public_key: rsa.RSAPublicKey | None = None
    storage_forbidden: bool = False
    """The Storage Read API answers 403 (not enabled, no read session role): the extract fallback applies."""
    extract_forbidden: bool = False
    """Starting an extract job answers 403 (no BigQuery Job User role): the fallback fails too."""
    forbidden: frozenset[str] = frozenset()
    """Dataset ids (or ``admin``) answered with HTTP 403."""
    rows_per_answer: int = 1
    """ReadRows rows per call; the connector reads again from the offset (``connector:contract`` pages)."""
    batch_rows: int = 1
    running_polls: int = 1
    revoked: bool = False
    seen: list[str] = field(default_factory=list)
    headers_seen: list[dict[str, str]] = field(default_factory=list)
    assertions: list[dict[str, Any]] = field(default_factory=list)
    issued: dict[str, tuple[str, ...]] = field(default_factory=dict)
    sessions: dict[str, _Session] = field(default_factory=dict)
    session_requests: list[dict[str, Any]] = field(default_factory=list)
    jobs: dict[str, dict[str, Any]] = field(default_factory=dict)
    bucket: dict[str, bytes] = field(default_factory=dict)

    @staticmethod
    def window_of(url: str) -> tuple[str, str] | None:
        """The day of a read session's ``events_YYYYMMDD`` table."""
        match = _DAY_TABLE.search(urlsplit(url).path)
        if match is None:
            return None
        day = date(int(match.group(1)[:4]), int(match.group(1)[4:6]), int(match.group(1)[6:]))
        return day.isoformat(), day.isoformat()

    def find(self, project: str, dataset: str) -> FakeDataset | None:
        if self.datasets is None:  # the contract: any dataset, two events a day
            return FakeDataset(project, dataset, time_zone="UTC")
        return next((d for d in self.datasets if (d.project, d.dataset) == (project, dataset)), None)

    def rows_of(self, found: FakeDataset, day: date) -> list[dict[str, Any]] | None:
        if self.datasets is None:
            return [_event(day, 60 * (i + 1), f"event_{i}", f"pseudo-{i}", []) for i in range(2)]
        return found.tables.get(day)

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
        scopes = self.issued.get(token)  # None: the docs token, any scope
        host, path = parts.hostname, unquote(parts.path)
        api = _api_of(host, path, request.method)
        if api is not None and scopes is not None and not ACCEPTED_SCOPES[api] & set(scopes):
            return _scope_error()
        if host == "analyticsadmin.googleapis.com" and path.startswith("/v1beta/properties/"):
            return self._property(path.removeprefix("/v1beta/properties/"))
        if host == "bigquerystorage.googleapis.com":
            match = _SESSION_TABLE.match(path)
            if match is not None and request.method == "POST":
                project, dataset, table = match.groups()
                return self._create_session(project, dataset, table, json.loads(request.content or b"{}"))
            stream = _STREAM.match(path)
            if stream is not None and request.method == "GET":
                if self.redirect_host is not None:
                    return Response(307, b"", {"Location": f"https://{self.redirect_host}{parts.path}"})
                return self._read_rows(stream.group(1), int(q.get("offset", "0")))
        if host == "bigquery.googleapis.com" and path.startswith("/bigquery/v2/"):
            return self._bigquery(request, path.removeprefix("/bigquery/v2"), q)
        if host == "storage.googleapis.com" and path.startswith("/storage/v1/b/"):
            return self._gcs(path.removeprefix("/storage/v1/b/"), q)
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
        scopes = tuple(str(claims.get("scope", "")).split())
        if header.get("alg") != "RS256" or claims.get("aud") != TOKEN_URL:
            return bad
        if scopes not in (READ_SCOPES, EXTRACT_SCOPES):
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
        self.issued[token] = scopes
        return Response(200, {"access_token": token, "expires_in": 3599, "token_type": "Bearer"}, JSON)

    # --- Admin API ---

    def _property(self, property_id: str) -> Response:
        found = next((d for d in self.datasets or [] if d.property_id == property_id), None)
        if found is None or "admin" in self.forbidden:
            return _error(403, "The caller does not have permission", "PERMISSION_DENIED")
        body = {"name": f"properties/{property_id}", "timeZone": found.time_zone, "currencyCode": "TRY"}
        return Response(200, body, JSON)

    # --- BigQuery REST ---

    @staticmethod
    def _page(items: list[dict[str, Any]], key: str, q: Mapping[str, str]) -> Response:
        size, offset = int(q.get("maxResults", "50")), int(q.get("pageToken", "0") or "0")
        body: dict[str, Any] = {key: items[offset : offset + size]}
        if offset + size < len(items):
            body["nextPageToken"] = str(offset + size)
        return Response(200, body, JSON)

    def _bigquery(self, request: Request, path: str, q: Mapping[str, str]) -> Response:
        segments = path.strip("/").split("/")
        known = self.datasets or []
        if segments == ["projects"]:
            projects = sorted({d.project for d in known})
            return self._page([{"projectReference": {"projectId": p}} for p in projects], "projects", q)
        if len(segments) == 3 and segments[2] == "jobs" and request.method == "POST":
            if self.extract_forbidden:
                return _error(403, "Access Denied: Project: bigquery.jobs.create", "PERMISSION_DENIED")
            return self._start_extract(segments[1], json.loads(request.content or b"{}"))
        if len(segments) == 4 and segments[2] == "jobs":
            job = self.jobs.get(segments[3])
            if job is None:
                return _error(404, "Not found: Job", "NOT_FOUND")
            job["_polls"] += 1
            if job["_polls"] > self.running_polls:
                job["status"] = {"state": "DONE"}
            return Response(200, {k: v for k, v in job.items() if not k.startswith("_")}, JSON)
        if len(segments) == 3 and segments[2] == "datasets":
            items = [{"datasetReference": {"projectId": d.project, "datasetId": d.dataset}}
                     for d in known if d.project == segments[1]]  # fmt: skip
            items.append({"datasetReference": {"projectId": segments[1], "datasetId": "scratch"}})
            return self._page(items, "datasets", q)
        if len(segments) >= 4 and segments[2] == "datasets":
            found = self.find(segments[1], segments[3])
            if found is None or found.dataset in self.forbidden:
                return _error(403 if found else 404, "Access Denied: Dataset", "PERMISSION_DENIED")
            if len(segments) == 4:
                body: dict[str, Any] = {
                    "datasetReference": {"projectId": found.project, "datasetId": found.dataset}
                }
                if found.expiration_ms is not None:
                    body["defaultTableExpirationMs"] = str(found.expiration_ms)
                return Response(200, body, JSON)
            if segments[4:] == ["tables"]:
                names = sorted(f"events_{d:%Y%m%d}" for d in found.tables)
                return self._page([{"tableReference": {"tableId": n}} for n in names], "tables", q)
            if len(segments) == 6 and segments[4] == "tables":
                return self._table(found, segments[5])
        return _error(404, "Not Found", "NOT_FOUND")

    def _day(self, table: str) -> date | None:
        match = re.fullmatch(r"events_([0-9]{4})([0-9]{2})([0-9]{2})", table)
        return None if match is None else date(*(int(g) for g in match.groups()))

    def _table(self, found: FakeDataset, table: str) -> Response:
        day = self._day(table)
        rows = None if day is None else self.rows_of(found, day)
        if day is None or rows is None:
            return _error(404, f"Not found: Table {found.project}:{found.dataset}.{table}", "NOT_FOUND")
        body: dict[str, Any] = {
            "tableReference": {"projectId": found.project, "datasetId": found.dataset, "tableId": table},
            "numRows": str(len(rows)),
            "lastModifiedTime": str(LAST_MODIFIED_BASE + found.revisions.get(day, 0)),
            "type": "TABLE",
        }
        if found.expiration_ms is not None:
            created = int(datetime(day.year, day.month, day.day, tzinfo=UTC).timestamp() * 1000)
            body["expirationTime"] = str(created + found.expiration_ms)
        return Response(200, body, JSON)

    def _arrow(self, found: FakeDataset, day: date, fields: list[str]) -> pa.Table | None:
        rows = self.rows_of(found, day)
        if rows is None:
            return None
        schema = export_schema(found.legacy)
        table = pa.Table.from_pylist(rows, schema=schema)
        return table.select(fields) if fields else table

    def _start_extract(self, project: str, body: Mapping[str, Any]) -> Response:
        config = body["configuration"]["extract"]
        source = config["sourceTable"]
        found = self.find(source["projectId"], source["datasetId"])
        day = self._day(source["tableId"])
        table = None if found is None or day is None else self._arrow(found, day, [])
        if table is None:
            return _error(404, "Not found: Table", "NOT_FOUND")
        [uri] = config["destinationUris"]
        bucket, _, pattern = uri.removeprefix("gs://").partition("/")
        half = max(table.num_rows // 2, 1)
        for i, start in enumerate(range(0, max(table.num_rows, 1), half)):
            sink = io.BytesIO()
            pq.write_table(table.slice(start, half), sink, compression="zstd")
            self.bucket[f"{bucket}/{pattern.replace('*', f'{i:012d}')}"] = sink.getvalue()
        job_id = body["jobReference"]["jobId"]
        job = {
            "jobReference": {"projectId": project, "jobId": job_id, "location": LOCATION},
            "configuration": body["configuration"],
            "status": {"state": "RUNNING"},
            "_polls": 0,
        }
        self.jobs[job_id] = job
        return Response(200, {k: v for k, v in job.items() if not k.startswith("_")}, JSON)

    # --- Storage Read API ---

    def _create_session(self, project: str, dataset: str, table: str, body: Mapping[str, Any]) -> Response:
        self.session_requests.append(dict(body))
        if self.storage_forbidden:
            return _error(
                403,
                "BigQuery Storage API has not been used in project or it is disabled.",
                "PERMISSION_DENIED",
            )
        found = self.find(project, dataset)
        day = self._day(table)
        if found is None or day is None:
            return _error(404, f"Not found: Table {project}:{dataset}.{table}", "NOT_FOUND")
        if found.dataset in self.forbidden:
            return _error(403, "Access Denied: Table", "PERMISSION_DENIED")
        session = body.get("readSession") or {}
        fields = list((session.get("readOptions") or {}).get("selectedFields") or [])
        data = self._arrow(found, day, fields)
        if data is None:
            return _error(404, f"Not found: Table {project}:{dataset}.{table}", "NOT_FOUND")
        name = f"projects/{project}/locations/us/sessions/s{len(self.sessions) + 1}"
        count = min(int(body.get("maxStreamCount", 1)) or 1, data.num_rows)
        per = -(-data.num_rows // count) if count else 0
        streams = [(i * per, min(per, data.num_rows - i * per)) for i in range(count)]
        self.sessions[name] = _Session(data, streams)
        answer = {
            "name": name,
            "dataFormat": "ARROW",
            "arrowSchema": {"serializedSchema": _b64(data.schema.serialize().to_pybytes())},
            "streams": [{"name": f"{name}/streams/k{i}"} for i in range(count)],
            "estimatedRowCount": str(data.num_rows),
            "table": f"projects/{project}/datasets/{dataset}/tables/{table}",
        }
        return Response(200, answer, JSON)

    def _read_rows(self, stream: str, offset: int) -> Response:
        name, _, index = stream.rpartition("/streams/k")
        session = self.sessions.get(name)
        if session is None or not index.isdigit() or int(index) >= len(session.streams):
            return _error(404, "Not found: stream", "NOT_FOUND")
        first, count = session.streams[int(index)]
        served = min(self.rows_per_answer, count - offset)
        answers = []
        at = offset
        while at < offset + served:
            size = min(self.batch_rows, offset + served - at)
            [batch] = session.table.slice(first + at, size).combine_chunks().to_batches()
            answers.append(
                {
                    "rowCount": str(size),
                    "arrowRecordBatch": {
                        "serializedRecordBatch": _b64(batch.serialize().to_pybytes()),
                        "rowCount": str(size),
                    },
                    "stats": {
                        "progress": {"atResponseStart": at / count, "atResponseEnd": (at + size) / count}
                    },
                }
            )
            at += size
        return Response(200, json.dumps(answers).encode(), JSON)

    # --- Cloud Storage ---

    def _gcs(self, path: str, q: Mapping[str, str]) -> Response:
        bucket, _, rest = path.partition("/o")
        if rest in ("", "/"):
            prefix = f"{bucket}/{q.get('prefix', '')}"
            names = sorted(k.removeprefix(f"{bucket}/") for k in self.bucket if k.startswith(prefix))
            return self._page([{"name": n} for n in names], "items", q)
        name = rest.removeprefix("/")
        data = self.bucket.get(f"{bucket}/{name}")
        if data is None or q.get("alt") != "media":
            return _error(404, "No such object", "NOT_FOUND")
        return Response(200, data, {"Content-Type": "application/octet-stream"})


def restate(dataset: FakeDataset, day: date, rows: list[dict[str, Any]]) -> None:
    """BigQuery adds late events to a daily table: new rows and a newer ``lastModifiedTime``."""
    dataset.tables[day] = rows
    dataset.revisions[day] = dataset.revisions.get(day, 0) + timedelta(minutes=5) // timedelta(milliseconds=1)
