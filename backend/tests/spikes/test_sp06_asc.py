# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P4.15 (SP-06 App Store Connect, SP-16 product page experiments).

- The probe reads the team's state with GET requests only, through the P4.19 read-only guard: on a team
  without an Analytics Reports request it reports the depth questions ``not_run`` (it never creates a request)
  and the Finance question ``not_run`` without a vendor number.
- On a team with requests it reports instance depth per report and granularity, the segment host, custom
  product pages and experiments as counts and dates only, never an id, a name or a URL.
- SP-16 has no stream to add, so both stores declare it in ``meta.capabilities`` and in the catalog caveats.
- The documented fields the outcome rests on match the code: MIA pulls the Standard reports, and the
  product page name (``Page Title``) is a Detailed-only field.
"""

import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import yaml
from cryptography.hazmat.primitives.asymmetric import ec

from mia.connectors.app_store_connect import fake as asc_fake
from mia.connectors.app_store_connect.connector import AppStoreConnectConnector
from mia.connectors.app_store_connect.token import TokenSource
from mia.connectors.base import Request, Response
from mia.connectors.google_play.connector import GooglePlayConnector
from mia.warehouse.capabilities import declared_capabilities
from spikes.sp06 import (
    DETAILED_ONLY_FIELDS,
    HISTORY_START,
    NO_REQUEST,
    NO_VENDOR,
    STANDARD_REPORTS,
    probe,
)

REPO = Path(__file__).resolve().parents[3]
SECRET_IDS = ("6400000001", "6400000002", "req-ongoing", "rep-eng", "inst-", "cpp-1", "exp-1")


class FakeTeam:
    """A JSON:API team: two apps; with ``requests`` the first one has an ONGOING and a stopped request."""

    def __init__(self, *, requests: bool) -> None:
        self.requests = requests
        self.seen: list[tuple[str, str]] = []

    async def __call__(self, request: Request) -> Response:
        parts = urlsplit(request.url)
        self.seen.append((request.method, parts.path))
        query = {k: v[0] for k, v in parse_qs(parts.query).items()}
        return Response(200, {"data": self.answer(parts.path, query), "links": {}}, {
            "X-Rate-Limit": "user-hour-lim:3600;user-hour-rem:3599;"
        })  # fmt: skip

    def answer(self, path: str, query: dict[str, str]) -> list[dict[str, Any]]:
        if path == "/v1/apps":
            return [
                {"type": "apps", "id": "6400000001", "attributes": {"name": "Secret App"}},
                {"type": "apps", "id": "6400000002", "attributes": {"name": "Other App"}},
            ]
        if path.endswith("/analyticsReportRequests"):
            if not self.requests or "6400000001" not in path:
                return []
            return [
                {"type": "analyticsReportRequests", "id": "req-ongoing",
                 "attributes": {"accessType": "ONGOING", "stoppedDueToInactivity": False}},
                {"type": "analyticsReportRequests", "id": "req-old",
                 "attributes": {"accessType": "ONGOING", "stoppedDueToInactivity": True}},
            ]  # fmt: skip
        if path == "/v1/analyticsReportRequests/req-ongoing/reports":
            return [
                {"type": "analyticsReports", "id": "rep-eng", "attributes": {"name": STANDARD_REPORTS[0]}},
                {"type": "analyticsReports", "id": "rep-x", "attributes": {"name": "App Crashes"}},
            ]
        if path == "/v1/analyticsReports/rep-eng/instances":
            if query.get("filter[granularity]") != "DAILY":
                return []
            days = ("2026-10-01", "2026-10-02", "2026-10-05")
            return [
                {"type": "analyticsReportInstances", "id": f"inst-{d}", "attributes": {"processingDate": d}}
                for d in days
            ]
        if path == "/v1/analyticsReportInstances/inst-2026-10-05/segments":
            return [{"type": "analyticsReportSegments", "id": "seg-1",
                     "attributes": {"url": "https://segments.example.apple.com/a/b?sig=secret"}}]  # fmt: skip
        if path.endswith("/appCustomProductPages") and self.requests:
            return [{"type": "appCustomProductPages", "id": "cpp-1",
                     "attributes": {"name": "Secret Page", "visible": True}}]  # fmt: skip
        if path.endswith("/appStoreVersionExperimentsV2") and self.requests:
            return [{"type": "appStoreVersionExperiments", "id": "exp-1",
                     "attributes": {"name": "Secret Test", "state": "COMPLETED"}}]  # fmt: skip
        return []


def _tokens() -> TokenSource:
    return TokenSource("00000000-0000-0000-0000-000000000000", "TESTKEY000",
                       ec.generate_private_key(ec.SECP256R1()), lambda: datetime.now(UTC))  # fmt: skip


def test_a_team_without_requests_is_not_run_and_nothing_is_created() -> None:
    team = FakeTeam(requests=False)
    result = asyncio.run(probe(team, _tokens()))
    assert {method for method, _ in team.seen} == {"GET"}
    assert not any(path.endswith("/v1/analyticsReportRequests") for _, path in team.seen)
    assert result["apps"] == 2
    assert result["apps_with_requests"] == 0
    assert result["hourly_quota"] == 3600
    assert result["refused_by_guard"] == []
    assert result["not_run"] == {
        "history_depth": NO_REQUEST,
        "instance_frequency": NO_REQUEST,
        "inactivity_stop": NO_REQUEST,
        "segment_host": NO_REQUEST,
        "finance_parameters": NO_VENDOR,
    }


def test_existing_requests_give_depth_counts_and_hosts_only() -> None:
    team = FakeTeam(requests=True)
    result = asyncio.run(probe(team, _tokens(), vendor="80000000"))
    assert {method for method, _ in team.seen} == {"GET"}
    assert result["requests"] == {"ONGOING": 1, "ONGOING stopped": 1}
    assert result["instances"] == {
        STANDARD_REPORTS[0]: {
            "DAILY": {
                "instances": 3,
                "first_processing_date": "2026-10-01",
                "last_processing_date": "2026-10-05",
                "largest_gap_days": 3,
            }
        }
    }
    assert result["segment_hosts"] == ["segments.example.apple.com"]
    assert result["custom_product_pages"] == {"total": 2, "visible": 2}
    assert result["ppo_experiments_by_state"] == {"COMPLETED": 2}
    assert result["not_run"] == {}
    text = json.dumps(result)
    assert not any(secret in text for secret in (*SECRET_IDS, "Secret", "sig=", "https://"))


def test_sp16_is_declared_unavailable_for_both_stores() -> None:
    declared = declared_capabilities([AppStoreConnectConnector(), GooglePlayConnector()])
    for source, platform in (("app_store_connect", ("ios",)), ("google_play", ("android",))):
        entries = {c.question_type: c for c in declared[source]}
        for question in ("product_page_experiment_results", "custom_product_page_breakdown"):
            assert entries[question].status == "unavailable"
            assert entries[question].platforms == platform
            assert "SP-16" in entries[question].reason


def test_sp16_and_sp06_caveats_are_in_the_catalog_and_streams() -> None:
    for table in ("store_engagement_daily", "store_installs_daily"):
        for layer, name in (("core", table), ("hist", f"{table}_versions")):
            doc = yaml.safe_load((REPO / f"warehouse/catalog/{layer}/{name}.yaml").read_text())
            assert any("SP-16" in p for p in doc["pitfalls"]), name
    engagement = yaml.safe_load((REPO / "warehouse/catalog/core/store_engagement_daily.yaml").read_text())
    assert "about 35 days" not in json.dumps(engagement)
    assert HISTORY_START.isoformat() in engagement["restatement_window"]
    for connector in ("app_store_connect", "google_play"):
        spec = yaml.safe_load((REPO / f"backend/mia/connectors/{connector}/connector.yaml").read_text())
        assert any("SP-16" in s.get("caveats", "") for s in spec["streams"]), connector


def test_mia_pulls_standard_reports_and_page_title_is_detailed_only() -> None:
    assert (asc_fake.ENGAGEMENT_NAME, asc_fake.DOWNLOADS_NAME) == STANDARD_REPORTS
    for fields in DETAILED_ONLY_FIELDS.values():
        assert "Page Title" in fields
    engagement_detailed = set(DETAILED_ONLY_FIELDS["App Store Discovery and Engagement"])
    assert not engagement_detailed & set(asc_fake.ENGAGEMENT_COLUMNS)
    # Known fixture gap (P4.25 re-records it): the docs-built downloads header carries the Detailed-only
    # fields. When P4.25 fixes the fake, this set becomes empty and the docs note is updated.
    assert set(DETAILED_ONLY_FIELDS["App Downloads"]) & set(asc_fake.DOWNLOAD_COLUMNS) == {
        "Source Info",
        "Campaign",
        "Page Title",
    }
