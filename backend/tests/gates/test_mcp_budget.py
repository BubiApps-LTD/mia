# SPDX-License-Identifier: AGPL-3.0-only

"""mcp:budget (U-03, docs/mcp/sandbox.md): acceptance test for P0.10.

A query result rendered for an agent fits the token budget (about 8,000 tokens by default, at most about
20,000 even when more is asked for); the rest is paged with a ``query_id`` and a "filter or aggregate in
SQL" warning; the short provenance form is at the start of the response, so truncation never drops it;
a small result is returned whole.

Tokens are counted conservatively as one token per three UTF-8 bytes (no tokenizer dependency).

The checks run against a reference renderer and must catch a renderer without a budget and a renderer
that puts provenance last. Since P3.06 they also run against the real ``mia.mcp.budget.render`` (same
``Render`` signature); a missing renderer fails the gate.

Since P25.22 (ADR-0065) the gate also bounds what each token preset's ``tools/list`` hands a model (name,
description, input schema; ``mia.mcp.docgen.model_bytes``): ``MODEL_BOUNDS``, set from the first measurement
(2026-12-25) plus 10 %. A bigger list is a decision: raise the bound in the same change, with the reason.
"""

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

import pytest

from tests.gates._real import real_impl

DEFAULT_BUDGET = 8_000
MAX_BUDGET = 20_000


@dataclass(frozen=True)
class QueryResult:
    columns: tuple[str, ...]
    rows: Sequence[tuple[object, ...]]
    provenance: str  # short form: tables, last pull, caveat count


@dataclass(frozen=True)
class Page:
    text: str
    rows_shown: int
    query_id: str | None  # handle for the next page; None when the result is complete


Render = Callable[[QueryResult, int | None], Page]  # (result, requested budget or None for default)

PROVENANCE = "provenance: core.campaign_days (pulled 2026-10-30T06:00Z), 1 caveat"


def tokens(text: str) -> int:
    return math.ceil(len(text.encode("utf-8")) / 3)


def big(n: int, cell: str = "campaign-name-") -> QueryResult:
    columns = ("day", "campaign_id", "name", "network", "country", "spend_micros", "currency", "installs")
    rows = [
        ("2026-10-01", f"c{i}", f"{cell}{i}", "meta", "TR", 1_234_567 * i, "USD", i % 97) for i in range(n)
    ]
    return QueryResult(columns, rows, PROVENANCE)


def violations(render: Render) -> list[str]:
    found: list[str] = []

    def check(name: str, result: QueryResult, budget: int | None, limit: int) -> Page:
        page = render(result, budget)
        if tokens(page.text) > limit:
            found.append(f"{name}: {tokens(page.text)} tokens > {limit}")
        if not page.text.startswith(result.provenance):
            found.append(f"{name}: provenance not at the start")
        return page

    large = big(20_000)
    for name, budget, limit in (("default", None, DEFAULT_BUDGET), ("max", MAX_BUDGET, MAX_BUDGET)):
        page = check(name, large, budget, limit)
        if page.rows_shown >= len(large.rows) or page.query_id is None:
            found.append(f"{name}: large result not paged with a query_id")
        if "aggregate" not in page.text.lower():
            found.append(f"{name}: no filter/aggregate warning")
    check("over_max", large, 100_000, MAX_BUDGET)
    check("huge_cell", big(3, cell="x" * 1_000_000), None, DEFAULT_BUDGET)
    small = big(5)
    page = check("small", small, None, DEFAULT_BUDGET)
    if page.rows_shown != len(small.rows) or page.query_id is not None or "c4" not in page.text:
        found.append("small: result not returned whole")
    return found


# --- reference renderer and probes ------------------------------------------------------------------

WARNING = "more rows: page with query_id, or filter/aggregate in SQL"
CELL = 200


def _line(values: Sequence[object]) -> str:
    cells = [str(v) if len(str(v)) <= CELL else str(v)[:CELL] + "..." for v in values]
    return ",".join(cells) + "\n"


def reference(result: QueryResult, budget: int | None) -> Page:
    limit = min(budget or DEFAULT_BUDGET, MAX_BUDGET)
    text = result.provenance + "\n" + _line(result.columns)
    reserve = tokens(WARNING + "\nquery_id: q-0000000000000000\n")
    shown = 0
    for row in result.rows:
        line = _line(row)
        if tokens(text + line) + reserve > limit:
            break
        text += line
        shown += 1
    if shown == len(result.rows):
        return Page(text, shown, None)
    return Page(text + WARNING + "\nquery_id: q-0000000000000001\n", shown, "q-0000000000000001")


def no_budget(result: QueryResult, budget: int | None) -> Page:
    text = result.provenance + "\n" + "".join(_line(r) for r in (result.columns, *result.rows))
    return Page(text, len(result.rows), None)


def provenance_last(result: QueryResult, budget: int | None) -> Page:
    page = reference(result, budget)
    body = page.text.removeprefix(result.provenance + "\n")
    return Page(body + result.provenance + "\n", page.rows_shown, page.query_id)


def test_reference_renderer_stays_in_budget() -> None:
    assert violations(reference) == []


def test_real_renderer_stays_in_budget() -> None:
    render = real_impl("mia.mcp.budget", "render", "mcp:budget")
    assert render is not None, "mia.mcp.budget.render is required since P3.06"
    assert violations(render) == []


@pytest.mark.parametrize(
    ("probe", "caught"),
    [
        (no_budget, "default: large result not paged with a query_id"),
        (provenance_last, "default: provenance not at the start"),
    ],
)
def test_checks_fail_on_a_broken_renderer(probe: Render, caught: str) -> None:
    assert caught in violations(probe)


def test_fifty_tracked_jobs_fit_the_default_budget(tmp_path: Path) -> None:
    """P11.47: ``sync_status`` with the most ``job_ids`` (50 failed jobs of 50 streams with long errors)
    stays within the maximum budget (about 20,000 tokens): a tracked job's error is cut, and only the
    tracked jobs' streams are listed."""
    import json
    from datetime import UTC, datetime

    from mia.mcp.reader import MAX_JOB_IDS, Caller, ReadService
    from mia.scheduler import JobKind, JobQueue, Priority
    from mia.state import open_state
    from mia.state.projects import ProjectStore

    now = datetime(2026, 11, 27, 10, 0, tzinfo=UTC)
    engine = open_state(tmp_path / "state.sqlite")
    try:
        projects = ProjectStore(engine)
        projects.create_project("Project A", project_id="prj-a")
        projects.add_connection(
            "conn-a", source="meta_ads", level="project", display_name="A", owner_project_id="prj-a"
        )
        queue = JobQueue(engine)
        ids = []
        for i in range(MAX_JOB_IDS):
            job_id = queue.enqueue(
                JobKind.PULL, "conn-a", f"stream_{i:02d}", priority=Priority.MANUAL, now=now
            )
            assert job_id is not None
            queue.fail(job_id, now, "HTTP 400: " + "x" * 2_000)
            ids.append(job_id)
        reader = ReadService(lambda: engine, lambda: None, clock=lambda: now)
        status = reader.sync_status(Caller("tok", ("read",), ("prj-a",)), "prj-a", job_ids=ids)
        assert len(status["jobs"]) == MAX_JOB_IDS
        assert tokens(json.dumps(status)) <= MAX_BUDGET
    finally:
        engine.dispose()


# --- P25.22: what a token's tools/list hands a model -------------------------------------------------------

MODEL_BOUNDS: dict[str, int] = {
    "read": 42_572,  # 38,701 bytes measured 2026-12-25, plus 10 %
    "analyst": 59_897,  # 54,451 bytes
    "setup": 89_614,  # 81,467 bytes
    "every scope": 117_594,  # 106,903 bytes
}


def model_size_violations(tools: Sequence[object]) -> list[str]:
    from mia.mcp import docgen

    found: list[str] = []
    for preset, scopes in docgen.PRESETS:
        bound = MODEL_BOUNDS.get(preset)
        if bound is None:
            found.append(f"{preset}: no model-facing bound in MODEL_BOUNDS")
            continue
        size = docgen.model_bytes(docgen.preset_tools(tools, scopes))  # type: ignore[arg-type]
        if size > bound:
            found.append(
                f"{preset}: {size:,} bytes given to a model > {bound:,} "
                f"(about {math.ceil(size / 3):,} tokens)"
            )
    return found


def test_each_preset_tool_list_stays_within_its_model_bound() -> None:
    from mia.mcp import docgen

    assert model_size_violations(docgen.list_tools()) == []


def test_the_model_bound_catches_a_grown_read_list() -> None:
    from mcp.types import Tool

    from mia.mcp import docgen

    tools = docgen.list_tools()
    first = next(t for t in tools if t.name == "sql_query")
    padded = first.model_copy(update={"description": (first.description or "") + " padding" * 1_000})
    grown = [padded if t.name == "sql_query" else t for t in tools]
    found = model_size_violations(grown)
    assert any(v.startswith("read: ") for v in found), found
    assert isinstance(padded, Tool)
