# SPDX-License-Identifier: AGPL-3.0-only

"""The Agents page's token list, revoke and bundle, shared by the panel and MCP (P17.20, R-MCP).

- ``mcp_tab`` is the body of ``GET /api/mcp`` (``getMcpTab``) and of the MCP tool ``tokens_list``: the
  endpoint, every token (active and revoked) and the projects a token can be limited to. Never a token or its
  hash (U-08): ``TokenStore.list`` reads neither.
- ``mcp_tab`` also carries the token presets (``presets``, ``default_preset``; P20.04): the one list in
  ``mia.mcp.tokens.TOKEN_PRESETS`` that the panel form, ``tokens_list`` and ``mia mcp-token create --preset``
  share.
- ``set_agent_grant`` is the body of ``PUT /api/mcp/agent-grant`` (``setAgentGrant``, P21.08): the human's
  local agent grant from the admin setup page, at most the ``setup`` preset. It has no MCP tool (an agent
  never grants itself access); its revoke is ``revoke_token`` with the grant's ID, which ``token_revoke``
  runs.
- ``revoke_token`` is the body of ``POST /api/mcp/tokens/{token_id}/revoke`` (``revokeMcpToken``) and of
  ``token_revoke``: idempotent, it takes effect on the token's next MCP request (401).
- ``bundle_bytes`` is the body of ``GET /api/mcp/bundle`` (``downloadMcpBundle``) and of ``mcp_bundle_get``:
  the deterministic Claude Desktop extension ``mia.mcpb`` (``mia.mcp.mcpb.build_mcpb``), the same bytes
  ``mia mcp-bundle`` writes. It holds no token and no user data.

The models keep their names; P20.04 added ``McpPreset`` and the two preset fields of ``McpTab``; P24.06 added
``McpTokenInfo.last_call_at`` (the token's newest ``mcp_calls`` row, computed when the list is read).
P24.80: the live grant's ``last_call_at`` is the newest call of any helper token (setup-principal ones and
ones the sweep already removed, known by ``HELPER_ID_PREFIX``): the helper's tokens are the local agent's
sessions, so the grant carries their newest call. Field and schema are unchanged.

Token reveal (P17.21, ADR-0045): ``mcp_token_create`` never returns a token. It seals the request (name,
scopes, projects, tables, the user-level tables switch and whether the setup token asked) in the vault under
its ``token_reveal`` link (``seal_token_request``); the link stores only the request's digest. The reveal page
(``mia.panel_api.reveal_page``) reads it back (``open_token_request``), lets the human narrow the scopes and
projects (``narrowed``, never wider) and only then creates the token through ``TokenStore.create`` and shows
it once. A request nobody confirms therefore never leaves a live token behind.

Token expiry (P24.42): every create path (``POST /api/mcp/tokens``, ``mcp_token_create``, the reveal page and
``mia mcp-token create --expires-in-days``) takes ``expires_in_days``, one of ``EXPIRY_DAYS`` or none (never
expires), and turns it into ``TokenStore.create``'s ``ttl`` (``expiry_ttl``). The reveal page lets the human
keep or shorten the agent's asked expiry, never lengthen it and never turn a limited one into never
(``narrowed_expiry``).
"""

import hashlib
import json
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any, Final, Literal

from pydantic import BaseModel, ConfigDict
from sqlalchemy import Engine, func, or_, select

from mia.mcp.mcpb import build_mcpb
from mia.mcp.tokens import (
    DEFAULT_PRESET,
    GRANT_KIND,
    HELPER_ID_PREFIX,
    TOKEN_PRESETS,
    TokenInfo,
    TokenStore,
    endpoint_url,
    grant_local_agent,
)
from mia.state.human_links import sealed_record_id
from mia.state.projects import ProjectStore
from mia.state.schema import mcp_calls
from mia.state.settings import public_url
from mia.vault import Vault, VaultError

__all__ = [
    "BUNDLE_FILE_NAME",
    "BUNDLE_MEDIA_TYPE",
    "EXPIRY_DAYS",
    "ExpiresInDays",
    "McpPreset",
    "McpProjectChoice",
    "McpTab",
    "McpTokenInfo",
    "Scope",
    "TokenRequest",
    "bundle_bytes",
    "expiry_ttl",
    "mcp_tab",
    "narrowed",
    "narrowed_expiry",
    "open_token_request",
    "revoke_token",
    "seal_token_request",
    "set_agent_grant",
    "token_info",
    "token_presets",
]

BUNDLE_FILE_NAME: Final = "mia.mcpb"
BUNDLE_MEDIA_TYPE: Final = "application/zip"
_GROUP: Final = {"token": 0, "grant": 1, "helper": 2}

Scope = Literal["read", "sync", "propose", "memory", "configure", "secrets", "admin"]
ExpiresInDays = Literal[7, 30, 90, 365]
"""The token lifetimes a create path offers (P24.42); none = the token never expires."""
EXPIRY_DAYS: Final[tuple[int, ...]] = (7, 30, 90, 365)


def expiry_ttl(days: int | None) -> timedelta | None:
    """``TokenStore.create``'s ``ttl`` for ``expires_in_days``; ``ValueError`` for a value not offered."""
    if days is None:
        return None
    if isinstance(days, bool) or days not in EXPIRY_DAYS:
        raise ValueError(f"expires_in_days must be one of {', '.join(map(str, EXPIRY_DAYS))} or omitted")
    return timedelta(days=days)


def narrowed_expiry(asked: int | None, chosen: int | None) -> int | None:
    """The expiry the human chose on the reveal page: the asked one or shorter, never longer and never "never"
    when the agent asked for a limit (``ValueError``, the page's 422)."""
    expiry_ttl(chosen)
    if asked is None or (chosen is not None and chosen <= asked):
        return chosen
    raise ValueError(
        f"the agent asked for a token that expires in {asked} days; the page can keep or shorten that only"
    )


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
    """Not revoked and not expired."""
    kind: Literal["token", "helper", "grant"] = "token"
    """``helper``: minted by ``mia agent-header`` for a client's header helper (P21.03); listed in its own
    group with its expiry. ``grant``: the local agent grant the human gave on the admin setup page (P21.08);
    not a bearer, but the scopes and projects the helper mints; revoking it stops the helper and every token
    minted from it."""
    expires_at: str | None = None
    """ISO 8601 UTC; ``None`` = never. An expired token stays listed seven days, then the sweep removes it."""
    last_call_at: str | None = None
    """The newest call of this token in the call log (``mcp_calls``), ISO 8601 UTC; ``None`` = no call yet
    (P24.06). A revoked or expired token keeps its last call."""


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
        kind=token.kind if token.kind in ("helper", "grant") else "token",  # type: ignore[arg-type]
        expires_at=token.expires_at,
        last_call_at=token.last_call_at,
    )


def mcp_tab(engine: Engine) -> McpTab:
    """The endpoint, every token (never the token itself) and the projects a token can be limited to."""
    configured = public_url(engine)
    # the tokens a person made, then the local agent grant (P21.08), then the helper tokens (P21.03), each
    # group oldest first
    tokens = [token_info(t) for t in sorted(TokenStore(engine).list(), key=lambda t: _GROUP.get(t.kind, 0))]
    return McpTab(
        endpoint=endpoint_url(configured),
        public_url=configured,
        tokens=_grant_with_helper_calls(engine, tokens),
        projects=[
            McpProjectChoice(project_id=p.project_id, name=p.name)
            for p in ProjectStore(engine).snapshot().projects
        ],
        presets=token_presets(),
        default_preset=DEFAULT_PRESET,
    )


def _grant_with_helper_calls(engine: Engine, tokens: list[McpTokenInfo]) -> list[McpTokenInfo]:
    """The live grant carries the newest call of any helper token (P24.80); the other rows are unchanged."""
    live = [t for t in tokens if t.kind == GRANT_KIND and t.revoked_at is None]
    if not live:
        return tokens
    grant = max(live, key=lambda t: (t.created_at, t.token_id))
    helpers = [t.token_id for t in tokens if t.kind == "helper"]
    with engine.connect() as conn:
        newest = conn.execute(
            select(func.max(mcp_calls.c.called_at)).where(
                or_(
                    mcp_calls.c.token_id.in_(helpers),
                    mcp_calls.c.token_id.startswith(HELPER_ID_PREFIX, autoescape=True),
                )
            )
        ).scalar_one_or_none()
    rolled = max(filter(None, (grant.last_call_at, newest)), default=None)
    return [t.model_copy(update={"last_call_at": rolled}) if t is grant else t for t in tokens]


def set_agent_grant(
    engine: Engine, scopes: Sequence[str], projects: Sequence[str] | None, *, session_id: str
) -> McpTab:
    """Store or change the local agent grant; ``TokenError`` for a scope outside the setup preset."""
    grant_local_agent(engine, scopes=scopes, projects=projects, session_id=session_id)
    return mcp_tab(engine)


def revoke_token(engine: Engine, token_id: str) -> bool:
    """Revoke a token; ``False`` when it was already revoked. ``TokenError`` for an unknown token."""
    return TokenStore(engine).revoke(token_id)


def bundle_bytes() -> bytes:
    """The ``mia.mcpb`` bytes: deterministic, the same as ``mia mcp-bundle`` writes (no token inside)."""
    with tempfile.TemporaryDirectory(prefix="mia-mcpb-") as folder:
        return build_mcpb(Path(folder) / BUNDLE_FILE_NAME).read_bytes()


# --- token reveal (P17.21) -------------------------------------------------------------------------------


@dataclass(frozen=True)
class TokenRequest:
    """What an agent asked ``mcp_token_create`` for; sealed under the reveal link until the human confirms."""

    name: str
    """Written by the agent: untrusted on the page (S-08)."""
    scopes: tuple[str, ...]
    projects: tuple[str, ...] | None
    """``None``: all projects."""
    tables: tuple[str, ...] | None
    user_level_tables: bool
    setup_token: bool
    """Asked with the setup token: the human's confirmation replaces "not wider than the caller"."""
    expires_in_days: int | None = None
    """The asked lifetime in days (P24.42); ``None``: never expires."""

    def canonical(self) -> str:
        fields: dict[str, Any] = {
            "name": self.name,
            "scopes": list(self.scopes),
            "projects": None if self.projects is None else list(self.projects),
            "tables": None if self.tables is None else list(self.tables),
            "user_level_tables": self.user_level_tables,
            "setup_token": self.setup_token,
        }
        if self.expires_in_days is not None:  # absent when never: a link sealed before P24.42 still opens
            fields["expires_in_days"] = self.expires_in_days
        return json.dumps(
            fields,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        )

    def digest(self) -> str:
        """The hex SHA-256 of the canonical request: the page reveals only what was asked."""
        return hashlib.sha256(self.canonical().encode()).hexdigest()


def seal_token_request(vault: Vault, link_hash: str, request: TokenRequest) -> None:
    """Seal the request under the link's vault record (swept with the link)."""
    vault.put(sealed_record_id(link_hash), request.canonical())


def _strings(value: Any) -> tuple[str, ...] | None:
    if value is None:
        return None
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ValueError("not a list of strings")
    return tuple(value)


def open_token_request(vault: Vault, link_hash: str, digest: str | None) -> TokenRequest | None:
    """The sealed request while it still matches ``digest``; ``None`` when missing, unreadable or changed."""
    record = sealed_record_id(link_hash)
    if digest is None or not vault.exists(record):
        return None
    try:
        data = json.loads(vault.get(record).reveal())
        scopes = _strings(data["scopes"])
        request = TokenRequest(
            name=str(data["name"]),
            scopes=() if scopes is None else scopes,
            projects=_strings(data["projects"]),
            tables=_strings(data["tables"]),
            user_level_tables=bool(data["user_level_tables"]),
            setup_token=bool(data["setup_token"]),
            expires_in_days=data.get("expires_in_days"),
        )
        expiry_ttl(request.expires_in_days)
    except (VaultError, ValueError, KeyError, TypeError):
        return None
    return request if request.digest() == digest else None


def narrowed(
    request: TokenRequest, scopes: Sequence[str], projects: Sequence[str] | None
) -> tuple[tuple[str, ...], tuple[str, ...] | None]:
    """The scopes and projects the human chose, checked to be no wider than the request.

    Raises ``ValueError`` (the page's 422) for no scope, a scope or project the agent did not ask for, or all
    projects when the agent asked for some."""
    chosen = tuple(s for s in request.scopes if s in set(scopes))
    extra = sorted(set(scopes) - set(request.scopes))
    if extra:
        raise ValueError(f"the agent did not ask for {', '.join(extra)}; the page only narrows the request")
    if not chosen:
        raise ValueError("choose at least one permission")
    if projects is None:
        if request.projects is not None:
            raise ValueError("the agent asked for some projects only; choose among them")
        return chosen, None
    picked = tuple(sorted(set(projects)))
    if not picked:
        raise ValueError("choose at least one project, or keep all projects")
    if request.projects is not None:
        outside = [p for p in picked if p not in request.projects]
        if outside:
            raise ValueError(f"the agent did not ask for {', '.join(outside)}; the page can only narrow")
    return chosen, picked
