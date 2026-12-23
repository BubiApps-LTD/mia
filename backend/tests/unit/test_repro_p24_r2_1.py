# SPDX-License-Identifier: AGPL-3.0-only

"""Repro P24-R2-1: a campaign moved by the real ``assign_campaign`` later in the same second claims a pull."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import Engine, insert

from mia.manage.activity import ActivityFilters, Viewer, activity_page
from mia.scheduler.model import to_text
from mia.state.migrations import open_state
from mia.state.projects import ProjectStore
from mia.state.schema import jobs


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[Engine]:
    engine = open_state(tmp_path / "state.sqlite")
    yield engine
    engine.dispose()


def test_real_assign_campaign_later_in_same_second_does_not_claim_pull(engine: Engine) -> None:
    queued = datetime(2026, 12, 21, 12, 0, 0, 100_000, tzinfo=UTC)
    bound = queued + timedelta(milliseconds=700)
    store = ProjectStore(engine, clock=lambda: bound)
    store.create_project("One", project_id="p1")
    store.create_project("Two", project_id="p2")
    store.add_connection("conn-g", source="google_ads", level="account", display_name="G")
    with engine.begin() as conn:
        conn.execute(insert(jobs).values(
            kind="pull", source_id="conn-g", stream="campaigns", priority=1, status="failed", attempts=1,
            not_before=to_text(queued), dedupe_key="d1", created_at=to_text(queued),
            finished_at=to_text(queued + timedelta(seconds=5)), error="HTTP 401 for p2",
            requested_by="mcp:tok-p2"))  # fmt: skip
    store.assign_campaign("conn-g", "c-1", "p1")
    only_p1 = Viewer(projects=frozenset({"p1"}), admin=True, token_id="tok-p1")  # noqa: S106
    assert activity_page(engine, only_p1, ActivityFilters(kind="pull")).events == []
    assert "HTTP 401 for p2" not in activity_page(engine, only_p1).model_dump_json()
