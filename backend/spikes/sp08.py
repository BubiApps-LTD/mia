# SPDX-License-Identifier: AGPL-3.0-only

"""SP-08 spike: MCP Python SDK 2.x (``mcp==2.3.0``) behind the FastAPI app.

Questions (spikes SP-08, ADR-0018, S-03): can ``MCPServer.streamable_http_app()`` be mounted into the
FastAPI factory with ``session_manager.run()`` in the FastAPI lifespan; does the SDK's ``TokenVerifier``
hook carry MIA's own bearer tokens without an OAuth authorization server; does its Host/Origin validation
cover local and remote setups; and do 2025-11-25 (initialize handshake) and 2026-07-28 (stateless
``server/discover``) clients both reach the same endpoint.

The prototype keeps one read-only tool (``spike_echo``) with ``outputSchema``, ``structuredContent`` and
``readOnlyHint``. Tokens are compared by SHA-256 hash only (the clear token is never stored).

``python -m spikes.sp08 serve --port 8765 --token-file F`` runs the prototype for the local client
checks (Claude Code, Codex CLI, Gemini CLI) recorded in ADR-0027; ``tests/spikes/test_sp08_mcp.py`` keeps
the protocol, auth and host behaviour from regressing.
"""

import argparse
import hashlib
import hmac
import json
import sys
from collections.abc import AsyncIterator, Iterable
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from fastapi import FastAPI
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from pydantic import AnyHttpUrl, BaseModel
from starlette.types import ASGIApp, Message, Receive, Scope, Send

SDK_PIN = "2.3.0"
MCP_PATH = "/mcp"
LOCAL_HOSTS = ("127.0.0.1:*", "localhost:*", "[::1]:*")
LOCAL_ORIGINS = ("http://127.0.0.1:*", "http://localhost:*", "http://[::1]:*")


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class HashedBearerVerifier:
    """``TokenVerifier`` over stored SHA-256 hashes (panel-issued bearer tokens, ADR-0018)."""

    def __init__(self, tokens: dict[str, tuple[str, list[str]]]) -> None:
        # token_id -> (sha256 hex, scopes)
        self._tokens = dict(tokens)

    async def verify_token(self, token: str) -> AccessToken | None:
        digest = token_hash(token)
        match: AccessToken | None = None
        for token_id, (stored, scopes) in self._tokens.items():
            # Compare every entry so timing does not reveal which entry matched.
            if hmac.compare_digest(stored, digest):
                match = AccessToken(token=token_id, client_id=token_id, scopes=list(scopes))
        return match


class EchoResult(BaseModel):
    """Structured output of ``spike_echo``; provenance first (U-03 shape)."""

    provenance: dict[str, str]
    text: str
    caller: str


def build_server(public_url: str, verifier: HashedBearerVerifier) -> MCPServer:
    """MCPServer with the SDK bearer hook on (``AuthSettings`` + ``token_verifier``) and one read tool."""
    server = MCPServer(
        "mia",
        version="0.0.0-sp08",
        instructions="SP-08 prototype. One read-only tool that echoes its input.",
        token_verifier=verifier,
        # issuer_url is required by the model; resource_server_url=None keeps the SDK from publishing
        # protected resource metadata for an authorization server MIA does not have until P10.
        auth=AuthSettings(issuer_url=AnyHttpUrl(public_url), resource_server_url=None),
    )

    @server.tool(
        name="spike_echo",
        description="Echo the given text back with the caller's token id.",
        annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False),
        structured_output=True,
    )
    def spike_echo(text: str) -> EchoResult:
        token = get_access_token()
        return EchoResult(
            provenance={"source": "sp08", "server": public_url},
            text=text,
            caller=token.client_id if token else "",
        )

    return server


def transport_security(public_hosts: Iterable[str]) -> TransportSecuritySettings:
    """Local hosts always; a remote deployment adds its public ``host[:port]`` and ``https://`` origin."""
    hosts = list(LOCAL_HOSTS)
    origins = list(LOCAL_ORIGINS)
    for host in public_hosts:
        hosts.append(host)
        origins.append(f"https://{host}")
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True, allowed_hosts=hosts, allowed_origins=origins
    )


def create_app(
    tokens: dict[str, tuple[str, list[str]]],
    *,
    public_url: str = "http://127.0.0.1:8765",
    public_hosts: Iterable[str] = (),
) -> FastAPI:
    """FastAPI app with the MCP endpoint at ``/mcp`` (the shape ``mia.app.create_app`` will take in P3)."""
    server = build_server(public_url, HashedBearerVerifier(tokens))
    mcp_app = server.streamable_http_app(
        streamable_http_path=MCP_PATH,
        stateless_http=True,
        json_response=True,
        transport_security=transport_security(public_hosts),
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        # A mounted Starlette app's own lifespan never runs; the session manager must run here.
        async with server.session_manager.run():
            yield

    app = FastAPI(title="MIA SP-08", lifespan=lifespan)

    @app.get("/healthz", include_in_schema=False)
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    # Mounted at the root after the FastAPI routes: the sub-app owns /mcp (no /mcp/ redirect) and its
    # auth middleware wraps only the MCP route.
    app.mount("/", mcp_app)
    return app


class ProtocolLog:
    """Serve-mode ASGI wrapper: logs client name and ``MCP-Protocol-Version`` per request (never auth)."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["path"] != MCP_PATH:
            await self.app(scope, receive, send)
            return
        headers = {k.decode().lower(): v.decode() for k, v in scope["headers"]}
        ua, header_version = headers.get("user-agent"), headers.get("mcp-protocol-version")

        async def logged_receive() -> Message:
            message = await receive()
            body = message.get("body", b"")
            offered = None
            if b'"initialize"' in body:
                try:
                    offered = json.loads(body).get("params", {}).get("protocolVersion")
                except ValueError:
                    offered = "unparsed"
            print(
                f"sp08 {scope['method']} ua={ua!r} header={header_version!r} initialize_offer={offered!r}",
                flush=True,
            )
            return message

        await self.app(scope, logged_receive if scope["method"] == "POST" else receive, send)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m spikes.sp08")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sv = sub.add_parser("serve", help="run the SP-08 prototype for local client checks")
    sv.add_argument("--port", type=int, default=8765)
    sv.add_argument("--token-file", required=True, help="file holding the bearer token (one line)")
    args = ap.parse_args(argv)
    token = Path(args.token_file).read_text().strip()
    url = f"http://127.0.0.1:{args.port}"
    app = create_app({"tok_local": (token_hash(token), ["read"])}, public_url=url)
    uvicorn.run(ProtocolLog(app), host="127.0.0.1", port=args.port, log_level="info")
    return 0


if __name__ == "__main__":
    sys.exit(main())
