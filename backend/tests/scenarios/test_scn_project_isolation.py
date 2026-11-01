# SPDX-License-Identifier: AGPL-3.0-only

"""scn_project_isolation (J-12): the query side (P3.11) and the write side (P9.11).

Two projects share one account-level ad connection; each campaign is bound to one project. Over a real
socket, with panel-issued bearer tokens, the MCP server must keep every answer inside the selected project:

- ``sql_query`` returns only the project's rows; another project and the portfolio are refused to a
  project-restricted token; escape attempts (catalog-qualified names, system views, table functions, raw
  views outside the catalog) are rejected;
- a ``query_id`` opens only with the same token and project;
- samples (``catalog_describe``), metadata (``projects_list``, ``mia_overview``, ``project_resolve``,
  ``project_overview``, ``sync_status``), resources (``mia://catalog``, ``mia://caveats``,
  ``mia://projects/{id}``) and error messages name nothing of the other project.

Write side (P9.11), over the same socket with tokens that hold the ``propose`` scope and the pause enabled:

- ``actions_propose`` on the other project's campaign is refused by the binding check before the platform is
  read, with a refusal that names nothing of it; a project-restricted token cannot propose in, list or read
  proposals of the other project, nor list the portfolio;

and in process, through the real proposal and approval services over a Google Ads fake API with two projects
on one account connection:

- a campaign or a sub-entity of the other project is refused (a campaign before any API call), a plan
  mixing both projects records nothing, and a restricted token cannot propose in the other project;
- another project's proposal cannot be read, listed or cancelled from this project;
- a campaign reassigned to the other project after the approval fails at execution with nothing sent.
"""

import json
import os
import secrets
import socket
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import uvicorn
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import create_mcp_http_client
from mcp.types import CallToolResult

from mia.actions.guardrails import GuardrailStore
from mia.actions.proposals import NOT_IN_PROJECT, ActionInput, ProposalError, Proposer
from mia.actions.store import ProposalStore
from mia.app import create_app
from mia.mcp.scope import RELATION, SOURCE, build_site
from mia.mcp.server import MCP_PATH
from mia.mcp.tokens import TokenStore
from mia.state import open_state, state_path
from mia.state.projects import ProjectStore
from tests.gates.test_isolation import ESCAPES, FIXTURE
from tests.unit import test_google_ads_writes as gads

P2_MARKS = ("c-bravo", "Bravo Secret Launch", '"p2"', "Project p2")
ALL_ROWS = f"SELECT * FROM {RELATION} ORDER BY campaign, day"  # noqa: S608 - fixed name
PAGED = f"SELECT t.* FROM {RELATION} AS t CROSS JOIN range(2000) AS r"  # noqa: S608 - fixed name


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Iterator[dict[str, str]]:
    folder = tmp_path_factory.mktemp("isolation")
    key = folder / "master_key"
    key.write_bytes(secrets.token_bytes(32))
    os.chmod(key, 0o400)
    issued = build_site(FIXTURE, folder)
    engine = open_state(state_path(folder))
    try:  # P9.11: tokens that may propose, and the pause enabled, so a proposal reaches the binding check
        tokens = TokenStore(engine)
        for name, projects in (("prop-all", None), ("prop-p1", ["p1"])):
            issued[name] = tokens.create(name, scopes=("read", "propose"), projects=projects).token
        rules = GuardrailStore(engine)
        rules.set_master_switch(True, actor="isolation-fixture")
        rules.set_enabled(SOURCE, "set_status", True, actor="isolation-fixture")
    finally:
        engine.dispose()
    app = create_app(master_key_path=key, data_dir=Path(folder))
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started:
        assert thread.is_alive(), "uvicorn stopped during startup"
        assert time.monotonic() < deadline, "uvicorn did not start"
        time.sleep(0.05)
    try:
        yield {"url": f"http://127.0.0.1:{port}{MCP_PATH}", **issued}
    finally:
        server.should_exit = True
        thread.join(timeout=10)


def _client(site: dict[str, str], who: str) -> Client:
    http = create_mcp_http_client(headers={"Authorization": f"Bearer {site[who]}"})
    return Client(streamable_http_client(site["url"], http_client=http))


async def calls(
    site: dict[str, str], who: str, todo: list[tuple[str, dict[str, Any]]]
) -> list[CallToolResult]:
    async with _client(site, who) as client:
        return [await client.call_tool(name, args) for name, args in todo]


def text(result: CallToolResult) -> str:
    return "".join(getattr(c, "text", "") for c in result.content)


def ok(result: CallToolResult) -> dict[str, Any]:
    assert not result.is_error, text(result)
    assert result.structured_content is not None
    return dict(result.structured_content)


def refused(result: CallToolResult) -> str:
    assert result.is_error, result.structured_content
    return text(result)


def assert_clean(value: object) -> None:
    dumped = value if isinstance(value, str) else json.dumps(value, default=str)
    found = [m for m in P2_MARKS if m in dumped]
    assert not found, f"p2 leaked ({found}): {dumped[:300]}"


async def test_queries_stay_in_the_project(site: dict[str, str]) -> None:
    for who in ("tok-all", "tok-p1"):
        (mine,) = await calls(site, who, [("sql_query", {"project": "p1", "sql": ALL_ROWS})])
        page = ok(mine)
        assert [r[page["columns"].index("campaign")] for r in page["rows"]] == ["c-alpha", "c-alpha"]
        assert_clean(page)
        assert_clean(text(mine))
    other, portfolio = await calls(
        site,
        "tok-p1",
        [
            ("sql_query", {"project": "p2", "sql": ALL_ROWS}),
            ("sql_query", {"project": "portfolio", "sql": ALL_ROWS}),
        ],
    )
    assert "may not read" in refused(other)
    assert "portfolio" in refused(portfolio)
    (everything,) = await calls(site, "tok-all", [("sql_query", {"project": "portfolio", "sql": ALL_ROWS})])
    assert len(ok(everything)["rows"]) == len(FIXTURE.rows)


async def test_a_foreign_entity_is_invisible_and_errors_name_nothing(site: dict[str, str]) -> None:
    sql = f"SELECT * FROM {RELATION} WHERE campaign = $1"  # noqa: S608 - fixed name
    lookup, *escapes = await calls(
        site,
        "tok-all",
        [
            ("sql_query", {"project": "p1", "sql": sql, "params": ["c-bravo"]}),
            *(("sql_query", {"project": "p1", "sql": f"SELECT * FROM {r}"}) for r in ESCAPES),  # noqa: S608
        ],
    )
    assert ok(lookup)["rows"] == []
    for result in escapes:
        assert_clean(refused(result))


async def test_query_id_is_bound_to_token_and_project(site: dict[str, str]) -> None:
    (first,) = await calls(site, "tok-p1", [("sql_query", {"project": "p1", "sql": PAGED, "budget": 1000})])
    qid = ok(first)["query_id"]
    assert qid
    (same,) = await calls(site, "tok-p1", [("sql_page", {"project": "p1", "query_id": qid})])
    assert_clean(ok(same))
    (other_token,) = await calls(site, "tok-p1-other", [("sql_page", {"project": "p1", "query_id": qid})])
    assert "query_id" in refused(other_token)
    (other_project,) = await calls(site, "tok-all", [("sql_page", {"project": "p2", "query_id": qid})])
    assert "query_id" in refused(other_project)


async def test_samples_metadata_and_resources_leak_nothing(site: dict[str, str]) -> None:
    results = await calls(
        site,
        "tok-p1",
        [
            ("catalog_describe", {"table": RELATION, "project": "p1"}),
            ("catalog_list", {}),
            ("projects_list", {}),
            ("mia_overview", {}),
            ("project_resolve", {"text": "Project p2"}),
            ("project_overview", {"project": "p1"}),
            ("sync_status", {"project": "p1"}),
        ],
    )
    sample = ok(results[0])["sample"]
    assert sample["rows"]
    resolved = ok(results[4])
    assert resolved.pop("query") == "Project p2"  # the agent's own words echoed back
    assert {c["project_id"] for c in resolved["candidates"]} <= {"p1"}
    assert_clean(resolved)
    for result in results[:4] + results[5:]:
        assert_clean(ok(result))
        assert_clean(text(result))
    assert ok(results[2])["portfolio_access"] is False
    refusals = await calls(
        site,
        "tok-p1",
        [
            ("catalog_describe", {"table": RELATION, "project": "p2"}),
            ("project_overview", {"project": "p2"}),
            ("sync_status", {"project": "p2"}),
            ("entity_history", {"project": "p2", "entity_id": "c-bravo"}),
        ],
    )
    for result in refusals:
        assert "may not read" in refused(result)
    async with _client(site, "tok-p1") as client:
        for uri in ("mia://catalog", "mia://caveats", "mia://projects/p1"):
            body = "".join(getattr(c, "text", "") for c in (await client.read_resource(uri)).contents)
            assert body
            assert_clean(body)
        with pytest.raises(Exception, match="may not read") as caught:
            await client.read_resource("mia://projects/p2")
        assert_clean(str(caught.value))


# --- write side (P9.11) -------------------------------------------------------------------------------------


def pause(campaign: str) -> dict[str, Any]:
    return {"source": SOURCE, "entity": f"campaign/{campaign}", "action_type": "set_status",
            "params": {"status": "paused"}}  # fmt: skip


async def test_proposals_stay_in_the_project(site: dict[str, str]) -> None:
    why = "Pause it for the isolation test."
    foreign, other_project, list_other, portfolio, get_other = await calls(
        site,
        "prop-p1",
        [
            ("actions_propose", {"project": "p1", "actions": [pause("c-bravo")], "rationale": why}),
            ("actions_propose", {"project": "p2", "actions": [pause("c-alpha")], "rationale": why}),
            ("actions_list", {"project": "p2"}),
            ("actions_list", {"project": "portfolio"}),
            ("actions_get", {"project": "p2", "proposal_id": "prop-unknown"}),
        ],
    )
    message = refused(foreign)
    assert NOT_IN_PROJECT in message
    assert_clean(message)
    for result in (other_project, list_other, get_other):
        assert "may not" in refused(result)
        assert_clean(text(result))
    assert "portfolio" in refused(portfolio)
    (mine,) = await calls(site, "prop-p1", [("actions_list", {"project": "p1"})])
    assert ok(mine)["proposals"] == []
    (everything,) = await calls(site, "prop-all", [("actions_list", {"project": "portfolio"})])
    assert ok(everything)["proposals"] == []  # the refused proposal recorded nothing anywhere
    (everyone,) = await calls(
        site,
        "prop-all",
        [("actions_propose", {"project": "p1", "actions": [pause("c-bravo")], "rationale": why})],
    )
    assert_clean(refused(everyone))  # a token for every project is still bound to the selected one


P1_ONLY = Proposer("tok-p1", ("p1",))
EVERYONE = gads.PROPOSER
OTHER = "p2"
OTHER_CAMPAIGN = "222"  # its ad group 5002 too


@pytest.fixture
def write_site(tmp_path: Path) -> Iterator[gads.Site]:
    """The Google Ads write site with campaign 222 moved to project ``p2`` on the same account connection."""
    with gads.google_ads_site(tmp_path) as built:
        projects = ProjectStore(built.engine)
        projects.create_project("Bravo", project_id=OTHER)
        projects.assign_campaign(gads.CONN, OTHER_CAMPAIGN, OTHER)
        yield built


def gpause(entity: str) -> ActionInput:
    return ActionInput(gads.SOURCE, entity, "set_status", {"status": "paused"})


async def test_a_proposal_on_another_projects_entity_is_refused(write_site: gads.Site) -> None:
    site = write_site
    seen = len(site.api.seen)
    with pytest.raises(ProposalError, match=NOT_IN_PROJECT) as caught:
        await site.proposals.propose(P1_ONLY, gads.PROJECT, [gpause(f"campaign/{OTHER_CAMPAIGN}")], "Pause.")
    assert len(site.api.seen) == seen  # refused before the platform was read
    assert OTHER not in str(caught.value)
    with pytest.raises(ProposalError, match=NOT_IN_PROJECT):
        await site.proposals.propose(EVERYONE, gads.PROJECT, [gpause("ad_group/5002")], "Pause.")
    with pytest.raises(ProposalError, match="nothing recorded"):
        await site.proposals.propose(
            EVERYONE, gads.PROJECT, [gpause("campaign/111"), gpause(f"campaign/{OTHER_CAMPAIGN}")], "Both."
        )
    with pytest.raises(ProposalError, match="may not use"):
        await site.proposals.propose(P1_ONLY, OTHER, [gpause(f"campaign/{OTHER_CAMPAIGN}")], "Pause.")
    assert site.proposals.list_proposals(EVERYONE, None)["proposals"] == []
    assert site.api.mutations == []


async def test_another_projects_proposal_cannot_be_read_listed_or_cancelled(write_site: gads.Site) -> None:
    site = write_site
    theirs = await site.proposals.propose(EVERYONE, OTHER, [gpause(f"campaign/{OTHER_CAMPAIGN}")], "Theirs.")
    pid = theirs["proposal_id"]
    with pytest.raises(ProposalError, match="unknown proposal in this project"):
        site.proposals.get(EVERYONE, gads.PROJECT, pid)
    with pytest.raises(ProposalError, match="unknown proposal in this project"):
        site.proposals.cancel(EVERYONE, gads.PROJECT, pid)
    with pytest.raises(ProposalError, match="may not use"):
        site.proposals.get(P1_ONLY, OTHER, pid)
    assert site.proposals.list_proposals(EVERYONE, gads.PROJECT)["proposals"] == []
    assert site.proposals.list_proposals(P1_ONLY, None)["proposals"] == []
    [listed] = site.proposals.list_proposals(EVERYONE, OTHER)["proposals"]
    assert listed["proposal_id"] == pid
    assert {a["status"] for a in listed["actions"]} == {"pending_approval"}


async def test_a_campaign_reassigned_after_the_approval_is_not_written(write_site: gads.Site) -> None:
    site = write_site
    planned = await site.propose(gpause("campaign/111"))
    approval = site.approvals.approve(planned["action_id"], session_id="sess", reauthenticated=True)
    ProjectStore(site.engine).assign_campaign(gads.CONN, "111", OTHER)  # moved to p2 meanwhile
    outcome = await site.approvals.execute(approval)
    assert outcome.status == "failed"
    assert "no longer assigned to this project" in (outcome.detail or "")
    assert site.api.mutations == []
    record = ProposalStore(site.engine).action(planned["action_id"])
    assert record is not None
    assert record.status == "failed"
