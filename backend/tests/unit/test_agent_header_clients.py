# SPDX-License-Identifier: AGPL-3.0-only

"""P21.03 (J-33): the token-less client lines for the header helper, checked against the real clients.

Codex: the value type of ``http_headers_helper`` is settled by the installed Codex CLI, which reads a
temporary ``CODEX_HOME/config.toml`` back with ``codex mcp get mia --json``. Without a Codex CLI on
``PATH`` the test is skipped (NOT RUN, never PASS). Claude Code: the ``add-json`` object carries ``type``,
``url`` and a string ``headersHelper``.
"""

import json
import os
import shlex
import shutil
import subprocess
from pathlib import Path

import pytest

from mia.mcp.tokens import HELPER_COMMAND, helper_client_config, helper_client_snippets

URL = "http://127.0.0.1:8790/mcp"
REPO = Path(__file__).resolve().parents[3]


def _codex_get(home: Path, toml: str) -> subprocess.CompletedProcess[str]:
    codex = shutil.which("codex")
    assert codex is not None
    (home / "config.toml").write_text(toml, encoding="utf-8")
    env = {**os.environ, "CODEX_HOME": str(home)}
    return subprocess.run(  # noqa: S603 - the installed Codex CLI with fixed arguments
        [codex, "mcp", "get", "mia", "--json"],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
        check=False,
    )


@pytest.mark.skipif(shutil.which("codex") is None, reason="NOT RUN: no Codex CLI on PATH")
def test_codex_reads_the_helper_line_as_a_command_string(tmp_path: Path) -> None:
    version = subprocess.run(  # noqa: S603 - the installed Codex CLI
        [str(shutil.which("codex")), "--version"], capture_output=True, text=True, timeout=60, check=False
    )
    assert version.returncode == 0, version.stderr
    snippet = helper_client_snippets(URL)["codex"]
    read = _codex_get(tmp_path, snippet + "\n")
    assert read.returncode == 0, read.stderr
    transport = json.loads(read.stdout)["transport"]
    assert transport["type"] == "streamable_http"
    assert transport["url"] == URL
    assert transport["http_headers_helper"]  # the CLI shows the command redacted, never empty
    assert transport["bearer_token_env_var"] is None
    assert transport["http_headers"] is None
    # the other value types are refused, so the string form is the one the README names
    as_list = json.dumps(shlex.split(HELPER_COMMAND))
    refused = _codex_get(tmp_path, f'[mcp_servers.mia]\nurl = "{URL}"\nhttp_headers_helper = {as_list}\n')
    assert refused.returncode != 0
    assert "expected a string" in refused.stderr


def test_the_claude_code_object_has_type_url_and_a_string_helper() -> None:
    config = helper_client_config(URL)["claude_code"]
    assert config == {"type": "http", "url": URL, "headersHelper": "docker exec mia agent-header"}
    line = helper_client_snippets(URL)["claude_code"]
    words = shlex.split(line)
    assert words[:4] == ["claude", "mcp", "add-json", "mia"]
    assert json.loads(words[4]) == config
    for snippet in helper_client_snippets(URL).values():
        assert "mia_" not in snippet  # no token in a helper line


def test_the_image_has_the_short_agent_header_command() -> None:
    dockerfile = (REPO / "Dockerfile").read_text(encoding="utf-8")
    assert "/usr/local/bin/agent-header" in dockerfile
    # P24.95: the shim runs the light entry point (test_agent_header_light.py bounds its imports)
    assert 'exec python -m mia.agent_header "$@"' in dockerfile
