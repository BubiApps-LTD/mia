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
- ``client_snippets`` builds the ready-to-paste configuration for Claude Code, Cursor, Codex CLI and Gemini
  CLI; it is shown together with the token, once.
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
from typing import Final

import anyio.to_thread
from mcp.server.auth.provider import AccessToken
from sqlalchemy import Engine, insert, select, update
from sqlalchemy.exc import IntegrityError

from mia.mcp.sandbox.precheck import SCHEMAS
from mia.state.db import immediate
from mia.state.schema import mcp_token_projects, mcp_tokens
from mia.state.schema import projects as projects_table
from mia.state.setup import setup_completed, store_setup_token, stored_setup_token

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
BOOTSTRAP_REFUSAL: Final = (
    "the setup token reaches only the setup tools; create an agent token (the panel's Agents page or "
    "mia mcp-token create) for everything else"
)
SETUP_DONE: Final = (
    "setup is complete, so no setup token is issued; create an agent token in the panel's Agents page or "
    "with mia mcp-token create"
)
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


class MiaAccessToken(AccessToken):
    """The SDK access token plus the token's project restriction; ``token`` holds the token ID only."""

    token_id: str
    projects: list[str] | None = None  # None = all projects (portfolio scope included)
    tables: list[str] | None = None  # None = every table; else the allowlist of logical relations
    user_level_tables: bool = True  # False = the user-level tables are refused (S-10)
    bootstrap: bool = False  # True = the setup token: only BOOTSTRAP_TOOLS admit it (P16.14)
    setup_hash: str | None = None
    """The setup token only: the SHA-256 of the very token that authenticated the request, so a link it makes
    is bound to that token and dies with it, even when a newer token replaced it meanwhile (P16.15)."""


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

    @property
    def active(self) -> bool:
        return self.revoked_at is None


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


class TokenStore:
    """Create, list and revoke MCP bearer tokens in ``state.sqlite``."""

    def __init__(self, engine: Engine, *, clock: Callable[[], datetime] | None = None) -> None:
        self._engine = engine
        self._clock = clock or (lambda: datetime.now(UTC))

    def create(
        self,
        name: str,
        *,
        scopes: Iterable[str] = ("read",),
        projects: Iterable[str] | None = None,
        tables: Iterable[str] | None = None,
        user_level_tables: bool = True,
    ) -> IssuedToken:
        """Issue a token; ``projects=None`` means all projects, otherwise a non-empty list of project IDs.

        ``tables=None`` means every table, otherwise a non-empty allowlist of ``<schema>.<table>`` names;
        ``user_level_tables=False`` refuses the user-level tables to this token (S-10).
        """
        clean_name = _name(name)
        clean_scopes = _scopes(scopes)
        clean_tables = _tables(tables)
        if not isinstance(user_level_tables, bool):
            raise TokenError("user_level_tables must be true or false")
        restricted = None if projects is None else tuple(sorted(set(projects)))
        if restricted is not None and not restricted:
            raise TokenError("a project-restricted token needs at least one project")
        token = TOKEN_PREFIX + secrets.token_urlsafe(32)
        token_id = f"tok_{uuid.uuid4().hex[:16]}"
        created_at = _iso(self._clock())
        # P20 review r1: the project check reads before the insert writes; IMMEDIATE waits for another
        # writer instead of failing on a stale WAL snapshot (SQLITE_BUSY_SNAPSHOT)
        with immediate(self._engine).begin() as conn:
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
            token_id, clean_name, clean_scopes, restricted, created_at, None, clean_tables, user_level_tables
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
                ).order_by(mcp_tokens.c.created_at, mcp_tokens.c.token_id)
            ).all()
            bound = _projects_by_token(conn.execute(select(mcp_token_projects)).all())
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
            )
            for r in rows
        ]

    def revoke(self, token_id: str) -> bool:
        """Revoke a token; ``False`` when it was already revoked. Takes effect on the next request."""
        with immediate(self._engine).begin() as conn:  # reads, then writes (P20 review r1)
            row = conn.execute(
                select(mcp_tokens.c.revoked_at).where(mcp_tokens.c.token_id == token_id)
            ).one_or_none()
            if row is None:
                raise TokenError(f"unknown token {token_id}")
            if row.revoked_at is not None:
                return False
            conn.execute(
                update(mcp_tokens)
                .where(mcp_tokens.c.token_id == token_id)
                .values(revoked_at=_iso(self._clock()))
            )
        return True

    def verify(self, token: str) -> MiaAccessToken | None:
        """The access token for a presented bearer token, or ``None`` (unknown, malformed or revoked)."""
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
                ).where(mcp_tokens.c.revoked_at.is_(None))
            ).all()
            match = None
            for row in rows:  # compare with every active hash, no early exit (ADR-0027)
                if hmac.compare_digest(row.token_hash, presented) and match is None:
                    match = row
            if match is None:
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
        return MiaAccessToken(
            token=match.token_id,
            client_id=match.token_id,
            token_id=match.token_id,
            scopes=list(json.loads(match.scopes)),
            projects=restricted,
            tables=None if match.tables is None else list(json.loads(match.tables)),
            user_level_tables=bool(match.user_level_tables),
        )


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

    def verify(self, token: str) -> MiaAccessToken | None:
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

    async def verify_token(self, token: str) -> AccessToken | None:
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
    }
