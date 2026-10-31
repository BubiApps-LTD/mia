# SPDX-License-Identifier: AGPL-3.0-only

"""scn_project_isolation (J-12), query side (P3.11; the write side joins in P9).

Two projects share one account-level ad connection; each campaign is bound to one project. Over a real
socket, with panel-issued bearer tokens, the MCP server must keep every answer inside the selected project:

- ``sql_query`` returns only the project's rows; another project and the portfolio are refused to a
  project-restricted token; escape attempts (catalog-qualified names, system views, table functions, raw
  views outside the catalog) are rejected;
- a ``query_id`` opens only with the same token and project;
- samples (``catalog_describe``), metadata (``projects_list``, ``mia_overview``, ``project_resolve``,
  ``project_overview``, ``sync_status``), resources (``mia://catalog``, ``mia://caveats``,
  ``mia://projects/{id}``) and error messages name nothing of the other project.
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

from mia.app import create_app
from mia.mcp.scope import RELATION, build_site
from mia.mcp.server import MCP_PATH
from tests.gates.test_isolation import ESCAPES, FIXTURE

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
