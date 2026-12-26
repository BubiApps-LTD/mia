# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P2.01: the panel API under /api, its OpenAPI document as the source of the panel's
generated TypeScript client, and FastAPI serving the built SPA without shadowing /api, /mcp or /healthz."""

import json
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest

from mia import __version__
from mia.app import create_app
from mia.panel_api.openapi import main as openapi_main
from mia.panel_api.openapi import render
from mia.panel_api.spa import PANEL_DIR_ENV

REPO = Path(__file__).resolve().parents[3]
INDEX = "<!doctype html><title>MIA</title><div id=root></div>"
ASSET = "console.log('panel');"


@pytest.fixture
def build(tmp_path: Path) -> Path:
    """A stand-in for ``panel/dist``: the shell, one fingerprinted asset and one root file."""
    folder = tmp_path / "dist"
    (folder / "assets").mkdir(parents=True)
    (folder / "index.html").write_text(INDEX)
    (folder / "assets" / "index-abc123.js").write_text(ASSET)
    (folder / "favicon.svg").write_text("<svg/>")
    (tmp_path / "secret.txt").write_text("outside the build")
    return folder


async def _client(panel: Path | None) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=create_app(panel_dir=panel))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


@pytest.fixture
async def spa(build: Path) -> AsyncIterator[httpx.AsyncClient]:
    async for client in _client(build):
        yield client


@pytest.fixture
async def api_only(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[httpx.AsyncClient]:
    monkeypatch.delenv(PANEL_DIR_ENV, raising=False)
    async for client in _client(None):
        yield client


async def test_system_endpoint_returns_name_and_version(api_only: httpx.AsyncClient) -> None:
    response = await api_only.get("/api/system")
    assert response.status_code == 200
    assert response.json() == {"name": "MIA", "version": __version__}


@pytest.mark.parametrize("path", ["/openapi.json", "/docs", "/redoc", "/docs/oauth2-redirect"])
async def test_no_runtime_api_docs(api_only: httpx.AsyncClient, path: str) -> None:
    assert (await api_only.get(path)).status_code == 404


async def test_without_a_build_only_the_api_is_served(api_only: httpx.AsyncClient) -> None:
    assert (await api_only.get("/")).status_code == 404
    assert (await api_only.get("/projects")).status_code == 404
    assert (await api_only.get("/healthz")).json() == {"status": "ok"}


def test_committed_openapi_document_matches_the_code() -> None:
    # The panel generates src/api/schema.d.ts from this file (its vitest keeps the two in step).
    committed = (REPO / "panel" / "openapi.json").read_text(encoding="utf-8")
    assert committed == render(), (
        "regenerate: cd backend && uv run python -m mia.panel_api.openapi ../panel/openapi.json"
    )


def test_openapi_document_lists_only_panel_endpoints() -> None:
    document = json.loads(render())
    assert document["openapi"].startswith("3.1")
    assert "/api/system" in document["paths"]
    assert "/api/auth/login" in document["paths"]
    assert all(path.startswith("/api/") for path in document["paths"])
    assert document["paths"]["/api/system"]["get"]["operationId"] == "getSystemInfo"


def test_openapi_check_flags_a_stale_file(tmp_path: Path) -> None:
    target = tmp_path / "openapi.json"
    assert openapi_main([str(target), "--check"]) == 1
    assert openapi_main([str(target)]) == 0
    assert openapi_main([str(target), "--check"]) == 0
    target.write_text(target.read_text() + " ")
    assert openapi_main([str(target), "--check"]) == 1


@pytest.mark.parametrize("path", ["/", "/projects", "/projects/demo/sources", "/settings/"])
async def test_client_routes_get_the_shell(spa: httpx.AsyncClient, path: str) -> None:
    response = await spa.get(path)
    assert response.status_code == 200
    assert response.text == INDEX
    assert response.headers["content-type"].startswith("text/html")
    assert response.headers["cache-control"] == "no-cache"


async def test_built_files_are_served_with_their_cache_policy(spa: httpx.AsyncClient) -> None:
    asset = await spa.get("/assets/index-abc123.js")
    assert asset.status_code == 200
    assert asset.text == ASSET
    assert "immutable" in asset.headers["cache-control"]
    icon = await spa.get("/favicon.svg")
    assert icon.status_code == 200
    assert icon.headers["cache-control"] == "no-cache"
    assert (await spa.head("/")).status_code == 200


@pytest.mark.parametrize("path", ["/assets/missing.js", "/missing.png", "/openapi.json"])
async def test_missing_files_are_404_not_the_shell(spa: httpx.AsyncClient, path: str) -> None:
    assert (await spa.get(path)).status_code == 404


async def test_a_page_chunk_is_served_like_the_entry_and_a_stale_one_is_a_clean_404(
    spa: httpx.AsyncClient, build: Path
) -> None:
    """P24.17 (ADR-0063): pages load on demand from hashed chunks under assets/. A chunk is served by the same
    handler with the same headers as the entry file; a tab left open across an upgrade asks for a chunk name
    the new build no longer has and gets a 404, never the shell, so the panel shows its chunk error state."""
    (build / "assets" / "data-page-Bx12cd.js").write_text("export const DataPage = 1;")
    entry = await spa.get("/assets/index-abc123.js")
    chunk = await spa.get("/assets/data-page-Bx12cd.js")
    assert chunk.status_code == 200
    assert (
        chunk.headers["cache-control"]
        == entry.headers["cache-control"]
        == "public, max-age=31536000, immutable"
    )
    varying = {"content-length", "etag", "last-modified"}
    assert {k: v for k, v in chunk.headers.items() if k not in varying} == {
        k: v for k, v in entry.headers.items() if k not in varying
    }
    for stale in ("/assets/data-page-OLD999.js", "/assets/pages-Zz00.js", "/assets/sub/area-Q1.js"):
        response = await spa.get(stale)
        assert response.status_code == 404, stale
        assert response.text != INDEX
        assert "immutable" not in response.headers.get("cache-control", "")
        assert not response.headers.get("content-type", "").startswith("text/html")


@pytest.mark.parametrize("path", ["/../secret.txt", "/%2e%2e/secret.txt", "/assets/%2e%2e/%2e%2e/secret.txt"])
async def test_paths_never_leave_the_build_folder(spa: httpx.AsyncClient, path: str) -> None:
    response = await spa.get(path)
    assert "outside the build" not in response.text
    assert response.status_code == 404


@pytest.mark.parametrize("path", ["/%00", "/a/%00b", "/assets/x%00.js"])
async def test_a_path_with_a_nul_byte_is_404_not_500(spa: httpx.AsyncClient, path: str) -> None:
    assert (await spa.get(path)).status_code == 404


async def test_api_and_health_are_not_shadowed(spa: httpx.AsyncClient) -> None:
    assert (await spa.get("/api/system")).json()["name"] == "MIA"
    assert (await spa.get("/healthz")).json() == {"status": "ok"}
    for path in ("/api", "/api/", "/api/does-not-exist", "/api/no-such-page/x"):
        response = await spa.get(path)
        assert response.status_code == 404, path
        assert response.headers["content-type"] == "application/json", path


@pytest.mark.parametrize("path", ["/mcp/", "/mcp/mcp", "/mcp/anything"])
async def test_mcp_stays_exact(spa: httpx.AsyncClient, path: str) -> None:
    # ADR-0027 amendment: only /mcp itself is the MCP endpoint; nothing below it falls back to the SPA.
    assert (await spa.get(path)).status_code == 404


async def test_mcp_endpoint_still_requires_a_bearer_token(spa: httpx.AsyncClient) -> None:
    response = await spa.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"})
    assert response.status_code == 401


def test_panel_dir_comes_from_the_environment(build: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(PANEL_DIR_ENV, str(build))
    paths = {getattr(route, "path", None) for route in create_app().routes}
    assert "/{path:path}" in paths


def test_a_configured_panel_dir_without_a_build_fails_fast(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError, match="panel build not found"):
        create_app(panel_dir=tmp_path / "missing")
