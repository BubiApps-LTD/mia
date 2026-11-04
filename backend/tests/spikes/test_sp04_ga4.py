# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P5.07 (SP-04 GA4 quota budget).

- The plan of one scheduled pull is the connector's own: the four day reports re-read their 14-day window
  in one request each, the cohort report its 44 days in 7-day chunks, twice a day; the cohort depth the
  spike assumes equals the declared restatement.
- The projection puts the daily share per property against the 40 % line, also for the conservative bound
  of 20 apps in one property, and checks one pull against the hourly per-project budget left after the
  reserve.
- The trial drives the connector's ``run_report`` behind the read-only guard: only the token exchange and
  ``runReport`` leave, the consumed tokens are summed from ``propertyQuota``, and the result holds counts
  only (no property id, no dimension value).
- The recorded measurement fits with the 14-day correction, so the fallback (7 days, a smaller set) is not
  needed and the agent tool's daily share still leaves room.
"""

import asyncio
import json
from datetime import date, timedelta
from urllib.parse import urlsplit

from mia.connectors.ga4 import DEFAULT_REPORTS, Ga4Connector
from mia.connectors.ga4.fake import DOCS_PROPERTY, FakeGa4Api, docs_credential, docs_key, docs_sample
from mia.connectors.ga4.reports import COHORT_DAILY
from spikes.sp04 import (
    APPS,
    MEASURED,
    TARGET_SHARE,
    TOKENS_PER_DAY,
    TOOL_DAILY_TOKENS,
    probe,
    project,
    pull_plan,
    pulls_per_day,
    restatement_for,
)

TODAY = date(2026, 1, 20)


def test_the_plan_follows_the_declared_windows() -> None:
    connector = Ga4Connector()
    for report in DEFAULT_REPORTS:
        assert restatement_for(report, 14) == connector.spec.stream(report.stream).restatement_days
    plan = pull_plan(connector, TODAY)
    days = [p for p in plan if not p.report.cohort]
    cohorts = [p for p in plan if p.report.cohort]
    assert len(days) == 4
    assert all((p.start, p.end) == (TODAY - timedelta(days=15), TODAY - timedelta(days=1)) for p in days)
    assert len(cohorts) == 7
    assert cohorts[0].start == TODAY - timedelta(days=45)
    assert cohorts[-1].end == TODAY - timedelta(days=1)
    assert all((p.end - p.start).days < 7 for p in cohorts)
    assert len([p for p in pull_plan(connector, TODAY, 7) if p.report is COHORT_DAILY]) == 6
    assert pulls_per_day(connector) == 2


def test_the_projection_draws_the_40_percent_line() -> None:
    line = int(TARGET_SHARE * TOKENS_PER_DAY)
    under = project(line // 2 - 1, 2)
    assert under["one_app_per_property"]["fits"] is True
    assert under["all_apps_in_one_property"]["fits"] is False
    over = project(line // 2, 2)
    assert over["one_app_per_property"]["fits"] is False
    assert over["one_app_per_property"]["share_of_daily_quota"] == TARGET_SHARE
    assert project(12_600, 1)["pull_fits_one_hour"] is True
    assert project(12_601, 1)["pull_fits_one_hour"] is False


def test_the_trial_reads_only_and_reports_counts() -> None:
    key = docs_key()
    api = FakeGa4Api(properties=docs_sample(), public_key=key.public_key())
    result = asyncio.run(
        probe(api, credential=docs_credential(key), property_id=DOCS_PROPERTY, today=date(2026, 1, 8))
    )
    assert result["refused_by_guard"] == []
    paths = {urlsplit(url).path for url in api.seen}
    assert paths == {"/token", f"/v1beta/properties/{DOCS_PROPERTY}:runReport"}
    assert all(q.get("returnPropertyQuota") is True for q in api.queries)
    fourteen = result["corrections"]["14_days"]
    assert sum(r["requests"] for r in fourteen["reports"].values()) == 11
    assert fourteen["reports"]["cohort_daily"]["windows"] == 7
    assert fourteen["tokens_per_pull"] == 11 * 10  # the fake charges 10 tokens a request
    assert fourteen["tokens_per_day"] == 220
    assert fourteen["reports"]["events_daily"]["rows"] > 0
    assert sum(r["requests"] for r in result["corrections"]["7_days"]["reports"].values()) == 10
    text = json.dumps(result)
    for secret in (DOCS_PROPERTY, "Winter Push", "session_start", "129.99"):
        assert secret not in text


def test_the_measured_budget_fits_without_the_fallback() -> None:
    measured = project(MEASURED[14], 2, apps=APPS)
    assert measured["one_app_per_property"]["fits"] is True
    assert measured["all_apps_in_one_property"]["fits"] is True
    assert measured["pull_fits_one_hour"] is True
    assert measured["tokens_per_day"] + TOOL_DAILY_TOKENS < TARGET_SHARE * TOKENS_PER_DAY
    assert MEASURED[7] < MEASURED[14]
