# SPDX-License-Identifier: AGPL-3.0-only

"""P17.28: ``system_doctor``, ``backup_create`` and ``backups_list`` run the CLI's doctor and backup code.

``system_doctor`` is ``mia doctor --json`` (``mia.doctor``) redacted; ``backup_create`` queues ``mia backup``
(local) in the service process, the writer (T-01, U-06), once per generation; ``backups_list`` shows the
backup folder and the job's progress. All three need the admin scope and an all-projects token (U-09).
"""

import base64
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import anyio
import pytest
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator  # type: ignore[import-untyped]
from mcp.server.auth.middleware.auth_context import auth_context_var
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from mcp.server.mcpserver.exceptions import ToolError

from mia.app import create_app
from mia.cli import main
from mia.mcp.reader import Caller
from mia.mcp.tools import TOOL_SCOPES

PASSWORD = "correct horse battery staple"  # noqa: S105 - a test password
ADMIN_ALL = Caller("tok-admin", ("read", "admin"), None)
ADMIN_ONE = Caller("tok-admin-one", ("read", "admin"), ("prj-one",))
READ_ALL = Caller("tok-read", ("read", "configure"), None)
OPS = ("system_doctor", "backup_create", "backups_list")
VOLATILE = {"disk", "memory"}
"""Checks whose detail is a live measurement (free bytes) that moves between two runs."""


@pytest.fixture
def site(data_dir: Path) -> Iterator[TestClient]:
    with TestClient(create_app()) as client:
        assert client.post("/api/auth/setup", json={"password": PASSWORD}).status_code == 201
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
