# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P21.02: the first start prints a banner with the client lines and no secret.

After a start while setup is open, ``docker logs mia`` says where the panel is, gives the token-less helper
line per client (Claude Code, Codex), the ``mia setup-token`` pointer for the others, the first sentence for
the agent and the SSH-tunnel line for a remote server. It never holds a token (M33 option 2, U-08, S-01).
``MIA_TRY=demo`` (the throwaway demo container) changes only the first sentence; any other value but empty
stops startup.
"""

import json
import logging
import re
import shlex
import tomllib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from mia.app import create_app
from mia.mcp.tokens import (
    BANNER_LOGGER,
    LOCAL_URL_ENV,
    TRY_ENV,
    TRY_ERROR,
    SetupTokenStore,
    TokenStore,
    TryModeError,
    first_start_banner,
    local_origin,
    try_demo,
)
from mia.state.db import state_path
from mia.state.migrations import open_state
from mia.state.records import SqliteRecordStore
from mia.state.setup import mark_completed
from mia.vault.envelope import Vault
from mia.vault.master import load_master_key

APPS = 'Then tell your agent: "Set up MIA with my apps."'
DEMO = 'Then tell your agent: "Set up MIA with the demo data."'
TOKEN_SHAPE = re.compile(r"mia_[A-Za-z0-9_-]{20,}")


def _banners(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.name == BANNER_LOGGER]


def _start(folder: Path, key: Path) -> None:
    with TestClient(create_app(data_dir=folder, master_key_path=key)) as client:
        assert client.get("/healthz").status_code == 200


def _claude_object(banner: str) -> dict[str, object]:
    line = next(x.strip() for x in banner.splitlines() if x.strip().startswith("claude mcp add-json mia "))
    words = shlex.split(line)
    assert words[:4] == ["claude", "mcp", "add-json", "mia"]
    assert len(words) == 5
    parsed = json.loads(words[4])
    assert isinstance(parsed, dict)
    return parsed


def _codex_block(banner: str) -> dict[str, object]:
    lines = banner.splitlines()
    start = next(i for i, x in enumerate(lines) if x.startswith("Codex"))
    block: list[str] = []
    for line in lines[start + 1 :]:
        if not line.startswith("  "):
            break
        block.append(line[2:])
    return tomllib.loads("\n".join(block))


def test_the_banner_appears_once_per_start_while_setup_is_open(
    tmp_path: Path, master_key_file: Path, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(TRY_ENV, raising=False)
    caplog.set_level(logging.INFO)
    folder = tmp_path / "data"
    _start(folder, master_key_file)
    assert len(_banners(caplog)) == 1
    caplog.clear()
    _start(folder, master_key_file)  # a restart while setup is open: once again
    assert len(_banners(caplog)) == 1
    caplog.clear()
    engine = open_state(state_path(folder))
    mark_completed(engine)
    engine.dispose()
    _start(folder, master_key_file)
    assert _banners(caplog) == []


def test_the_banner_never_holds_a_secret(
    tmp_path: Path, master_key_file: Path, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(TRY_ENV, raising=False)
    folder = tmp_path / "data"
    folder.mkdir(mode=0o700)
    engine = open_state(state_path(folder))
    canary = "miacanary-banner-5f1d0c9a7e3b"
    key = load_master_key(master_key_file).key
    Vault(key, SqliteRecordStore(engine)).put("connection:canary", canary)
    setup = SetupTokenStore(engine).issue().token
    token = TokenStore(engine).create("planted", scopes=("read",)).token
    engine.dispose()
    caplog.set_level(logging.DEBUG)
    _start(folder, master_key_file)
    [banner] = _banners(caplog)
    everything = "\n".join(r.getMessage() for r in caplog.records)
    for secret in (canary, setup, token):
        assert secret not in everything
    assert TOKEN_SHAPE.search(banner) is None
    assert "mia_setup_" not in banner
    assert "Bearer" not in banner


def test_the_client_lines_parse_and_name_the_helper(
    tmp_path: Path, master_key_file: Path, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(TRY_ENV, raising=False)
    caplog.set_level(logging.INFO)
    _start(tmp_path / "data", master_key_file)
    [banner] = _banners(caplog)
    assert "Panel: http://127.0.0.1:8790" in banner
    claude = _claude_object(banner)
    assert claude == {
        "type": "http",
        "url": "http://127.0.0.1:8790/mcp",
        "headersHelper": "docker exec mia agent-header",
    }
    codex = _codex_block(banner)
    assert codex == {
        "mcp_servers": {
            "mia": {"url": "http://127.0.0.1:8790/mcp", "http_headers_helper": "docker exec mia agent-header"}
        }
    }
    assert "docker exec mia mia setup-token" in banner
    for client in ("Cursor", "Gemini CLI", "VS Code"):
        assert client in banner
    assert "ssh -L 8790:127.0.0.1:8790 <server>" in banner
    assert "docs/operations/remote-access.md" in banner
    assert "Named the container differently? Use that name in the lines above." in banner
    lines = banner.splitlines()
    assert len(lines) <= 20
    for line in lines:
        assert line.isascii(), line
        assert len(line) <= 160, line


def test_a_published_port_is_named_everywhere(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(LOCAL_URL_ENV, "http://127.0.0.1:8791")
    banner = first_start_banner(local_origin())
    assert "8790" not in banner
    urls = re.findall(r"https?://[^\s\"']+", banner)
    assert urls
    assert all(":8791" in url for url in urls)
    assert "ssh -L 8791:127.0.0.1:8791 <server>" in banner


def test_a_persistent_install_asks_for_my_apps(
    tmp_path: Path, master_key_file: Path, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(TRY_ENV, raising=False)
    caplog.set_level(logging.INFO)
    _start(tmp_path / "data", master_key_file)
    [banner] = _banners(caplog)
    assert APPS in banner
    assert "throwaway container in docs/operations/deployment.md" in banner
    assert "demo data" not in banner


@pytest.mark.parametrize("value", ["demo", ""])
def test_the_throwaway_demo_asks_for_the_demo(
    value: str,
    tmp_path: Path,
    master_key_file: Path,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(TRY_ENV, value)
    caplog.set_level(logging.INFO)
    _start(tmp_path / "data", master_key_file)
    [banner] = _banners(caplog)
    if value == "demo":
        assert DEMO in banner
        assert "my apps" not in banner
        assert "throwaway" not in banner
    else:  # empty is unset
        assert APPS in banner
        assert DEMO not in banner


def test_the_throwaway_demo_banner_names_its_own_container(monkeypatch: pytest.MonkeyPatch) -> None:
    """P24.95 (walk N7): the throwaway demo runs beside a real install as ``mia-demo`` (README, deployment
    guide). Its banner names that container and that server, so the printed line neither mints a token on
    the real install ``mia`` nor collides with its ``claude mcp add-json mia`` entry (red before P24.95)."""
    monkeypatch.setenv(LOCAL_URL_ENV, "http://127.0.0.1:8791")
    banner = first_start_banner(local_origin(), demo=True)
    line = next(x.strip() for x in banner.splitlines() if x.strip().startswith("claude mcp add-json "))
    words = shlex.split(line)
    assert words[:4] == ["claude", "mcp", "add-json", "mia-demo"]
    assert json.loads(words[4]) == {
        "type": "http",
        "url": "http://127.0.0.1:8791/mcp",
        "headersHelper": "docker exec mia-demo agent-header",
    }
    assert _codex_block(banner) == {
        "mcp_servers": {
            "mia-demo": {
                "url": "http://127.0.0.1:8791/mcp",
                "http_headers_helper": "docker exec mia-demo agent-header",
            }
        }
    }
    assert "docker exec mia-demo mia setup-token" in banner
    assert "docker exec mia " not in banner
    assert "add-json mia '" not in banner
    lines = banner.splitlines()
    assert len(lines) <= 20
    for text in lines:
        assert text.isascii(), text
        assert len(text) <= 160, text
    # a persistent install keeps the name ``mia``
    assert "docker exec mia agent-header" in first_start_banner(local_origin())


@pytest.mark.parametrize("value", ["Demo", "1", "demo ", "d\u00e9mo", "connect"])
def test_any_other_try_value_stops_startup(
    value: str, tmp_path: Path, master_key_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(TRY_ENV, value)
    with pytest.raises(TryModeError) as raised:
        create_app(data_dir=tmp_path / "data", master_key_path=master_key_file)
    assert str(raised.value) == TRY_ERROR == "MIA_TRY must be demo or unset"
    with pytest.raises(TryModeError):
        try_demo({TRY_ENV: value})
    assert try_demo({}) is False
    assert try_demo({TRY_ENV: ""}) is False
    assert try_demo({TRY_ENV: "demo"}) is True
