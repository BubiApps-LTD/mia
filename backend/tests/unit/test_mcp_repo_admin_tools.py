# SPDX-License-Identifier: AGPL-3.0-only

"""P17.14: a project's repositories over MCP match the panel's Repos tab.

``github_repos_list`` (scope ``read``, open world) runs the code of ``GET
/api/github/connections/{id}/repos``; ``project_repo_add``, ``project_repo_update`` and
``project_repo_remove`` (scope ``configure``) run the code of the panel's repo routes
(``mia.manage.repos``). ``repo_list`` names each binding's connection. A bound repository is readable by
``repo_tree`` while the read deny list still holds (S-04); another project's bindings are invisible to a
restricted token (U-09). GitHub is the fake transport; the clone is made from a
local bare repository by the real ``RepoSync``.
"""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator  # type: ignore[import-untyped]
from mcp.server.auth.middleware.auth_context import auth_context_var
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from mcp.server.mcpserver.exceptions import ToolError
from sqlalchemy import Engine

from mia.app import create_app
from mia.connectors.base.http import Request, Response
from mia.connectors.github import GitHubApi
from mia.connectors.github.fake import FakeGitHubApi, FakeToken, repo
from mia.mcp.reader import Caller
from mia.mcp.tools import TOOL_SCOPES
from mia.panel_api.security import CSRF_HEADER, SESSION_COOKIE, csrf_token
from mia.repos import GitRunner
from mia.repos.sync import RepoSync
from mia.state.projects import ProjectStore
from tests._admin_setup import setup_code
from tests.unit.test_repo_sync import T0, git, make_remote

PASSWORD = "correct horse battery staple"  # noqa: S105 - a test password
TOKEN = "github_pat_11ACME0000000000000000_acmeacmeacmeacmeacmeacme"  # noqa: S105 - synthetic
TOKEN_B = "github_pat_11BRAVO000000000000000_bravobravobravobravobravo"  # noqa: S105 - synthetic
PROJECT_A = "prj-a"
PROJECT_B = "prj-b"
NOTES = "acme/notes-ios"
MONO = "acme/mono"
CONFIGURE_ALL = Caller("tok-all", ("read", "configure"), None)
CONFIGURE_A = Caller("tok-a", ("read", "configure"), (PROJECT_A,))
READ_A = Caller("tok-read", ("read",), (PROJECT_A,))
TOOLS = ("github_repos_list", "project_repo_add", "project_repo_update", "project_repo_remove")


@pytest.fixture
def github() -> FakeGitHubApi:
    repos = [repo(NOTES), repo(MONO, default_branch="develop"), repo("acme/site", private=False)]
    return FakeGitHubApi(
        tokens={TOKEN: FakeToken("octo-owner", repos), TOKEN_B: FakeToken("bravo-owner", repos)}
    )


@pytest.fixture
def site(tmp_path: Path, data_dir: Path, github: FakeGitHubApi) -> Iterator[TestClient]:
    app = create_app(master_key_path=tmp_path / "secrets" / "mia_master_key")
    app.state.github_api = GitHubApi(transport=github)
    with TestClient(app) as client:
        assert (
            client.post(
                "/api/auth/setup", json={"password": PASSWORD, "code": setup_code(client)}
            ).status_code
            == 201
        )
        engine: Engine = app.state.state_engine
        store = ProjectStore(engine)
        store.create_project("Alpha", project_id=PROJECT_A)
        store.create_project("Bravo", project_id=PROJECT_B)
        yield client


def _send(client: TestClient, method: str, path: str, body: object = None) -> Any:
    token = client.cookies.get(SESSION_COOKIE)
    assert token is not None
    return client.request(method, path, json=body, headers={CSRF_HEADER: csrf_token(token)})


async def _call(client: TestClient, caller: Caller, tool: str, args: dict[str, Any]) -> Any:
    marker = auth_context_var.set(AuthenticatedUser(caller.access_token()))
    try:
        return await client.app.state.mcp_server.call_tool(tool, args)  # type: ignore[attr-defined]
    finally:
        auth_context_var.reset(marker)


async def _data(client: TestClient, caller: Caller, tool: str, args: dict[str, Any]) -> dict[str, Any]:
    result = await _call(client, caller, tool, args)
    assert not result.is_error, result.content
    server = client.app.state.mcp_server  # type: ignore[attr-defined]
    listed = next(t for t in await server.list_tools() if t.name == tool)
    data = dict(result.structured_content)
    Draft202012Validator(listed.model_dump(mode="json", by_alias=True)["outputSchema"]).validate(data)
    assert list(data)[:2] == ["provenance", "untrusted"]  # U-03 first, S-08 marked
    return data


async def _refused(client: TestClient, caller: Caller, tool: str, args: dict[str, Any]) -> str:
    with pytest.raises(ToolError) as refused:
        await _call(client, caller, tool, args)
    return str(refused.value)


def _clone(client: TestClient, tmp_path: Path, name: str, files: dict[str, str]) -> None:
    """Make MIA's local clone of ``name`` from a local bare repository holding ``files``."""
    remote = make_remote(tmp_path, name.replace("/", "-"))
    for path, text in files.items():
        (remote.work / path).parent.mkdir(parents=True, exist_ok=True)
        (remote.work / path).write_text(text, encoding="utf-8")
    git("add", "-A", cwd=remote.work)
    git("commit", "-q", "-m", "code", cwd=remote.work)
    git("push", "-q", "origin", "main", cwd=remote.work)
    data: Path = client.app.state.data_dir  # type: ignore[attr-defined]
    engine: Engine = client.app.state.state_engine  # type: ignore[attr-defined]
    RepoSync(
        lambda: engine,
        data / "repos",
        lambda _connection: {"token": TOKEN},
        runner=GitRunner(tmp_path / "git-home", protocols=("file",)),
        remote=lambda _repo: remote.url,
        clock=lambda: T0,
    ).sync(name)


async def test_project_repos_over_mcp_match_the_panel(
    site: TestClient, tmp_path: Path, github: FakeGitHubApi
) -> None:
    for tool in TOOLS:
        assert TOOL_SCOPES[tool] == ("read" if tool == "github_repos_list" else "configure")
    connected = _send(site, "POST", "/api/github/connections", {"token": TOKEN})
    assert connected.status_code == 201, connected.text
    conn = connected.json()["connection_id"]
    # a repository of project B, bound in the panel through B's own GitHub connection (a connection only
    # another project binds through is not usable by a project-A token, see the next test)
    connected_b = _send(site, "POST", "/api/github/connections", {"token": TOKEN_B})
    assert connected_b.status_code == 201, connected_b.text
    bound_b = _send(
        site,
        "POST",
        f"/api/projects/{PROJECT_B}/repos",
        {"connection_id": connected_b.json()["connection_id"], "repo": MONO, "role": "shared"},
    )
    assert bound_b.status_code == 201, bound_b.text

    # github_repos_list: an all-projects token sees what the panel sees
    panel = _send(site, "GET", f"/api/github/connections/{conn}/repos").json()
    listed = await _data(site, CONFIGURE_ALL, "github_repos_list", {"project": PROJECT_A, "connection": conn})
    assert listed["repos"] == panel
    assert [r["full_name"] for r in listed["repos"]] == ["acme/mono", "acme/notes-ios", "acme/site"]
    assert listed["next_skip"] is None
    assert "repos[].full_name" in listed["untrusted"]["fields"]
    # a project-A token does not see that project B binds acme/mono (U-09)
    own = await _data(site, READ_A, "github_repos_list", {"project": PROJECT_A, "connection": conn})
    assert [r["projects"] for r in own["repos"]] == [[], [], []]
    assert "Bravo" not in str(own)
    assert "unknown project" in await _refused(
        site, READ_A, "github_repos_list", {"project": PROJECT_B, "connection": conn}
    )
    assert "not found" in await _refused(
        site, READ_A, "github_repos_list", {"project": PROJECT_A, "connection": "github-nope"}
    )

    # project_repo_add: GitHub's canonical name and default branch, like the panel
    added = await _data(
        site,
        CONFIGURE_A,
        "project_repo_add",
        {"project": PROJECT_A, "connection": conn, "repo": "ACME/Notes-iOS", "role": "app", "paths": ["lib"]},
    )
    assert added["changed"] is True
    assert added["repos"] == _send(site, "GET", f"/api/projects/{PROJECT_A}/repos").json()
    assert [(r["repo"], r["default_branch"], r["paths"]) for r in added["repos"]] == [
        (NOTES, "main", ["lib"])
    ]
    assert "already bound" in await _refused(
        site,
        CONFIGURE_A,
        "project_repo_add",
        {"project": PROJECT_A, "connection": conn, "repo": NOTES, "role": "app"},
    )
    assert "does not show" in await _refused(
        site,
        CONFIGURE_A,
        "project_repo_add",
        {"project": PROJECT_A, "connection": conn, "repo": "acme/hidden", "role": "app"},
    )
    assert "no configure scope" in await _refused(
        site,
        READ_A,
        "project_repo_add",
        {"project": PROJECT_A, "connection": conn, "repo": MONO, "role": "app"},
    )
    assert "unknown project" in await _refused(
        site,
        CONFIGURE_A,
        "project_repo_add",
        {"project": PROJECT_B, "connection": conn, "repo": NOTES, "role": "app"},
    )

    # repo_list names the role, the paths and the connection
    rows = (await _data(site, READ_A, "repo_list", {"project": PROJECT_A}))["repos"]
    assert [(r["repo"], r["role"], r["paths"], r["connection_id"]) for r in rows] == [
        (NOTES, "app", ["lib"], conn)
    ]

    # the added repository is readable by repo_tree; a denied file stays unreadable (S-04)
    _clone(site, tmp_path, NOTES, {"lib/main.dart": "void main() {}\n", "lib/.env": "SECRET=x\n"})
    tree = await _data(site, READ_A, "repo_tree", {"project": PROJECT_A, "repo": NOTES})
    assert [e["path"] for e in tree["entries"]] == ["lib", "lib/main.dart"]
    assert tree["denied"] == 1
    assert "read deny list" in await _refused(
        site, READ_A, "repo_read", {"project": PROJECT_A, "repo": NOTES, "path": "lib/.env"}
    )

    # project_repo_update: role and paths; the same call again changes nothing
    args = {"project": PROJECT_A, "repo": NOTES, "role": "shared", "paths": []}
    updated = await _data(site, CONFIGURE_A, "project_repo_update", args)
    assert (updated["changed"], updated["repos"][0]["role"], updated["repos"][0]["paths"]) == (
        True,
        "shared",
        [],
    )
    assert updated["repos"] == _send(site, "GET", f"/api/projects/{PROJECT_A}/repos").json()
    assert (await _data(site, CONFIGURE_A, "project_repo_update", args))["changed"] is False
    assert "not bound" in await _refused(
        site, CONFIGURE_A, "project_repo_update", {"project": PROJECT_A, "repo": MONO, "role": "app"}
    )

    # the project-B binding is invisible: neither listed nor changeable through project A
    assert "may not read" in await _refused(site, CONFIGURE_A, "repo_list", {"project": PROJECT_B})
    assert "unknown project" in await _refused(
        site, CONFIGURE_A, "project_repo_remove", {"project": PROJECT_B, "repo": MONO}
    )
    assert [r["repo"] for r in _send(site, "GET", f"/api/projects/{PROJECT_B}/repos").json()] == [MONO]

    # project_repo_remove unbinds like the panel; the clone is no longer readable for the project
    removed = await _data(site, CONFIGURE_A, "project_repo_remove", {"project": PROJECT_A, "repo": NOTES})
    assert (removed["changed"], removed["repos"]) == (True, [])
    assert _send(site, "GET", f"/api/projects/{PROJECT_A}/repos").json() == []
    assert "not bound" in await _refused(site, READ_A, "repo_tree", {"project": PROJECT_A, "repo": NOTES})
    # GitHub was asked only through the fake transport, never for project B's names
    assert set(github.calls) <= {
        "GET /user",
        "GET /user/repos",
        f"GET /repos/{NOTES}",
        "GET /repos/ACME/Notes-iOS",
        "GET /repos/acme/mono",
        "GET /repos/acme/hidden",
    }


async def test_a_restricted_token_cannot_use_another_projects_github_connection(site: TestClient) -> None:
    """P17 review r1: a GitHub connection only project B binds through is not project A's to use (U-09).

    Filtering B's names out of the result is not enough: the connection's reach (the private repository
    names its token can read) and its repositories would still serve project A."""
    connected = _send(site, "POST", "/api/github/connections", {"token": TOKEN})
    assert connected.status_code == 201, connected.text
    conn = connected.json()["connection_id"]
    # a fresh connection no project binds through is usable, so a restricted token can start
    fresh = await _data(site, READ_A, "github_repos_list", {"project": PROJECT_A, "connection": conn})
    assert [r["full_name"] for r in fresh["repos"]] == ["acme/mono", "acme/notes-ios", "acme/site"]
    bound_b = _send(
        site, "POST", f"/api/projects/{PROJECT_B}/repos", {"connection_id": conn, "repo": MONO, "role": "app"}
    )
    assert bound_b.status_code == 201, bound_b.text
    assert "not found" in await _refused(
        site, READ_A, "github_repos_list", {"project": PROJECT_A, "connection": conn}
    )
    assert "not found" in await _refused(
        site,
        CONFIGURE_A,
        "project_repo_add",
        {"project": PROJECT_A, "connection": conn, "repo": MONO, "role": "app"},
    )
    assert _send(site, "GET", f"/api/projects/{PROJECT_A}/repos").json() == []
    # an all-projects token is the panel's view: the shared account connection serves every project
    listed = await _data(site, CONFIGURE_ALL, "github_repos_list", {"project": PROJECT_A, "connection": conn})
    assert [r["full_name"] for r in listed["repos"]] == ["acme/mono", "acme/notes-ios", "acme/site"]


async def test_a_connection_bound_to_another_project_during_the_github_call_is_refused(
    site: TestClient, github: FakeGitHubApi
) -> None:
    """P17 review r2: the scope check of ``project_repo_add`` holds until the binding is saved.

    The panel binds the connection to project B while the restricted token's call waits for GitHub; the
    binding the call then saves for project A would put B's connection under A (U-09)."""
    connected = _send(site, "POST", "/api/github/connections", {"token": TOKEN})
    assert connected.status_code == 201, connected.text
    conn = connected.json()["connection_id"]
    engine: Engine = site.app.state.state_engine  # type: ignore[attr-defined]

    async def racing(request: Request) -> Response:
        if request.url.split("?")[0].endswith(f"/repos/{MONO}"):  # the call's GitHub lookup
            ProjectStore(engine).bind_repo(PROJECT_B, conn, NOTES, default_branch="main", role="app")
        return await github(request)

    site.app.state.github_api = GitHubApi(transport=racing)  # type: ignore[attr-defined]
    assert "not found" in await _refused(
        site,
        CONFIGURE_A,
        "project_repo_add",
        {"project": PROJECT_A, "connection": conn, "repo": MONO, "role": "app"},
    )
    assert _send(site, "GET", f"/api/projects/{PROJECT_A}/repos").json() == []
    assert [r["repo"] for r in _send(site, "GET", f"/api/projects/{PROJECT_B}/repos").json()] == [NOTES]


ADMIN_ALL = Caller("tok-admin", ("read", "admin"), None)
ADMIN_A = Caller("tok-admin-a", ("read", "admin"), (PROJECT_A,))
READ_ALL = Caller("tok-read-all", ("read",), None)


async def test_read_deny_is_tighten_only_over_mcp(site: TestClient, tmp_path: Path) -> None:
    """P17.15: the agent reads the deny list and adds patterns; a removal goes to the human (S-04)."""
    assert (TOOL_SCOPES["repo_read_deny_get"], TOOL_SCOPES["repo_read_deny_set"]) == ("read", "admin")
    connected = _send(site, "POST", "/api/github/connections", {"token": TOKEN})
    assert connected.status_code == 201, connected.text
    bound = _send(
        site,
        "POST",
        f"/api/projects/{PROJECT_A}/repos",
        {"connection_id": connected.json()["connection_id"], "repo": NOTES, "role": "app"},
    )
    assert bound.status_code == 201, bound.text
    _clone(site, tmp_path, NOTES, {"lib/main.dart": "void main() {}\n", "lib/vault.yaml": "pin: 1\n"})
    read_args = {"project": PROJECT_A, "repo": NOTES, "path": "lib/vault.yaml"}
    assert (await _data(site, READ_A, "repo_read", read_args))["lines"] == ["pin: 1"]

    # repo_read_deny_get equals the panel's Settings > Repos
    got = await _data(site, READ_ALL, "repo_read_deny_get", {})
    panel = _send(site, "GET", "/api/github/read-deny").json()
    assert (got["built_in"], got["extra"]) == (panel["built_in"], panel["extra"]) == (panel["built_in"], [])
    assert ".env" in got["built_in"]
    assert "extra" in got["untrusted"]["fields"]

    # adding a pattern applies at once: repo_read refuses the file
    added = await _data(site, ADMIN_ALL, "repo_read_deny_set", {"add": ["Vault.yaml", " docs/private/ "]})
    assert (added["changed"], added["added"], added["extra"]) == (
        True,
        ["Vault.yaml", "docs/private"],
        ["Vault.yaml", "docs/private"],
    )
    assert (added["not_removed"], added["url"]) == ([], None)
    assert _send(site, "GET", "/api/github/read-deny").json()["extra"] == ["Vault.yaml", "docs/private"]
    assert "read deny list" in await _refused(site, READ_A, "repo_read", read_args)
    # the same add again changes nothing
    again = await _data(site, ADMIN_ALL, "repo_read_deny_set", {"add": ["Vault.yaml"]})
    assert (again["changed"], again["added"]) == (False, [])

    # a removal widens the agent's own access: nothing changes, the human gets the panel page
    asked = await _data(
        site, ADMIN_ALL, "repo_read_deny_set", {"add": ["*.sqlite"], "remove": ["Vault.yaml", "nope"]}
    )
    assert (asked["changed"], asked["added"], asked["not_removed"]) == (
        True,
        ["*.sqlite"],
        ["Vault.yaml", "nope"],
    )
    assert asked["url"] == "http://127.0.0.1:8790/settings/repos"
    assert asked["panel_page"] == "/settings/repos"
    assert asked["extra"] == ["*.sqlite", "Vault.yaml", "docs/private"]
    only_remove = await _data(site, ADMIN_ALL, "repo_read_deny_set", {"remove": ["docs/private"]})
    assert (only_remove["changed"], only_remove["url"]) == (False, "http://127.0.0.1:8790/settings/repos")
    assert _send(site, "GET", "/api/github/read-deny").json()["extra"] == [
        "*.sqlite",
        "Vault.yaml",
        "docs/private",
    ]
    assert "read deny list" in await _refused(site, READ_A, "repo_read", read_args)

    # a malformed pattern is refused with the panel's text; nothing changes
    assert "no '..'" in await _refused(site, ADMIN_ALL, "repo_read_deny_set", {"add": ["../x"]})
    # a restricted token is refused for both tools; a read-only token cannot add
    assert "all-projects token" in await _refused(site, ADMIN_A, "repo_read_deny_set", {"add": ["*.db"]})
    assert "all-projects token" in await _refused(site, READ_A, "repo_read_deny_get", {})
    assert "no admin scope" in await _refused(site, READ_ALL, "repo_read_deny_set", {"add": ["*.db"]})
    assert _send(site, "GET", "/api/github/read-deny").json()["extra"] == [
        "*.sqlite",
        "Vault.yaml",
        "docs/private",
    ]
