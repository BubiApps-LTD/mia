# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P5.10: real-account fixtures and live check for GA4 and AppLovin MAX.

- The account fixtures (``fixture_origin: account``, in the account fixture folder outside the repo) were
  recorded with ``mia dev record`` from the owner's accounts (the PX v4 GA4 property, the MAX Report Key)
  through the P4.19 read-only guard. Both connectors pull a window, so the recording is the connector's
  ``pull`` (the read ``mia dev live-check`` makes); MAX is one day (2026-11-01, about 2,600 rows). They
  replay through ``pull`` and pass the leak scan.
- What the real answers showed that the docs-built fixtures did not: the GA4 property time zone is the
  POSIX-style ``Etc/GMT-3`` and ``(not set)`` is a real event name; the MAX ``ecpm`` of a small row comes in
  scientific notation (``5.0E-4``).
- Differences fixed: the User-Level Ad Revenue answer links its CSV on ``storage.googleapis.com`` (bucket
  ``applovin-externalreports``), not on the S3 host the docs name, so every user-level pull was refused by
  the egress allowlist; the CSV also carries a ``Waterfall`` column, a ``User ID`` header and an
  ``application/octet-stream`` content type. The connector accepts the link only on AppLovin's report
  bucket (either host).
"""

from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest

from mia.connectors.applovin_max.connector import USER_STREAM, AppLovinMaxConnector
from mia.connectors.applovin_max.fake import CSV_HEADER, CSV_HOST, FakeMaxApi, docs_sample
from mia.connectors.applovin_max.reports import report_url, revenue_row, user_rows
from mia.connectors.base import BadResponse, make_client
from mia.connectors.base.recorder import (
    ACCOUNT_FIXTURES_ENV,
    ACCOUNT_ORIGIN,
    ReplayTransport,
    account_fixture,
    fixture_leaks,
    load_fixture,
)
from mia.connectors.ga4.connector import ENV_KEY_FILE, ENV_PROPERTY, Ga4Connector
from mia.connectors.ga4.reports import EVENTS_DAILY
from mia.lake.writer import LakeWriter

GA4_FIXTURE = account_fixture("ga4", "2026-10-31_2026-11-02.json")
GA4_WINDOW = (date(2026, 10, 31), date(2026, 11, 2))
MAX_FIXTURE = account_fixture("applovin_max", "2026-11-01_2026-11-01.json")
MAX_DAY = date(2026, 11, 1)
GCS_LINK = (
    "https://storage.googleapis.com/applovin-externalreports/max/2026-11-01/a.b-android.csv"
    "?X-Goog-Algorithm=GOOG4-RSA-SHA256&X-Goog-Expires=3600&X-Goog-SignedHeaders=host"
)


def _account(path: Path) -> dict[str, Any]:
    """A real-account recording from the owner's machine (never committed, P4.14); skip without it."""
    if not path.is_file():
        pytest.skip(f"real-account recording not on this machine: {path} (set {ACCOUNT_FIXTURES_ENV})")
    return load_fixture(path)


def _ga4_property() -> str:
    url: str = next(
        e["request"]["url"] for e in _account(GA4_FIXTURE)["exchanges"] if "runReport" in e["request"]["url"]
    )
    return urlsplit(url).path.split("/")[3].removesuffix(":runReport")


# --- account fixtures --------------------------------------------------------------------------------------


def test_account_fixtures_are_marked_reads_and_pass_the_leak_scan() -> None:
    for path, connector_id in ((GA4_FIXTURE, "ga4"), (MAX_FIXTURE, "applovin_max")):
        document = _account(path)
        assert document["fixture_origin"] == ACCOUNT_ORIGIN, path
        assert document["connector"] == connector_id
        assert fixture_leaks(document) == [], path
        for exchange in document["exchanges"]:
            method, url = exchange["request"]["method"], exchange["request"]["url"]
            # GET, the Google token exchange and GA4 runReport are the reads the P4.19 guard lets through
            assert (
                method == "GET" or url == "https://oauth2.googleapis.com/token" or url.endswith(":runReport")
            )
            assert "api_key=[REDACTED]" in url or "api_key" not in url


async def test_ga4_account_fixture_replays_through_pull_with_the_property_time_zone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv(ENV_KEY_FILE, raising=False)
    monkeypatch.delenv(ENV_PROPERTY, raising=False)
    prop = _ga4_property()
    # P14.25: the recording predates totalUsers; it replays through the definition it was recorded with
    recorded = replace(EVENTS_DAILY, metrics=("eventCount", "activeUsers"))
    monkeypatch.setattr("mia.connectors.ga4.connector.EVENTS_DAILY", recorded)
    connector = Ga4Connector(property_id=prop, now=lambda: datetime(2026, 11, 4, 7, 30, tzinfo=UTC))
    client = make_client(connector.egress_domains, ReplayTransport(_account(GA4_FIXTURE)))
    pulled = await connector.pull(client, *GA4_WINDOW)
    assert len(pulled) == 407
    assert {d for d, _ in pulled} == {"2026-10-31", "2026-11-01", "2026-11-02"}
    assert await connector.pull(client, *GA4_WINDOW) == pulled  # T-02
    rows = await connector.run_report(client, connector._tokens_for(None), prop, recorded, *GA4_WINDOW)
    assert {r["source_tz"] for r in rows} == {"Etc/GMT-3"}
    assert any('"(not set)"' in str(r["dimensions_json"]) for r in rows)


async def test_max_account_fixture_replays_through_pull_and_reads_scientific_ecpm() -> None:
    document = _account(MAX_FIXTURE)
    connector = AppLovinMaxConnector({"report_key": "replay-only-key"})
    client = make_client(connector.egress_domains, ReplayTransport(document))
    pulled = await connector.pull(client, MAX_DAY, MAX_DAY)
    results = document["exchanges"][0]["response"]["json"]["results"]
    assert len(pulled) == len(results) > 1000
    assert {d for d, _ in pulled} == {MAX_DAY.isoformat()}
    scientific = [r for r in results if "E" in r["ecpm"]]
    assert scientific, "the real answer carries small eCPMs in scientific notation"
    for raw in scientific:
        row = revenue_row(raw)
        assert row["ecpm"] is not None
        assert row["ecpm"] > 0


def test_scientific_notation_amounts_are_kept_as_decimals() -> None:
    raw = {
        "day": "2026-11-01", "application": "A", "package_name": "a.b", "platform": "ios", "country": "ar",
        "ad_format": "BANNER", "network": "FACEBOOK_NETWORK", "max_ad_unit_id": "u1", "max_ad_unit": "U",
        "impressions": "2", "estimated_revenue": "0.000001", "ecpm": "5.0E-4",
    }  # fmt: skip
    row = revenue_row(raw)
    assert str(row["ecpm"]) == "0.000500000"


# --- User-Level Ad Revenue differences ---------------------------------------------------------------------


def test_report_link_is_accepted_only_on_applovins_report_bucket() -> None:
    for link in (
        GCS_LINK,
        "https://applovin-externalreports.s3.amazonaws.com/max/2026-11-01/a.b-android.csv?X-Amz-Expires=3599",
    ):
        assert report_url({"status": 200, "ad_revenue_report_url": link}) == link
    for bad in (
        "https://storage.googleapis.com/someone-elses-bucket/max/a.csv",
        "https://storage.googleapis.com/applovin-externalreports-evil/a.csv",
        "https://evil.example/applovin-externalreports/a.csv",
        "https://storage.googleapis.com.evil.example/applovin-externalreports/a.csv",
    ):
        with pytest.raises(BadResponse, match="report bucket"):
            report_url({"status": 200, "ad_revenue_report_url": bad})


def test_user_csv_with_waterfall_and_user_id_columns_parses() -> None:
    body = (
        b"Ad Unit ID,Waterfall,Placement,IDFA,IDFV,User ID,Revenue,Impressions\n"
        b"15502f5c5176eb9b,Default Waterfall,home,,6f9619ff-8b86-d011-b42d-00cf4fc964ff,,0.0123,3\n"
    )
    (row,) = user_rows(body, MAX_DAY, "a.b", "ios")
    assert (row["ad_unit_id"], row["placement"], row["idfa"], row["user_id"], row["impressions"]) == (
        "15502f5c5176eb9b",
        "home",
        None,
        None,
        3,
    )
    assert str(row["revenue"]) == "0.012300000"


async def test_user_level_pull_follows_the_storage_googleapis_link(tmp_path: Path) -> None:
    connector = AppLovinMaxConnector(now=lambda: datetime(2026, 1, 10, 9, 0, tzinfo=UTC))
    assert "storage.googleapis.com" in connector.egress_domains
    assert CSV_HOST == "storage.googleapis.com"
    assert CSV_HEADER == (
        "Ad Unit ID",
        "Waterfall",
        "Placement",
        "IDFA",
        "IDFV",
        "User ID",
        "Revenue",
        "Impressions",
    )
    api = FakeMaxApi(account=docs_sample(), retention_days=None)
    seen: list[str] = []

    async def spy(request: Any) -> Any:
        seen.append(request.url)
        return await api(request)

    records = await connector.pull_stream_to_lake(
        make_client(connector.egress_domains, spy),
        LakeWriter(tmp_path, clock=lambda: datetime(2026, 1, 10, 9, 0, tzinfo=UTC)),
        USER_STREAM,
        date(2026, 1, 5),
        date(2026, 1, 7),
    )
    assert len(records) == 3
    links = [urlsplit(u) for u in seen if "storage.googleapis.com" in u]
    assert links
    assert all(u.path.startswith("/applovin-externalreports/") for u in links)
    assert sum(r.rows for r in records) > 0
