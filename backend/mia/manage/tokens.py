# SPDX-License-Identifier: AGPL-3.0-only

"""The Agents page's token list, revoke and bundle, shared by the panel and MCP (P17.20, R-MCP).

- ``mcp_tab`` is the body of ``GET /api/mcp`` (``getMcpTab``) and of the MCP tool ``tokens_list``: the
  endpoint, every token (active and revoked) and the projects a token can be limited to. Never a token or its
  hash (U-08): ``TokenStore.list`` reads neither.
- ``mcp_tab`` also carries the token presets (``presets``, ``default_preset``; P20.04): the one list in
  ``mia.mcp.tokens.TOKEN_PRESETS`` that the panel form, ``tokens_list`` and ``mia mcp-token create --preset``
  share.
- ``revoke_token`` is the body of ``POST /api/mcp/tokens/{token_id}/revoke`` (``revokeMcpToken``) and of
  ``token_revoke``: idempotent, it takes effect on the token's next MCP request (401).
- ``bundle_bytes`` is the body of ``GET /api/mcp/bundle`` (``downloadMcpBundle``) and of ``mcp_bundle_get``:
  the deterministic Claude Desktop extension ``mia.mcpb`` (``mia.mcp.mcpb.build_mcpb``), the same bytes
  ``mia mcp-bundle`` writes. It holds no token and no user data.

The models keep their names; P20.04 added ``McpPreset`` and the two preset fields of ``McpTab``.
"""

import tempfile
from pathlib import Path
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict
from sqlalchemy import Engine

from mia.mcp.mcpb import build_mcpb
from mia.mcp.tokens import DEFAULT_PRESET, TOKEN_PRESETS, TokenInfo, TokenStore, endpoint_url
from mia.state.projects import ProjectStore
from mia.state.settings import public_url

__all__ = [
    "BUNDLE_FILE_NAME",
    "BUNDLE_MEDIA_TYPE",
    "McpPreset",
    "McpProjectChoice",
    "McpTab",
    "McpTokenInfo",
    "Scope",
    "bundle_bytes",
    "mcp_tab",
    "revoke_token",
    "token_info",
    "token_presets",
]

BUNDLE_FILE_NAME: Final = "mia.mcpb"
BUNDLE_MEDIA_TYPE: Final = "application/zip"

Scope = Literal["read", "sync", "propose", "memory", "configure", "secrets", "admin"]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class McpProjectChoice(_Body):
    project_id: str
    name: str


class McpPreset(_Body):
    """A token preset the create form offers (P20.04): a name and its scopes in canonical order."""

    id: str
    label: str
    scopes: list[Scope]


def token_presets() -> list[McpPreset]:
    """``TOKEN_PRESETS`` as the panel and ``tokens_list`` show them."""
    return [
        McpPreset(id=p.preset_id, label=p.label, scopes=list(p.scopes))  # type: ignore[arg-type]
        for p in TOKEN_PRESETS
    ]


class McpTokenInfo(_Body):
    """A token as the panel lists it: never the token, never its hash."""

    token_id: str
    name: str
    scopes: list[Scope]
    projects: list[str] | None
    """``None``: all projects (portfolio scope included)."""
    tables: list[str] | None
    """``None``: every table; else the allowlist of ``<schema>.<table>`` names."""
    user_level_tables: bool
    created_at: str
    revoked_at: str | None
    active: bool


class McpTab(_Body):
    endpoint: str
    public_url: str | None
    tokens: list[McpTokenInfo]
    projects: list[McpProjectChoice]
    presets: list[McpPreset]
    """The token presets (P20.04); the panel's checkboxes are the third, custom choice."""
    default_preset: str
    """The preset the create form starts on: ``setup``, so the defaults can set MIA up (X-25)."""


def token_info(token: TokenInfo) -> McpTokenInfo:
    """A stored token's metadata (no token, no hash)."""
    return McpTokenInfo(
        token_id=token.token_id,
        name=token.name,
        scopes=list(token.scopes),  # type: ignore[arg-type]  # TokenStore admits only SCOPES
        projects=None if token.projects is None else list(token.projects),
        tables=None if token.tables is None else list(token.tables),
        user_level_tables=token.user_level_tables,
        created_at=token.created_at,
        revoked_at=token.revoked_at,
        active=token.active,
    )


def mcp_tab(engine: Engine) -> McpTab:
    """The endpoint, every token (never the token itself) and the projects a token can be limited to."""
    configured = public_url(engine)
    return McpTab(
        endpoint=endpoint_url(configured),
        public_url=configured,
        tokens=[token_info(t) for t in TokenStore(engine).list()],
        projects=[
            McpProjectChoice(project_id=p.project_id, name=p.name)
            for p in ProjectStore(engine).snapshot().projects
        ],
        presets=token_presets(),
        default_preset=DEFAULT_PRESET,
    )


def revoke_token(engine: Engine, token_id: str) -> bool:
    """Revoke a token; ``False`` when it was already revoked. ``TokenError`` for an unknown token."""
    return TokenStore(engine).revoke(token_id)


def bundle_bytes() -> bytes:
    """The ``mia.mcpb`` bytes: deterministic, the same as ``mia mcp-bundle`` writes (no token inside)."""
    with tempfile.TemporaryDirectory(prefix="mia-mcpb-") as folder:
        return build_mcpb(Path(folder) / BUNDLE_FILE_NAME).read_bytes()
