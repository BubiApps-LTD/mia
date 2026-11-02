# SPDX-License-Identifier: AGPL-3.0-only

"""A fake Adjust Report Service and upload bucket for tests.

``FakeAdjustApi`` is a transport for the base client (never a server, no network). It answers the way the
documented API does:

- ``GET https://automate.adjust.com/reports-service/parquet_report?…``: a brotli Parquet file of the rows
  of ``app_token__in`` and the UTC days of ``date_period``, with the asked ``dimensions`` and ``metrics``
  as columns; ``/reports-service/report`` answers the same rows as ``{"rows": [...]}`` (metric values as
  text, as Adjust's JSON does). No row is HTTP 204 with an empty body.
- ``GET https://automate.adjust.com/reports-service/filters_data?required_filters=metrics&…``: the
  account's metric filter items (``skad_filters``) whose id or name contains ``metrics__contains``.
- ``Authorization: Bearer <token>``: a wrong token is 401; an app the account does not have is 400 ("app
  not found"); an app the plan does not open to the API (``denied``) is 403. A request without
  ``dimensions``, ``metrics`` or ``date_period`` is 400.

``docs_sample()`` is the committed fixture's account (``fixture_origin: docs``): two apps, the second on a
plan without Report Service access. Without an account the API serves two rows a day for any app and
window (``connector:contract``). ``redirect_host`` answers with a redirect to that host (the contract's
egress probe); ``status`` forces an HTTP error.

``docs_uploads()`` is a bucket of the cloud storage upload: hourly gzip CSV files of the documented naming
convention with a CSV definition of common placeholders (installs, a Meta-attributed install, events, a
session, an uninstall and an ad revenue line), a file of an app the connection does not name and a file
that is not an upload. Every value is synthetic.
"""

import csv
import gzip
import io
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any, Final
from urllib.parse import parse_qs, urlsplit

import pyarrow as pa
import pyarrow.parquet as pq

from mia.connectors.adjust.connector import DOCS_APP, DOCS_OTHER_APP, DOCS_TOKEN
from mia.connectors.adjust.reports import FILTERS_PATH, HOST, JSON_PATH, PARQUET_PATH
from mia.connectors.base.http import Request, Response
from mia.connectors.revenuecat.fake import FakeExportBucket, FakeHosts

TEXT: Final = {"Content-Type": "text/plain; charset=utf-8"}
JSON: Final = {"Content-Type": "application/json"}
PARQUET: Final = {"Content-Type": "application/octet-stream"}
DOCS_PREFIX: Final = "adjust/"
IDFA_1: Final = "6d92078a-8246-4ba4-ae5b-76104861e7dc"  # Apple's documented example IDFA
_INT_METRICS: Final = frozenset({"installs", "clicks", "impressions", "sessions"})


def report_row(
    day: str, network: str, campaign: str, country: str, installs: int, cost: str, revenue: str, **extra: Any
) -> dict[str, Any]:
    """One Report Service row of the docs sample (all asked dimensions and metrics)."""
    return {
        "day": day,
        "network": network,
        "campaign": campaign,
        "country_code": country,
        "installs": installs,
        "clicks": installs * 10,
        "impressions": installs * 100,
        "sessions": installs * 3,
        "cost": float(cost),
        "all_revenue": float(revenue),
        **extra,
    }


def filter_item(metric: str, name: str, formatting: str | None = None) -> dict[str, Any]:
    """One metric of the Filters Data answer."""
    return {"id": metric, "name": name, "short_name": "", "section": "SKAdNetwork",
            "formatting": formatting, "description": ""}  # fmt: skip


SKAD_FILTERS: Final = (
    filter_item("skad_installs", "SKAN installs"),
    filter_item("skad_reinstalls", "SKAN reinstalls"),
    filter_item("skad_total_installs", "SKAN total installs"),
    filter_item("skad_revenue", "SKAN revenue", "money"),
    filter_item("skad_install_rate", "SKAN install rate", "percent"),
    filter_item("installs", "Installs"),
)
"""The docs sample's metric filters: three SKAN counts, SKAN money and a rate, and a non-SKAN metric."""


@dataclass
class FakeAdjustAccount:
    token: str = DOCS_TOKEN
    rows: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    """App token → Report Service rows (``report_row`` keys, ``skad_*`` metrics among them)."""
    skad_filters: tuple[dict[str, Any], ...] = SKAD_FILTERS
    skad_denied: set[str] = field(default_factory=set)
    """App tokens whose ``skad_*`` metrics the plan does not open: HTTP 403 for a request asking one."""
    denied: set[str] = field(default_factory=set)
    """App tokens the plan does not open to the Report Service: HTTP 403."""
    report_denied: set[str] = field(default_factory=set)
    """App tokens whose non-SKAN report the plan does not open: HTTP 403 for a request without ``skad_*``."""


def docs_sample() -> FakeAdjustAccount:
    """MagicWeather (every report) and a second app on a plan without API access to the Report Service."""
    r = report_row
    return FakeAdjustAccount(
        rows={
            DOCS_APP: [
                r(
                    "2026-01-05",
                    "Google Ads",
                    "Spring Launch",
                    "tr",
                    12,
                    "15.0",
                    "18.5",
                    skad_installs=8,
                    skad_reinstalls=1,
                    skad_total_installs=9,
                    skad_revenue=7.5,
                ),
                r(
                    "2026-01-05",
                    "Google Ads",
                    "Spring Launch",
                    "us",
                    4,
                    "8.4",
                    "9.99",
                    skad_installs=3,
                    skad_reinstalls=0,
                    skad_total_installs=3,
                    skad_revenue=1.25,
                ),
                r("2026-01-05", "Facebook Installs", "Meta Broad", "tr", 7, "6.3", "4.99"),
                r("2026-01-05", "Organic", "", "tr", 30, "0", "21.0"),
                r(
                    "2026-01-06",
                    "Google Ads",
                    "Spring Launch",
                    "tr",
                    10,
                    "13.1",
                    "12.0",
                    skad_installs=6,
                    skad_reinstalls=2,
                    skad_total_installs=8,
                    skad_revenue=3.0,
                ),
                r("2026-01-06", "Organic", "", "tr", 28, "0", "19.5"),
                r("2026-01-07", "Google Ads", "Spring Launch", "tr", 9, "11.7", "0"),
            ],
            DOCS_OTHER_APP: [r("2026-01-05", "Organic", "", "de", 5, "0", "1.0")],
        },
        denied={DOCS_OTHER_APP},
    )


def _days(first: date, last: date) -> list[date]:
    return [first + timedelta(days=i) for i in range((last - first).days + 1)]


def parquet_bytes(records: Sequence[Mapping[str, object]], columns: Sequence[str]) -> bytes:
    """A brotli Parquet file of ``records`` as the Report Service writes it."""
    arrays: dict[str, pa.Array[Any]] = {}
    for c in columns:
        values = [r.get(c) for r in records]
        if c in _INT_METRICS or (
            any(v is not None for v in values)
            and all(isinstance(v, int) and not isinstance(v, bool) for v in values if v is not None)
            and c.startswith("skad_")
        ):
            kind: pa.DataType = pa.int64()
        elif c in ("cost", "all_revenue") or any(isinstance(v, float) for v in values):
            kind = pa.float64()
        else:
            kind = pa.string()
        arrays[c] = pa.array(values, kind)
    out = io.BytesIO()
    pq.write_table(pa.table(arrays), out, compression="brotli")
    return out.getvalue()


@dataclass
class FakeAdjustApi:
    status: int = 200
    redirect_host: str | None = None
    account: FakeAdjustAccount | None = field(default_factory=docs_sample)
    seen: list[str] = field(default_factory=list)
    headers_seen: list[dict[str, str]] = field(default_factory=list)
    requests: list[tuple[str, str, str]] = field(default_factory=list)
    """Every report request: ``(endpoint, app, date_period)``."""

    host: str = HOST

    @staticmethod
    def window_of(url: str) -> tuple[str, str] | None:
        q = parse_qs(urlsplit(url).query)
        if "date_period" not in q:
            return None
        first, _, last = q["date_period"][0].partition(":")
        return first, last

    async def __call__(self, request: Request) -> Response:
        url = request.url
        self.seen.append(url)
        self.headers_seen.append(dict(request.headers))
        if self.status != 200:
            return Response(self.status, b'{"error": "fake"}', JSON)
        parts = urlsplit(url)
        if parts.hostname != HOST or request.method != "GET" or parts.path not in (
            PARQUET_PATH, JSON_PATH, FILTERS_PATH,
        ):  # fmt: skip
            return Response(404, b"Not Found", TEXT)
        if self.redirect_host is not None:
            return Response(307, b"", {"Location": f"https://{self.redirect_host}{parts.path}?{parts.query}"})
        token = self.account.token if self.account is not None else DOCS_TOKEN
        if request.headers.get("Authorization") != f"Bearer {token}":
            return Response(401, b'{"error": "Unauthorized"}', JSON)
        q = {k: v[0] for k, v in parse_qs(parts.query).items()}
        if parts.path == FILTERS_PATH:
            return self._filters(q)
        if not all(q.get(k) for k in ("dimensions", "metrics", "date_period", "app_token__in")):
            return Response(400, b'{"error": "missing parameter"}', JSON)
        app = q["app_token__in"]
        endpoint = "parquet" if parts.path == PARQUET_PATH else "json"
        self.requests.append((endpoint, app, q["date_period"]))
        if self.account is not None and app not in self.account.rows:
            return Response(400, b'{"error": "app not found"}', JSON)
        if self.account is not None and app in self.account.denied:
            return Response(403, b'{"error": "You do not have permission to view this data"}', JSON)
        if (
            self.account is not None
            and app in self.account.skad_denied
            and any(m.startswith("skad_") for m in q["metrics"].split(","))
        ):
            return Response(403, b'{"error": "You do not have permission to view this data"}', JSON)
        if (
            self.account is not None
            and app in self.account.report_denied
            and not any(m.startswith("skad_") for m in q["metrics"].split(","))
        ):
            return Response(403, b'{"error": "You do not have permission to view this data"}', JSON)
        first_text, _, last_text = q["date_period"].partition(":")
        first, last = date.fromisoformat(first_text), date.fromisoformat(last_text)
        dimensions = q["dimensions"].split(",")
        metrics = q["metrics"].split(",")
        if self.account is None:
            source = [
                report_row(d.isoformat(), f"network_{i}", f"Campaign {i}", "us", 3, "0.5", "1.0")
                for d in _days(first, last)
                for i in range(2)
            ]
        else:
            source = [r for r in self.account.rows[app] if first <= date.fromisoformat(r["day"]) <= last]
        rows = self._grouped(source, app, dimensions, metrics)
        if not rows:
            return Response(204, b"", {})
        if endpoint == "parquet":
            return Response(200, parquet_bytes(rows, [*dimensions, *metrics]), PARQUET)
        shown = [{k: (str(v) if k in metrics else v) for k, v in r.items()} for r in rows]
        return Response(200, json.dumps({"rows": shown, "totals": {}, "warnings": []}).encode(), JSON)

    def _filters(self, q: Mapping[str, str]) -> Response:
        if "metrics" not in q.get("required_filters", "").split(","):
            return Response(400, b'{"error": "unsupported filter"}', JSON)
        items = self.account.skad_filters if self.account is not None else SKAD_FILTERS[:1]
        needle = q.get("metrics__contains", "").lower()
        shown = [i for i in items if needle in i["id"].lower() or needle in i["name"].lower()]
        return Response(200, json.dumps({"metrics": shown}).encode(), JSON)

    @staticmethod
    def _grouped(
        source: Sequence[Mapping[str, Any]], app: str, dimensions: Sequence[str], metrics: Sequence[str]
    ) -> list[dict[str, Any]]:
        """The rows grouped by the asked dimensions (Adjust sums its metrics per group)."""
        groups: dict[tuple[Any, ...], dict[str, Any]] = {}
        for r in source:
            values = {**r, "app_token": app}
            key = tuple(values.get(d) for d in dimensions)
            group = groups.setdefault(
                key, {**dict(zip(dimensions, key, strict=True)), **dict.fromkeys(metrics, 0)}
            )
            for m in metrics:
                group[m] = group[m] + values.get(m, 0)
        return [groups[k] for k in sorted(groups, key=lambda k: tuple(str(v) for v in k))]


# --- the upload bucket -------------------------------------------------------------------------------------

UPLOAD_COLUMNS: Final = (
    "{activity_kind}", "{created_at}", "{installed_at}", "{click_time}", "{adid}", "{idfa}", "{idfv}",
    "{gps_adid}", "{network_name}", "{campaign_name}", "{adgroup_name}", "{creative_name}", "{country}",
    "{os_name}", "{app_version}", "{event_name}", "{revenue_float}", "{currency}", "{ad_revenue_network}",
    "{fb_campaign_name}", "{fb_campaign_id}", "{ip_address}", "{city}",
)  # fmt: skip
"""A CSV definition of common placeholders; ``{city}`` is one MIA does not pin (kept in extra_columns)."""


def upload_line(kind: str, created: int, adid: str, **values: str) -> dict[str, str]:
    """One uploaded line (Unix seconds as Adjust's placeholders render them)."""
    line = {
        "{activity_kind}": kind,
        "{created_at}": str(created),
        "{adid}": adid,
        "{country}": "tr",
        "{os_name}": "ios",
        "{app_version}": "3.2.0",
        "{idfv}": "6f9619ff-8b86-d011-b42d-00cf4fc964ff",
        "{ip_address}": "203.0.113.7",
        "{city}": "Istanbul",
    }
    line.update({f"{{{k}}}": v for k, v in values.items()})
    return line


def upload_file(columns: Sequence[str], lines: Sequence[Mapping[str, str]]) -> bytes:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(columns)
    for line in lines:
        writer.writerow([line.get(c, "") for c in columns])
    return gzip.compress(out.getvalue().encode("utf-8"), mtime=0)


def docs_upload_lines() -> dict[str, list[dict[str, str]]]:
    """The lines of the docs sample's two hourly files of MagicWeather (2026-01-05 09:00 and 23:00 UTC)."""
    u = upload_line
    google = {"network_name": "Google Ads", "campaign_name": "Spring Launch", "adgroup_name": "Adgroup A",
              "creative_name": "Ad A"}  # fmt: skip
    meta = {"network_name": "Facebook Installs", "campaign_name": "Meta Broad",
            "fb_campaign_name": "Meta Broad", "fb_campaign_id": "9001"}  # fmt: skip
    at_9 = 1767603600  # 2026-01-05 09:00:00 UTC
    return {
        "09": [
            u("install", at_9 + 902, "adid-0001", installed_at=str(at_9 + 902), click_time=str(at_9 + 100),
              idfa=IDFA_1, **google),
            u("install", at_9 + 1500, "adid-0003", installed_at=str(at_9 + 1500), **meta),
            u("event", at_9 + 2000, "adid-0001", installed_at=str(at_9 + 902), event_name="purchase",
              revenue_float="9.99", currency="USD", **google),
            u("session", at_9 + 2100, "adid-0001", **google),
        ],
        "23": [
            u("reattribution", at_9 + 14 * 3600 + 3580, "adid-0002", installed_at="1767500000", **google),
            u("uninstall", at_9 + 14 * 3600 + 3590, "adid-0002", installed_at="1767500000", **google),
            u("ad_revenue", at_9 + 14 * 3600 + 3595, "adid-0001", revenue_float="0.0125", currency="USD",
              ad_revenue_network="applovin", **google),
        ],
    }  # fmt: skip


def docs_uploads() -> dict[str, bytes]:
    """The bucket of the docs sample (keys as the documented naming convention)."""
    lines = docs_upload_lines()
    return {
        f"{DOCS_PREFIX}README.txt": b"not an upload",
        f"{DOCS_PREFIX}{DOCS_APP}_2026-01-05T090000_a1b2c3_p1.csv.gz": upload_file(
            UPLOAD_COLUMNS, lines["09"]
        ),
        f"{DOCS_PREFIX}{DOCS_APP}_2026-01-05T230000_a1b2c3_p1.csv.gz": upload_file(
            UPLOAD_COLUMNS, lines["23"]
        ),
        f"{DOCS_PREFIX}zzz000other99_2026-01-05T090000_a1b2c3_p1.csv.gz": upload_file(
            UPLOAD_COLUMNS, [upload_line("install", 1767603700, "adid-other")]
        ),
    }


def docs_bucket(**fields: Any) -> FakeExportBucket:
    return FakeExportBucket(files=fields.pop("files", None) or docs_uploads(), **fields)


def docs_credential(bucket: FakeExportBucket | None = None, **extra: str) -> dict[str, str]:
    """A credential of the docs sample, with the upload bucket of ``bucket`` when one is given."""
    credential = {"api_token": DOCS_TOKEN, "app_tokens": f"{DOCS_APP}, {DOCS_OTHER_APP}"}
    if bucket is not None:
        credential.update({"export_provider": bucket.provider, "export_bucket": bucket.bucket,
                           "export_prefix": DOCS_PREFIX, "export_access_id": bucket.access_id,
                           "export_secret": "fake-secret-key-for-tests"})  # fmt: skip
        if bucket.provider == "s3":
            credential["export_region"] = bucket.region
    credential.update(extra)
    return {k: v for k, v in credential.items() if v != ""}


def world(bucket: FakeExportBucket | None = None, api: FakeAdjustApi | None = None) -> FakeHosts:
    """One transport for the docs bucket and the docs Report Service."""
    bucket = bucket or docs_bucket()
    api = api or FakeAdjustApi()
    return FakeHosts({bucket.host: bucket, api.host: api})
