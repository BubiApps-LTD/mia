# SPDX-License-Identifier: AGPL-3.0-only

"""P8.01: the GitHub connection (fine-grained PAT) and the project ↔ repo binding.

An account-level PAT is tested before it is saved, its expiry is shown and the token never comes back
(U-08); several organizations take several connections; a project binds repositories with a role and
monorepo ``paths`` that can never leave the repository (S-04); the binding reaches ``core.project_repos``
and ``core.project_bindings`` and stays inside its project (U-09). GitHub is a fake transport.
"""

import json
import threading
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import duckdb
import pytest
from fastapi.testclient import TestClient

from mia.app import create_app
from mia.connectors.base.errors import AuthError
from mia.connectors.github import GitHubApi
from mia.connectors.github.api import parse_expiry
from mia.connectors.github.fake import FakeGitHubApi, FakeToken, repo
from mia.panel_api.security import CSRF_HEADER, SESSION_COOKIE, csrf_token
from mia.state.projects import ProjectModelError, ProjectStore, normalize_repo_paths
from mia.warehouse.projects import publish_projects
from tests._admin_setup import setup_code

PASSWORD = "correct horse battery staple"  # noqa: S105 - a test password
ACME = "github_pat_11ACME0000000000000000_acmeacmeacmeacmeacmeacme"  # synthetic
UMBRELLA = "github_pat_11UMBR0000000000000000_umbrellaumbrellaumbrella"  # synthetic
RENEWED = "github_pat_11ACME0000000000000000_renewedrenewedrenewedrenew"  # synthetic
REVOKED = "github_pat_11GONE0000000000000000_gonegonegonegonegonegonego"  # synthetic, unknown to GitHub


@pytest.fixture
def github() -> FakeGitHubApi:
    acme_repos = [
        repo("acme/notes-ios"),
        repo("acme/notes-backend", default_branch="develop"),
        repo("acme/mono"),
        *(repo(f"acme/lib-{n:03d}", private=False) for n in range(150)),
    ]
    return FakeGitHubApi(
        tokens={
            ACME: FakeToken("octo-owner", acme_repos, expires="2027-01-31 00:00:00 UTC"),
            RENEWED: FakeToken("octo-owner", acme_repos, expires="2027-04-30 12:00:00 +0200"),
            UMBRELLA: FakeToken("octo-owner", [repo("Umbrella/shared-kit")]),
        }
    )


@pytest.fixture
def client(github: FakeGitHubApi) -> Iterator[TestClient]:
    app = create_app()
    app.state.github_api = GitHubApi(transport=github)
    with TestClient(app) as c:
        assert (
            c.post("/api/auth/setup", json={"password": PASSWORD, "code": setup_code(c)}).status_code == 201
        )
        yield c


@pytest.fixture
def store(client: TestClient) -> ProjectStore:
    return ProjectStore(client.app.state.state_engine)  # type: ignore[attr-defined]


def _headers(client: TestClient) -> dict[str, str]:
    token = client.cookies.get(SESSION_COOKIE)
    assert token is not None
    return {CSRF_HEADER: csrf_token(token)}


def _send(client: TestClient, method: str, path: str, body: object = None) -> Any:
    return client.request(method, path, json=body, headers=_headers(client))


def _connect(client: TestClient, token: str, name: str | None = None) -> dict[str, Any]:
    body: dict[str, str] = {"token": token}
    if name is not None:
        body["display_name"] = name
    answer = _send(client, "POST", "/api/github/connections", body)
    assert answer.status_code == 201, answer.text
    return dict(answer.json())


def _project(client: TestClient, name: str) -> str:
    answer = _send(client, "POST", "/api/projects", {"name": name})
    assert answer.status_code == 201
    return str(answer.json()["project"]["project_id"])


# --- the connection --------------------------------------------------------------------------------------


def test_routes_need_a_session_and_csrf(data_dir: object) -> None:
    with TestClient(create_app()) as c:
        assert c.get("/api/github/connections").status_code == 401
        assert c.post("/api/github/connections", json={"token": ACME}).status_code == 401
        assert c.get("/api/projects/p1/repos").status_code == 401
        assert (
            c.post("/api/auth/setup", json={"password": PASSWORD, "code": setup_code(c)}).status_code == 201
        )
        assert c.post("/api/github/connections", json={"token": ACME}).status_code == 403
        assert c.post("/api/projects/p1/repos", json={}).status_code == 403
        assert c.delete("/api/projects/p1/repos/acme/x").status_code == 403


def test_a_tested_token_is_saved_with_its_expiry_and_never_shown_again(
    client: TestClient, github: FakeGitHubApi
) -> None:
    created = _connect(client, ACME)
    assert created["display_name"] == "GitHub (octo-owner)"
    assert (created["status"], created["expires_at"], created["credential_set"]) == (
        "active",
        "2027-01-31T00:00:00Z",
        True,
    )
    assert github.calls == ["GET /user"]
    # a second organization is a second token, a second connection; a token without expiry shows none
    other = _connect(client, UMBRELLA, "Umbrella org")
    assert (other["display_name"], other["expires_at"]) == ("Umbrella org", None)
    listed = client.get("/api/github/connections").json()
    assert sorted(c["display_name"] for c in listed) == ["GitHub (octo-owner)", "Umbrella org"]
    # the Connections page lists them as account-level GitHub connections with the expiry
    page = {c["connection_id"]: c for c in client.get("/api/connections").json()}
    assert page[created["connection_id"]]["source"] == "github"
    assert page[created["connection_id"]]["level"] == "account"
    assert page[created["connection_id"]]["expires_at"] == "2027-01-31T00:00:00Z"
    for path in (
        "/api/github/connections",
        "/api/connections",
        f"/api/connections/{created['connection_id']}",
    ):
        text = client.get(path).text
        assert ACME not in text  # U-08
        assert UMBRELLA not in text


def test_a_rejected_or_classic_token_is_not_saved(client: TestClient, github: FakeGitHubApi) -> None:
    refused = _send(client, "POST", "/api/github/connections", {"token": REVOKED})
    assert refused.status_code == 422
    assert "GitHub rejected the token" in refused.json()["detail"]
    assert REVOKED not in refused.text
    classic = _send(client, "POST", "/api/github/connections", {"token": "ghp_" + "a" * 36})
    assert classic.status_code == 422
    assert "fine-grained" in classic.json()["detail"]
    assert github.calls == ["GET /user"]  # the classic token never left MIA
    assert client.get("/api/github/connections").json() == []


def test_renewing_a_token_tests_it_and_moves_the_expiry(client: TestClient) -> None:
    created = _connect(client, ACME)
    path = f"/api/github/connections/{created['connection_id']}/token"
    assert _send(client, "PUT", path, {"token": REVOKED}).status_code == 422
    renewed = _send(client, "PUT", path, {"token": RENEWED})
    assert renewed.status_code == 200
    assert renewed.json()["expires_at"] == "2027-04-30T10:00:00Z"
    assert RENEWED not in renewed.text
    assert _send(client, "PUT", "/api/github/connections/nope/token", {"token": RENEWED}).status_code == 404


def test_the_token_lists_its_repositories_on_every_page(client: TestClient) -> None:
    created = _connect(client, ACME)
    pid = _project(client, "Snap Notes")
    repos = client.get(f"/api/github/connections/{created['connection_id']}/repos").json()
    assert len(repos) == 153  # 100 + 53: the Link header's next page was followed
    names = [r["full_name"] for r in repos]
    assert names == sorted(names, key=str.lower)
    assert (
        _send(
            client,
            "POST",
            f"/api/projects/{pid}/repos",
            {"connection_id": created["connection_id"], "repo": "acme/notes-ios", "role": "app"},
        ).status_code
        == 201
    )
    listed = {
        r["full_name"]: r
        for r in client.get(f"/api/github/connections/{created['connection_id']}/repos").json()
    }
    assert listed["acme/notes-ios"]["projects"] == [{"project_id": pid, "name": "Snap Notes"}]
    assert listed["acme/notes-backend"]["projects"] == []


# --- the project binding ---------------------------------------------------------------------------------


def test_a_project_binds_repositories_with_role_and_monorepo_paths(
    client: TestClient, store: ProjectStore
) -> None:
    conn = _connect(client, ACME)["connection_id"]
    pid = _project(client, "Snap Notes")
    base = f"/api/projects/{pid}/repos"
    added = _send(
        client, "POST", base, {"connection_id": conn, "repo": "ACME/Notes-Backend", "role": "backend"}
    )
    assert added.status_code == 201
    [backend] = added.json()
    # GitHub's canonical name and default branch, not what was typed
    assert (backend["repo"], backend["default_branch"], backend["paths"], backend["role"]) == (
        "acme/notes-backend",
        "develop",
        [],
        "backend",
    )
    assert backend["connection_name"] == "GitHub (octo-owner)"
    mono = _send(
        client,
        "POST",
        base,
        {
            "connection_id": conn,
            "repo": "acme/mono",
            "role": "app",
            "paths": ["./apps/ios/", "apps/ios", "packages/ui"],
        },
    )
    assert mono.status_code == 201
    assert [(r["repo"], r["paths"]) for r in mono.json()] == [
        ("acme/mono", ["apps/ios", "packages/ui"]),
        ("acme/notes-backend", []),
    ]
    # the same repository twice in one project is a conflict, whatever its case
    again = _send(client, "POST", base, {"connection_id": conn, "repo": "acme/MONO", "role": "shared"})
    assert again.status_code == 409
    # the connection's repo part is bound to the project as well
    detail = client.get(f"/api/projects/{pid}").json()
    assert sorted((b["selector_type"], b["selector_value"]) for b in detail["bindings"]) == [
        ("repo", "acme/mono"),
        ("repo", "acme/notes-backend"),
    ]
    # edit the role and the paths, then unbind
    edited = _send(client, "PATCH", f"{base}/acme/mono", {"role": "shared", "paths": ["packages/ui/"]})
    assert edited.status_code == 200
    assert [(r["role"], r["paths"]) for r in edited.json() if r["repo"] == "acme/mono"] == [
        ("shared", ["packages/ui"])
    ]
    assert _send(client, "DELETE", f"{base}/acme/mono").status_code == 200
    assert [r["repo"] for r in client.get(base).json()] == ["acme/notes-backend"]
    assert [b["selector_value"] for b in client.get(f"/api/projects/{pid}").json()["bindings"]] == [
        "acme/notes-backend"
    ]
    assert _send(client, "DELETE", f"{base}/acme/mono").status_code == 404
    assert _send(client, "PATCH", f"{base}/acme/mono", {"role": "app"}).status_code == 404


def test_unbinding_the_repo_part_in_sources_revokes_the_repository(
    client: TestClient, store: ProjectStore
) -> None:
    conn = _connect(client, ACME)["connection_id"]
    pid, other = _project(client, "Snap Notes"), _project(client, "Habit Hero")
    for project in (pid, other):
        body = {"connection_id": conn, "repo": "acme/mono", "role": "app"}
        assert _send(client, "POST", f"/api/projects/{project}/repos", body).status_code == 201
    # the Sources tab's Unbind of the mirrored repo part (P8 review r1): the repository goes with it
    query = {"connection_id": conn, "selector_type": "repo", "selector_value": "acme/mono"}
    removed = client.request(
        "DELETE", f"/api/projects/{pid}/bindings", params=query, headers=_headers(client)
    )
    assert removed.status_code == 200, removed.text
    assert removed.json()["bindings"] == []
    assert client.get(f"/api/projects/{pid}/repos").json() == []
    assert [(r.project_id, r.repo) for r in store.snapshot().repos] == [(other, "acme/mono")]
    # the other project keeps its own binding and repository (U-09)
    assert [r["repo"] for r in client.get(f"/api/projects/{other}/repos").json()] == ["acme/mono"]
    sync = client.app.state.repo_sync  # type: ignore[attr-defined]
    assert sync.target("acme/mono").projects == (other,)


@pytest.mark.parametrize(
    "paths", [["../secrets"], ["apps/../../etc"], ["/etc/passwd"], ["apps\\ios"], ["apps/\x00ios"]]
)
def test_a_path_that_leaves_the_repository_is_refused(client: TestClient, paths: list[str]) -> None:
    conn = _connect(client, ACME)["connection_id"]
    pid = _project(client, "Snap Notes")
    answer = _send(
        client,
        "POST",
        f"/api/projects/{pid}/repos",
        {"connection_id": conn, "repo": "acme/mono", "role": "app", "paths": paths},
    )
    assert answer.status_code == 422
    assert client.get(f"/api/projects/{pid}/repos").json() == []


def test_a_repository_the_token_cannot_see_or_a_foreign_connection_is_refused(
    client: TestClient, store: ProjectStore
) -> None:
    conn = _connect(client, ACME)["connection_id"]
    pid = _project(client, "Snap Notes")
    base = f"/api/projects/{pid}/repos"
    unseen = _send(
        client, "POST", base, {"connection_id": conn, "repo": "umbrella/shared-kit", "role": "shared"}
    )
    assert unseen.status_code == 422
    assert "does not show umbrella/shared-kit" in unseen.json()["detail"]
    store.add_connection("meta", source="meta_ads", level="account", display_name="Meta")
    not_github = _send(client, "POST", base, {"connection_id": "meta", "repo": "acme/mono", "role": "app"})
    assert not_github.status_code == 404
    with pytest.raises(ProjectModelError, match="not a GitHub connection"):
        store.bind_repo(pid, "meta", "acme/mono", default_branch="main", role="app")
    assert (
        _send(
            client,
            "POST",
            "/api/projects/nope/repos",
            {"connection_id": conn, "repo": "acme/mono", "role": "app"},
        ).status_code
        == 404
    )
    bad_role = _send(client, "POST", base, {"connection_id": conn, "repo": "acme/mono", "role": "library"})
    assert bad_role.status_code == 422


def test_a_shared_repository_serves_two_projects_each_in_its_own_scope(
    client: TestClient, store: ProjectStore
) -> None:
    conn = _connect(client, UMBRELLA)["connection_id"]
    notes, habits = _project(client, "Snap Notes"), _project(client, "Habit Hero")
    for pid in (notes, habits):
        body = {"connection_id": conn, "repo": "umbrella/shared-kit", "role": "shared", "paths": [f"{pid}/"]}
        assert _send(client, "POST", f"/api/projects/{pid}/repos", body).status_code == 201
    assert [r["paths"] for r in client.get(f"/api/projects/{notes}/repos").json()] == [[notes]]
    assert [r["paths"] for r in client.get(f"/api/projects/{habits}/repos").json()] == [[habits]]
    # the warehouse copy: one row per project, read through the GitHub connection
    conn_db = duckdb.connect()
    changed = publish_projects(conn_db, store.snapshot())
    assert "core.project_repos" in changed
    rows = conn_db.execute(
        "SELECT project_id, repo, default_branch, paths, role, connection_id"
        " FROM core.project_repos ORDER BY 1"
    ).fetchall()
    assert rows == sorted(
        [
            (notes, "Umbrella/shared-kit", "main", [notes], "shared", conn),
            (habits, "Umbrella/shared-kit", "main", [habits], "shared", conn),
        ]
    )
    assert publish_projects(conn_db, store.snapshot()) == {}  # unchanged: nothing to recompute


def test_the_vault_holds_the_token_only(client: TestClient) -> None:
    from mia.state import SqliteRecordStore
    from mia.state.connections import credential_record_id
    from mia.vault import Vault

    created = _connect(client, ACME)
    app = client.app
    vault = Vault(app.state.master_key.key, SqliteRecordStore(app.state.state_engine))  # type: ignore[attr-defined]
    sealed = vault.get(credential_record_id(created["connection_id"]))
    assert json.loads(sealed.reveal()) == {"token": ACME}


# --- pieces ----------------------------------------------------------------------------------------------


def test_expiry_header_formats() -> None:
    assert parse_expiry("2027-01-31 00:00:00 UTC") == datetime(2027, 1, 31, tzinfo=UTC)
    assert parse_expiry("2027-01-31 03:00:00 +0300") == datetime(2027, 1, 31, tzinfo=UTC)
    assert parse_expiry(None) is None
    assert parse_expiry("never") is None


def test_repo_path_normalization() -> None:
    assert normalize_repo_paths(["apps/ios/", "./apps/ios", "", ".", "packages//ui"]) == [
        "apps/ios",
        "packages/ui",
    ]
    assert normalize_repo_paths([]) == []
    for bad in ("..", "a/../..", "/abs", "a\\b", "a/\x01"):
        with pytest.raises(ProjectModelError):
            normalize_repo_paths([bad])
    with pytest.raises(ProjectModelError, match="at most"):
        normalize_repo_paths([f"p{n}" for n in range(51)])


async def test_a_classic_token_never_reaches_the_network() -> None:
    api = FakeGitHubApi()
    with pytest.raises(AuthError, match="fine-grained"):
        await GitHubApi(transport=api).check_token("ghp_" + "a" * 36)
    assert api.calls == []


def test_the_owner_extends_the_repo_read_deny_list(client: TestClient) -> None:
    # P8.03 (S-04): the built-in list is fixed; the owner's patterns are added, normalized and validated.
    first = client.get("/api/github/read-deny").json()
    assert ".env" in first["built_in"]
    assert first["extra"] == []
    saved = _send(client, "PUT", "/api/github/read-deny", {"extra": [" *.secret ", "/config/prod/*", ""]})
    assert saved.status_code == 200
    assert saved.json()["extra"] == ["*.secret", "config/prod/*"]
    assert client.get("/api/github/read-deny").json()["extra"] == ["*.secret", "config/prod/*"]
    assert _send(client, "PUT", "/api/github/read-deny", {"extra": ["../up"]}).status_code == 422
    assert (
        _send(client, "PUT", "/api/github/read-deny", {"extra": ["*.x"], "built_in": []}).status_code == 422
    )
    assert client.get("/api/github/read-deny").json()["built_in"] == first["built_in"]


def test_concurrent_read_deny_additions_keep_every_pattern(tmp_path: Path) -> None:
    """P17 review r1 (S-04): two ``repo_read_deny_set`` calls that read the same list and add different
    patterns must both land; the last writer must not drop the other's pattern."""
    from mia.manage.repos import add_read_deny
    from mia.state import open_state, state_path
    from mia.state.settings import read_deny

    engine = open_state(state_path(tmp_path))
    try:
        workers, each = 4, 15
        start = threading.Barrier(workers)

        def add(worker: int) -> None:
            start.wait()
            for i in range(each):
                add_read_deny(engine, [f"secret-{worker}-{i}.txt"])

        threads = [threading.Thread(target=add, args=(w,)) for w in range(workers)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        wanted = {f"secret-{w}-{i}.txt" for w in range(workers) for i in range(each)}
        assert wanted - set(read_deny(engine)) == set()
    finally:
        engine.dispose()
