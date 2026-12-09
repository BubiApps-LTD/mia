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

import pytest

from mia.connectors.revenuecat import RevenueCatConnector
from mia.state import open_state
from mia.state.connections import record_credential_fields
from mia.state.projects import ProjectSnapshot, ProjectStore
from mia.warehouse.capabilities import (
    BASIS_CONFIGURATION,
    CapabilityError,
    capability_rows,
    declared_capabilities,
    parse_entry,
)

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
    assert without["subscription_state"]["status"] == "available"
    assert without["subscription_state"]["basis"] == "connection"
    assert "core.subscriptions" in str(without["subscription_state"]["reason"])
    revenue = without["transaction_level_revenue"]
    assert (revenue["status"], revenue["basis"]) == ("restricted", BASIS_CONFIGURATION)
    assert "export bucket" in str(revenue["reason"])
    assert "App Store and Play Store" in str(revenue["reason"])
    details = without["transaction_export_details"]
    assert (details["status"], details["basis"]) == ("unavailable", BASIS_CONFIGURATION)
    assert "export bucket" in str(details["reason"])
    for question in (
        "vendor_charts_revenue_churn_trials",
        "subscription_lifecycle_events",
        "per_segment_charts",
    ):
        assert without[question]["status"] == "available", question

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
