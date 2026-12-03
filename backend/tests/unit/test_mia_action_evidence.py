# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P9.16: ``mia_action`` evidence in ``hist.ad_entity_changes``.

Through the real proposal and approval services (fake Google Ads API, real ``state.sqlite``) and a real
warehouse rebuild:

- the applied changes of the action log are published as ``core.mia_actions``: one row per field the action
  changed and its read-back confirmed (field, value before, proposed value, sent time, read-back time and
  note); an unchanged routing dependency is no row, a partially applied action keeps only the confirmed
  fields, a reconciled action is there with its reconciled outcome;
- failed, stale, pending and unknown actions are not published; nothing secret is (no approval, signature,
  digest, session, token, idempotency key, rationale or evidence);
- ``hist.ad_entity_changes`` lists each published change as ``evidence = mia_action:<id>`` next to the change
  events and snapshot diffs, an interval (sent, read-back] with actor type ``api``, in the campaign's project;
- the table is project-scoped in the sandbox (``project_id``) and exists empty without applied actions.
"""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import duckdb
import pytest

from mia.actions.proposals import ActionInput
from mia.mcp.sandbox.compiler import Filter, rule_for
from mia.state.action_log import applied_changes, held_fields, value_text
from mia.state.projects import ProjectStore
from mia.warehouse.catalog import catalog_dir, load_catalog
from mia.warehouse.graph import load_models, models_dir
from mia.warehouse.raw import rebuild_warehouse
from tests.unit.test_google_ads_writes import PROJECT, SOURCE, Site, campaign, google_ads_site

BUDGET = ActionInput(SOURCE, "campaign/111", "set_daily_budget", {"amount": "60", "currency": "USD"})
PAUSE_AD_GROUP = ActionInput(SOURCE, "ad_group/5001", "set_status", {"status": "paused"})
TARGET_CPA = ActionInput(SOURCE, "campaign/111", "set_bid_target", {"field": "target_cpa", "value": "2.75"})
PAUSE = ActionInput(SOURCE, "campaign/111", "set_status", {"status": "paused"})
SECRET_COLUMNS = {
    "approval_id",
    "signature",
    "payload_digest",
    "session_id",
    "token_id",
    "idempotency_key",
    "rationale",
    "evidence",
}


@pytest.fixture
def site(tmp_path: Path) -> Iterator[Site]:
    with google_ads_site(tmp_path / "site") as built:
        yield built


def build(site: Site, tmp_path: Path) -> duckdb.DuckDBPyConnection:
    lake = tmp_path / "lake"
    lake.mkdir(exist_ok=True)
    target = tmp_path / "mia.duckdb"
    rebuild_warehouse(
        lake,
        target,
        load_models(models_dir()),
        load_catalog(catalog_dir()),
        ProjectStore(site.engine).snapshot(),
        actions=applied_changes(site.engine),
    )
    return duckdb.connect(str(target), read_only=True)


def rows(conn: duckdb.DuckDBPyConnection, sql: str) -> list[dict[str, Any]]:
    cur = conn.execute(sql)
    names = [d[0] for d in cur.description]
    return [dict(zip(names, r, strict=True)) for r in cur.fetchall()]


async def test_an_applied_action_is_mia_action_evidence_next_to_the_other_changes(
    site: Site, tmp_path: Path
) -> None:
    planned, outcome, detail = await site.run(BUDGET)
    assert outcome == "applied", detail
    action_id = planned["action_id"]
    diff = {d["field"]: d for d in planned["diff"]}
    conn = build(site, tmp_path)

    published = rows(conn, "SELECT * FROM core.mia_actions ORDER BY field")
    assert published, "the applied budget change is published"
    assert not SECRET_COLUMNS & set(published[0])
    for row in published:
        assert (row["action_id"], row["project_id"], row["platform"]) == (action_id, PROJECT, SOURCE)
        assert (row["entity_type"], row["entity_id"], row["campaign_id"]) == ("campaign", "111", "111")
        assert (row["action_type"], row["status"]) == ("set_daily_budget", "applied")
        assert row["field"] in diff
        assert row["old_value"] != row["new_value"]
        assert row["sent_at"] is not None
        assert row["sent_at"] <= row["applied_at"]
        assert row["read_back"].startswith("read-back at")

    changes = rows(conn, "SELECT * FROM hist.ad_entity_changes ORDER BY field")
    assert {c["evidence"] for c in changes} == {f"mia_action:{action_id}"}
    assert [(c["field"], c["old_value"], c["new_value"]) for c in changes] == [
        (r["field"], r["old_value"], r["new_value"]) for r in published
    ]
    for c, r in zip(changes, published, strict=True):
        assert c["change_ref"] == action_id
        assert (c["changed_after"], c["observed_at"]) == (r["sent_at"], r["applied_at"])  # an interval
        assert c["effective_at"] is None
        assert (c["actor_type"], c["actor"], c["client_type"]) == ("api", None, "mia")
        assert c["operation"] == "UPDATE"
        assert c["read_back"] == r["read_back"]
        assert c["project_id"] == PROJECT  # the campaign's binding (link.campaign_app, U-09)
        assert c["pull_id"] is None


async def test_only_changed_fields_the_read_back_confirmed_are_published(site: Site, tmp_path: Path) -> None:
    pause, outcome, _ = await site.run(PAUSE_AD_GROUP)
    assert outcome == "applied"

    def strategy_changed_on_the_platform() -> None:
        campaign(site.api, "111")["campaign.bidding_strategy_type"] = "TARGET_ROAS"

    site.after_send.append(strategy_changed_on_the_platform)
    partial, outcome, detail = await site.run(TARGET_CPA)
    # P11 review r1: the strategy type moved after the send, so the read-back does not confirm the plan
    assert outcome == "partially_applied", detail
    site.after_send.clear()
    conn = build(site, tmp_path)

    published = rows(conn, "SELECT action_id, field, status FROM core.mia_actions ORDER BY action_id, field")
    by_action: dict[str, list[str]] = {}
    for row in published:
        by_action.setdefault(row["action_id"], []).append(row["field"])
    changed = [d["field"] for d in partial["diff"] if d.get("before") != d.get("after")]
    # the strategy type was never MIA's change: only the confirmed target value is published
    assert "bidding_strategy_type" not in by_action[partial["action_id"]]
    assert by_action[partial["action_id"]] == [f for f in sorted(changed) if f != "bidding_strategy_type"]
    statuses = {r["action_id"]: r["status"] for r in published}
    assert statuses == {pause["action_id"]: "applied", partial["action_id"]: "partially_applied"}
    [ad_group] = rows(
        conn,
        f"SELECT * FROM hist.ad_entity_changes WHERE change_ref = '{pause['action_id']}'",  # noqa: S608
    )
    assert (ad_group["entity_type"], ad_group["ad_group_id"]) == ("ad_group", "5001")


async def test_failed_stale_pending_and_unknown_actions_are_not_published(site: Site, tmp_path: Path) -> None:
    pending = await site.propose(PAUSE_AD_GROUP)
    stale = await site.propose(PAUSE)
    approval = site.approvals.approve(stale["action_id"], session_id="sess", reauthenticated=True)
    campaign(site.api, "111")["campaign.status"] = "PAUSED"  # changed in the Google Ads UI meanwhile
    assert (await site.approvals.execute(approval)).status == "stale"
    campaign(site.api, "111")["campaign.status"] = "ENABLED"
    site.api.mutate_failure = (400, "INVALID_FIELD_VALUE")
    _, outcome, _ = await site.run(BUDGET)
    assert outcome == "failed"
    site.api.mutate_failure = None
    site.api.answer_after_apply = 503
    lost, outcome, _ = await site.run(PAUSE)
    assert outcome == "unknown"
    assert pending["action_id"]
    assert applied_changes(site.engine) == ()
    conn = build(site, tmp_path)
    assert conn.execute("SELECT count(*) FROM core.mia_actions").fetchone() == (0,)
    assert conn.execute("SELECT count(*) FROM hist.ad_entity_changes").fetchone() == (0,)

    site.api.answer_after_apply = None
    [settled] = await site.approvals.reconcile()
    assert settled.status == "reconciled_applied"
    conn.close()
    conn = build(site, tmp_path)
    [row] = rows(conn, "SELECT * FROM core.mia_actions")
    assert (row["action_id"], row["status"]) == (lost["action_id"], "reconciled_applied")
    assert row["field"] == "status"
    assert row["sent_at"] < row["applied_at"]


def test_the_table_is_project_scoped_and_built_empty(tmp_path: Path) -> None:
    lake = tmp_path / "lake"
    lake.mkdir()
    rebuild_warehouse(lake, tmp_path / "mia.duckdb", load_models(models_dir()), load_catalog(catalog_dir()))
    with duckdb.connect(str(tmp_path / "mia.duckdb"), read_only=True) as conn:
        columns = [r[0] for r in conn.execute("DESCRIBE core.mia_actions").fetchall()]
        assert conn.execute("SELECT count(*) FROM core.mia_actions").fetchone() == (0,)
    assert rule_for("core.mia_actions", columns).filter is Filter.PROJECT_COLUMN
    assert not SECRET_COLUMNS & set(columns)


def test_values_as_text_and_partial_notes() -> None:
    assert value_text(None) is None
    assert value_text("PAUSED") == "PAUSED"
    assert value_text(60) == "60"
    assert value_text(["GB", "US"]) == '["GB","US"]'
    changed = ["a, b", "status", "target_cpa"]
    note = "read-back at 2026-01-01T00:00:00Z: applied a, b, target_cpa; not applied status"
    assert held_fields("partially_applied", changed, note) == ["a, b", "target_cpa"]
    assert held_fields("reconciled_partially_applied", changed, note) == ["a, b", "target_cpa"]
    assert held_fields("applied", changed, "anything") == changed
    assert held_fields("partially_applied", changed, "read-back at ...: applied a, b, tar...") == []
