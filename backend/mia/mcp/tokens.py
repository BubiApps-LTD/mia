# SPDX-License-Identifier: AGPL-3.0-only

"""MCP bearer tokens (P3.02, S-03, ADR-0018, ADR-0027, docs/mcp/server.md#authentication).

- ``TokenStore`` is the service behind the panel MCP tab and ``mia mcp-token``: create, list, revoke.
  A token is ``mia_`` + 43 URL-safe characters (256 random bits). Only its SHA-256 is stored in
  ``state.sqlite`` (``mcp_tokens``); the token itself is returned once by ``create`` and never again (U-08).
- Scopes (ADR-0039, ADR-0045): ``read`` (read tools), ``sync`` (``sync_request``, ``connection_test``),
  ``propose`` (proposals; it also allows what ``sync`` allows), ``memory`` (project memory note writes,
  ADR-0051; it needs ``read`` and implies nothing), ``configure`` (MIA configuration: projects, apps,
  bindings, streams), ``secrets`` (credential-entry links only) and ``admin`` (tokens, OAuth, auth settings,
  backups, retention), any non-empty subset that holds each scope's ``SCOPE_REQUIRES``. There is never an
  ``approve`` scope (U-02).
- Project restriction: all projects (the default; includes portfolio scope) or a non-empty list of existing
  projects (``mcp_token_projects``).
- Table access (P3.09, S-10): every table (the default) or a non-empty allowlist of logical relations
  (``core.ad_campaigns``), and a switch that refuses the user-level tables. The query compiler enforces both
  (``mia.mcp.sandbox.exposure``).
- ``StateTokenVerifier`` is the SDK ``TokenVerifier``: it hashes the presented token and compares it with
  every active stored hash with ``hmac.compare_digest``. Unknown, malformed and revoked tokens get ``None``,
  which the SDK turns into ``401``. The returned ``MiaAccessToken`` carries the token ID (never the token),
  its scopes and its project restriction for the tools.
- Presets (P20.04, X-25): ``TOKEN_PRESETS`` is the one list the panel form, ``GET /api/mcp``,
  ``tokens_list`` and ``mia mcp-token create --preset`` share. ``analyst`` = read, sync, memory; ``setup``
  ("Set up MIA with my agent", the panel form's default ``DEFAULT_PRESET``) adds configure and secrets. No
  preset holds ``propose`` or ``admin``: ad proposals and token management stay a deliberate choice.
- Setup token (P16.14, ADR-0045 M33 option 2): ``SetupTokenStore.issue`` (only ``mia setup-token``) makes
  ``mia_setup_`` + 43 URL-safe characters and stores its SHA-256 in ``setup.token``. One is live at a time (a
  newer one replaces it); it dies ``SETUP_TOKEN_TTL`` after it was issued (never extended by use) or when
  ``setup.completed_at`` is set. The verifier admits it as the bootstrap principal
  (``token_id="setup"``, scopes configure and secrets, all projects, ``bootstrap=True``), which reaches
  only ``BOOTSTRAP_TOOLS`` (``mia.mcp.reader.Caller.require`` and ``MiaMCPServer.call_tool``). No log line
  holds it.
- Demo reads (P21.04, ADR-0058 M33b): the bootstrap principal also reaches ``BOOTSTRAP_DEMO_READS`` while
  ``mia.state.demo.demo_only`` holds (checked by ``MiaMCPServer.call_tool`` on every call); once real data
  could exist a demo read is refused with ``DEMO_REFUSAL``.
- Helper tokens (P21.03, J-33, ADR-0058): ``issue_helper_token`` (only ``mia agent-header``, the command a
  client's ``headersHelper`` / ``http_headers_helper`` runs) makes a new ``mia_`` token on every run, stored
  hash only as ``kind=helper`` and named ``agent-header``, that dies ``HELPER_TOKEN_TTL`` after it was made.
  While setup is open it is a setup-principal token (``setup_principal=1``): the verifier admits it as the
  bootstrap principal, and it also dies when setup completes. Helper tokens stand outside the one-live rule
  of the setup token: neither revokes the other, and several may be live. Once setup is complete the helper
  mints a token of the local agent grant (``local_agent_grant``, P21.08), or nothing. Every token may carry
  an ``expires_at``; at or after it the verifier answers ``None`` (401 with ``WWW-Authenticate``, so the
  client runs its helper again), and ``sweep_expired_tokens`` removes it ``EXPIRED_KEEP`` later.
- Local agent grant (P21.08, ADR-0058): the human allows the local helper agent once on the admin setup page
  (``PUT /api/mcp/agent-grant``, session only). ``grant_local_agent`` stores it as one ``mcp_tokens`` row of
  ``kind=grant`` (scopes, projects, granted at; its ``token_hash`` is ``grant:`` + random hex, never a
  SHA-256, so no bearer ever matches it) and the session that gave it in the ``agent.grant`` setting. Its
  scopes are a non-empty subset of the ``setup`` preset (``GRANT_SCOPES``); ``propose`` and ``admin`` are
  never offered. Granting again while a grant is live changes that grant in place. Once a grant is live the
  helper mints tokens of exactly its scopes and projects (also while setup is still open), and the verifier
  narrows every such token (``kind=helper``, not a setup principal) to the grant on each request, so a
  narrowing applies at once. ``TokenStore.revoke`` of the grant's ID (``token_revoke``, the Agents page)
  revokes it together with every live token minted from it; the next helper run then exits 1 once setup is
  complete.
- ``client_snippets`` builds the ready-to-paste configuration for Claude Code, Cursor, Codex CLI, Gemini
  CLI and VS Code (``code --add-mcp``); it is shown together with the token, once.
- ``first_start_banner`` (P21.02) is the banner the writer logs on each start while setup is open: the
  token-less helper lines of ``helper_client_snippets``, the ``mia setup-token`` pointer, the first sentence
  for the agent (``MIA_TRY=demo`` picks the demo one, ``try_demo``, and names the ``mia-demo`` container and
  server in every line, P24.95) and the SSH-tunnel line; never a token.
- ``local_origin`` (P20.03) is the host-side address of the panel and ``/mcp`` from ``MIA_LOCAL_URL``
  (default ``http://127.0.0.1:8790``): plain ``http`` on a loopback host with an explicit port and nothing
  else (S-09). The container itself always listens on 8790; the variable names the published host port, so
  every link, client line and hint names the port the human and the client really reach.
"""

import hashlib
import hmac
import json
import os
import re
import secrets
import shlex
import uuid
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from typing import TYPE_CHECKING, Any, Final

from sqlalchemy import Connection, Engine, delete, func, insert, select, update
from sqlalchemy.exc import IntegrityError

from mia.state.db import immediate
from mia.state.schema import mcp_calls, mcp_token_projects, mcp_tokens
from mia.state.schema import projects as projects_table
from mia.state.settings import set_setting
from mia.state.setup import setup_completed, store_setup_token, stored_setup_token

if TYPE_CHECKING:
    from mia.mcp.access import MiaAccessToken as MiaAccessToken


def __getattr__(name: str) -> Any:
    """``MiaAccessToken`` on first use (P24.95): importing this module never loads the MCP SDK, so the
    ``agent-header`` helper starts fast; every other importer gets the class as before."""
    if name == "MiaAccessToken":
        from mia.mcp.access import MiaAccessToken

        return MiaAccessToken
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


TOKEN_PREFIX: Final = "mia_"  # noqa: S105 - a format prefix, not a secret
SETUP_TOKEN_PREFIX: Final = "mia_setup_"  # noqa: S105 - a format prefix, not a secret
SETUP_TOKEN_ID: Final = "setup"  # noqa: S105 - the bootstrap principal's token ID, not a secret
SETUP_TOKEN_TTL: Final = timedelta(minutes=60)
SETUP_TOKEN_SCOPES: Final = ("configure", "secrets")
BOOTSTRAP_TOOLS: Final = frozenset(
    {
        "setup_status",
        "setup_step",
        "setup_admin_link",
        "project_create",
        "app_add",
        "sources_catalog",
        "connection_create",
        "connection_credential_link",
        "connection_test",
        "connection_discover",
        "bindings_set",
        "mcp_token_create",
    }
)
"""The only tools the setup token reaches, whatever their usual scope (P16.14); a name not built yet simply
does not exist. Never ``sql_query``, ``sync_request``, a read of synced data, an action tool or an admin tool
other than ``mcp_token_create``."""
BOOTSTRAP_DEMO_READS: Final = frozenset(
    {
        "projects_list",
        "project_resolve",
        "project_overview",
        "catalog_list",
        "catalog_describe",
        "sql_query",
        "sql_page",
        "sync_status",
        "memory_index",
        "memory_read",
        "memory_search",
        "repo_list",
        "repo_tree",
        "repo_search",
        "repo_read",
        "repo_log",
    }
)
"""The read tools the setup principal also reaches, only while ``mia.state.demo.demo_only`` holds, checked on
every call (P21.04, ADR-0058 M33b). Never ``sync_request``, an ``actions_*`` tool or a memory write."""
DEMO_READ_SCOPES: Final = ("read", "memory")
"""The scopes a demo read is checked against (``mia.mcp.reader.Caller.require``)."""
DEMO_REFUSAL: Final = (
    "the setup token reads only the demo data, and this MIA now holds your own data: finish setup on MIA's "
    "page (setup_status names it) and use your agent's own access"
)
BOOTSTRAP_REFUSAL: Final = (
    "the setup token reaches only the setup tools; create an agent token (the panel's Agents page or "
    "mia mcp-token create) for everything else"
)
SETUP_DONE: Final = (
    "setup is complete, so no setup token is issued; create an agent token in the panel's Agents page or "
    "with mia mcp-token create"
)
HELPER_TOKEN_TTL: Final = timedelta(hours=12)
"""How long a token minted by ``mia agent-header`` lives (P21.03, the research proposal of ADR-0058)."""
HELPER_TOKEN_NAME: Final = "agent-header"  # noqa: S105 - a token's display name, not a secret
EXPIRED_KEEP: Final = timedelta(days=7)
"""How long an expired token stays listed before the writer's sweep removes it (P21.03)."""
TOKEN_KINDS: Final = ("token", "helper")
HELPER_ID_PREFIX: Final = "hlp_"
"""The ID prefix of a ``kind=helper`` token (P24.80); other tokens start ``tok_``. ``mcp_calls`` keeps the ID
after ``sweep_expired_tokens`` removed the row, so the prefix still says the call was the local agent's."""
GRANT_KIND: Final = "grant"
"""The ``mcp_tokens.kind`` of the local agent grant row (P21.08); never a bearer, never made by ``create``."""
GRANT_NAME: Final = "Local agent (agent-header)"
GRANT_SETTING: Final = "agent.grant"
"""Settings key: the grant ID, the panel session that gave or last changed it and when (P21.08)."""
_GRANT_HASH_PREFIX: Final = "grant:"
HELPER_NO_GRANT: Final = "approve this agent on MIA's page first (setup is complete and no agent is approved)"
SCOPES: Final = ("read", "sync", "propose", "memory", "configure", "secrets", "admin")
SCOPE_REQUIRES: Final = {"memory": ("read",)}
"""Scopes a token may hold only together with others (ADR-0051, P18.12): ``memory`` needs ``read``."""


@dataclass(frozen=True)
class TokenPreset:
    """A named set of scopes the token form and the CLI offer (P20.04); scopes in ``SCOPES`` order."""

    preset_id: str
    label: str
    scopes: tuple[str, ...]


TOKEN_PRESETS: Final = (
    TokenPreset("analyst", "Analyst", ("read", "sync", "memory")),
    TokenPreset("setup", "Set up MIA with my agent", ("read", "sync", "memory", "configure", "secrets")),
)
DEFAULT_PRESET: Final = "setup"
"""The preset the panel's token form starts on: an owner who accepts the defaults can set MIA up (X-25)."""
GRANT_SCOPES: Final = next(p.scopes for p in TOKEN_PRESETS if p.preset_id == "setup")
"""The most a local agent grant may hold, the ``setup`` preset (P21.08): a scope is removed, never added."""


def preset_scopes(preset_id: str) -> tuple[str, ...]:
    """The scopes of a preset; ``TokenError`` for an unknown preset."""
    for preset in TOKEN_PRESETS:
        if preset.preset_id == preset_id:
            return preset.scopes
    names = ", ".join(p.preset_id for p in TOKEN_PRESETS)
    raise TokenError(f"unknown preset: {preset_id}; allowed: {names}")


DEFAULT_PORT: Final = 8790
DEFAULT_LOCAL_ORIGIN: Final = f"http://127.0.0.1:{DEFAULT_PORT}"
LOCAL_ENDPOINT: Final = f"{DEFAULT_LOCAL_ORIGIN}/mcp"
"""The default install's MCP address (the public site documents it); a running MIA uses ``local_endpoint``."""
LOCAL_URL_ENV: Final = "MIA_LOCAL_URL"
LOCAL_URL_ERROR: Final = (
    "MIA_LOCAL_URL must be http://127.0.0.1:<port> (loopback only; remote access uses the public URL "
    "over HTTPS)"
)
_LOCAL_URL = re.compile(r"http://(127\.0\.0\.1|localhost|\[::1\]):([0-9]{1,5})/?", re.ASCII)
CODEX_TOKEN_ENV: Final = "MIA_MCP_TOKEN"  # noqa: S105 - an env variable name
_TOKEN_SHAPE = re.compile(r"mia_[A-Za-z0-9_-]{43}")
_SETUP_SHAPE = re.compile(r"mia_setup_[A-Za-z0-9_-]{43}")
_NAME_MAX = 80
_RELATION = re.compile(r"[a-z_][a-z0-9_]*\.[a-z_][a-z0-9_]*")


class TokenError(ValueError):
    """A token request the store refuses (bad name, scope, project or unknown token ID)."""


@dataclass(frozen=True)
class TokenInfo:
    """What the panel lists about a token: never the token, never its hash."""

    token_id: str
    name: str
    scopes: tuple[str, ...]
    projects: tuple[str, ...] | None  # None = all projects
    created_at: str
    revoked_at: str | None
    tables: tuple[str, ...] | None = None  # None = every table
    user_level_tables: bool = True
    kind: str = "token"
    """``token`` (panel, CLI, reveal page) or ``helper`` (``mia agent-header``, P21.03)."""
    expires_at: str | None = None
    """ISO 8601 UTC; ``None`` = never."""
    expired: bool = False
    """The expiry has passed (at the time the list was read)."""
    last_call_at: str | None = None
    """The newest ``mcp_calls.called_at`` of the token (P24.06); ``None`` = no call yet. Read from the call
    log in one grouped query, never stored on the token."""

    @property
    def active(self) -> bool:
        return self.revoked_at is None and not self.expired


@dataclass(frozen=True)
class IssuedToken:
    """The result of ``create``: the only moment the token itself exists outside the client."""

    info: TokenInfo
    token: str

    def __repr__(self) -> str:  # never print the token by accident (S-01)
        return f"IssuedToken(info={self.info!r}, token='***')"


def _utcnow() -> datetime:
    return datetime.now(UTC)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _scopes(values: Iterable[str]) -> tuple[str, ...]:
    chosen = set(values)
    unknown = sorted(chosen - set(SCOPES))
    if unknown:
        raise TokenError(f"unknown scope(s): {', '.join(unknown)}; allowed: {', '.join(SCOPES)}")
    if not chosen:
        raise TokenError("a token needs at least one scope")
    for scope, needs in SCOPE_REQUIRES.items():
        missing = [n for n in needs if scope in chosen and n not in chosen]
        if missing:
            raise TokenError(f"the {scope} scope needs the {' and '.join(missing)} scope; add it")
    return tuple(s for s in SCOPES if s in chosen)


def _tables(values: Iterable[str] | None) -> tuple[str, ...] | None:
    if values is None:
        return None
    chosen = sorted({str(v).strip().lower() for v in values})
    if not chosen:
        raise TokenError("a table allowlist needs at least one table")
    from mia.mcp.sandbox.precheck import SCHEMAS  # here, not at import: the helper never loads the sandbox

    for relation in chosen:
        if _RELATION.fullmatch(relation) is None or relation.partition(".")[0] not in SCHEMAS:
            raise TokenError(
                f"not a table name: {relation}; use <schema>.<table> with one of {', '.join(sorted(SCHEMAS))}"
            )
    return tuple(chosen)


def _name(value: str) -> str:
    name = value.strip() if isinstance(value, str) else ""
    if not name or len(name) > _NAME_MAX or any(ord(c) < 32 for c in name):
        raise TokenError(f"the token name must be 1-{_NAME_MAX} printable characters")
    return name


def checked_request(
    name: str, scopes: Iterable[str], tables: Iterable[str] | None
) -> tuple[str, tuple[str, ...], tuple[str, ...] | None]:
    """The name, scopes and table allowlist as ``TokenStore.create`` would store them; ``TokenError`` for a
    value it would refuse (P17.21: ``mcp_token_create`` checks a request before it makes a reveal link)."""
    return _name(name), _scopes(scopes), _tables(tables)


class GrantChangedError(TokenError):
    """The local agent grant a helper token was to be minted from was revoked or replaced meanwhile."""


class TokenStore:
    """Create, list and revoke MCP bearer tokens in ``state.sqlite``."""

    def __init__(self, engine: Engine, *, clock: Callable[[], datetime] | None = None) -> None:
        self._engine = engine
        self._clock = clock or (lambda: _utcnow())

    def create(
        self,
        name: str,
        *,
        scopes: Iterable[str] = ("read",),
        projects: Iterable[str] | None = None,
        tables: Iterable[str] | None = None,
        user_level_tables: bool = True,
        ttl: timedelta | None = None,
        kind: str = "token",
        setup_principal: bool = False,
        grant_id: str | None = None,
    ) -> IssuedToken:
        """Issue a token; ``projects=None`` means all projects, otherwise a non-empty list of project IDs.

        ``tables=None`` means every table, otherwise a non-empty allowlist of ``<schema>.<table>`` names;
        ``user_level_tables=False`` refuses the user-level tables to this token (S-10). ``ttl=None`` makes a
        token that never expires; ``kind`` is ``token`` or ``helper`` (P21.03). ``setup_principal`` is for
        ``issue_helper_token`` only: the token authenticates as the setup principal while setup is open.
        ``grant_id`` is for ``issue_helper_token`` only too: the token is stored only while that local
        agent grant is still the live one, checked in the inserting transaction (``GrantChangedError``
        otherwise), so a revoke between the helper's grant read and its insert leaves no token behind
        (P21 review r1).
        """
        clean_name = _name(name)
        clean_scopes = _scopes(scopes)
        clean_tables = _tables(tables)
        if not isinstance(user_level_tables, bool):
            raise TokenError("user_level_tables must be true or false")
        if kind not in TOKEN_KINDS:
            raise TokenError(f"unknown token kind: {kind}; allowed: {', '.join(TOKEN_KINDS)}")
        if ttl is not None and ttl <= timedelta(0):
            raise TokenError("a token lifetime must be positive")
        restricted = None if projects is None else tuple(sorted(set(projects)))
        if restricted is not None and not restricted:
            raise TokenError("a project-restricted token needs at least one project")
        token = TOKEN_PREFIX + secrets.token_urlsafe(32)
        # P24.80: a helper token's ID says so, so its calls stay the local agent's after the sweep removes it
        token_id = f"{HELPER_ID_PREFIX if kind == 'helper' else 'tok_'}{uuid.uuid4().hex[:16]}"
        now = self._clock()
        created_at = _iso(now)
        expires_at = None if ttl is None else _iso(now + ttl)
        # P20 review r1: the project check reads before the insert writes; IMMEDIATE waits for another
        # writer instead of failing on a stale WAL snapshot (SQLITE_BUSY_SNAPSHOT)
        with immediate(self._engine).begin() as conn:
            if grant_id is not None:
                live = _live_grant(conn)
                if live is None or live.grant_id != grant_id:
                    raise GrantChangedError(f"the local agent grant {grant_id} is no longer live")
            if restricted is not None:
                known = set(
                    conn.execute(
                        select(projects_table.c.project_id).where(projects_table.c.project_id.in_(restricted))
                    ).scalars()
                )
                missing = [p for p in restricted if p not in known]
                if missing:
                    raise TokenError(f"unknown project(s): {', '.join(missing)}")
            try:
                conn.execute(
                    insert(mcp_tokens).values(
                        token_id=token_id,
                        name=clean_name,
                        token_hash=hash_token(token),
                        scopes=json.dumps(list(clean_scopes)),
                        all_projects=1 if restricted is None else 0,
                        created_at=created_at,
                        revoked_at=None,
                        tables=None if clean_tables is None else json.dumps(list(clean_tables)),
                        user_level_tables=1 if user_level_tables else 0,
                        expires_at=expires_at,
                        kind=kind,
                        setup_principal=1 if setup_principal else 0,
                    )
                )
                if restricted is not None:
                    conn.execute(
                        insert(mcp_token_projects),
                        [{"token_id": token_id, "project_id": p} for p in restricted],
                    )
            except IntegrityError as exc:  # pragma: no cover - 256 random bits do not collide
                raise TokenError("token could not be stored") from exc
        info = TokenInfo(
            token_id,
            clean_name,
            clean_scopes,
            restricted,
            created_at,
            None,
            clean_tables,
            user_level_tables,
            kind,
            expires_at,
        )
        return IssuedToken(info=info, token=token)

    def list(self) -> list[TokenInfo]:
        """Every token, active and revoked, oldest first."""
        with self._engine.connect() as conn:
            rows = conn.execute(
                select(
                    mcp_tokens.c.token_id,
                    mcp_tokens.c.name,
                    mcp_tokens.c.scopes,
                    mcp_tokens.c.all_projects,
                    mcp_tokens.c.created_at,
                    mcp_tokens.c.revoked_at,
                    mcp_tokens.c.tables,
                    mcp_tokens.c.user_level_tables,
                    mcp_tokens.c.kind,
                    mcp_tokens.c.expires_at,
                ).order_by(mcp_tokens.c.created_at, mcp_tokens.c.token_id)
            ).all()
            bound = _projects_by_token(conn.execute(select(mcp_token_projects)).all())
            # P24.06: the last call per token, one grouped query over the audit (ISO text sorts by time)
            last_call = {
                token_id: called_at
                for token_id, called_at in conn.execute(
                    select(mcp_calls.c.token_id, func.max(mcp_calls.c.called_at))
                    .where(mcp_calls.c.token_id.is_not(None))
                    .group_by(mcp_calls.c.token_id)
                ).all()
            }
        now = _iso(self._clock())
        return [
            TokenInfo(
                r.token_id,
                r.name,
                tuple(json.loads(r.scopes)),
                None if r.all_projects else tuple(bound.get(r.token_id, ())),
                r.created_at,
                r.revoked_at,
                None if r.tables is None else tuple(json.loads(r.tables)),
                bool(r.user_level_tables),
                r.kind,
                r.expires_at,
                r.expires_at is not None and now >= r.expires_at,
                last_call.get(r.token_id),
            )
            for r in rows
        ]

    def revoke(self, token_id: str) -> bool:
        """Revoke a token; ``False`` when it was already revoked. Takes effect on the next request."""
        with immediate(self._engine).begin() as conn:  # reads, then writes (P20 review r1)
            row = conn.execute(
                select(mcp_tokens.c.revoked_at, mcp_tokens.c.kind).where(mcp_tokens.c.token_id == token_id)
            ).one_or_none()
            if row is None:
                raise TokenError(f"unknown token {token_id}")
            if row.revoked_at is not None:
                return False
            now = _iso(self._clock())
            conn.execute(update(mcp_tokens).where(mcp_tokens.c.token_id == token_id).values(revoked_at=now))
            if row.kind == GRANT_KIND:
                # P21.08: the grant goes with every live token minted from it, so a later grant revives none
                conn.execute(
                    update(mcp_tokens)
                    .where(
                        mcp_tokens.c.kind == "helper",
                        mcp_tokens.c.setup_principal == 0,
                        mcp_tokens.c.revoked_at.is_(None),
                    )
                    .values(revoked_at=now)
                )
        return True

    def verify(self, token: str) -> "MiaAccessToken | None":
        from mia.mcp.access import MiaAccessToken

        """The access token for a presented bearer token, or ``None`` (unknown, malformed, revoked or
        expired; a setup-principal helper token also once setup is complete)."""
        if not isinstance(token, str) or _TOKEN_SHAPE.fullmatch(token) is None:
            return None
        presented = hash_token(token)
        with self._engine.connect() as conn:
            rows = conn.execute(
                select(
                    mcp_tokens.c.token_id,
                    mcp_tokens.c.token_hash,
                    mcp_tokens.c.scopes,
                    mcp_tokens.c.all_projects,
                    mcp_tokens.c.tables,
                    mcp_tokens.c.user_level_tables,
                    mcp_tokens.c.expires_at,
                    mcp_tokens.c.setup_principal,
                    mcp_tokens.c.kind,
                ).where(mcp_tokens.c.revoked_at.is_(None), mcp_tokens.c.kind != GRANT_KIND)
            ).all()
            match = None
            for row in rows:  # compare with every active hash, no early exit (ADR-0027)
                if hmac.compare_digest(row.token_hash, presented) and match is None:
                    match = row
            if match is None:
                return None
            # ISO 8601 UTC text with the same format compares in time order
            if match.expires_at is not None and _iso(self._clock()) >= match.expires_at:
                return None
            restricted = None
            if not match.all_projects:
                restricted = sorted(
                    conn.execute(
                        select(mcp_token_projects.c.project_id).where(
                            mcp_token_projects.c.token_id == match.token_id
                        )
                    ).scalars()
                )
            scopes = list(json.loads(match.scopes))
            if match.kind == "helper" and not match.setup_principal:
                # a token minted from the local agent grant: never wider than the grant as it stands now
                narrowed = _within_grant(_live_grant(conn), scopes, restricted)
                if narrowed is None:
                    return None
                scopes, restricted = narrowed
        if match.setup_principal:
            if setup_completed(self._engine):
                return None
            return MiaAccessToken(
                token=SETUP_TOKEN_ID,
                client_id=SETUP_TOKEN_ID,
                token_id=SETUP_TOKEN_ID,
                scopes=list(SETUP_TOKEN_SCOPES),
                projects=None,
                bootstrap=True,
                setup_hash=match.token_hash,
                audit_id=match.token_id,  # P24.96: the local agent's call, audited under its helper ID
            )
        return MiaAccessToken(
            token=match.token_id,
            client_id=match.token_id,
            token_id=match.token_id,
            scopes=scopes,
            projects=restricted,
            tables=None if match.tables is None else list(json.loads(match.tables)),
            user_level_tables=bool(match.user_level_tables),
        )


def live_setup_helper_hash(engine: Engine, token_hash: str, *, now: datetime | None = None) -> bool:
    """Whether ``token_hash`` is a live setup-principal helper token: unrevoked, unexpired, setup open."""
    moment = _iso(now if now is not None else _utcnow())
    with engine.connect() as conn:
        rows = conn.execute(
            select(mcp_tokens.c.token_hash, mcp_tokens.c.expires_at).where(
                mcp_tokens.c.setup_principal == 1, mcp_tokens.c.revoked_at.is_(None)
            )
        ).all()
    found = False
    for row in rows:  # no early exit (ADR-0027)
        unexpired = row.expires_at is None or moment < row.expires_at
        if hmac.compare_digest(row.token_hash, token_hash) and unexpired:
            found = True
    return found and not setup_completed(engine)


def live_setup_principal(engine: Engine, token_hash: str, *, now: datetime | None = None) -> bool:
    """Whether the setup-principal token with this SHA-256 is live: the ``mia setup-token`` token or a
    helper setup token (P21.03). P16.15's page and ``setup_admin_link`` accept either."""
    live = SetupTokenStore(engine, clock=(lambda: now) if now is not None else None).live_hash()
    if live is not None and hmac.compare_digest(live, token_hash):
        return True
    return live_setup_helper_hash(engine, token_hash, now=now)


def sweep_expired_tokens(engine: Engine, *, now: datetime | None = None) -> int:
    """Delete the tokens whose expiry passed ``EXPIRED_KEEP`` ago (the writer's sweep, P21.03); their count.

    ``mcp_calls`` keeps the token ID text, so the audit still names the call's token."""
    cutoff = _iso((now if now is not None else _utcnow()) - EXPIRED_KEEP)
    with immediate(engine).begin() as conn:
        gone = list(
            conn.execute(
                select(mcp_tokens.c.token_id).where(
                    mcp_tokens.c.expires_at.is_not(None), mcp_tokens.c.expires_at <= cutoff
                )
            ).scalars()
        )
        if gone:
            conn.execute(delete(mcp_token_projects).where(mcp_token_projects.c.token_id.in_(gone)))
            conn.execute(delete(mcp_tokens).where(mcp_tokens.c.token_id.in_(gone)))
    return len(gone)


@dataclass(frozen=True)
class AgentGrant:
    """The local agent grant the human gave on the admin setup page (P21.08): the helper's token scopes."""

    scopes: tuple[str, ...]
    projects: tuple[str, ...] | None  # None = all projects
    grant_id: str = ""
    granted_at: str = ""


def _live_grant(conn: Connection) -> AgentGrant | None:
    row = conn.execute(
        select(mcp_tokens.c.token_id, mcp_tokens.c.scopes, mcp_tokens.c.all_projects, mcp_tokens.c.created_at)
        .where(mcp_tokens.c.kind == GRANT_KIND, mcp_tokens.c.revoked_at.is_(None))
        .order_by(mcp_tokens.c.created_at.desc(), mcp_tokens.c.token_id)
        .limit(1)
    ).one_or_none()
    if row is None:
        return None
    projects = None
    if not row.all_projects:
        projects = tuple(
            sorted(
                conn.execute(
                    select(mcp_token_projects.c.project_id).where(
                        mcp_token_projects.c.token_id == row.token_id
                    )
                ).scalars()
            )
        )
    return AgentGrant(tuple(json.loads(row.scopes)), projects, row.token_id, row.created_at)


def _within_grant(
    grant: AgentGrant | None, scopes: list[str], projects: list[str] | None
) -> tuple[list[str], list[str] | None] | None:
    """A grant token's scopes and projects cut down to the live grant; ``None`` when nothing is left."""
    if grant is None:
        return None
    kept = {s for s in scopes if s in grant.scopes}
    for scope, needs in SCOPE_REQUIRES.items():
        if scope in kept and not all(n in kept for n in needs):
            kept.discard(scope)
    if not kept:
        return None
    if grant.projects is None:
        within = projects
    elif projects is None:
        within = list(grant.projects)
    else:
        within = sorted(set(projects) & set(grant.projects))
    if within is not None and not within:
        return None
    return [s for s in SCOPES if s in kept], within


def local_agent_grant(engine: Engine) -> AgentGrant | None:
    """The live local agent grant (P21.08), ``None`` while none exists or after its revoke.

    The one lookup ``issue_helper_token`` uses."""
    with engine.connect() as conn:
        return _live_grant(conn)


def grant_scopes(values: Iterable[str]) -> tuple[str, ...]:
    """The scopes of a grant request in canonical order; ``TokenError`` for one outside ``GRANT_SCOPES``."""
    chosen = set(values)
    extra = sorted(chosen - set(GRANT_SCOPES))
    if extra:
        raise TokenError(
            f"the local agent grant holds only the setup preset's permissions ({', '.join(GRANT_SCOPES)}); "
            f"{', '.join(extra)} is not offered"
        )
    return _scopes(chosen)


def grant_local_agent(
    engine: Engine,
    *,
    scopes: Iterable[str],
    projects: Iterable[str] | None,
    session_id: str,
    clock: Callable[[], datetime] | None = None,
) -> AgentGrant:
    """Store the local agent grant the human gave on the admin setup page (P21.08), or change the live one.

    ``scopes`` is a non-empty subset of ``GRANT_SCOPES`` (``TokenError`` otherwise, and nothing is stored);
    ``projects=None`` means all projects. The grant keeps its ID; tokens already minted from it follow the
    change on their next request (never wider than they were minted)."""
    clean = grant_scopes(scopes)
    restricted = None if projects is None else tuple(sorted(set(projects)))
    if restricted is not None and not restricted:
        raise TokenError("a project-restricted grant needs at least one project")
    now = _iso((clock or _utcnow)())
    with immediate(engine).begin() as conn:
        if restricted is not None:
            known = set(
                conn.execute(
                    select(projects_table.c.project_id).where(projects_table.c.project_id.in_(restricted))
                ).scalars()
            )
            missing = [p for p in restricted if p not in known]
            if missing:
                raise TokenError(f"unknown project(s): {', '.join(missing)}")
        live = _live_grant(conn)
        values = {"scopes": json.dumps(list(clean)), "all_projects": 1 if restricted is None else 0}
        if live is None:
            grant_id = f"grant_{uuid.uuid4().hex[:16]}"
            conn.execute(
                insert(mcp_tokens).values(
                    token_id=grant_id,
                    name=GRANT_NAME,
                    token_hash=_GRANT_HASH_PREFIX + secrets.token_hex(32),
                    created_at=now,
                    revoked_at=None,
                    tables=None,
                    user_level_tables=1,
                    expires_at=None,
                    kind=GRANT_KIND,
                    setup_principal=0,
                    **values,
                )
            )
            granted_at = now
        else:
            grant_id, granted_at = live.grant_id, live.granted_at
            conn.execute(update(mcp_tokens).where(mcp_tokens.c.token_id == grant_id).values(**values))
            conn.execute(delete(mcp_token_projects).where(mcp_token_projects.c.token_id == grant_id))
        if restricted is not None:
            conn.execute(
                insert(mcp_token_projects), [{"token_id": grant_id, "project_id": p} for p in restricted]
            )
    set_setting(engine, GRANT_SETTING, {"grant_id": grant_id, "session_id": session_id, "changed_at": now})
    return AgentGrant(clean, restricted, grant_id, granted_at)


_HELPER_GRANT_TRIES: Final = 3


class HelperRefusedError(TokenError):
    """``mia agent-header`` mints nothing: setup is complete and no local agent grant exists (exit 1)."""


def issue_helper_token(engine: Engine, *, clock: Callable[[], datetime] | None = None) -> IssuedToken:
    """A new token for the client's header helper (P21.03, ADR-0058); ``HelperRefusedError`` if none may be.

    A live local agent grant (P21.08): a token of exactly that grant, whether setup is open or not. No grant
    and setup open: a setup-principal token. No grant and setup complete: ``HelperRefusedError``. Either way
    it lives ``HELPER_TOKEN_TTL`` and is ``kind=helper``; it never revokes another token."""
    store = TokenStore(engine, clock=clock)
    for _ in range(_HELPER_GRANT_TRIES):
        grant = local_agent_grant(engine)
        if grant is None and not setup_completed(engine):
            return store.create(
                HELPER_TOKEN_NAME,
                scopes=SETUP_TOKEN_SCOPES,
                ttl=HELPER_TOKEN_TTL,
                kind="helper",
                setup_principal=True,
            )
        if grant is None:
            raise HelperRefusedError(HELPER_NO_GRANT)
        try:
            # P21 review r1: stored only while this grant is still live, in the inserting transaction
            return store.create(
                HELPER_TOKEN_NAME,
                scopes=grant.scopes,
                projects=grant.projects,
                ttl=HELPER_TOKEN_TTL,
                kind="helper",
                grant_id=grant.grant_id,
            )
        except GrantChangedError:
            continue  # revoked or replaced meanwhile: decide again from the grant as it stands now
    raise HelperRefusedError(HELPER_NO_GRANT)


def _projects_by_token(rows: Iterable[object]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for row in rows:
        out.setdefault(row.token_id, []).append(row.project_id)  # type: ignore[attr-defined]
    return {k: sorted(v) for k, v in out.items()}


@dataclass(frozen=True)
class IssuedSetupToken:
    """The result of ``SetupTokenStore.issue``: printed once by ``mia setup-token``, never logged."""

    token: str
    expires_at: datetime

    def __repr__(self) -> str:  # never print the token by accident (S-01)
        return f"IssuedSetupToken(token='***', expires_at={self.expires_at.isoformat()})"


class SetupTokenStore:
    """Issue and verify the one live setup token (P16.14); only its SHA-256 is stored."""

    def __init__(self, engine: Engine, *, clock: Callable[[], datetime] | None = None) -> None:
        self._engine = engine
        self._clock = clock

    def _now(self) -> datetime:
        return (self._clock or _utcnow)()

    def issue(self) -> IssuedSetupToken:
        """A new setup token; the previous one stops working. ``TokenError`` once setup is complete."""
        if setup_completed(self._engine):
            raise TokenError(SETUP_DONE)
        token = SETUP_TOKEN_PREFIX + secrets.token_urlsafe(32)
        issued_at = self._now()
        expires_at = issued_at + SETUP_TOKEN_TTL
        store_setup_token(self._engine, hash_token(token), issued_at, expires_at)
        return IssuedSetupToken(token=token, expires_at=expires_at)

    def live_hash(self) -> str | None:
        """The SHA-256 of the live setup token, ``None`` when none is live (expired, replaced by nothing yet,
        or setup complete). P16.15: an ``admin_setup`` link carries the hash of the token that made it, and
        its page opens only while that token is still the live one."""
        stored = stored_setup_token(self._engine)
        if stored is None or self._now() >= stored.expires_at or setup_completed(self._engine):
            return None
        return stored.token_hash

    def verify(self, token: str) -> "MiaAccessToken | None":
        from mia.mcp.access import MiaAccessToken

        """The bootstrap principal for the live setup token, else ``None`` (401)."""
        if not isinstance(token, str) or _SETUP_SHAPE.fullmatch(token) is None:
            return None
        stored = stored_setup_token(self._engine)
        if stored is None or not hmac.compare_digest(stored.token_hash, hash_token(token)):
            return None
        if self._now() >= stored.expires_at or setup_completed(self._engine):
            return None
        return MiaAccessToken(
            token=SETUP_TOKEN_ID,
            client_id=SETUP_TOKEN_ID,
            token_id=SETUP_TOKEN_ID,
            scopes=list(SETUP_TOKEN_SCOPES),
            projects=None,
            bootstrap=True,
            setup_hash=stored.token_hash,
        )


class StateTokenVerifier:
    """SDK ``TokenVerifier`` over the tokens in ``state.sqlite``; admits nothing until the state is open.

    A ``mia_setup_`` token is checked against the live setup token (P16.14), every other one against
    ``mcp_tokens``."""

    def __init__(self, engine: Callable[[], Engine | None]) -> None:
        self._engine = engine

    async def verify_token(self, token: str) -> "MiaAccessToken | None":
        import anyio.to_thread

        engine = self._engine()
        if engine is None:
            return None
        if isinstance(token, str) and token.startswith(SETUP_TOKEN_PREFIX):
            setup = await anyio.to_thread.run_sync(SetupTokenStore(engine).verify, token)
            if setup is not None:
                return setup
            # a panel token is mia_ + 43 random characters, so 1 in 64**6 starts with setup_; its own hash
            # table decides it, so the fallback widens nothing
        return await anyio.to_thread.run_sync(TokenStore(engine).verify, token)


class LocalUrlError(ValueError):
    """``MIA_LOCAL_URL`` is not a plain-http loopback origin with a port; startup stops (S-09)."""


@lru_cache(maxsize=16)
def _parse_local_url(value: str) -> str:
    match = _LOCAL_URL.fullmatch(value)
    if match is None or not 1 <= int(match.group(2)) <= 65535:
        raise LocalUrlError(LOCAL_URL_ERROR)
    return f"http://{match.group(1)}:{int(match.group(2))}"


def local_origin(environ: Mapping[str, str] | None = None) -> str:
    """The panel's host-side origin from ``MIA_LOCAL_URL``, without a trailing slash (P20.03).

    Unset or empty means ``http://127.0.0.1:8790``. Accepted: ``http``, host exactly ``127.0.0.1``,
    ``localhost`` or ``[::1]``, an ASCII port 1 to 65535, at most one trailing slash; no user info, path,
    query or fragment. Anything else raises ``LocalUrlError`` (``create_app`` checks it at startup).
    """
    env = os.environ if environ is None else environ
    value = env.get(LOCAL_URL_ENV, "").strip(" ")
    return _parse_local_url(value) if value else DEFAULT_LOCAL_ORIGIN


def local_endpoint(environ: Mapping[str, str] | None = None) -> str:
    """The MCP address on the loopback interface: ``<local_origin>/mcp``."""
    return f"{local_origin(environ)}/mcp"


def endpoint_url(public_url: str | None) -> str:
    """The MCP URL a client uses: the public URL when set (HTTPS, S-09), else the local loopback address."""
    return f"{public_url.rstrip('/')}/mcp" if public_url else local_endpoint()


def client_snippets(url: str, token: str) -> Mapping[str, str]:
    """Ready-to-paste configuration per client (the shapes proven in SP-08, ADR-0027)."""
    header = f"Authorization: Bearer {token}"
    servers = {"mcpServers": {"mia": {"url": url, "headers": {"Authorization": f"Bearer {token}"}}}}
    gemini = {"mcpServers": {"mia": {"httpUrl": url, "headers": {"Authorization": f"Bearer {token}"}}}}
    vscode = {"name": "mia", "type": "http", "url": url, "headers": {"Authorization": f"Bearer {token}"}}
    return {
        "claude_code": (
            f"claude mcp add --transport http mia {shlex.quote(url)} --header {shlex.quote(header)}"
        ),
        "cursor": "# .cursor/mcp.json\n" + json.dumps(servers, indent=2),
        "codex": (
            f"# ~/.codex/config.toml\n[mcp_servers.mia]\nurl = {json.dumps(url)}\n"
            f'bearer_token_env_var = "{CODEX_TOKEN_ENV}"\n\n'
            f"# shell profile\nexport {CODEX_TOKEN_ENV}={shlex.quote(token)}"
        ),
        "gemini_cli": "# .gemini/settings.json\n" + json.dumps(gemini, indent=2),
        "vscode": f"code --add-mcp {shlex.quote(json.dumps(vscode))}",
    }


CONTAINER: Final = "mia"
"""The container name of a persistent install (P20.03), and the MCP server name its client lines use."""
DEMO_CONTAINER: Final = "mia-demo"
"""The name the throwaway demo line runs under (``docker run --rm --name mia-demo ... -e MIA_TRY=demo``,
P21.07): it runs beside a real install, so its banner names this container and server (P24.95)."""


def helper_command(container: str = CONTAINER) -> str:
    """The header helper a local client runs (P21.03): ``docker exec <container> agent-header``."""
    return f"docker exec {container} agent-header"


HELPER_COMMAND: Final = helper_command()
"""The header helper a local client runs (P21.03): the container is named ``mia`` (P20.03)."""


def helper_client_config(url: str, command: str = HELPER_COMMAND) -> Mapping[str, Any]:
    """The token-less client configurations (P21.03, J-33): no token, the client runs ``command``.

    ``claude_code``: the JSON object for ``claude mcp add-json mia '<object>'`` (``type``, ``url`` and the
    ``headersHelper`` command string). ``codex``: the ``[mcp_servers.mia]`` table of ``~/.codex/config.toml``;
    ``http_headers_helper`` is a command string (verified against the installed Codex CLI, which refuses a
    list or a table). Both clients read one JSON object of header names and values from the helper's
    stdout."""
    return {
        "claude_code": {"type": "http", "url": url, "headersHelper": command},
        "codex": {"url": url, "http_headers_helper": command},
    }


def helper_client_snippets(
    url: str, command: str = HELPER_COMMAND, *, server: str = CONTAINER
) -> Mapping[str, str]:
    """Ready-to-paste lines for ``helper_client_config``: the Claude Code command and the Codex TOML block,
    under the MCP server name ``server`` (``mia``; the throwaway demo's ``mia-demo``, P24.95)."""
    config = helper_client_config(url, command)
    return {
        "claude_code": f"claude mcp add-json {server} {shlex.quote(json.dumps(config['claude_code']))}",
        "codex": (
            f"# ~/.codex/config.toml\n[mcp_servers.{server}]\nurl = {json.dumps(url)}\n"
            f"http_headers_helper = {json.dumps(command)}"
        ),
    }


BANNER_LOGGER: Final = "mia.banner"
"""The logger of the first-start banner (P21.02): ``docker logs mia`` shows it."""
TRY_ENV: Final = "MIA_TRY"
TRY_ERROR: Final = "MIA_TRY must be demo or unset"


class TryModeError(ValueError):
    """``MIA_TRY`` is neither ``demo`` nor unset; startup stops (P21.02)."""


def try_demo(environ: Mapping[str, str] | None = None) -> bool:
    """Whether this container is the throwaway demo (``MIA_TRY=demo``, P21.02, P21.07).

    Unset or empty means a persistent install. Any other value raises ``TryModeError`` (``create_app`` checks
    it at startup). It changes only the first-start banner: its first sentence and, since P24.95, the
    container and server name ``mia-demo`` in its lines.
    """
    value = (os.environ if environ is None else environ).get(TRY_ENV, "")
    if value not in ("", "demo"):
        raise TryModeError(TRY_ERROR)
    return value == "demo"


def first_start_banner(origin: str, *, demo: bool = False) -> str:
    """The first-start banner (P21.02, AS-2, M33 option 2): where the panel is, one line per client, the
    first sentence for the agent and the remote path. It never holds a token: Claude Code and Codex run the
    ``agent-header`` helper (P21.03), the other clients get theirs from ``mia setup-token``. English, ASCII,
    at most 20 lines of at most 160 characters. ``origin`` is ``local_origin()``.
    """
    # P24.95: the throwaway demo runs beside a real install as ``mia-demo``; its lines name that container
    container = DEMO_CONTAINER if demo else CONTAINER
    snippets = helper_client_snippets(f"{origin}/mcp", helper_command(container), server=container)
    port = origin.rsplit(":", 1)[1]
    codex = [f"  {line}" for line in snippets["codex"].splitlines() if not line.startswith("# ")]
    lines = [
        f"MIA is running. Panel: {origin}",
        "Connect your agent (no token to copy):",
        "Claude Code, run:",
        f"  {snippets['claude_code']}",
        "Codex, add to ~/.codex/config.toml:",
        *codex,
        f"Others (Cursor, Gemini CLI, VS Code): `docker exec {container} mia setup-token` prints a 60-minute "
        "token and your line.",
    ]
    if demo:
        lines.append('Then tell your agent: "Set up MIA with the demo data."')
    else:
        lines += [
            'Then tell your agent: "Set up MIA with my apps."',
            "To try the demo first, use the throwaway container in docs/operations/deployment.md; it never "
            "touches this install.",
        ]
    lines += [
        f"On a remote server? On your computer run: ssh -L {port}:127.0.0.1:{port} <server>",
        "  then see docs/operations/remote-access.md.",
        "Named the container differently? Use that name in the lines above.",
    ]
    return "\n".join(lines)
