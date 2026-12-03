# SPDX-License-Identifier: AGPL-3.0-only

"""``mia mcp-stdio``: the local stdio bridge to the MIA MCP endpoint (P3.13, docs/mcp/server.md).

A client that speaks only stdio (Claude Desktop, any stdio-only client) starts this bridge as its MCP server.
The bridge reads newline-delimited JSON-RPC messages on stdin, POSTs each one to the streamable HTTP
endpoint ``/mcp`` with the same bearer token the HTTP clients use, and writes the answers to stdout, one
message per line. Nothing is decided here: authentication, scopes, project isolation, the audit and every
tool stay in the server; the bridge only carries bytes.

- **Token:** read from the ``MIA_MCP_TOKEN`` environment variable, never from the command line (a process
  list would show it), and never written to stdout, stderr or an error message (U-08, S-01).
- **URL:** ``--url``, else ``MIA_MCP_URL``, else ``http://127.0.0.1:8790/mcp``. Plain ``http`` is accepted
  only for a loopback host; anything else must be ``https`` (S-09). No user info, query or fragment.
- **Only that URL:** proxies from the environment are ignored and redirects are refused, so the token goes
  to the configured endpoint and nowhere else (U-05).
- **Protocol:** both the 2025-era ``initialize`` handshake (the negotiated version and a session ID, if one
  is ever issued, are sent back on later requests) and the 2026-07-28 stateless envelope (the
  ``MCP-Protocol-Version``, ``Mcp-Method`` and ``Mcp-Name`` headers are derived from the request body, as
  the HTTP transport requires). JSON and SSE answers are both relayed. In the 2026 era the HTTP wire takes no
  client notifications, so they are not forwarded.
- **Errors:** an HTTP refusal (401, 403, 421, ...) or an unreachable endpoint becomes a JSON-RPC error for
  the request that caused it, so the client shows a reason instead of hanging; a JSON-RPC error body from
  the server is relayed unchanged.

Standard library only and Python 3.10+, so the same file runs as the server of the ``.mcpb`` package
(``mia.mcp.mcpb``) on a machine without MIA installed.
"""

import argparse
import base64
import json
import os
import re
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from typing import IO, Any, NoReturn

ENV_TOKEN = "MIA_MCP_TOKEN"  # noqa: S105 - an env variable name
ENV_URL = "MIA_MCP_URL"
DEFAULT_URL = "http://127.0.0.1:8790/mcp"
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
TIMEOUT_S = 300.0
WORKERS = 8
BRIDGE_ERROR = -32000
"""JSON-RPC server-error code of the answers the bridge writes itself (refusal, unreachable endpoint)."""

VERSION_META_KEY = "io.modelcontextprotocol/protocolVersion"
NAME_BEARING_METHODS = {"tools/call": "name", "prompts/get": "name", "resources/read": "uri"}
_HEADER_SAFE = re.compile(r"^[\x20-\x7E]*$")
_B64_SENTINEL = re.compile(r"^=\?base64\?.*\?=$")

REFUSALS = {
    401: f"the bearer token was refused (missing, unknown or revoked); check {ENV_TOKEN}",
    403: "the request was refused (forbidden origin)",
    421: "the request was refused (the host name is not allowed: use the server's public URL, or set one in "
    "the panel's Settings)",
}


class BridgeError(Exception):
    """A configuration the bridge cannot start with (bad URL, missing token)."""


def check_url(url: str) -> str:
    """The endpoint URL if it is safe to send the token to: https, or http on a loopback host (S-09)."""
    parts = urllib.parse.urlsplit(url.strip())
    host = parts.hostname or ""
    if parts.scheme not in {"http", "https"} or not host:
        raise BridgeError(f"the MCP URL must be an http(s) URL, got {url!r}")
    if parts.username is not None or parts.password is not None or parts.query or parts.fragment:
        raise BridgeError("the MCP URL must not carry user info, a query or a fragment")
    if parts.scheme == "http" and host not in LOOPBACK_HOSTS:
        raise BridgeError("plain http is allowed only on a loopback host; use https for a remote MIA (S-09)")
    return urllib.parse.urlunsplit(parts)


def encode_header_value(value: str) -> str:
    """The value as an HTTP header: verbatim when printable ASCII, else the ``=?base64?…?=`` form (spec)."""
    if _HEADER_SAFE.fullmatch(value) and value == value.strip() and not _B64_SENTINEL.fullmatch(value):
        return value
    return f"=?base64?{base64.b64encode(value.encode('utf-8')).decode('ascii')}?="


def _envelope_version(message: Any) -> str | None:
    """The 2026-07-28 per-request protocol version in ``params._meta``, if the message carries one."""
    if not isinstance(message, dict):
        return None
    params = message.get("params")
    meta = params.get("_meta") if isinstance(params, dict) else None
    version = meta.get(VERSION_META_KEY) if isinstance(meta, dict) else None
    return version if isinstance(version, str) else None


def _error(message_id: Any, text: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": message_id, "error": {"code": BRIDGE_ERROR, "message": text}}


def _sse_payloads(body: str) -> list[str]:
    """The ``data`` payloads of a server-sent event stream, one per event."""
    payloads: list[str] = []
    lines: list[str] = []
    for line in [*body.splitlines(), ""]:
        if line == "":
            if lines:
                payloads.append("\n".join(lines))
            lines = []
        elif line.startswith("data:"):
            lines.append(line[5:].removeprefix(" "))
    return payloads


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> NoReturn:
        raise urllib.error.URLError("the endpoint answered with a redirect; the bridge follows none")


class Bridge:
    """Relays newline-delimited JSON-RPC between stdio and one streamable HTTP MCP endpoint."""

    def __init__(self, url: str, token: str, out: IO[str], err: IO[str], timeout: float = TIMEOUT_S) -> None:
        if not token.strip():
            raise BridgeError(f"no MCP token: set {ENV_TOKEN} to a token issued in the panel")
        self.url = check_url(url)
        self._token = token.strip()
        self._out = out
        self._err = err
        self._timeout = timeout
        self._write_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._legacy_version: str | None = None
        self._session_id: str | None = None
        self._modern = False
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())

    # --- output ---------------------------------------------------------------------------------------

    def _write(self, payload: str) -> None:
        with self._write_lock:
            self._out.write(payload.replace("\n", " ") + "\n")
            self._out.flush()

    def _log(self, text: str) -> None:
        with self._write_lock:
            self._err.write(f"mia mcp-stdio: {text}\n")
            self._err.flush()

    def _fail(self, message: Any, text: str) -> None:
        """Answer a request with a bridge error; a notification or response only gets a log line."""
        if isinstance(message, dict) and "method" in message and "id" in message:
            self._write(json.dumps(_error(message["id"], text)))
        else:
            self._log(text)

    # --- forwarding -----------------------------------------------------------------------------------

    def _headers(self, message: Any) -> dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "Authorization": f"Bearer {self._token}",
        }
        version = _envelope_version(message)
        if version is not None:
            headers["MCP-Protocol-Version"] = version
            method = message.get("method")
            if isinstance(method, str):
                headers["Mcp-Method"] = method
                name = message["params"].get(NAME_BEARING_METHODS.get(method, ""))
                if isinstance(name, str):
                    headers["Mcp-Name"] = encode_header_value(name)
            return headers
        with self._state_lock:
            if self._legacy_version is not None:
                headers["MCP-Protocol-Version"] = self._legacy_version
            if self._session_id is not None:
                headers["Mcp-Session-Id"] = self._session_id
        return headers

    def _remember(self, message: Any, answer: Any, session_id: str | None) -> None:
        """After a 2025-era ``initialize``: keep the negotiated version and any session ID."""
        if not (isinstance(message, dict) and message.get("method") == "initialize"):
            return
        result = answer.get("result") if isinstance(answer, dict) else None
        version = result.get("protocolVersion") if isinstance(result, dict) else None
        with self._state_lock:
            if isinstance(version, str):
                self._legacy_version = version
            if session_id:
                self._session_id = session_id

    def forward(self, message: Any) -> None:
        """POST one message (or batch) and write every answer to stdout."""
        is_request = isinstance(message, dict) and "method" in message and "id" in message
        if _envelope_version(message) is not None:
            with self._state_lock:
                self._modern = True
        elif isinstance(message, dict) and "method" in message and "id" not in message:
            with self._state_lock:
                modern = self._modern and self._legacy_version is None
            if modern:
                return  # the 2026 HTTP wire takes no client notifications
        request = urllib.request.Request(  # noqa: S310 - scheme checked in check_url
            self.url, data=json.dumps(message).encode("utf-8"), headers=self._headers(message), method="POST"
        )
        try:
            with self._opener.open(request, timeout=self._timeout) as response:
                body = response.read().decode("utf-8")
                content_type = response.headers.get("Content-Type", "")
                session_id = response.headers.get("Mcp-Session-Id")
        except urllib.error.HTTPError as exc:
            self._refused(message, exc)
            return
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
            self._fail(message, f"MIA is not reachable at {self.url}: {reason}")
            return
        payloads = _sse_payloads(body) if "text/event-stream" in content_type else [body]
        for payload in payloads:
            if not payload.strip():
                continue
            try:
                answer = json.loads(payload)
            except json.JSONDecodeError:
                self._fail(message, "MIA answered with a body that is not JSON")
                continue
            self._remember(message, answer, session_id)
            self._write(json.dumps(answer))
        if is_request and not any(p.strip() for p in payloads):
            self._fail(message, "MIA answered the request with an empty body")

    def _refused(self, message: Any, exc: urllib.error.HTTPError) -> None:
        try:
            answer = json.loads(exc.read().decode("utf-8"))
        except (OSError, ValueError):
            answer = None
        if isinstance(answer, dict) and answer.get("jsonrpc") == "2.0" and "error" in answer:
            if isinstance(message, dict) and "id" in message and answer.get("id") is None:
                answer["id"] = message["id"]
            if "id" in answer and answer["id"] is not None:
                self._write(json.dumps(answer))
            else:
                self._log(f"MIA refused a message: {answer['error']}")
            return
        reason = REFUSALS.get(exc.code, "the request was refused")
        self._fail(message, f"MIA answered HTTP {exc.code}: {reason}")

    def handle_line(self, line: str) -> None:
        if not line.strip():
            return
        try:
            message = json.loads(line)
        except json.JSONDecodeError:
            self._write(
                json.dumps(
                    {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
                )
            )
            return
        try:
            self.forward(message)
        except Exception as exc:  # a broken message must not stop the bridge
            self._fail(message, f"bridge error: {type(exc).__name__}")

    def run(self, source: IO[str]) -> int:
        """Relay until stdin closes; requests run in parallel, answers are written whole, one per line."""
        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            for line in source:
                pool.submit(self.handle_line, line)
        return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="mia mcp-stdio",
        description=f"stdio bridge to the MIA MCP endpoint; the bearer token is read from {ENV_TOKEN}",
    )
    parser.add_argument("--url", help=f"MCP endpoint (default: ${ENV_URL} or {DEFAULT_URL})")
    args = parser.parse_args(argv)
    url = args.url or os.environ.get(ENV_URL) or DEFAULT_URL
    try:
        bridge = Bridge(url, os.environ.get(ENV_TOKEN, ""), sys.stdout, sys.stderr)
    except BridgeError as exc:
        print(f"mia mcp-stdio: {exc}", file=sys.stderr)
        return 1
    return bridge.run(sys.stdin)


if __name__ == "__main__":
    sys.exit(main())
