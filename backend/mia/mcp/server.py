# SPDX-License-Identifier: AGPL-3.0-only

"""The MCP server mounted into the FastAPI app (P3.01, ADR-0027, docs/mcp/server.md).

- ``MCPServer`` (SDK ``mcp`` 2.x) with ``streamable_http_app(streamable_http_path="/mcp", stateless_http=True,
  json_response=True)``; ``mia.app.create_app`` routes the exact path ``/mcp`` to it and runs
  ``session_manager.run()`` in its lifespan. One endpoint serves the 2025-06-18/2025-11-25 ``initialize``
  handshake and the 2026-07-28 stateless envelope (``server/discover``).
- Authentication (S-03) goes through the SDK ``TokenVerifier`` hook with ``AuthSettings(resource_server_url=
  None)``, so no OAuth metadata is published before P10. ``mia.app.create_app`` passes
  ``mia.mcp.tokens.StateTokenVerifier`` (panel-issued, hash-only tokens, P3.02); a server built without a
  verifier admits nothing: the endpoint answers 401 to every request.
- ``tools/list`` is ordered by tool name whatever the registration order, and the list methods carry a
  ``ttlMs`` cache hint with a private scope (a token may see a different list).
- The server instructions (P3.03, docs/mcp/instructions.md) are rendered from the packaged
  ``instructions.md.j2`` with the registered tool names per scope (P16.17); the SDK returns them in the
  ``initialize`` result and in ``server/discover``. ``instructions:lint`` keeps the committed snapshot
  ``instructions.md`` method-only, under 4,000 characters (first 512 self-contained) and the ten headings.
- The read tools (P3.07, ``mia.mcp.read_tools``) and the resources (P3.08, ``mia.mcp.resources``) are
  registered when a ``ReadService`` is given; ``mia.app.create_app`` always gives one. The six method prompts
  (P3.08, D-11) are always registered. ``prompts/list``, ``resources/list`` and ``resources/templates/list``
  are ordered by name, like ``tools/list``.
- ``source_query_ga4`` (P5.02, ``mia.mcp.ga4_tool``) is registered when a ``Ga4QueryService`` is given;
  ``mia.app.create_app`` always gives one.
- ``sync_request`` (P8.02, ``mia.mcp.sync_tool``) is registered when a ``SyncRequestService`` is given;
  ``mia.app.create_app`` always gives one.
- The five repo tools (P8.03, ``mia.mcp.repo_tools``) are registered when a ``RepoToolService`` is given;
  ``mia.app.create_app`` always gives one.
- The five proposal tools (P9.01, ``mia.mcp.action_tools``) are registered when an ``ActionToolService`` is
  given; ``mia.app.create_app`` always gives one. None of them approves or executes (U-02).
- Host/Origin validation (DNS rebinding) is always on: loopback hosts plus the configured public URL
  (``server.public_url``, https only, S-09).
- Step-up (P16.07, ADR-0045): a 2026-07-28 ``tools/call`` names its tool in the ``Mcp-Name`` header, so
  ``ScopeStepUp`` (inside the SDK's authentication, before dispatch and after the Host/Origin check) answers
  HTTP 403 ``WWW-Authenticate: Bearer error="insufficient_scope", scope="<needed>"`` when the token lacks
  the tool's scope (``mia.mcp.tools.TOOL_SCOPES``); ``mia.oauth.server.protect_mcp`` adds
  ``resource_metadata`` when OAuth is on. A call without the headers (2025 era) is not classified from its
  body: the tool's own ``Caller.require`` answers with the same text as a tool error. A token without
  ``propose`` gets the propose tools' human-page refusal (``no_propose_refusal``, P24.79) both ways. A demo
  read of the setup principal (``BOOTSTRAP_DEMO_READS``, P21.04) passes through: ``call_tool`` decides it
  on every call.
- The guide resources ``mia://guide/setup``, ``mia://guide/tools``, ``mia://guide/source/{source_id}`` and
  the setup prompts ``setup`` (P21.05), ``connect_source`` and ``first_question`` (P16.16,
  ``mia.mcp.guide``) are always registered; their text is generated from the live tool registry,
  ``TOOL_SCOPES``, the setup wizard and each ``connector.yaml`` when read.
- ``setup_status`` and ``setup_step`` (P16.13, ``mia.mcp.setup_tools``) are registered when a
  ``SetupToolService`` is given; ``mia.app.create_app`` always gives one. They run the wizard's shared steps
  (``mia.manage.setup``).
- ``human_step_link`` (P17.01, ``mia.mcp.human_tools``) is registered when a ``HumanStepService`` is given;
  ``mia.app.create_app`` always gives one. It returns a human-only step's panel page and performs nothing.
- ``sources_catalog`` (P17.02, ``mia.mcp.source_tools``) is registered when a ``SourceToolService`` is given;
  ``mia.app.create_app`` always gives one. It serves the panel's source cards (``mia.manage.sources``).
- the memory read tools (P18.11, ``mia.mcp.memory_tools``) are registered when a ``MemoryToolService`` is
  given; ``mia.app.create_app`` always gives one.
- the memory write tools (P18.13, ``mia.mcp.memory_write_tools``) are registered when a
  ``MemoryWriteToolService`` is given; ``mia.app.create_app`` always gives one.
- Asking the human (P16.09, ``mia.mcp.elicit``): a tool may return an ``InputRequiredResult`` with one URL or
  form request when the call declares that elicitation mode; ``requestState`` carries only the link ID,
  sealed under a key derived from the master key (``state_key``). The audit row records ``input_required``
  with the request key (the link purpose), never the link.
- Pasted secrets (P16.12, ``mia.mcp.secret_guard``): before dispatch every string argument is scanned for
  a connector's ``secret_pattern``, a PEM private key and MIA's own token shapes; a match refuses the call
  (the tool never runs), audits each holding argument as ``[redacted]`` and registers the value with the
  log redactor. A person's key given to an erasure tool (``person_purge``, P17.30) is audited only as its
  hash prefix and registered with the log redactor (``mask_personal``).
- Arguments (P24.86, ``mia.mcp.arguments``): after the secret-paste refusal and the setup-token gate, an
  argument the tool's ``inputSchema`` does not declare is refused by name (closest name, missing required
  ones, everything the tool takes); an argument validation error is rewritten to one sentence per error that
  names the argument and its type, never the raw pydantic text. The published ``inputSchema`` is unchanged.
- Audit (P3.12, ``mia.mcp.audit``): every ``tools/call``, refused or failed calls included, is written to
  ``mcp_calls`` with its token ID, argument summary, duration, row count and error. The row is written off
  the event loop after the call; a failing audit write is logged and never changes the agent's result.
"""

import json
import logging
import re
import time
from collections.abc import Callable
from functools import cache, partial
from importlib.resources import files
from typing import Any, Final

import anyio.to_thread
from mcp.server.auth.middleware.auth_context import auth_context_var, get_access_token
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from mcp.server.auth.provider import AccessToken, TokenVerifier
from mcp.server.auth.settings import AuthSettings
from mcp.server.caching import CacheableMethod, CacheHint
from mcp.server.context import ServerRequestContext
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecurityMiddleware, TransportSecuritySettings
from mcp.types import (
    CallToolResult,
    InputRequiredResult,
    ListToolsResult,
    PaginatedRequestParams,
    Prompt,
    Resource,
    ResourceTemplate,
    TextContent,
    Tool,
)
from pydantic import AnyHttpUrl, ValidationError
from sqlalchemy import Engine
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from mia import __version__
from mia.mcp.action_tools import PROPOSE_SCOPE, ActionToolService, register_action_tools
from mia.mcp.admin_tools import (
    ActivityToolService,
    AuditToolService,
    OAuthToolService,
    OpsToolService,
    SettingsToolService,
    TokenToolService,
    register_activity_tools,
    register_admin_tools,
    register_audit_tools,
    register_oauth_tools,
    register_ops_tools,
    register_token_tools,
)
from mia.mcp.arguments import explain, refuse_unknown
from mia.mcp.audit import AuditLog
from mia.mcp.connection_tools import ConnectionToolService, register_connection_tools
from mia.mcp.elicit import input_required_note, state_security
from mia.mcp.ga4_tool import Ga4QueryService, register_ga4_tool
from mia.mcp.guide import register_guide
from mia.mcp.human_tools import HumanStepService, no_propose_refusal, page_origin, register_human_tools
from mia.mcp.memory_tools import MemoryToolService, register_memory_tools
from mia.mcp.memory_write_tools import MemoryWriteToolService, register_memory_write_tools
from mia.mcp.project_tools import ProjectToolService, register_project_tools
from mia.mcp.read_tools import register_read_tools
from mia.mcp.reader import PORTFOLIO, Caller, ReadError, ReadService
from mia.mcp.repo_tools import RepoToolService, register_repo_tools
from mia.mcp.resources import register_prompts, register_resources
from mia.mcp.secret_guard import SECRET_REFUSAL, mask_personal, redact_arguments
from mia.mcp.setup_tools import SetupToolService, register_setup_tools
from mia.mcp.source_tools import SourceToolService, register_source_tools
from mia.mcp.sync_tool import SyncRequestService, register_sync_tool
from mia.mcp.tokens import (
    BOOTSTRAP_DEMO_READS,
    BOOTSTRAP_REFUSAL,
    BOOTSTRAP_TOOLS,
    DEMO_READ_SCOPES,
    DEMO_REFUSAL,
    MiaAccessToken,
    endpoint_url,
    local_endpoint,
)
from mia.mcp.tools import TOOL_SCOPES
from mia.mcp.unassigned_tools import UnassignedToolService, register_unassigned_tools
from mia.state.demo import demo_only, demo_projects, holds_non_demo_data, only_demo_projects

MCP_PATH = "/mcp"
DEMO_PORTFOLIO_REFUSAL: Final = "the portfolio scope needs a token for all projects"
SERVER_NAME = "mia"
LOCAL_ISSUER_URL = "http://127.0.0.1"
LOCAL_HOSTS = ("127.0.0.1:*", "localhost:*", "[::1]:*")
LOCAL_ORIGINS = ("http://127.0.0.1:*", "http://localhost:*", "http://[::1]:*")
LIST_TTL_MS = 60_000
"""How long a client may reuse a list result. Short: per-token tool allowlists (P3.09) can change it."""
LIST_CACHE_HINTS: dict[CacheableMethod, CacheHint] = {
    "tools/list": CacheHint(ttl_ms=LIST_TTL_MS, scope="private"),
    "prompts/list": CacheHint(ttl_ms=LIST_TTL_MS, scope="private"),
    "resources/list": CacheHint(ttl_ms=LIST_TTL_MS, scope="private"),
    "resources/templates/list": CacheHint(ttl_ms=LIST_TTL_MS, scope="private"),
}


INSTRUCTIONS_FILE = "instructions.md"
INSTRUCTIONS_TEMPLATE = "instructions.md.j2"


def render_instructions() -> str:
    """The server instructions rendered from ``mia/mcp/instructions.md.j2`` (P16.17).

    Since P21.05 the template has no placeholder: the per-scope tool list left it for the pointer to
    ``mia://guide/tools``, which lists every live tool with its scope (P16.16), so the text stays under the
    4,000-character cap. ``mia dev instructions --write`` writes the result to the committed
    ``instructions.md`` snapshot that ``instructions:lint`` reads; ``test_mcp_instructions.py`` checks that
    the two are equal.
    """
    text = files("mia.mcp").joinpath(INSTRUCTIONS_TEMPLATE).read_text(encoding="utf-8")
    if "{{" in text or "}}" in text:
        raise ValueError(f"{INSTRUCTIONS_TEMPLATE}: unknown placeholder left after rendering")
    return text


@cache
def load_instructions() -> str:
    """The server instructions the agent receives: the render of the packaged template (P16.17)."""
    return render_instructions()


class NoTokens:
    """``TokenVerifier`` that admits no token: the fail-closed default of ``build_server``."""

    async def verify_token(self, token: str) -> AccessToken | None:
        return None


logger = logging.getLogger(__name__)

AuditSource = Callable[[], AuditLog | None]
"""Gives the audit log, or ``None`` while the state is not open (the call is then not recorded)."""
EngineSource = Callable[[], Engine | None]
"""Gives the ``state.sqlite`` engine, or ``None`` while the state is not open (then no demo read)."""


def _token_id() -> str | None:
    """The ID the audit records: a setup-principal helper token's own ID (P24.96), else the token ID."""
    token = get_access_token()
    if token is None:
        return None
    return getattr(token, "audit_id", None) or getattr(token, "token_id", None)


def _row_count(result: CallToolResult | InputRequiredResult) -> int | None:
    structured = getattr(result, "structured_content", None)
    if isinstance(structured, dict) and isinstance(structured.get("rows_shown"), int):
        return int(structured["rows_shown"])
    return None


def _error_text(result: CallToolResult | InputRequiredResult) -> str | None:
    if isinstance(result, InputRequiredResult):
        return input_required_note(result)  # the request key (link purpose), never the link (P16.09)
    if not result.is_error:
        return None
    text = " ".join(c.text for c in result.content if isinstance(c, TextContent))
    return text or "error"


def _audited_project(arguments: dict[str, Any]) -> str | None:
    """The call's ``project`` argument for the audit row (P24.03, X-23), only when the token may read it.

    ``AuditLog.record`` then keeps it only if it names an existing project; ``portfolio`` is no project.
    """
    project = arguments.get("project")
    if not isinstance(project, str) or not project or project == PORTFOLIO:
        return None
    token = get_access_token()
    allowed = getattr(token, "projects", ()) if isinstance(token, MiaAccessToken) else ()
    if allowed is not None and project not in allowed:
        return None
    return project


class MiaMCPServer(MCPServer):
    """``MCPServer`` with deterministic list methods (ordered by name) and audited tool calls."""

    audit: AuditSource | None = None
    state_engine: EngineSource | None = None

    async def call_tool(
        self, name: str, arguments: dict[str, Any], context: Context[Any, Any] | None = None
    ) -> CallToolResult | InputRequiredResult:
        started = time.perf_counter()
        token_id = _token_id()
        redacted = redact_arguments(arguments)
        if redacted is not None:  # a pasted secret: refused before dispatch, audited as [redacted] (P16.12)
            refusal = CallToolResult(content=[TextContent(type="text", text=SECRET_REFUSAL)], is_error=True)
            await self._audit(name, redacted, token_id, started, None, SECRET_REFUSAL)
            return refusal
        # P17.30: a person's key is audited only as its hash prefix (and kept out of the logs)
        audited = mask_personal(name, arguments) or arguments
        token = get_access_token()
        demo_read: MiaAccessToken | None = None
        if getattr(token, "bootstrap", False) and name not in BOOTSTRAP_TOOLS:
            # P16.14: the setup token reaches only the setup tools, refused before dispatch; P21.04: plus the
            # demo reads while the install holds only demo data, checked on every call
            demo_read, denied = await self._demo_read(name, token, arguments)
            if demo_read is None:
                await self._audit(name, audited, token_id, started, None, denied)
                raise ToolError(denied)
        elif token is not None and name in TOOL_SCOPES and not Caller.of(token).may_call(name):
            # P25.22: a tool the token is not listed answers the scope refusal before its arguments are read,
            # the same text as the step-up 403 (ScopeStepUp) and the tool's own check
            denied = await anyio.to_thread.run_sync(scope_refusal, self, Caller.of(token), name)
            await self._audit(name, audited, token_id, started, None, denied)
            raise ToolError(denied)
        tool = self._tool_manager.get_tool(name)
        schema: dict[str, Any] = tool.parameters if tool is not None else {}
        unknown = refuse_unknown(name, schema, arguments) if tool is not None else None
        if unknown is not None:  # P24.86: an unknown argument is refused by name, never dropped
            await self._audit(name, audited, token_id, started, None, unknown)
            raise ToolError(unknown)
        marker = auth_context_var.set(AuthenticatedUser(demo_read)) if demo_read is not None else None
        try:
            result = await super().call_tool(name, arguments, context)
        except ToolError as exc:
            if isinstance(exc.__cause__, ValidationError) and str(exc).startswith(
                f"Error executing tool {name}: "
            ):
                # P24.86: argument validation, named in plain words instead of the raw pydantic text
                explained = explain(name, exc.__cause__, schema, arguments)
                await self._audit(name, audited, token_id, started, None, explained)
                raise ToolError(explained) from exc.__cause__
            await self._audit(name, audited, token_id, started, None, str(exc) or type(exc).__name__)
            raise
        except Exception as exc:
            await self._audit(name, audited, token_id, started, None, str(exc) or type(exc).__name__)
            raise
        finally:
            if marker is not None:
                auth_context_var.reset(marker)
        if demo_read is not None and demo_read.projects is None and not await self._still_demo_portfolio():
            # P21 review r1 (P21-R2-1): a project the owner created while the portfolio read ran may be in
            # the result; drop it, refuse as for any token restricted to projects (U-09)
            await self._audit(name, audited, token_id, started, None, DEMO_PORTFOLIO_REFUSAL)
            raise ToolError(DEMO_PORTFOLIO_REFUSAL)
        await self._audit(name, audited, token_id, started, _row_count(result), _error_text(result))
        return result

    async def _still_demo_portfolio(self) -> bool:
        """After a setup-principal ``portfolio`` read: the install still holds only demo data and projects."""
        engine = self.state_engine() if self.state_engine is not None else None
        if engine is None:
            return False
        if not await anyio.to_thread.run_sync(demo_only, engine):
            return False
        return bool(await anyio.to_thread.run_sync(only_demo_projects, engine))

    async def _demo_read(
        self, name: str, token: AccessToken | None, arguments: dict[str, Any]
    ) -> tuple[MiaAccessToken | None, str]:
        """The setup principal's token for one demo read (P21.04), or ``None`` and the refusal text.

        Admitted only for a ``BOOTSTRAP_DEMO_READS`` tool while ``demo_only`` holds; the copy carries the
        ``read`` and ``memory`` scopes and ``demo_reads`` for this call only, restricted to the projects in
        ``demo.projects``, or for all projects (``portfolio`` included) while every project is a demo
        project (P21.11, ``only_demo_projects``) and the call asks for ``project="portfolio"``; ``call_tool``
        re-checks that after such a call and drops its result when a project appeared meanwhile (P21 review
        r1). Every other call keeps the explicit demo allowlist, so a project created while it runs is never
        listed. A demo read refused once real data could exist names the way on (``DEMO_REFUSAL``); any other
        refusal is the setup token's usual.
        """
        engine = self.state_engine() if self.state_engine is not None else None
        if engine is None or not isinstance(token, MiaAccessToken):
            return None, BOOTSTRAP_REFUSAL
        if name not in BOOTSTRAP_DEMO_READS:
            return None, BOOTSTRAP_REFUSAL
        if await anyio.to_thread.run_sync(demo_only, engine):
            # P21 review r1: only the projects mia demo created; a project the owner added (a private note,
            # no connector) stays out of reach (U-09). P21.11: while every project is a demo project the copy
            # keeps all-projects access, so ``portfolio`` reads the demo; one more project lists it again
            # P21 review r1 (P21-R2-1): only a portfolio read drops the allowlist, and call_tool re-checks it
            allowed: list[str] | None = None
            portfolio = arguments.get("project") == PORTFOLIO and token.projects is None
            # P24.95: whether a portfolio read is admitted now, so projects_list reports what the path allows
            reachable = token.projects is None and await anyio.to_thread.run_sync(only_demo_projects, engine)
            if not portfolio or not reachable:
                demo = await anyio.to_thread.run_sync(demo_projects, engine)
                allowed = sorted(demo if token.projects is None else demo & set(token.projects))
            update = {
                "scopes": list(DEMO_READ_SCOPES),
                "demo_reads": True,
                "projects": allowed,
                "demo_portfolio": reachable,
            }
            return token.model_copy(update=update), ""
        if await anyio.to_thread.run_sync(holds_non_demo_data, engine):
            return None, DEMO_REFUSAL
        return None, BOOTSTRAP_REFUSAL

    async def _audit(
        self,
        name: str,
        arguments: dict[str, Any],
        token_id: str | None,
        started: float,
        row_count: int | None,
        error: str | None,
    ) -> None:
        log = self.audit() if self.audit is not None else None
        if log is None:
            return
        project = _audited_project(arguments)
        duration_ms = round((time.perf_counter() - started) * 1000)
        try:
            await anyio.to_thread.run_sync(
                partial(
                    log.record,
                    tool=name,
                    arguments=arguments,
                    token_id=token_id,
                    duration_ms=duration_ms,
                    row_count=row_count,
                    error=error,
                    project=project,
                )
            )
        except Exception:
            logger.exception("could not write the MCP audit row for tool %r", name)

    async def list_tools(self) -> list[Tool]:
        """The whole registry, ordered by name: what the docs, the guide and ``mcp:parity`` read."""
        return sorted(await super().list_tools(), key=lambda tool: tool.name)

    async def tools_for(self, token: AccessToken | None) -> list[Tool]:
        """The ``tools/list`` a token is served (P25.22, ADR-0065): the registry's tools ``Caller.may_call``
        admits, the same decision the call-time scope check makes. No token lists nothing (S-03); the setup
        principal sees the demo reads only while the install holds only demo data (P21.04)."""
        if token is None:
            return []
        caller = Caller.of(token)
        demo_open = False
        if caller.bootstrap:
            engine = self.state_engine() if self.state_engine is not None else None
            demo_open = engine is not None and bool(await anyio.to_thread.run_sync(demo_only, engine))
        return [t for t in await self.list_tools() if caller.may_call(t.name, demo_open=demo_open)]

    async def _handle_list_tools(
        self, ctx: ServerRequestContext[Any], params: PaginatedRequestParams | None
    ) -> ListToolsResult:
        return ListToolsResult(tools=await self.tools_for(get_access_token()))

    async def list_prompts(self) -> list[Prompt]:
        return sorted(await super().list_prompts(), key=lambda prompt: prompt.name)

    async def list_resources(self) -> list[Resource]:
        return sorted(await super().list_resources(), key=lambda resource: str(resource.uri))

    async def list_resource_templates(self) -> list[ResourceTemplate]:
        return sorted(await super().list_resource_templates(), key=lambda t: t.uri_template)


def build_server(
    token_verifier: TokenVerifier | None = None,
    reader: ReadService | None = None,
    audit: AuditSource | None = None,
    ga4: Ga4QueryService | None = None,
    sync: SyncRequestService | None = None,
    repos: RepoToolService | None = None,
    actions: ActionToolService | None = None,
    connections: ConnectionToolService | None = None,
    setup: SetupToolService | None = None,
    human: HumanStepService | None = None,
    sources: SourceToolService | None = None,
    projects: ProjectToolService | None = None,
    unassigned: UnassignedToolService | None = None,
    settings: SettingsToolService | None = None,
    audit_tools: AuditToolService | None = None,
    activity_tools: ActivityToolService | None = None,
    token_tools: TokenToolService | None = None,
    oauth_tools: OAuthToolService | None = None,
    ops_tools: OpsToolService | None = None,
    memory: MemoryToolService | None = None,
    memory_writes: MemoryWriteToolService | None = None,
    state_key: Callable[[], bytes | None] | None = None,
    state_engine: EngineSource | None = None,
) -> MiaMCPServer:
    """The MIA MCP server with its instructions and the bearer hook on (no verifier = no token admitted).

    ``audit`` gives the ``mcp_calls`` log (P3.12); ``mia.app.create_app`` always passes one. ``state_key``
    gives the master key the ``requestState`` sealing key is derived from (P16.09, ``mia.mcp.elicit``), so
    state survives a restart; without it the SDK's process-local key seals it.
    """
    server = MiaMCPServer(
        SERVER_NAME,
        version=__version__,
        instructions=load_instructions(),
        token_verifier=token_verifier if token_verifier is not None else NoTokens(),
        # issuer_url is required by the model; resource_server_url=None keeps the SDK from publishing
        # protected resource metadata for an authorization server MIA does not have until P10 (ADR-0018).
        auth=AuthSettings(issuer_url=AnyHttpUrl(LOCAL_ISSUER_URL), resource_server_url=None),
        cache_hints=LIST_CACHE_HINTS,
        request_state_security=state_security(state_key) if state_key is not None else None,
    )
    server.audit = audit
    server.state_engine = state_engine  # P21.04: the demo reads of the setup principal
    register_prompts(server)
    register_guide(server, setup)  # P16.16: with or without a ReadService, scope read
    if reader is not None:
        register_read_tools(server, reader)
        register_resources(server, reader)
    if ga4 is not None:
        register_ga4_tool(server, ga4)
    if sync is not None:
        register_sync_tool(server, sync)
    if repos is not None:
        register_repo_tools(server, repos)
    if actions is not None:
        register_action_tools(server, actions)
    if connections is not None:
        register_connection_tools(server, connections)
    if setup is not None:
        register_setup_tools(server, setup)
    if human is not None:
        register_human_tools(server, human)
    if sources is not None:
        register_source_tools(server, sources)
    if projects is not None:
        register_project_tools(server, projects)
    if unassigned is not None:
        register_unassigned_tools(server, unassigned)
    if settings is not None:
        register_admin_tools(server, settings)
    if audit_tools is not None:
        register_audit_tools(server, audit_tools)
    if activity_tools is not None:
        register_activity_tools(server, activity_tools)
    if token_tools is not None:
        register_token_tools(server, token_tools)
    if oauth_tools is not None:
        register_oauth_tools(server, oauth_tools)
    if ops_tools is not None:
        register_ops_tools(server, ops_tools)
    if memory is not None:
        register_memory_tools(server, memory)
    if memory_writes is not None:
        register_memory_write_tools(server, memory_writes)
    return server


def transport_security(public_url: str | None) -> TransportSecuritySettings:
    """Host/Origin allowlist: loopback always, plus the host of a normalized ``https://host[:port]`` URL.

    The SDK matches the Host header literally (``name:*`` for any port), so a public URL on the default port
    admits both the bare name (proxies omit ``:443``) and ``name:443``.
    """
    hosts = list(LOCAL_HOSTS)
    origins = list(LOCAL_ORIGINS)
    if public_url is not None:
        if not public_url.startswith("https://"):
            raise ValueError("the public URL must be https:// (S-09)")
        authority = public_url.removeprefix("https://")
        hosts.append(authority)
        origins.append(public_url)
        if authority.endswith("]") or ":" not in authority:  # default port 443
            hosts.append(f"{authority}:443")
            origins.append(f"{public_url}:443")
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True, allowed_hosts=hosts, allowed_origins=origins
    )


_SAFE_HOST = re.compile(
    r"^(?:[A-Za-z0-9-]{1,63}(?:\.[A-Za-z0-9-]{1,63})*|\[[0-9A-Fa-f:.]{2,45}\])(?::[0-9]{1,5})?$"
)


def host_refusal_text(host: str, public_url: str | None) -> str:
    """The body of a 421: why the host name was refused and how to fix it (P11.08, R-02).

    Only an authenticated caller reaches the host check (auth runs first), and the Host header is echoed
    only when it is a plain ``name[:port]``, so the text never carries injected markup or control bytes.
    """
    if public_url is not None:
        return (
            f"MIA refused this host name: this server's public URL is {public_url}, so call "
            f"{endpoint_url(public_url)}. If you reach MIA under another name, change the public URL "
            "in the panel's Settings.\n"
        )
    here = f" (here: https://{host})" if len(host) <= 260 and _SAFE_HOST.fullmatch(host) else ""
    return (
        "MIA refused this host name: no public URL is set, so /mcp answers only on this server's loopback "
        f"address. To connect from another machine, set the public URL in the panel's Settings to the "
        f"https:// address you use{here}; on the server itself call {local_endpoint()}.\n"
    )


class HostRefusalHint:
    """Wrap the MCP app: the SDK's bare ``421 Invalid Host header`` becomes a text that names the fix."""

    def __init__(self, app: ASGIApp, public_url: Callable[[], str | None]) -> None:
        self._app = app
        self._public_url = public_url

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        refused = False

        async def send_with_hint(message: Message) -> None:
            nonlocal refused
            if message["type"] == "http.response.start" and message["status"] == 421:
                refused = True
                host = next((v.decode("latin-1") for k, v in scope.get("headers", []) if k == b"host"), "")
                body = host_refusal_text(host, self._public_url()).encode("utf-8")
                await send(
                    {
                        "type": "http.response.start",
                        "status": 421,
                        "headers": [
                            (b"content-type", b"text/plain; charset=utf-8"),
                            (b"content-length", str(len(body)).encode("ascii")),
                        ],
                    }
                )
                await send({"type": "http.response.body", "body": body, "more_body": False})
                return
            if refused:
                return  # the SDK's own body; the hint above replaced it
            await send(message)

        await self._app(scope, receive, send_with_hint)


def _header(scope: Scope, name: bytes) -> str | None:
    for key, value in scope.get("headers", []):
        if key.lower() == name:
            return str(value.decode("latin-1")).strip()
    return None


def insufficient_scope_challenge(needed: str) -> str:
    """The ``WWW-Authenticate`` value of a step-up 403 (RFC 6750 §3.1); ``protect_mcp`` adds the metadata."""
    return f'Bearer error="insufficient_scope", scope="{needed}"'


STEP_UP_ERROR_CODE: Final = -32001
"""The JSON-RPC error code of a step-up 403's body (implementation-defined server error range)."""


def step_up_body(needed: str, message: str) -> dict[str, Any]:
    """The body of a step-up 403 (P24.96): a JSON-RPC error with ``id: null`` (the body is not read before
    the refusal), so a client that surfaces a non-2xx JSON-RPC error (the MCP Python SDK does) shows the
    refusal's text, the ``propose_access`` page included, instead of a bare status. ``error_description``
    repeats the text for an OAuth-style reader; the challenge stays in ``WWW-Authenticate``."""
    return {
        "jsonrpc": "2.0",
        "id": None,
        "error": {
            "code": STEP_UP_ERROR_CODE,
            "message": message,
            "data": {"error": "insufficient_scope", "scope": needed},
        },
        "error_description": message,
    }


def scope_refusal(server: MCPServer, caller: Caller, tool: str) -> str:
    """The refusal text of a call ``caller`` may not make (P25.22): the propose tools' human-page refusal
    for a token without propose (P24.79), else ``Caller.require``'s text naming the missing scope. It reads
    the public URL from ``state.sqlite`` (``page_origin``), so an async caller runs it in a thread."""
    needed = TOOL_SCOPES[tool]
    if needed == PROPOSE_SCOPE and not caller.bootstrap and not caller.has(needed):
        source = server.state_engine if isinstance(server, MiaMCPServer) else None
        return no_propose_refusal(tool, page_origin(source() if source is not None else None))
    try:
        caller.require(needed, tool=tool)
    except ReadError as exc:
        return str(exc)
    return ""


class ScopeStepUp:
    """Pre-dispatch scope check of a 2026-07-28 ``tools/call`` (P16.07, ADR-0045).

    Runs after the SDK's authentication middleware (``scope["user"]``) and before the transport. Anything it
    cannot classify (no ``Mcp-Method``/``Mcp-Name``, another method, an unknown tool, no authenticated user,
    a request the Host/Origin check refuses) passes through unchanged: it only ever refuses earlier what
    the tool itself would refuse."""

    def __init__(self, app: ASGIApp, server: MCPServer) -> None:
        self._app = app
        self._server = server

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        refusal = await self._refusal(scope) if scope["type"] == "http" else None
        if refusal is None:
            await self._app(scope, receive, send)
            return
        tool, needed, message, user = refusal
        started = time.perf_counter()
        body = json.dumps(step_up_body(needed, message)).encode("utf-8")
        await send(
            {
                "type": "http.response.start",
                "status": 403,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode("ascii")),
                    (b"www-authenticate", insufficient_scope_challenge(needed).encode("ascii")),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body, "more_body": False})
        if isinstance(self._server, MiaMCPServer):  # the refused call is audited like any other (P3.12)
            access = user.access_token
            token_id = getattr(access, "audit_id", None) or getattr(access, "token_id", None)
            await self._server._audit(tool, {}, token_id, started, None, message)

    async def _refusal(self, scope: Scope) -> tuple[str, str, str, AuthenticatedUser] | None:
        if scope.get("method") != "POST" or _header(scope, b"mcp-method") != "tools/call":
            return None
        tool = _header(scope, b"mcp-name")
        needed = TOOL_SCOPES.get(tool) if tool is not None else None
        user = scope.get("user")
        if tool is None or needed is None or not isinstance(user, AuthenticatedUser):
            return None
        if getattr(user.access_token, "bootstrap", False) and tool in BOOTSTRAP_DEMO_READS:
            return None  # P21.06: a demo read of the setup principal is decided per call (P21.04, call_tool)
        settings = self._server.session_manager.security_settings
        if await TransportSecurityMiddleware(settings).validate_request(Request(scope), is_post=True):
            return None  # the transport answers it (421/403/400) as before
        caller = Caller.of(user.access_token)
        if caller.may_call(tool):
            return None
        # P24.79: a token without propose gets the human-page refusal the tool gives (public URL, else
        # loopback); any other the text naming the missing scope (P25.22: the same decision as tools/list)
        message = await anyio.to_thread.run_sync(scope_refusal, self._server, caller, tool)
        return tool, needed, message, user


def mount_app(server: MCPServer, public_url: str | None = None) -> ASGIApp:
    """The ASGI app serving ``/mcp``; the FastAPI app routes the exact path ``/mcp`` to it (ADR-0027).

    A refused host name answers 421 with the fix in words (``HostRefusalHint``, P11.08). ``ScopeStepUp``
    sits innermost in the Starlette middleware, after authentication (P16.07)."""
    app: Starlette = server.streamable_http_app(
        streamable_http_path=MCP_PATH,
        stateless_http=True,
        json_response=True,
        transport_security=transport_security(public_url),
    )
    app.user_middleware.append(Middleware(ScopeStepUp, server=server))
    return HostRefusalHint(app, partial(allowed_public_url, server))


def allowed_public_url(server: MCPServer) -> str | None:
    """The public URL the server's current Host/Origin allowlist admits (``transport_security`` order)."""
    settings = server.session_manager.security_settings
    origins = settings.allowed_origins if settings is not None else []
    return origins[len(LOCAL_ORIGINS)] if len(origins) > len(LOCAL_ORIGINS) else None


def apply_public_url(server: MCPServer, public_url: str | None) -> None:
    """Refill the Host/Origin allowlist; each request builds its transport from the current settings."""
    server.session_manager.security_settings = transport_security(public_url)
