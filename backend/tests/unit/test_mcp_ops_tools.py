# SPDX-License-Identifier: AGPL-3.0-only

"""P17.28 and P17.29: the installation's CLI operations over MCP.

``system_doctor`` is ``mia doctor --json`` (``mia.doctor``) redacted; ``backup_create`` queues ``mia backup``
(local) in the service process, the writer (T-01, U-06), once per generation; ``backups_list`` shows the
backup folder and the job's progress (P17.28). ``warehouse_rebuild`` and ``lake_compact`` run
``mia rebuild-warehouse`` and ``mia compact`` as writer jobs; ``lake_compact(drop_invisible_versions=true)``
runs only from MIA's confirm page (P17.29, U-04). All need the admin scope and an all-projects token (U-09).
"""

import base64
import functools
import json
import re
import shutil
import threading
import time
from collections.abc import Iterator
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import anyio
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq
import pytest
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator  # type: ignore[import-untyped]
from mcp.server.auth.middleware.auth_context import auth_context_var
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from mcp.server.mcpserver.exceptions import ToolError

from mia.app import create_app
from mia.cli import main
from mia.demo.generator import write_demo
from mia.lake import LakeIndex, LakeWriter, PullMeta
from mia.mcp.reader import Caller
from mia.mcp.server import apply_public_url
from mia.mcp.tokens import TokenStore
from mia.mcp.tools import TOOL_SCOPES
from mia.panel_api.security import CSRF_HEADER, SESSION_COOKIE, csrf_token
from mia.state import open_state, state_path
from mia.state.generations import GenerationStore
from mia.state.projects import ProjectStore
from mia.state.settings import set_public_url
from tests._admin_setup import setup_code

PASSWORD = "correct horse battery staple"  # noqa: S105 - a test password
ADMIN_ALL = Caller("tok-admin", ("read", "admin"), None)
ADMIN_ONE = Caller("tok-admin-one", ("read", "admin"), ("prj-one",))
READ_ALL = Caller("tok-read", ("read", "configure"), None)
OPS = ("system_doctor", "backup_create", "backups_list")
VOLATILE = {"disk", "memory", "ports"}
"""Checks whose detail is a live measurement that moves between two runs: free bytes, and the host's other
listening ports (any process, or a test on another worker, opens and closes ports between the two calls)."""


@pytest.fixture
def site(data_dir: Path) -> Iterator[TestClient]:
    with TestClient(create_app()) as client:
        assert (
            client.post(
                "/api/auth/setup", json={"password": PASSWORD, "code": setup_code(client)}
            ).status_code
            == 201
        )
        yield client


async def _call(client: TestClient, caller: Caller, tool: str, args: dict[str, Any]) -> Any:
    marker = auth_context_var.set(AuthenticatedUser(caller.access_token()))
    try:
        return await client.app.state.mcp_server.call_tool(tool, args)  # type: ignore[attr-defined]
    finally:
        auth_context_var.reset(marker)


async def _data(client: TestClient, caller: Caller, tool: str) -> dict[str, Any]:
    result = await _call(client, caller, tool, {})
    assert not result.is_error, result.content
    server = client.app.state.mcp_server  # type: ignore[attr-defined]
    listed = next(t for t in await server.list_tools() if t.name == tool)
    data = dict(result.structured_content)
    Draft202012Validator(listed.model_dump(mode="json", by_alias=True)["outputSchema"]).validate(data)
    assert list(data)[:2] == ["provenance", "untrusted"]  # U-03 first, S-08 marked
    return data


async def _refused(client: TestClient, caller: Caller, tool: str) -> str:
    with pytest.raises(ToolError) as refused:
        await _call(client, caller, tool, {})
    return str(refused.value)


def _cli_json(capsys: pytest.CaptureFixture[str], argv: list[str]) -> tuple[int, str]:
    capsys.readouterr()
    code = main(argv)
    return code, capsys.readouterr().out


async def _done(client: TestClient) -> dict[str, Any]:
    for _ in range(300):
        listed = await _data(client, ADMIN_ALL, "backups_list")
        if listed["job"] is not None and listed["job"]["status"] in ("done", "failed"):
            return listed
        await anyio.sleep(0.05)
    raise AssertionError("the backup job did not end")


async def test_doctor_and_backup_over_mcp_match_the_cli(
    site: TestClient, data_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert tuple(TOOL_SCOPES[t] for t in OPS) == ("admin", "admin", "admin")

    # system_doctor is mia doctor --json minus the live measurements, with no key material
    got = await _data(site, ADMIN_ALL, "system_doctor")
    _, out = _cli_json(capsys, ["doctor", "--json"])
    cli = json.loads(out)
    assert (got["version"], got["build"]) == (cli["version"], cli["build"])
    # P24.40: structuredContent carries the check time, like the CLI's JSON
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", got["checked_at"])
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", cli["checked_at"])
    assert [(c["name"], c["status"]) for c in got["checks"]] == [
        (c["name"], c["status"]) for c in cli["checks"]
    ]
    stable = [c for c in cli["checks"] if c["name"] not in VOLATILE]
    assert [c for c in got["checks"] if c["name"] not in VOLATILE] == stable
    assert {c["name"] for c in got["checks"]} >= VOLATILE | {"master key", "state database"}
    material = site.app.state.master_key.key.material()  # type: ignore[attr-defined]
    text = json.dumps(got)
    for form in (
        material.hex(),
        base64.b64encode(material).decode(),
        base64.urlsafe_b64encode(material).decode(),
    ):
        assert form not in text
    assert "checks[].detail" in got["untrusted"]["fields"]

    # backup_create queues one local backup in the writer process; backups_list shows its progress
    before = await _data(site, ADMIN_ALL, "backups_list")
    assert before["backups"]["files"] == []
    assert before["job"] is None
    first = await _data(site, ADMIN_ALL, "backup_create")
    assert first["queued"] is True
    assert first["job"]["status"] in ("queued", "running", "done")
    assert first["job"]["requested_by"] == "mcp:tok-admin"
    listed = await _done(site)
    job = listed["job"]
    assert job["status"] == "done", job["error"]
    assert job["generation"] == first["generation"] == listed["generation"]
    assert [f["name"] for f in listed["backups"]["files"]] == [job["file"]]
    archive = data_dir / "backups" / job["file"]
    assert archive.is_file()
    assert archive.stat().st_size == job["size_bytes"]

    # mia restore --dry-run accepts it and changes nothing
    state = (data_dir / "state.sqlite").read_bytes()
    code, out = _cli_json(capsys, ["restore", str(archive), "--dry-run"])
    assert code == 0, out
    assert "integrity check passed" in out
    assert "nothing was changed" in out
    assert (data_dir / "state.sqlite").read_bytes() == state
    assert sorted(p.name for p in (data_dir / "backups").iterdir()) == [job["file"]]

    # a second call in the same generation queues nothing
    second = await _data(site, ADMIN_ALL, "backup_create")
    assert second["queued"] is False
    assert second["job"]["file"] == job["file"]
    again = await _data(site, ADMIN_ALL, "backups_list")
    assert [f["name"] for f in again["backups"]["files"]] == [job["file"]]

    # a token restricted to projects and a token without admin are refused (U-09, P16.06)
    for tool in OPS:
        assert "all-projects token" in await _refused(site, ADMIN_ONE, tool), tool
        assert "admin" in await _refused(site, READ_ALL, tool), tool
    assert len(list((data_dir / "backups").glob("mia-backup-*.tar"))) == 1


async def test_a_restart_finds_this_generations_backup_in_the_folder(
    site: TestClient, data_dir: Path
) -> None:
    code = main(["backup"])
    assert code == 0
    asked = await _data(site, ADMIN_ALL, "backup_create")
    assert asked["queued"] is False
    assert asked["job"]["status"] == "done"
    assert asked["job"]["requested_by"] is None
    assert len(list((data_dir / "backups").glob("mia-backup-*.tar"))) == 1


# --- P17.29: warehouse_rebuild and lake_compact ------------------------------------------------------------

ORIGIN = "https://mia.example.test"
URL_MODE: dict[str, Any] = {"elicitation": {"url": {}}}
MAINTENANCE = ("warehouse_rebuild", "lake_compact")
META = ("source", "stream", "account_id", "pulled_at", "pull_id", "source_revision")
STALE_DAY = date(2025, 9, 15)
"""A day of a closed month before the demo's first month (2025-10)."""


def _at(moment: datetime) -> datetime:
    return moment


def _stale_pull(lake: Path) -> int:
    """Two pulls of one Play day of a closed month before the demo's start: revision 2, then a stale
    out-of-order download of revision 1. Under the stream's declared rule (the highest revision of the
    account and day wins) the stale rows were never visible; returns their count."""
    first = next(r for r in LakeWriter(lake).pulls() if r.source == "google_play" and r.files)
    old = pq.read_table(lake / first.files[0].path)
    keep = [c for c in old.column_names if c not in META]
    day = old.column("source_date")[0]
    rows = old.filter(pc.equal(old.column("source_date"), day)).select(keep)
    rows = rows.set_column(keep.index("source_date"), "source_date", pa.array([STALE_DAY] * rows.num_rows))
    pulls = (("2", first.pulled_at, 5), ("1", first.pulled_at + timedelta(hours=1), 1))
    for revision, pulled_at, installs in pulls:
        table = rows.set_column(
            keep.index("install_events"), "install_events", pa.array([installs] * rows.num_rows, pa.int64())
        )
        meta = PullMeta(first.source, first.stream, first.account_id, STALE_DAY, STALE_DAY, revision)
        LakeWriter(lake, clock=functools.partial(_at, pulled_at)).write_pull(
            meta, table.schema, table.to_batches()
        )
    return int(rows.num_rows)


def _live(lake: Path) -> tuple[int, int]:
    """(live files, live rows) of the lake as its records list them."""
    files = LakeIndex.read(lake).live_files()
    return len(files), sum(f.rows for f in files)


JOB_DEADLINE = 300.0
"""Seconds a maintenance job may run in these tests. A full rebuild of the four-month demo takes about 20 s on
a quiet machine and is CPU bound, so it ran past the old fixed 30 s of polls under K2's ``-n auto`` load (P17
review round 2); a job that never ends still fails, with its state."""


def _job_thread(tool: str) -> threading.Thread | None:
    """The running thread of the ``tool`` job (``MaintenanceJobs`` names it ``mia-<kind>``), if any."""
    return next((t for t in threading.enumerate() if t.name == f"mia-{tool}" and t.is_alive()), None)


async def _settled(client: TestClient, tool: str, args: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Call ``tool`` until its job ended; every answer in order. Between calls it waits on the job's thread
    (its completion signal), so a slow job is waited for and a finished one is seen at once."""
    seen: list[dict[str, Any]] = []
    deadline = time.monotonic() + JOB_DEADLINE
    gone = 0  # answers in a row that were not final while no job thread ran
    while True:
        result = await _call(client, ADMIN_ALL, tool, args or {})
        assert not result.is_error, result.content
        seen.append(dict(result.structured_content))
        job = seen[-1]["job"]
        if job["status"] in ("done", "failed"):
            return seen
        thread = _job_thread(tool)
        gone = gone + 1 if thread is None else 0
        if gone > 1:  # the thread had ended before the first of these answers: the job can never end
            raise AssertionError(f"the {tool} job thread ended but the job stayed {job['status']}: {job}")
        if time.monotonic() > deadline:
            raise AssertionError(f"the {tool} job did not end within {JOB_DEADLINE:.0f} s: {job}")
        if thread is None:
            await anyio.sleep(0.05)
        else:
            await anyio.to_thread.run_sync(thread.join, 0.5)


async def test_rebuild_and_compact_over_mcp_run_as_writer_jobs(
    data_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert (TOOL_SCOPES["warehouse_rebuild"], TOOL_SCOPES["lake_compact"]) == ("admin", "admin")
    lake = data_dir / "lake"
    state = open_state(state_path(data_dir))
    try:
        write_demo(data_dir, ProjectStore(state), end=date(2026, 1, 31), months=4)
    finally:
        state.dispose()
    stale = _stale_pull(lake)
    twin = tmp_path / "twin"  # the same folder for `mia compact` in a shell
    shutil.copytree(data_dir, twin)

    app = create_app()
    with TestClient(app, base_url=ORIGIN) as site:
        engine = app.state.state_engine
        assert (
            site.post("/api/auth/setup", json={"password": PASSWORD, "code": setup_code(site)}).status_code
            == 201
        )
        server = app.state.mcp_server
        listed = {t.name: t for t in await server.list_tools()}
        for tool in MAINTENANCE:
            Draft202012Validator.check_schema(
                listed[tool].model_dump(mode="json", by_alias=True)["outputSchema"]
            )
            assert "project" not in listed[tool].input_schema.get("required", [])

        # warehouse_rebuild: one writer job however often it is asked while the lake is unchanged (T-04)
        assert GenerationStore(engine).current() is None
        rebuilds = [await _data(site, ADMIN_ALL, "warehouse_rebuild")]
        rebuilds.append(await _data(site, ADMIN_ALL, "warehouse_rebuild"))
        rebuilds += await _settled(site, "warehouse_rebuild")
        rebuilds.append(await _data(site, ADMIN_ALL, "warehouse_rebuild"))
        assert [r["queued"] for r in rebuilds].count(True) == 1
        assert rebuilds[0]["queued"] is True
        assert rebuilds[0]["job"]["requested_by"] == "mcp:tok-admin"
        assert {r["job"]["queued_at"] for r in rebuilds} == {rebuilds[0]["job"]["queued_at"]}
        job = rebuilds[-1]["job"]
        assert job["status"] == "done", job["error"]
        current = GenerationStore(engine).current()
        assert current is not None
        assert job["generation"] == current.n == rebuilds[-1]["generation"]
        assert (data_dir / "mia.duckdb").is_file()

        # lake_compact() compacts like `mia compact` and drops no version
        files, rows = _live(lake)
        compacts = [await _data(site, ADMIN_ALL, "lake_compact")]
        compacts += await _settled(site, "lake_compact")
        assert [c["queued"] for c in compacts].count(True) == 1
        done = compacts[-1]["job"]
        assert done["status"] == "done", done["error"]
        summary = done["compaction"]
        _, out = _cli_json(capsys, ["compact", "--data-dir", str(twin)])
        assert f"months compacted: {summary['months_compacted']}, " in out
        assert f"months still open: {summary['months_open']}" in out
        assert f"lake files: {summary['files_before']} -> {summary['files_after']}" in out
        assert summary["months_compacted"] > 0
        assert summary["files_before"] == files > summary["files_after"] == _live(lake)[0]
        assert summary["version_rows_dropped"] is None
        assert _live(lake)[1] == rows == _live(twin / "lake")[1]  # every version kept (U-04)
        again = await _data(site, ADMIN_ALL, "lake_compact")
        assert again["queued"] is False
        assert again["job"]["queued_at"] == done["queued_at"]

        # lake_compact(drop_invisible_versions=true) runs nothing from the call: the human confirms it
        set_public_url(engine, ORIGIN)
        apply_public_url(server, ORIGIN)
        agent = TokenStore(engine).create("ops agent", scopes=["admin"]).token
        site.cookies.clear()  # the human's browser starts signed out

        def call(*, state: str | None = None, capabilities: dict[str, Any] | None = None) -> Any:
            meta = {
                "io.modelcontextprotocol/protocolVersion": "2026-07-28",
                "io.modelcontextprotocol/clientInfo": {"name": "test", "version": "0"},
                "io.modelcontextprotocol/clientCapabilities": URL_MODE
                if capabilities is None
                else capabilities,
            }
            params: dict[str, Any] = {
                "name": "lake_compact",
                "arguments": {"drop_invisible_versions": True},
                "_meta": meta,
            }
            if state is not None:
                params["requestState"] = state
                params["inputResponses"] = {"confirm": {"action": "accept"}}
            reply = site.post(
                "/mcp",
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": params},
                headers={
                    "Accept": "application/json, text/event-stream",
                    "Authorization": f"Bearer {agent}",
                    "MCP-Protocol-Version": "2026-07-28",
                    "Mcp-Method": "tools/call",
                    "Mcp-Name": "lake_compact",
                },
            )
            assert reply.status_code == 200, reply.text
            return reply.json()["result"]

        compacted = _live(lake)
        refused = call(capabilities={})
        assert refused["isError"] is True
        assert "mia compact --versions" in json.dumps(refused)
        asked = call()
        assert asked["resultType"] == "input_required", asked
        [request] = asked["inputRequests"].values()
        url = request["params"]["url"]
        assert url.startswith(f"{ORIGIN}/confirm/")
        link = url.rsplit("/", 1)[1]
        assert _live(lake) == compacted
        assert call(state=asked["requestState"])["structuredContent"]["confirm"]["outcome"] == "pending"

        assert site.post("/api/auth/login", json={"password": PASSWORD}).status_code == 200
        session = site.cookies.get(SESSION_COOKIE)
        assert session is not None
        headers = {CSRF_HEADER: csrf_token(session)}
        shown = site.get(f"/api/confirm/{link}").json()
        assert shown["payload"] == {"drop_invisible_versions": True}
        body = {"digest": shown["digest"], "password": PASSWORD}
        confirmed = site.post(f"/api/confirm/{link}", json=body, headers=headers)
        assert confirmed.status_code == 200, confirmed.text
        assert confirmed.json() == {"outcome": "done", "reason": None}
        assert _live(lake)[1] == rows - stale  # the never-visible versions dropped, once
        assert site.post(f"/api/confirm/{link}", json=body, headers=headers).status_code == 404
        assert _live(lake)[1] == rows - stale
        assert call(state=asked["requestState"])["structuredContent"]["confirm"]["outcome"] == "done"
        newest = await _data(site, ADMIN_ALL, "lake_compact")
        assert newest["queued"] is False
        assert newest["job"]["compaction"]["version_rows_dropped"] == stale
        assert newest["job"]["requested_by"] == "confirm page"

        # the thinned lake is a change: the next rebuild runs and publishes a new generation
        thinned = await _settled(site, "warehouse_rebuild")
        assert thinned[0]["queued"] is True
        assert thinned[-1]["job"]["status"] == "done", thinned[-1]["job"]["error"]
        assert thinned[-1]["job"]["generation"] == job["generation"] + 1

        # a token restricted to projects and a token without admin are refused (U-09, P16.06)
        for tool in MAINTENANCE:
            assert "all-projects token" in await _refused(site, ADMIN_ONE, tool), tool
            assert "admin" in await _refused(site, READ_ALL, tool), tool
