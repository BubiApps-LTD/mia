# SPDX-License-Identifier: AGPL-3.0-only

"""P14.14: ``meta.capabilities`` answers for RevenueCat, and an entry can depend on the configuration.

An entry may name a connector stream it ``requires``. Its row then has basis ``configuration``: the
connector's own ``plannable`` hook decides, from the connection's saved credential field names only (never a
value, U-08), so the panel, ``sync_status.will_not_sync`` and the capability table give one answer. Without an
export bucket RevenueCat's transaction-level revenue is restricted to the REST subscription transactions
(App Store and Play Store, since P14.11) and its export-only columns are unavailable, both naming the export
bucket.
"""

from datetime import UTC, datetime
from pathlib import Path

import duckdb
import pytest

from mia.connectors.revenuecat import RevenueCatConnector
from mia.state import open_state
from mia.state.connections import record_credential_fields
from mia.state.projects import ProjectSnapshot, ProjectStore
from mia.warehouse.capabilities import (
    BASIS_CONFIGURATION,
    BASIS_PULL_STATE,
    CapabilityError,
    capability_rows,
    declared_capabilities,
    parse_entry,
    publish_capabilities,
)
from mia.warehouse.lakemeta import _DDL as PULLS_DDL
from mia.warehouse.lakemeta import PULLS

CONNECTION = "revenuecat-1a2b3c4d"
KEY = {"secret_key": "sk_testtesttesttest"}
EXPORT = {**KEY, "export_provider": "s3", "export_bucket": "rc-exports"}
EVIDENCE = "https://www.revenuecat.com/docs/integrations/scheduled-data-exports"


def _snapshot(tmp_path: Path, saved: dict[str, str] | None) -> ProjectSnapshot:
    engine = open_state(tmp_path / "state.sqlite")
    store = ProjectStore(engine, clock=lambda: datetime(2026, 12, 8, tzinfo=UTC))
    store.create_project("Pilot", project_id="pilot")
    store.add_connection(CONNECTION, source="revenuecat", level="account", display_name="RevenueCat")
    store.bind("pilot", CONNECTION, "rc_project", "proj1a2b3c4d")
    if saved is not None:
        record_credential_fields(engine, CONNECTION, saved)  # names only
    snapshot = store.snapshot()
    engine.dispose()
    return snapshot


def _rows(snapshot: ProjectSnapshot) -> dict[str, dict[str, object]]:
    names = [
        "project_id",
        "source",
        "connection_id",
        "connection_status",
        "platform",
        "question_type",
        "status",
        "effective_date",
        "measurement",
        "reason",
        "evidence",
        "basis",
        "plan",
    ]
    rows: list[dict[str, object]] = [
        dict(zip(names, r, strict=True)) for r in capability_rows(snapshot, declared_capabilities())
    ]
    out: dict[str, dict[str, object]] = {}
    for r in rows:
        if r["source"] == "revenuecat" and r["platform"] == "ios":
            out[str(r["question_type"])] = r
    return out


def test_revenuecat_capabilities_follow_configuration(tmp_path: Path) -> None:
    without = _rows(_snapshot(tmp_path / "a", KEY))
    # P15.10: with no pull of its feeding stream the entry is not pulled yet (it was 'available' before)
    assert without["subscription_state"]["status"] == "unavailable"
    assert without["subscription_state"]["basis"] == BASIS_PULL_STATE
    assert "core.subscriptions" in str(without["subscription_state"]["reason"])
    revenue = without["transaction_level_revenue"]
    assert (revenue["status"], revenue["basis"]) == ("restricted", BASIS_CONFIGURATION)
    assert "export bucket" in str(revenue["reason"])
    assert "App Store and Play Store" in str(revenue["reason"])
    details = without["transaction_export_details"]
    assert (details["status"], details["basis"]) == ("unavailable", BASIS_CONFIGURATION)
    assert "export bucket" in str(details["reason"])
    for question in ("vendor_charts_revenue_churn_trials", "per_segment_charts"):
        assert without[question]["status"] == "available", question
    assert without["subscription_lifecycle_events"]["status"] == "unavailable"

    with_export = _rows(_snapshot(tmp_path / "b", EXPORT))
    for question in ("transaction_level_revenue", "transaction_export_details"):
        row = with_export[question]
        assert (row["status"], row["basis"]) == ("available", BASIS_CONFIGURATION), question
        assert "Scheduled Data Exports" in str(row["reason"]), question


def test_unknown_field_names_keep_the_declared_status(tmp_path: Path) -> None:
    # a credential saved before P11.52: the hook cannot tell and plans the stream, so the entry applies
    rows = _rows(_snapshot(tmp_path, None))
    assert rows["transaction_level_revenue"]["status"] == "available"


def test_requires_names_a_stream_and_an_unmet_status_only_with_it() -> None:
    base = {"question_type": "q", "status": "available", "reason": "r", "evidence": EVIDENCE}
    entry = parse_entry("revenuecat", {**base, "requires": "transactions", "unmet_status": "restricted"})
    assert (entry.requires, entry.unmet_status) == ("transactions", "restricted")
    assert parse_entry("revenuecat", {**base, "requires": "transactions"}).unmet_status == "unavailable"
    with pytest.raises(CapabilityError, match="unmet_status"):
        parse_entry("revenuecat", {**base, "unmet_status": "restricted"})
    with pytest.raises(CapabilityError, match="unmet_status"):
        parse_entry("revenuecat", {**base, "requires": "transactions", "unmet_status": "maybe"})


def test_every_required_stream_is_a_declared_stream() -> None:
    streams = {s.name for s in RevenueCatConnector().spec.streams}
    for entry in declared_capabilities()["revenuecat"]:
        assert entry.requires is None or entry.requires in streams, entry.question_type


def _pulls(rows: list[tuple[str, str, str, bool]]) -> duckdb.DuckDBPyConnection:
    """An in-memory build with ``meta.pulls`` holding (source, stream, account, complete) rows of 0 rows."""
    conn = duckdb.connect(":memory:")
    conn.execute("CREATE SCHEMA meta")
    conn.execute(PULLS_DDL[PULLS])
    for n, (source, stream, account, complete) in enumerate(rows):
        conn.execute(
            "INSERT INTO meta.pulls (pull_id, source, stream, account_id, pulled_at, complete, content_hash, "
            "row_count, status, file_count) VALUES (?, ?, ?, ?, TIMESTAMPTZ '2026-12-09 03:00:00+00', ?, "
            "'h', 0, 'empty', 0)",
            [f"pull-{n}", source, stream, account, complete],
        )
    return conn


def _published(conn: duckdb.DuckDBPyConnection, snapshot: ProjectSnapshot, question: str) -> tuple[str, ...]:
    publish_capabilities(conn, snapshot)
    row = conn.execute(
        "SELECT status, basis, reason FROM meta.capabilities "
        "WHERE source = 'revenuecat' AND platform = 'ios' AND question_type = ?",
        [question],
    ).fetchone()
    assert row is not None, question
    return tuple(str(v) for v in row)


def test_lifecycle_events_wait_for_their_feeding_pull(tmp_path: Path) -> None:
    # P15.10: an entry fed by a stream is unavailable until a complete pull of it exists for its own account
    snapshot = _snapshot(tmp_path, KEY)
    status, basis, reason = _published(_pulls([]), snapshot, "subscription_lifecycle_events")
    assert (status, basis) == ("unavailable", BASIS_PULL_STATE)
    assert "customer_events" in reason
    assert "sync_status" in reason
    assert "core.revenue_events" in reason

    # another project's account never counts (U-09), and a truncated pull is no pull
    other = _pulls(
        [
            ("revenuecat", "customer_events", "projOTHER", True),
            ("revenuecat", "customer_events", "proj1a2b3c4d", False),
        ]
    )
    assert _published(other, snapshot, "subscription_lifecycle_events")[:2] == (
        "unavailable",
        BASIS_PULL_STATE,
    )

    # a complete pull with zero rows counts as fed: the read ran and the table is truthfully empty
    fed = _pulls([("revenuecat", "customer_events", "proj1a2b3c4d", True)])
    assert _published(fed, snapshot, "subscription_lifecycle_events")[:2] == ("available", BASIS_PULL_STATE)
    # subscription_state is fed by its own stream, not by customer_events
    assert _published(fed, snapshot, "subscription_state")[:2] == ("unavailable", BASIS_PULL_STATE)


def test_fed_by_names_a_stream_and_never_goes_with_a_plan() -> None:
    base = {"question_type": "q", "status": "available", "reason": "r", "evidence": EVIDENCE}
    assert parse_entry("revenuecat", {**base, "fed_by": "customer_events"}).fed_by == "customer_events"
    both = parse_entry("revenuecat", {**base, "fed_by": "subscriptions", "requires": "transactions"})
    assert (both.fed_by, both.requires) == ("subscriptions", "transactions")
    with pytest.raises(CapabilityError, match="fed_by"):
        parse_entry("revenuecat", {**base, "fed_by": "Bad Stream"})
    with pytest.raises(CapabilityError, match="fed_by"):
        parse_entry("revenuecat", {**base, "fed_by": "customer_events", "plan": "premium"})


def test_every_feeding_stream_is_a_declared_stream() -> None:
    streams = {s.name for s in RevenueCatConnector().spec.streams}
    entries = declared_capabilities()["revenuecat"]
    fed = {e.question_type: e.fed_by for e in entries}
    assert fed["subscription_lifecycle_events"] == "customer_events"
    assert fed["subscription_state"] == "subscriptions"
    for entry in entries:
        assert entry.fed_by is None or entry.fed_by in streams, entry.question_type
