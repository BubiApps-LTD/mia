# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P22.05: the demo repository as a local copy that the planner skips.

``mia demo`` writes the recipe app's repository (``mia.demo.repo``) into ``<data>/repos/demo-studio/<slug>``
with a standard-library loose-object writer and binds it to the recipe project through the demo's GitHub
connection. The expected values come from the task spec and demo-story §1.3 (subjects, dates, paths, the bug
line), never from the writer's output; the product identifier and the repository name come from the P22.01
constants. Every read runs under the socket guard of ``test_egress.py``: no connect, no name lookup.
"""

import shutil
import time
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp.server.auth.middleware.auth_context import auth_context_var
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from mcp.server.mcpserver.exceptions import ToolError
from sqlalchemy import Engine, select

from mia import cli
from mia.app import create_app
from mia.demo import repo as demo_repo
from mia.demo.generator import TRUTHS_FILE, write_demo
from mia.demo.identity import (
    ADS_PROJECT_ID,
    PROJECT_NAMES,
    STORY_PROJECT_ID,
    build_identity,
    product_prefix,
    project_slug,
    repository_name,
)
from mia.demo.repo import (
    DEMO_GITHUB_CONNECTION,
    DEMO_REPO,
    FIXTURES,
    build_repository,
    load_history,
    write_demo_repository,
)
from mia.demo.truths import loads_known_truths
from mia.mcp.tokens import MiaAccessToken, SetupTokenStore, StateTokenVerifier
from mia.repos import RepoSync
from mia.repos.read import RepoReader, RepoReadError
from mia.scheduler.model import JobKind
from mia.scheduler.queue import JobQueue
from mia.state import DATA_DIR_ENV, open_state, state_path
from mia.state.demo import demo_only, demo_repositories, mark_demo_connections, real_data_seen
from mia.state.projects import ProjectStore
from mia.state.repos import RepoSyncStore
from mia.state.schema import jobs
from mia.state.setup import set_demo_status, set_mode
from tests.gates.test_egress import SocketGuard

END = date(2026, 9, 30)
NOW = datetime(2026, 10, 1, 8, 0, tzinfo=UTC)
SLUG = project_slug(PROJECT_NAMES[2])  # the recipe app (P22.01 constants)
REPO = repository_name(SLUG)
PR_SUBJECT = "paywall: preselect the annual trial plan (#212)"
PR_PATHS = ["src/paywall/PaywallScreen.tsx", "src/paywall/usePaywallPackages.ts"]
TRIAL_LINE = f"const TRIAL_PRODUCT_ID = '{product_prefix(STORY_PROJECT_ID)}_annual';"
GUARD = "if (!selected) return"
JAPANESE = "copy: Japanese paywall headline レシピ"
STORY_SUBJECTS = (
    ("2026-07-02", "release: 4.11.2"),
    ("2026-07-28", "recipes: faster link import for Instagram posts"),
    ("2026-08-11", PR_SUBJECT),
    ("2026-08-12", "copy: new paywall headline for the trial"),
    ("2026-08-13", "release: 4.12.0"),
    ("2026-09-08", "fix: crash when importing a recipe from a link"),
    ("2026-09-09", "release: 4.12.1"),
    ("2026-09-24", "chore: update dependencies"),
)
AUTHOR = "Demo Studio"
DEMO_NOTE = "demo repository: a local copy written by `mia demo`, nothing to fetch"
DEMO_REFUSED = "the setup token reads only the demo data, and this MIA now holds your own data"


def _clock() -> datetime:
    return NOW


def _minimal(folder: Path) -> tuple[Engine, ProjectStore]:
    """The recipe project and the demo's GitHub connection, as ``register_projects`` leaves them."""
    engine = open_state(state_path(folder))
    store = ProjectStore(engine, clock=_clock)
    store.create_project(PROJECT_NAMES[2], project_id=STORY_PROJECT_ID)
    store.add_connection(DEMO_GITHUB_CONNECTION, source="github", level="account", display_name="Demo GitHub")
    mark_demo_connections(engine, [DEMO_GITHUB_CONNECTION])
    return engine, store


def _files(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def _reader(engine: Engine, folder: Path) -> RepoReader:
    return RepoReader(RepoSync(lambda: engine, folder / "repos", lambda _: {}))


@pytest.fixture
def guard(monkeypatch: pytest.MonkeyPatch) -> SocketGuard:
    g = SocketGuard()
    g.install(monkeypatch)
    return g


@dataclass
class Loaded:
    folder: Path
    engine: Engine


@pytest.fixture(scope="module")
def full(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A full ``mia demo --end 2026-09-30`` load (no warehouse: the repo and memory tools do not need one)."""
    folder = tmp_path_factory.mktemp("demo-repo-full")
    engine = open_state(state_path(folder))
    try:
        result = write_demo(folder, ProjectStore(engine), end=END, clock=_clock)
        set_mode(engine, "demo")
        set_demo_status(engine, "done")
    finally:
        engine.dispose()
    assert result.repository is not None
    assert result.repository.status == "written", result.repository.message
    return folder


@pytest.fixture
def loaded(full: Path, tmp_path: Path) -> Iterator[Loaded]:
    """A private copy of the full load, so a test may change it."""
    folder = tmp_path / "data"
    shutil.copytree(full, folder)
    engine = open_state(state_path(folder))
    try:
        yield Loaded(folder, engine)
    finally:
        engine.dispose()


# --- the writer ---------------------------------------------------------------------------------------------


def test_two_runs_into_two_empty_folders_give_identical_commits_and_head(tmp_path: Path) -> None:
    heads = []
    trees = []
    for name in ("one", "two"):
        folder = tmp_path / name
        engine, store = _minimal(folder)
        outcome = write_demo_repository(folder, store, shift_days=0, clock=_clock)
        assert outcome.status == "written", outcome.message
        clone = folder / "repos" / "demo-studio" / SLUG
        heads.append((clone / ".git" / "refs" / "heads" / "main").read_text(encoding="ascii").strip())
        trees.append(_files(clone))
        record = RepoSyncStore(engine).get(REPO)
        assert record is not None
        assert record.head_commit == heads[-1]
        assert record.status == "ok"
        engine.dispose()
    assert heads[0] == heads[1]
    assert trees[0] == trees[1]  # every object, ref and working file, byte for byte
    assert (trees[0][".git/HEAD"]) == b"ref: refs/heads/main\n"
    assert b"[remote" not in trees[0][".git/config"]
    assert not any(p.startswith(".git/hooks") for p in trees[0])


def test_a_second_run_with_the_same_head_writes_nothing(tmp_path: Path) -> None:
    engine, store = _minimal(tmp_path)
    assert write_demo_repository(tmp_path, store, shift_days=0, clock=_clock).status == "written"
    clone = tmp_path / "repos" / "demo-studio" / SLUG
    before = {p: p.stat().st_mtime_ns for p in clone.rglob("*")}
    again = write_demo_repository(tmp_path, store, shift_days=0, clock=_clock)
    assert again.status == "unchanged"
    assert {p: p.stat().st_mtime_ns for p in clone.rglob("*")} == before
    assert len([b for b in store.snapshot().repos if b.repo == REPO]) == 1
    engine.dispose()


def test_the_history_follows_the_story_and_the_shifted_calendar() -> None:
    history = load_history()
    assert history.author == f"{AUTHOR} <dev@demo-studio.invalid>"
    assert DEMO_REPO == REPO
    dates = [c.when for c in history.commits]
    assert dates == sorted(dates)
    assert dates[0].date() == date(2025, 9, 2)
    assert dates[-1].date() == date(2026, 9, 24)
    assert 40 <= len(history.commits) <= 50
    assert {c.when.utcoffset().total_seconds() for c in history.commits} == {3 * 3600}  # type: ignore[union-attr]
    found = {(c.when.date().isoformat(), c.subject) for c in history.commits}
    assert set(STORY_SUBJECTS) <= found
    pr = next(c for c in history.commits if c.subject == PR_SUBJECT)
    assert pr.when.strftime("%Y-%m-%d %H:%M") == "2026-08-11 10:42"
    assert sorted(pr.changes) == PR_PATHS
    # a window ending two weeks later moves every commit by 14 days (whole weeks, P22 story dates)
    shifted = {s: w for _sha, w, s, _p in build_repository(14).log}
    assert shifted[PR_SUBJECT].date() == date(2026, 8, 25)
    assert shifted["chore: update dependencies"].date() == date(2026, 10, 8)


def test_the_fixture_files_carry_the_spdx_header_and_only_placeholders() -> None:
    tree = FIXTURES / SLUG / "tree"
    sources = [p for p in tree.rglob("*") if p.suffix in (".ts", ".tsx", ".js")]
    assert len(sources) >= 15
    for path in sources:
        assert "SPDX-License-Identifier: AGPL-3.0-only" in path.read_text(encoding="utf-8").splitlines()[0]
    for name in (".env", ".env.example"):
        values = [ln.split("=", 1)[1] for ln in (tree / name).read_text().splitlines() if "=" in ln]
        assert values
        assert all(v.startswith(("placeholder-", "replace-with-")) for v in values), values
    assert len(_files(tree)) >= 20


def test_no_story_writes_no_repository(tmp_path: Path) -> None:
    engine, store = _minimal(tmp_path)
    outcome = write_demo_repository(tmp_path, store, shift_days=None, clock=_clock)
    assert outcome.status == "no_story"
    assert not (tmp_path / "repos").exists()
    assert store.snapshot().repos == ()
    engine.dispose()


def test_a_folder_that_is_not_the_demos_copy_is_left_untouched_and_reported(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    engine, store = _minimal(tmp_path)
    clone = tmp_path / "repos" / "demo-studio" / SLUG
    clone.mkdir(parents=True)
    (clone / "mine.txt").write_text("the owner's own file\n", encoding="utf-8")
    outcome = write_demo_repository(tmp_path, store, shift_days=0, clock=_clock)
    assert outcome.status == "refused"
    assert "left untouched" in outcome.message
    assert _files(clone) == {"mine.txt": b"the owner's own file\n"}
    assert store.snapshot().repos == ()
    assert RepoSyncStore(engine).get(REPO) is None
    engine.dispose()


def test_a_bound_non_demo_repository_with_the_same_name_is_never_overwritten(tmp_path: Path) -> None:
    engine, store = _minimal(tmp_path)
    store.add_connection("conn-own-gh", source="github", level="account", display_name="Own GitHub")
    store.bind_repo(STORY_PROJECT_ID, "conn-own-gh", REPO, default_branch="main", role="app")
    outcome = write_demo_repository(tmp_path, store, shift_days=0, clock=_clock)
    assert outcome.status == "refused"
    assert "not the demo's own" in outcome.message
    assert not (tmp_path / "repos" / "demo-studio" / SLUG).exists()
    assert [b.connection_id for b in store.snapshot().repos] == ["conn-own-gh"]
    assert REPO.lower() not in demo_repositories(engine)
    engine.dispose()


def test_mia_demo_prints_what_the_repository_step_did(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    clone = tmp_path / "repos" / "demo-studio" / SLUG
    clone.mkdir(parents=True)
    (clone / "mine.txt").write_text("x\n", encoding="utf-8")
    assert cli.main(["demo", "--data-dir", str(tmp_path), "--end", END.isoformat()]) == 0
    out = capsys.readouterr().out
    assert f"demo repository: {clone} holds something that is not the demo's own copy; left untouched" in out
    assert (clone / "mine.txt").read_text(encoding="utf-8") == "x\n"


def test_the_writer_finishes_within_a_second_and_stays_under_300_kb(tmp_path: Path) -> None:
    engine, store = _minimal(tmp_path)
    started = time.perf_counter()
    write_demo_repository(tmp_path, store, shift_days=0, clock=_clock)
    assert time.perf_counter() - started <= 1.0
    clone = tmp_path / "repos" / "demo-studio" / SLUG
    assert sum(p.stat().st_size for p in clone.rglob("*") if p.is_file()) <= 300_000
    engine.dispose()


def test_the_truths_record_the_pull_request_and_its_subject(full: Path) -> None:
    truths = loads_known_truths((full / TRUTHS_FILE).read_text(encoding="utf-8"), build_identity())
    repo = truths.stories["recipe"]["repository"]
    assert repo["repo"] == REPO
    assert repo["pr_number"] == 212  # J-06: "PR #212", the squash merge's pull request
    assert repo["commit_subject"] == PR_SUBJECT
    assert repo["commit_date"] == "2026-08-11"
    assert repo["commit_paths"] == PR_PATHS
    assert repo["bug_line"] == TRIAL_LINE


# --- the read tools on the demo copy ------------------------------------------------------------------------


def test_repo_log_read_and_search_answer_without_network(loaded: Loaded, guard: SocketGuard) -> None:
    r = _reader(loaded.engine, loaded.folder)
    log = r.log(STORY_PROJECT_ID, REPO, path="src/paywall", max_commits=200)["commits"]
    pr = [c for c in log if c["subject"] == PR_SUBJECT]
    assert len(pr) == 1
    assert pr[0]["date"].startswith("2026-08-11")  # 10:42 +03:00 is 07:42 UTC
    assert sorted(pr[0]["files"]) == PR_PATHS
    assert pr[0]["author"] == AUTHOR
    lines = r.read(STORY_PROJECT_ID, REPO, "src/paywall/usePaywallPackages.ts")["lines"]
    assert TRIAL_LINE in lines
    hits = r.search(STORY_PROJECT_ID, REPO, GUARD, fixed_strings=True)["hits"]
    assert [h.path for h in hits] == ["src/paywall/PaywallScreen.tsx"]
    assert guard.attempts == []


def test_the_deny_list_and_path_escapes_hold_on_the_demo_copy(loaded: Loaded, guard: SocketGuard) -> None:
    """The task spec expected ``.env.example`` to answer, but the built-in deny list (S-04, ``.env.*``)
    refuses it, and a security invariant outranks the task text (AGENTS.md source precedence): both
    environment files are refused, as demo-story §1.3 says ("shows the read deny list working on
    ``.env*``"), and a plain configuration file still answers."""
    r = _reader(loaded.engine, loaded.folder)
    assert r.read(STORY_PROJECT_ID, REPO, "app.json")["lines"]
    for name in (".env", ".env.example"):
        with pytest.raises(RepoReadError, match="deny list"):
            r.read(STORY_PROJECT_ID, REPO, name)
    tree = r.tree(STORY_PROJECT_ID, REPO, depth=1)
    assert {e["path"] for e in tree["entries"]} >= {"app.json", "src"}
    assert not {".env", ".env.example"} & {e["path"] for e in tree["entries"]}
    with pytest.raises(RepoReadError):
        r.read(STORY_PROJECT_ID, REPO, "../state.sqlite")
    with pytest.raises(RepoReadError):
        r.read(STORY_PROJECT_ID, REPO, "../../../state.sqlite")
    assert guard.attempts == []


def test_a_non_ascii_subject_comes_back_byte_exact(loaded: Loaded, guard: SocketGuard) -> None:
    log = _reader(loaded.engine, loaded.folder).log(STORY_PROJECT_ID, REPO, max_commits=200)["commits"]
    subjects = [c["subject"] for c in log]
    assert JAPANESE in subjects
    assert next(s for s in subjects if s == JAPANESE).encode("utf-8") == JAPANESE.encode("utf-8")
    assert guard.attempts == []


# --- the planner, sync_status and sync_request --------------------------------------------------------------


def _repo_jobs(engine: Engine) -> list[Any]:
    with engine.connect() as conn:
        return list(conn.execute(select(jobs).where(jobs.c.kind == JobKind.REPO_SYNC.value)).all())


def test_the_planner_queues_no_repo_sync_and_keeps_the_clone(loaded: Loaded, guard: SocketGuard) -> None:
    sync = RepoSync(lambda: loaded.engine, loaded.folder / "repos", lambda _: {})
    assert sync.plan(JobQueue(loaded.engine), NOW) == 0
    assert sync.plan(JobQueue(loaded.engine), NOW.replace(hour=12)) == 0
    assert _repo_jobs(loaded.engine) == []
    assert (loaded.folder / "repos" / "demo-studio" / SLUG / ".git").is_dir()
    assert RepoSyncStore(loaded.engine).get(REPO) is not None
    assert guard.attempts == []


async def _call(client: TestClient, access: MiaAccessToken, tool: str, args: dict[str, Any]) -> Any:
    marker = auth_context_var.set(AuthenticatedUser(access))
    try:
        return await client.app.state.mcp_server.call_tool(tool, args)  # type: ignore[attr-defined]
    finally:
        auth_context_var.reset(marker)


async def test_sync_status_shows_the_demo_copy_and_sync_request_queues_nothing(
    loaded: Loaded, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(DATA_DIR_ENV, str(loaded.folder))
    agent = MiaAccessToken(
        token="tok-agent",  # noqa: S106 - a token ID, not a secret
        client_id="tok-agent",
        token_id="tok-agent",  # noqa: S106
        scopes=["read", "sync"],
        projects=[STORY_PROJECT_ID],
    )
    with TestClient(create_app(), base_url="http://127.0.0.1:8790") as client:
        engine = client.app.state.state_engine  # type: ignore[attr-defined]
        status = await _call(client, agent, "sync_status", {"project": STORY_PROJECT_ID})
        assert not status.is_error, status.content
        body = status.structured_content
        assert body["repositories"] == [
            {
                "repo": REPO,
                "connection_id": DEMO_GITHUB_CONNECTION,
                "sync": "demo (local, no sync)",
                "status": "ok",
                "head_commit": RepoSyncStore(engine).get(REPO).head_commit,  # type: ignore[union-attr]
                "commits": len(load_history().commits),
                "synced_at": "2026-10-01T08:00:00Z",
                "error": None,
            }
        ]
        assert not [s for s in body["streams"] if s["stream"].startswith("repo:")]
        assert not [s for s in body["streams"] if s["health"] in ("failed", "needs_attention", "stopped")]
        asked = await _call(client, agent, "sync_request", {"project": STORY_PROJECT_ID, "repo": REPO})
        assert not asked.is_error, asked.content
        assert asked.structured_content["repo"]["note"] == DEMO_NOTE
        assert asked.structured_content["repo"]["sync"] == "demo (local, no sync)"
        assert _repo_jobs(engine) == []
        other = await _call(client, agent, "sync_status", {"project": STORY_PROJECT_ID})
        assert other.structured_content["repositories"][0]["sync"] == "demo (local, no sync)"
        # another demo project sees no repository (U-09)
        ads = agent.model_copy(update={"projects": [ADS_PROJECT_ID]})
        assert (await _call(client, ads, "sync_status", {"project": ADS_PROJECT_ID})).structured_content[
            "repositories"
        ] == []


async def test_the_setup_principal_reads_the_demo_repo_until_a_real_repository_is_bound(
    loaded: Loaded, monkeypatch: pytest.MonkeyPatch, guard: SocketGuard
) -> None:
    assert demo_only(loaded.engine)
    assert not real_data_seen(loaded.engine)
    token = SetupTokenStore(loaded.engine).issue().token
    monkeypatch.setenv(DATA_DIR_ENV, str(loaded.folder))
    with TestClient(create_app(), base_url="http://127.0.0.1:8790") as client:
        engine = client.app.state.state_engine  # type: ignore[attr-defined]
        access = await StateTokenVerifier(lambda: engine).verify_token(token)
        assert isinstance(access, MiaAccessToken)
        logged = await _call(client, access, "repo_log", {"project": STORY_PROJECT_ID, "repo": REPO})
        assert not logged.is_error, logged.content
        assert PR_SUBJECT in [c["subject"] for c in logged.structured_content["commits"]]
        note = await _call(client, access, "memory_read", {"project": ADS_PROJECT_ID, "slugs": ["overview"]})
        assert not note.is_error, note.content
        assert note.structured_content["notes"][0]["body"].startswith("# Overview")
        assert demo_only(engine)
        # binding a repository that is not the demo's closes both reads
        store = ProjectStore(engine)
        store.bind_repo(
            STORY_PROJECT_ID, DEMO_GITHUB_CONNECTION, "acme/real-app", default_branch="main", role="app"
        )
        assert not demo_only(engine)
        for tool, args in (
            ("repo_log", {"project": STORY_PROJECT_ID, "repo": REPO}),
            ("memory_read", {"project": ADS_PROJECT_ID, "slugs": ["overview"]}),
        ):
            with pytest.raises(ToolError) as refused:
                await _call(client, access, tool, args)
            assert DEMO_REFUSED in str(refused.value)
    assert guard.attempts == []


def test_the_module_never_runs_git(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import subprocess

    def refuse(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("the demo repository writer ran a subprocess")

    monkeypatch.setattr(subprocess, "run", refuse)
    monkeypatch.setattr(subprocess, "Popen", refuse)
    engine, store = _minimal(tmp_path)
    assert write_demo_repository(tmp_path, store, shift_days=0, clock=_clock).status == "written"
    assert demo_repo.BRANCH == "main"
    engine.dispose()
