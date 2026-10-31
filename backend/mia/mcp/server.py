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
- The server instructions (P3.03, docs/mcp/instructions.md) are the packaged ``instructions.md``; the SDK
  returns them in the ``initialize`` result and in ``server/discover``. ``instructions:lint`` keeps them
  method-only, within 2,500 tokens and under the ten fixed headings.
- The read tools (P3.07, ``mia.mcp.read_tools``) and the resources (P3.08, ``mia.mcp.resources``) are
  registered when a ``ReadService`` is given; ``mia.app.create_app`` always gives one. The six method prompts
  (P3.08, D-11) are always registered. ``prompts/list``, ``resources/list`` and ``resources/templates/list``
  are ordered by name, like ``tools/list``.
- Host/Origin validation (DNS rebinding) is always on: loopback hosts plus the configured public URL
  (``server.public_url``, https only, S-09).
"""

from functools import cache
from importlib.resources import files

from mcp.server.auth.provider import AccessToken, TokenVerifier
from mcp.server.auth.settings import AuthSettings
from mcp.server.caching import CacheableMethod, CacheHint
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import Prompt, Resource, ResourceTemplate, Tool
from pydantic import AnyHttpUrl
from starlette.applications import Starlette

from mia import __version__
from mia.mcp.read_tools import register_read_tools
from mia.mcp.reader import ReadService
from mia.mcp.resources import register_prompts, register_resources

MCP_PATH = "/mcp"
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


@cache
def load_instructions() -> str:
    """The server instructions shipped inside the package (``mia/mcp/instructions.md``)."""
    return files("mia.mcp").joinpath(INSTRUCTIONS_FILE).read_text(encoding="utf-8")


class NoTokens:
    """``TokenVerifier`` that admits no token: the fail-closed default of ``build_server``."""

    async def verify_token(self, token: str) -> AccessToken | None:
        return None


class MiaMCPServer(MCPServer):
    """``MCPServer`` whose list methods are deterministic: ordered by name, not by registration."""

    async def list_tools(self) -> list[Tool]:
        return sorted(await super().list_tools(), key=lambda tool: tool.name)

    async def list_prompts(self) -> list[Prompt]:
        return sorted(await super().list_prompts(), key=lambda prompt: prompt.name)

    async def list_resources(self) -> list[Resource]:
        return sorted(await super().list_resources(), key=lambda resource: str(resource.uri))

    async def list_resource_templates(self) -> list[ResourceTemplate]:
        return sorted(await super().list_resource_templates(), key=lambda t: t.uri_template)


def build_server(
    token_verifier: TokenVerifier | None = None, reader: ReadService | None = None
) -> MiaMCPServer:
    """The MIA MCP server with its instructions and the bearer hook on (no verifier = no token admitted)."""
    server = MiaMCPServer(
        SERVER_NAME,
        version=__version__,
        instructions=load_instructions(),
        token_verifier=token_verifier if token_verifier is not None else NoTokens(),
        # issuer_url is required by the model; resource_server_url=None keeps the SDK from publishing
        # protected resource metadata for an authorization server MIA does not have until P10 (ADR-0018).
        auth=AuthSettings(issuer_url=AnyHttpUrl(LOCAL_ISSUER_URL), resource_server_url=None),
        cache_hints=LIST_CACHE_HINTS,
    )
    register_prompts(server)
    if reader is not None:
        register_read_tools(server, reader)
        register_resources(server, reader)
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


def mount_app(server: MCPServer, public_url: str | None = None) -> Starlette:
    """The ASGI app serving ``/mcp``; the FastAPI app routes the exact path ``/mcp`` to it (ADR-0027)."""
    return server.streamable_http_app(
        streamable_http_path=MCP_PATH,
        stateless_http=True,
        json_response=True,
        transport_security=transport_security(public_url),
    )


def apply_public_url(server: MCPServer, public_url: str | None) -> None:
    """Refill the Host/Origin allowlist; each request builds its transport from the current settings."""
    server.session_manager.security_settings = transport_security(public_url)
