# SPDX-License-Identifier: AGPL-3.0-only

"""P14.25: the events_daily default report asks GA4 for totalUsers next to activeUsers.

activeUsers is 0 for an event logged without engagement (a purchase sent server-side); totalUsers counts every
user who logged the event, so "how many users sent event X per day" is answerable from the scheduled report.
"""

from datetime import date

from mia.connectors.ga4.reports import EVENTS_DAILY, request_body


def test_events_daily_asks_for_total_users() -> None:
    assert "totalUsers" in EVENTS_DAILY.metrics
    assert "activeUsers" in EVENTS_DAILY.metrics
    assert EVENTS_DAILY.definition()["metrics"] == list(EVENTS_DAILY.metrics)
    body = request_body(EVENTS_DAILY, date(2026, 1, 5), date(2026, 1, 7), 0, 100)
    assert {"name": "totalUsers"} in body["metrics"]
    assert len(body["metrics"]) <= 10  # GA4 allows at most 10 metrics per request
