# SPDX-License-Identifier: AGPL-3.0-only

"""P24.09: the System & security page's doctor report and its MCP counterpart (R-MCP, ADR-0046).

``GET /api/system/doctor`` (``getSystemDoctor``) and the MCP tool ``system_doctor`` run the same report
(``mia.manage.ops.doctor_report``): equal checks, no key material and no token in either, and a fresh
installation's backup check says "No backup yet" instead of failing.
"""

import base64
import json
import os
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp.server.auth.middleware.auth_context import auth_context_var
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser

from mia.app import create_app
from mia.mcp.reader import Caller
from mia.mcp.tokens import TokenStore
from mia.panel_api.security import CSRF_HEADER, SESSION_COOKIE, csrf_token
from tests._admin_setup import setup_code

PASSWORD = "correct horse battery staple"  # noqa: S105 - a test password
ADMIN_ALL = Caller("tok-admin", ("read", "admin"), None)
VOLATILE = {"disk", "memory", "ports"}
"""Live measurements that move between two runs (as in ``test_mcp_ops_tools``)."""
TOKEN_SHAPE = re.compile(r"mia_[A-Za-z0-9_-]{20,}")


@pytest.fixture
def site(data_dir: Path) -> Iterator[TestClient]:
    with TestClient(create_app()) as client:
        answer = client.post("/api/auth/setup", json={"password": PASSWORD, "code": setup_code(client)})
        assert answer.status_code == 201
        yield client


async def _mcp_doctor(client: TestClient) -> dict[str, Any]:
    marker = auth_context_var.set(AuthenticatedUser(ADMIN_ALL.access_token()))
    try:
        result = await client.app.state.mcp_server.call_tool("system_doctor", {})  # type: ignore[attr-defined]
    finally:
        auth_context_var.reset(marker)
    assert not result.is_error, result.content
    return dict(result.structured_content)


def _stable(checks: list[dict[str, str]]) -> list[dict[str, str]]:
    return [c for c in checks if c["name"] not in VOLATILE]


async def test_system_doctor_route_matches_mcp_and_has_no_secret(site: TestClient, data_dir: Path) -> None:
    # an agent token exists, so a leak of its value would show
    token = TokenStore(site.app.state.state_engine).create("agent").token  # type: ignore[attr-defined]
    answer = site.get("/api/system/doctor")
    assert answer.status_code == 200, answer.text
    panel = answer.json()
    mcp = await _mcp_doctor(site)
    assert (panel["version"], panel["build"]) == (mcp["version"], mcp["build"])
    # P24.40: the report says when it was checked (ISO UTC with Z)
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", panel["checked_at"])
    assert [(c["name"], c["status"]) for c in panel["checks"]] == [
        (c["name"], c["status"]) for c in mcp["checks"]
    ]
    assert _stable(panel["checks"]) == _stable(mcp["checks"])
    names = {c["name"] for c in panel["checks"]}
    assert names >= {"master key", "state database", "backups"}

    # no backup yet is said plainly, not an error
    backups = next(c for c in panel["checks"] if c["name"] == "backups")
    assert (backups["status"], backups["detail"]) == ("info", "No backup yet")
    assert panel["result"] == mcp["result"]

    # no key material and no token shape in either answer (U-08, S-01)
    material = site.app.state.master_key.key.material()  # type: ignore[attr-defined]
    for text in (answer.text, json.dumps(mcp)):
        for form in (
            material.hex(),
            base64.b64encode(material).decode(),
            base64.urlsafe_b64encode(material).decode(),
        ):
            assert form not in text
        assert token not in text
        assert TOKEN_SHAPE.search(text) is None


async def test_system_doctor_names_the_newest_backup(site: TestClient, data_dir: Path) -> None:
    folder = data_dir / "backups"
    folder.mkdir(exist_ok=True)
    (folder / "mia-backup-20261220T030000Z.tar").write_bytes(b"x" * 10)
    (folder / "mia-backup-20261221T030000Z.tar").write_bytes(b"y" * 2048)
    (folder / "notes.txt").write_text("not a backup")  # other files are not backups
    newest = folder / "mia-backup-20261221T030000Z.tar"
    older = folder / "mia-backup-20261220T030000Z.tar"
    os.utime(older, (1_766_200_000, 1_766_200_000))
    os.utime(newest, (1_766_300_000, 1_766_300_000))
    panel = site.get("/api/system/doctor").json()
    backups = next(c for c in panel["checks"] if c["name"] == "backups")
    assert backups["status"] == "ok"
    assert backups["detail"] == (
        "last backup 2025-12-21T06:53:20Z (2.0 KiB), mia-backup-20261221T030000Z.tar; "
        f"2 local backups in {folder}"
    )
    mcp = await _mcp_doctor(site)
    assert next(c for c in mcp["checks"] if c["name"] == "backups") == backups


def test_system_doctor_needs_a_session(data_dir: Path) -> None:
    with TestClient(create_app()) as client:
        assert client.get("/api/system/doctor").status_code == 401
        # the route only reads: a state-changing method is not offered
        client.cookies.set(SESSION_COOKIE, "nope")
        refused = client.post("/api/system/doctor", headers={CSRF_HEADER: csrf_token("nope")})
        assert refused.status_code in (401, 403, 405)
