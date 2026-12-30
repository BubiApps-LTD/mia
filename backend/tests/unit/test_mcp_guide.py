# SPDX-License-Identifier: AGPL-3.0-only

"""P16.16: the agent guide resources and the setup prompts are generated from the code.

- ``resources/list`` has ``mia://guide/setup`` and ``mia://guide/tools``, ``resources/templates/list`` has
  ``mia://guide/source/{source_id}``; each body is Markdown that starts with its provenance line (U-03);
- ``mia://guide/tools`` names exactly the live tools, each with its scope (``TOOL_SCOPES``) and project
  rule; a tool registered after start appears without a docs edit;
- ``mia://guide/source/revenuecat`` lists exactly the ``connector.yaml`` credential field names, never a
  value, and the D-13 write split; an unknown source is refused;
- ``mia://guide/setup`` names the current wizard step and which tool or MIA page does it;
- ``prompts/list`` has ``connect_source`` and ``first_question``; both pass ``instructions:lint``.
"""

import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp.server.auth.middleware.auth_context import auth_context_var
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from mcp.server.mcpserver.exceptions import ResourceError

from mia.app import create_app
from mia.connectors.registry import connector_by_id
from mia.mcp.guide import (
    SETUP_GUIDE_URI,
    SETUP_PROMPTS,
    SOURCE_GUIDE_URI,
    TOOLS_GUIDE_URI,
    load_setup_prompt,
)
from mia.mcp.reader import Caller
from mia.mcp.tools import TOOL_SCOPES
from tests.unit.test_mcp_instructions import REPO, _lint

ALL = Caller("tok-all", ("read",), None)
NO_READ = Caller("tok-sync", ("sync",), None)
RESTRICTED = Caller("tok-one", ("read",), ("prj-x",))


@pytest.fixture
def app_client(tmp_path: Path) -> Iterator[TestClient]:
    with TestClient(create_app(master_key_path=tmp_path / "secrets" / "mia_master_key")) as client:
        yield client


def _server(client: TestClient) -> Any:
    return client.app.state.mcp_server  # type: ignore[attr-defined]


async def _read(client: TestClient, caller: Caller, uri: str) -> str:
    marker = auth_context_var.set(AuthenticatedUser(caller.access_token()))
    try:
        contents = list(await _server(client).read_resource(uri))
    finally:
        auth_context_var.reset(marker)
    assert len(contents) == 1
    assert contents[0].mime_type == "text/markdown"
    return str(contents[0].content)


def _section(text: str, heading: str) -> list[str]:
    """The lines of one ``## heading`` section."""
    lines = text.split("\n")
    start = lines.index(f"## {heading}") + 1
    end = next((i for i in range(start, len(lines)) if lines[i].startswith("## ")), len(lines))
    return lines[start:end]


def _named(lines: list[str]) -> list[str]:
    return [m.group(1) for ln in lines if (m := re.match(r"- `([^`]+)`", ln))]


async def test_guide_resources_and_setup_prompts_follow_the_code(app_client: TestClient) -> None:
    server = _server(app_client)

    # listed: two resources and one template, Markdown, provenance first
    resources = {str(r.uri): r for r in await server.list_resources()}
    templates = {t.uri_template: t for t in await server.list_resource_templates()}
    assert {SETUP_GUIDE_URI, TOOLS_GUIDE_URI} <= set(resources)
    assert SOURCE_GUIDE_URI in templates
    for item in (resources[SETUP_GUIDE_URI], resources[TOOLS_GUIDE_URI], templates[SOURCE_GUIDE_URI]):
        assert item.mime_type == "text/markdown"
        assert item.description
    for uri in (SETUP_GUIDE_URI, TOOLS_GUIDE_URI, "mia://guide/source/revenuecat"):
        text = await _read(app_client, ALL, uri)
        assert text.startswith("provenance: "), uri
        assert not [ln for ln in text.split("\n")[1:] if ln.startswith("provenance:")], uri

    # the tools guide names exactly the live tools, each with its scope and project rule
    live = sorted(t.name for t in await server.list_tools())
    tools = await _read(app_client, ALL, TOOLS_GUIDE_URI)
    lines = [ln for ln in _section(tools, "Tools") if ln.startswith("- `")]
    assert _named(lines) == live
    for ln in lines:
        name = _named([ln])[0]
        assert f"scope `{TOOL_SCOPES[name]}`" in ln, ln
    by_name = dict(zip(_named(lines), lines, strict=True))
    assert "takes `project`" in by_name["sql_query"]
    assert "no `project`" in by_name["setup_status"]
    assert "scope `secrets`" in by_name["connection_credential_link"]

    # a tool registered later appears without a docs edit
    async def zz_probe_tool(project: str) -> str:
        return project

    server.add_tool(
        zz_probe_tool, name="zz_probe_tool", description="A probe tool for the guide test. Second sentence."
    )

    again = await _read(app_client, ALL, TOOLS_GUIDE_URI)
    probe = [ln for ln in _section(again, "Tools") if ln.startswith("- `zz_probe_tool`")]
    assert len(probe) == 1
    assert "A probe tool for the guide test." in probe[0]
    assert "Second sentence" not in probe[0]
    assert "takes `project`" in probe[0]

    # one source page: exactly the connector.yaml credential field names, no value; the write split
    spec = connector_by_id("revenuecat").spec  # type: ignore[attr-defined]
    fields = list(spec.auth.credential_schema["properties"])
    page = await _read(app_client, ALL, "mia://guide/source/revenuecat")
    assert _named(_section(page, "Credential fields")) == fields
    assert "secret_key" in fields
    for prop in spec.auth.credential_schema["properties"].values():
        for key in ("pattern", "secret_pattern"):
            if key in prop:
                assert prop[key] not in page
    assert "connection_credential_link" in page
    assert "Never paste" in page
    writes = " ".join(_section(page, "Writes"))
    assert "Read only" in writes
    assert _named(_section(page, "Streams")) == [s.name for s in spec.streams]
    meta = await _read(app_client, ALL, "mia://guide/source/meta_ads")
    assert "Enable writes" in " ".join(_section(meta, "Writes"))
    with pytest.raises(ResourceError, match="unknown source"):
        await _read(app_client, ALL, "mia://guide/source/nope")

    # the setup guide names the current step and who does it; a restricted token gets the generic map
    setup = await _read(app_client, ALL, SETUP_GUIDE_URI)
    assert "Current step: `admin_password`" in setup
    assert "setup_status" in setup
    assert "setup_step" in setup
    generic = await _read(app_client, RESTRICTED, SETUP_GUIDE_URI)
    assert "Current step" not in generic
    assert "token for all projects" in generic
    with pytest.raises(ResourceError, match="no read scope"):
        await _read(app_client, NO_READ, TOOLS_GUIDE_URI)

    # the setup prompts: listed, rendered, lint clean
    prompts = {p.name: p for p in await server.list_prompts()}
    assert {"connect_source", "first_question"} <= set(prompts)
    assert [a.name for a in prompts["connect_source"].arguments or []] == ["source", "project"]
    rendered = await server.get_prompt("connect_source", {"source": "revenuecat"})
    text = rendered.messages[0].content.text
    assert "mia://guide/source/revenuecat" in text
    assert load_setup_prompt("connect_source") in text
    lint = _lint()
    for name in SETUP_PROMPTS:
        rel = f"backend/mia/mcp/prompts/{name}.md"
        assert rel in lint.targets(str(REPO))
        assert lint.check(str(REPO), [rel]) == []


SETUP_TOKEN = Caller("setup", ("configure", "secrets"), None, bootstrap=True)
"""The bootstrap principal of ``mia setup-token`` (P16.14): no ``read`` scope."""


async def test_the_setup_token_reads_every_guide_the_instructions_send_it_to(app_client: TestClient) -> None:
    """P16.27: the instructions tell a ``mia setup-token`` caller to read the guides first, so it can."""
    instructions = (REPO / "backend" / "mia" / "mcp" / "instructions.md").read_text(encoding="utf-8")
    named = sorted(set(re.findall(r"`(mia://guide/[a-z]+)`", instructions)))
    assert named == sorted({SETUP_GUIDE_URI, TOOLS_GUIDE_URI})
    for uri in [*named, "mia://guide/source/revenuecat"]:
        text = await _read(app_client, SETUP_TOKEN, uri)
        assert text.startswith("provenance: "), uri
    # the setup guide shows the setup token the live wizard step, not the restricted-token map
    setup = await _read(app_client, SETUP_TOKEN, SETUP_GUIDE_URI)
    assert "Current step: `admin_password`" in setup
    # every other token still needs read; the setup token still reaches no data tool
    with pytest.raises(ResourceError, match="no read scope"):
        await _read(app_client, NO_READ, SETUP_GUIDE_URI)
    with pytest.raises(ResourceError, match="no read scope"):
        await _read(app_client, NO_READ, "mia://guide/source/revenuecat")


async def test_setup_prompt_is_method_only(app_client: TestClient) -> None:
    """P21.05 (AS-6): clients with prompts get ``/mia:setup``. ``prompts/list`` holds ``setup`` in sorted
    order; the prompt names only registered tools, passes ``instructions:lint`` (no formula, threshold, rule
    table or ad-control decision), tells the agent never to ask for a secret in chat, and the
    ``mia://guide/setup`` body names the prompt."""
    from mia.mcp.tools import TOOLS

    server = _server(app_client)
    names = [p.name for p in await server.list_prompts()]
    assert "setup" in names
    assert names == sorted(names)
    assert "setup" in SETUP_PROMPTS
    text = load_setup_prompt("setup")
    rendered = await server.get_prompt("setup", {})
    assert rendered.messages[0].content.text == text
    named = {c for c in re.findall(r"`([^`(]+)(?:\([^`]*\))?`", text) if re.fullmatch(r"[a-z][a-z0-9_]*", c)}
    named -= {
        "setup",
        "connect_source",
        "first_question",
        "demo",
        "connect",
        "mode",
        "first_project",
        "agent_access",
        "complete",
    }
    assert named, text
    assert named <= set(TOOLS), named - set(TOOLS)
    for tool in (
        "setup_status",
        "setup_step",
        "projects_list",
        "sql_query",
        "app_add",
        "github_repos_list",
        "project_repo_add",
        "sync_request",
        "sync_status",
    ):
        assert f"`{tool}" in text, tool
    lint = _lint()
    rel = "backend/mia/mcp/prompts/setup.md"
    assert rel in lint.targets(str(REPO))
    assert lint.check(str(REPO), [rel]) == []
    assert re.search(
        r"[Nn]ever ask (?:the human |the user )?for a (?:secret|key)[^.]*in (?:the )?chat", text
    ), text
    steps = re.sub(r"(?m)^\d+\. ", "", text)  # the step numbers of the method list
    assert not re.search(r"\d", steps), "method only: no numbers, durations or thresholds"
    guide = await _read(app_client, ALL, SETUP_GUIDE_URI)
    assert "`setup` prompt" in guide
    generic = await _read(app_client, RESTRICTED, SETUP_GUIDE_URI)
    assert "`setup` prompt" in generic


async def test_setup_guide_marks_app_and_source_as_agent_steps(app_client: TestClient) -> None:
    """P24.84: the guide's 'Finish setting up' names app_add and connection_create, with the page as the
    human alternative; the encryption key step says a supplied key file needs only a copy kept."""
    app_client.app.state.panel_auth.set_initial_password("correct horse battery staple")  # type: ignore[attr-defined]
    configure = Caller("tok-configure", ("read", "configure"), None)
    marker = auth_context_var.set(AuthenticatedUser(configure.access_token()))
    try:
        await _server(app_client).call_tool("setup_step", {"step": "mode", "mode": "connect"})
        await _server(app_client).call_tool("setup_step", {"step": "first_project", "name": "Kitchen Atlas"})
    finally:
        auth_context_var.reset(marker)
    setup = await _read(app_client, ALL, SETUP_GUIDE_URI)
    [project_id] = re.findall(r"/projects/([^/`]+)/apps", setup)
    finish = _section(setup, "Finish setting up")
    assert (
        f"- [ ] `app`: Add app. Done by tool `app_add` (or the human on MIA's page "
        f"`/projects/{project_id}/apps`)." in finish
    )
    assert (
        f"- [ ] `source`: Connect a source. Done by tool `connection_create` (or the human on MIA's page "
        f"`/projects/{project_id}/sources`)." in finish
    )
    assert any(
        ln.startswith("- [x] `project`: Create project. Done by tool `project_create`") for ln in finish
    )
    assert "only a copy to keep" in "\n".join(_section(setup, "Wizard steps"))


async def test_tools_guide_says_token_create_never_widens_and_propose_comes_from_the_agents_page(
    app_client: TestClient,
) -> None:
    """P25.38: ``mcp_token_create`` refuses any scope the calling token lacks (S-03), so the tools guide must
    not send an agent there for wider access; wider access, ``propose`` included, comes from the human on
    the Agents page of MIA's panel."""
    guide = await _read(app_client, ALL, TOOLS_GUIDE_URI)
    intro = " ".join(guide.split("## Tools")[0].split())
    assert "from an agent that holds `admin`" not in intro
    assert "`mcp_token_create` mints only scopes the calling token already holds" in intro
    assert "`propose` comes only from the Agents page" in intro
