# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P3.13: ``mia mcp-stdio`` and the ``.mcpb`` package (docs/mcp/server.md).

- A stdio MCP client (the SDK ``Client`` over ``StdioServerParameters``, as Claude Desktop starts a local
  server) runs ``mia mcp-stdio`` with a panel-issued token in ``MIA_MCP_TOKEN`` and gets the same server
  over a real socket: tools, a project query with provenance, scope and project refusals, the audit row
  under that token. Both the 2025-era ``initialize`` handshake and the 2026-07-28 stateless envelope work.
- A refused token becomes a JSON-RPC error the client can show; the token never appears in the output.
- The bridge refuses to start without a token or with a plain-http non-loopback URL (S-09), and reports an
  unreachable endpoint instead of hanging.
- ``mia mcp-bundle`` writes a deterministic ``.mcpb``: manifest with the token as a sensitive user setting,
  the bridge source as its server, runnable on its own with only the standard library.
"""

import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import zipfile
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import pytest
import uvicorn
from mcp import Client, StdioServerParameters

import mia
from mia.app import create_app
from mia.cli import main
from mia.demo.generator import write_demo
from mia.demo.identity import ADS_PROJECT_ID, REFUND_PROJECT_ID
from mia.mcp.audit import AuditLog
from mia.mcp.bridge import BridgeError, check_url, encode_header_value
from mia.mcp.mcpb import ENTRY_POINT, bridge_source, build_mcpb
from mia.mcp.server import MCP_PATH
from mia.mcp.tokens import TokenStore
from mia.state import open_state, state_path
from mia.state.generations import PUBLISHED_DIR, GenerationStore, generation_file
from mia.state.projects import ProjectStore
from mia.warehouse import catalog_dir, load_catalog, load_models, rebuild_warehouse
from mia.warehouse.graph import models_dir

PUZZLE = ADS_PROJECT_ID
HABIT = REFUND_PROJECT_ID
AD_TABLE = "core.ad_perf_campaign_country_daily"
SRC_ROOT = Path(mia.__file__).resolve().parent.parent
LEGACY = "2025-11-25"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Iterator[dict[str, Any]]:
    folder = tmp_path_factory.mktemp("stdio")
    key = folder / "master_key"
    key.write_bytes(secrets.token_bytes(32))
    os.chmod(key, 0o400)
    engine = open_state(state_path(folder))
    try:
        store = ProjectStore(engine)
        write_demo(folder, store, end=date(2025, 10, 31), months=1)
        target = folder / "mia.duckdb"
        rebuild_warehouse(
            folder / "lake", target, load_models(models_dir()), load_catalog(catalog_dir()), store.snapshot()
        )
        published = folder / PUBLISHED_DIR / generation_file(1)
        published.parent.mkdir(exist_ok=True)
        shutil.copyfile(target, published)
        GenerationStore(engine).record_and_switch(1, published.stat().st_size)
        tokens = TokenStore(engine)
        made = {"puzzle": tokens.create("desktop", projects=[PUZZLE]), "revoked": tokens.create("old")}
        tokens.revoke(made["revoked"].info.token_id)
    finally:
        engine.dispose()
    app = create_app(master_key_path=key, data_dir=folder)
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
        yield {
            "url": f"http://127.0.0.1:{port}{MCP_PATH}",
            "folder": folder,
            "tokens": {who: issued.token for who, issued in made.items()},
            "ids": {who: issued.info.token_id for who, issued in made.items()},
        }
    finally:
        server.should_exit = True
        thread.join(timeout=10)


def _env(token: str | None, **extra: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in {"MIA_MCP_TOKEN", "MIA_MCP_URL"}}
    env["PYTHONPATH"] = str(SRC_ROOT)
    if token is not None:
        env["MIA_MCP_TOKEN"] = token
    env.update(extra)
    return env


def _bridge_cmd(url: str) -> list[str]:
    return [sys.executable, "-m", "mia.cli", "mcp-stdio", "--url", url]


def _relay(cmd: list[str], env: dict[str, str], messages: list[dict[str, Any]]) -> tuple[list[Any], str, int]:
    """Send the messages one per line, close stdin, return the answers, stderr and the exit code."""
    stdin = "".join(json.dumps(m) + "\n" for m in messages)
    done = subprocess.run(  # noqa: S603 - our own interpreter and module
        cmd, input=stdin, capture_output=True, text=True, env=env, timeout=60, check=False
    )
    answers = [json.loads(line) for line in done.stdout.splitlines() if line.strip()]
    return answers, done.stderr, done.returncode


def _initialize(request_id: int = 1) -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": request_id,
        "method": "initialize",
        "params": {
            "protocolVersion": LEGACY,
            "capabilities": {},
            "clientInfo": {"name": "t", "version": "0"},
        },
    }


# --- 1. a stdio client reaches the real server through the bridge --------------------------------------


@pytest.mark.parametrize("mode", ["legacy", "2026-07-28"])
async def test_a_stdio_client_gets_the_server_through_the_bridge(site: dict[str, Any], mode: str) -> None:
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "mia.cli", "mcp-stdio"],
        env=_env(site["tokens"]["puzzle"], MIA_MCP_URL=site["url"]),
    )
    sql = f"SELECT project_id, source_date FROM {AD_TABLE} ORDER BY source_date LIMIT 2"  # noqa: S608
    async with Client(params, mode=mode) as client:
        tools = await client.list_tools()
        names = [t.name for t in tools.tools]
        assert names == sorted(names)
        assert {"sql_query", "projects_list", "catalog_list"} <= set(names)
        ok = await client.call_tool("sql_query", {"project": PUZZLE, "sql": sql})
        foreign = await client.call_tool("sql_query", {"project": HABIT, "sql": sql})
        resources = await client.list_resources()
    assert not ok.is_error
    text = ok.content[0].text  # type: ignore[union-attr]
    assert text.startswith("provenance:")
    assert foreign.is_error
    assert any(str(r.uri) == "mia://catalog" for r in resources.resources)
    engine = open_state(state_path(site["folder"]))
    try:
        last = AuditLog(engine).recent(limit=2, token_id=site["ids"]["puzzle"])
    finally:
        engine.dispose()
    assert [c.tool for c in last] == ["sql_query", "sql_query"]
    assert last[1].row_count == 2
    assert json.loads(last[1].arguments)["sql"] == sql


def test_raw_legacy_lines_are_relayed_one_answer_per_request(site: dict[str, Any]) -> None:
    answers, stderr, code = _relay(
        _bridge_cmd(site["url"]),
        _env(site["tokens"]["puzzle"]),
        [
            _initialize(),
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "projects_list", "arguments": {}},
            },
        ],
    )
    assert code == 0, stderr
    by_id = {a["id"]: a for a in answers}
    assert sorted(by_id) == [1, 2, 3]
    assert by_id[1]["result"]["protocolVersion"] == LEGACY
    assert by_id[1]["result"]["serverInfo"]["name"] == "mia"
    assert by_id[2]["result"]["tools"]
    assert by_id[3]["result"]["isError"] is False
    assert PUZZLE in json.dumps(by_id[3]["result"]["structuredContent"])


# --- 2. refusals and configuration errors --------------------------------------------------------------


@pytest.mark.parametrize("who", ["revoked", "unknown"])
def test_a_refused_token_becomes_a_json_rpc_error_without_the_token(site: dict[str, Any], who: str) -> None:
    token = site["tokens"]["revoked"] if who == "revoked" else "mia_" + "x" * 43
    answers, stderr, code = _relay(_bridge_cmd(site["url"]), _env(token), [_initialize(7)])
    assert code == 0
    assert len(answers) == 1
    (answer,) = answers
    assert answer["id"] == 7
    assert "401" in answer["error"]["message"]
    assert "MIA_MCP_TOKEN" in answer["error"]["message"]
    assert token not in json.dumps(answers) + stderr


def test_the_bridge_needs_a_token(site: dict[str, Any]) -> None:
    answers, stderr, code = _relay(_bridge_cmd(site["url"]), _env(None), [_initialize()])
    assert code == 1
    assert answers == []
    assert "MIA_MCP_TOKEN" in stderr


def test_plain_http_to_a_remote_host_is_refused_before_any_request(site: dict[str, Any]) -> None:
    token = site["tokens"]["puzzle"]
    answers, stderr, code = _relay(_bridge_cmd("http://mia.example.com/mcp"), _env(token), [_initialize()])
    assert code == 1
    assert answers == []
    assert "https" in stderr
    assert token not in stderr


def test_an_unreachable_endpoint_is_answered_not_hung() -> None:
    url = f"http://127.0.0.1:{_free_port()}/mcp"
    answers, _, code = _relay(_bridge_cmd(url), _env("mia_" + "y" * 43), [_initialize(4)])
    assert code == 0
    (answer,) = answers
    assert answer["id"] == 4
    assert "not reachable" in answer["error"]["message"]


def test_a_line_that_is_not_json_gets_a_parse_error(site: dict[str, Any]) -> None:
    done = subprocess.run(  # noqa: S603
        _bridge_cmd(site["url"]),
        input="{not json\n",
        capture_output=True,
        text=True,
        env=_env(site["tokens"]["puzzle"]),
        timeout=60,
        check=False,
    )
    (answer,) = [json.loads(line) for line in done.stdout.splitlines()]
    assert answer["error"]["code"] == -32700


@pytest.mark.parametrize(
    ("url", "ok"),
    [
        ("http://127.0.0.1:8790/mcp", True),
        ("http://localhost:8790/mcp", True),
        ("http://[::1]:8790/mcp", True),
        ("https://mia.example.com/mcp", True),
        ("http://mia.example.com/mcp", False),
        ("http://10.0.0.5:8790/mcp", False),
        ("ftp://127.0.0.1/mcp", False),
        ("https://user:pw@mia.example.com/mcp", False),
        ("https://mia.example.com/mcp?x=1", False),
        ("https://mia.example.com/mcp#f", False),
        ("not a url", False),
    ],
)
def test_check_url_allows_https_or_loopback_http_only(url: str, ok: bool) -> None:
    if ok:
        assert check_url(url) == url
    else:
        with pytest.raises(BridgeError):
            check_url(url)


def test_header_values_are_encoded_like_the_spec() -> None:
    assert encode_header_value("sql_query") == "sql_query"
    assert encode_header_value("mia://projects/é").startswith("=?base64?")
    assert encode_header_value(" padded").startswith("=?base64?")


# --- 3. the .mcpb package --------------------------------------------------------------------------------


def test_mcp_bundle_writes_a_deterministic_mcpb_with_a_sensitive_token(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "dist" / "mia.mcpb"
    assert main(["mcp-bundle", "--out", str(out)]) == 0
    assert str(out) in capsys.readouterr().out
    again = build_mcpb(tmp_path / "again.mcpb")
    assert out.read_bytes() == again.read_bytes()
    with zipfile.ZipFile(out) as bundle:
        assert bundle.namelist() == ["manifest.json", ENTRY_POINT]
        manifest = json.loads(bundle.read("manifest.json"))
        assert bundle.read(ENTRY_POINT) == bridge_source()
    assert manifest["name"] == "mia"
    assert manifest["version"] == mia.__version__
    server = manifest["server"]
    assert server["type"] == "python"
    assert server["entry_point"] == ENTRY_POINT
    assert server["mcp_config"]["args"] == ["${__dirname}/" + ENTRY_POINT]
    assert server["mcp_config"]["env"] == {
        "MIA_MCP_URL": "${user_config.mcp_url}",
        "MIA_MCP_TOKEN": "${user_config.mcp_token}",
    }
    settings = manifest["user_config"]
    assert settings["mcp_token"]["sensitive"] is True
    assert "default" not in settings["mcp_token"]
    assert settings["mcp_url"]["default"] == "http://127.0.0.1:8790/mcp"
    assert re.search(r"mia_[A-Za-z0-9_-]{43}", json.dumps(manifest)) is None  # no token in the bundle


def test_the_bundled_bridge_runs_alone_with_the_standard_library(
    site: dict[str, Any], tmp_path: Path
) -> None:
    out = build_mcpb(tmp_path / "mia.mcpb")
    unpacked = tmp_path / "unpacked"
    with zipfile.ZipFile(out) as bundle:
        bundle.extractall(unpacked)
    script = unpacked / ENTRY_POINT
    env = {
        "PATH": os.environ.get("PATH", ""),
        "MIA_MCP_URL": site["url"],
        "MIA_MCP_TOKEN": site["tokens"]["puzzle"],
    }
    answers, stderr, code = _relay(
        [sys.executable, "-I", str(script)],
        env,
        [_initialize(), {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}],
    )
    assert code == 0, stderr
    assert {a["id"] for a in answers} == {1, 2}
    assert next(a for a in answers if a["id"] == 2)["result"]["tools"]
