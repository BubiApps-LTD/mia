# SPDX-License-Identifier: AGPL-3.0-only

"""Scenario harness: an MCP agent and a scripted test browser that drive MIA as an agent and a human would.

Scenario tests built on it (P16.20, docs/development/verification.md "MCP-only scenarios") reach MIA only
through ``/mcp``. When a tool asks the human (P16.09: an ``InputRequiredResult`` with a URL or form request),
the agent hands each request to a ``HumanBrowser``, which opens MIA's single-use page in its own cookie jar,
signs in to the panel when asked, fills the form from its script and submits, as a person would. The agent
then retries with the returned ``requestState``.

- ``Recorder`` is the ASGI middleware of the test app: it records each request's path by client (the
  ``x-harness-client`` header), so a scenario can assert that the agent never called ``/api/*``.
- ``McpAgent(client, token)`` speaks JSON-RPC ``tools/call`` (2026-07-28) to ``/mcp`` through the
  ``TestClient`` of ``create_app``. It declares ``elicitation.url`` and ``elicitation.form`` by default
  (``url_mode``/``form_mode`` switch them).
- ``HumanBrowser(client, script, password=...)`` follows a page link ``/<page>/<link>`` the way the panel
  SPA does: the shell ``GET /<page>/<link>``, then the form ``GET /api/<page>/<link>`` (signing in on a 401)
  and the submit ``POST /api/<page>/<link>`` with the session's CSRF token. ``script`` is keyed by the
  request key (the link purpose, or ``confirm`` for a form request).
- An ``oauth`` link (P17.08) is a provider sign-in: ``start_sign_in`` opens the page, enters the OAuth client
  from the script and starts the sign-in (``POST /api/connect/<link>/oauth/start``), returning the provider's
  consent URL; ``finish_sign_in`` is the provider's redirect back to ``/oauth/callback``, whose page hands
  ``state`` and ``code`` to ``POST /api/oauth/complete``. A test may re-create the app in between.
- ``page`` reads a page's form as it stands and ``submit`` posts a body and returns the reply unchecked
  (P17.27: a review page refuses an approval without re-authentication, a used link and a changed action).
- Two pages have their own forms (P17.32): the admin setup page (``/admin-setup/<link>``, P16.15) sets the
  browser's ``password``, which signs it in, then downloads and confirms the master key backup when the wizard
  offers it, and, when the script has ``agent_grant``, allows the local agent with those values
  (``PUT /api/mcp/agent-grant``, P21.08); the reveal page (``/reveal/<link>``, P17.21) confirms the scopes and
  projects it shows and keeps the token it reveals in ``revealed``, which the test hands to a second agent's
  configuration, as a person pastes it into the client, never into chat.
- ``McpAgent.read_resource`` reads a resource (``resources/read``) such as ``mia://guide/setup``;
  ``McpAgent.get_prompt`` reads a prompt's text (``prompts/get``) such as ``setup``.
- ``HumanLedger`` (P21.06, J-28) counts what the human does: one line typed or pasted in a terminal, one
  sentence to the agent, or one completed MIA page (opening and submitting counts once; a page opened but not
  submitted counts nothing, a page submitted twice counts once). A ``HumanBrowser`` with a ``ledger`` records
  every page it opens and completes there.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final
from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient
from starlette.types import ASGIApp, Receive, Scope, Send

from mia.panel_api.security import CSRF_HEADER

__all__ = [
    "AGENT",
    "BROWSER",
    "CLIENT_HEADER",
    "HumanBrowser",
    "HumanLedger",
    "McpAgent",
    "PageScript",
    "Recorder",
]

CLIENT_HEADER: Final = "x-harness-client"
AGENT: Final = "agent"
BROWSER: Final = "browser"
PROTOCOL: Final = "2026-07-28"
MAX_ROUNDS: Final = 4


class Recorder:
    """ASGI middleware: ``calls[client]`` lists every HTTP path that client requested, in order."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        self.calls: dict[str, list[str]] = {}

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            headers = dict(scope.get("headers") or [])
            who = headers.get(CLIENT_HEADER.encode(), b"unknown").decode()
            self.calls.setdefault(who, []).append(str(scope["path"]))
        await self.app(scope, receive, send)

    def api_calls(self, who: str) -> list[str]:
        return [p for p in self.calls.get(who, []) if p == "/api" or p.startswith("/api/")]


@dataclass(frozen=True)
class PageScript:
    """What the human does on one kind of page: the form values to submit (or the form answer to give)."""

    values: Mapping[str, Any]
    action: str = "accept"


@dataclass
class HumanLedger:
    """The human actions of a scenario (P21.06): terminal lines, sentences to the agent, completed pages.

    Installing Docker is not counted. A page is keyed by its link, so a second submit of the same page adds
    nothing, and a page that was only opened adds nothing.
    """

    lines: list[str] = field(default_factory=list)
    sentences: list[str] = field(default_factory=list)
    pages: dict[str, bool] = field(default_factory=dict)

    def type_line(self, line: str) -> None:
        """One line typed or pasted in a terminal."""
        assert line.strip(), "an empty terminal line"
        assert "\n" not in line.strip(), f"one terminal line, not {line!r}"
        self.lines.append(line)

    def say(self, sentence: str) -> None:
        """One sentence the human tells the agent (any language)."""
        assert sentence.strip(), "an empty sentence"
        assert "\n" not in sentence.strip(), f"one sentence, not {sentence!r}"
        self.sentences.append(sentence)

    def open_page(self, url: str) -> None:
        self.pages.setdefault(url, False)

    def submit_page(self, url: str) -> None:
        self.pages[url] = True

    @property
    def count(self) -> int:
        return len(self.lines) + len(self.sentences) + sum(self.pages.values())


@dataclass
class HumanBrowser:
    """A person with a browser: its own cookie jar on MIA's origin, the panel password and a script."""

    client: TestClient
    script: Mapping[str, PageScript]
    password: str
    totp: Callable[[], str] | None = None
    opened: list[str] = field(default_factory=list)
    submitted: list[tuple[str, int]] = field(default_factory=list)
    revealed: list[str] = field(default_factory=list)
    key_backup: list[bytes] = field(default_factory=list)
    ledger: HumanLedger | None = None

    def __post_init__(self) -> None:
        origin = str(self.client.base_url).rstrip("/")
        # its own TestClient (its own cookie jar) in the app's lifespan portal, without a second lifespan
        self._http = TestClient(
            self.client.app,
            base_url=origin,
            headers={CLIENT_HEADER: BROWSER, "Origin": origin},
            follow_redirects=False,
        )
        self._http.portal = self.client.portal
        self.origin = origin

    def _sign_in(self) -> None:
        body: dict[str, str] = {"password": self.password}
        if self.totp is not None:
            body["code"] = self.totp()
        reply = self._http.post("/api/auth/login", json=body)
        assert reply.status_code == 200, reply.text

    def open_url(self, key: str, url: str) -> None:
        """Open a URL request's page, sign in when asked, fill it from the script and submit it once."""
        parts = urlsplit(url)
        assert f"{parts.scheme}://{parts.netloc}" == self.origin, f"not MIA's origin: {url}"
        if self.ledger is not None:
            self.ledger.open_page(url)
        if parts.path.startswith("/admin-setup/"):
            self._admin_setup(url)
        elif parts.path.startswith("/reveal/"):
            self._reveal(url)
        else:
            self._fill(key, url)
        if self.ledger is not None:
            self.ledger.submit_page(url)

    def panel_page(self, url: str, steps: Sequence[tuple[str, str, Mapping[str, Any]]]) -> list[Any]:
        """A panel page the agent named (P24.79): open it, sign in if needed, do ``steps`` (method, API path,
        JSON body) as the page's buttons do, and count it once as a completed page."""
        parts = urlsplit(url)
        assert f"{parts.scheme}://{parts.netloc}" == self.origin, f"not MIA's origin: {url}"
        if self.ledger is not None:
            self.ledger.open_page(url)
        self.opened.append(url)  # the panel's own page (the built SPA is not served in tests)
        if self._http.get("/api/auth/status").json().get("authenticated") is not True:
            self._sign_in()
        replies = []
        for method, api, body in steps:
            reply = self._http.request(method, api, json=dict(body), headers={CSRF_HEADER: self._csrf()})
            self.submitted.append((api, reply.status_code))
            assert reply.status_code in (200, 201), reply.text
            replies.append(reply.json())
        if self.ledger is not None:
            self.ledger.submit_page(url)
        return replies

    def _fill(self, key: str, url: str) -> None:
        parts = urlsplit(url)
        page = self.script[key]
        self.opened.append(url)
        shell = self._http.get(parts.path)
        assert shell.status_code == 200, shell.text
        api = "/api" + parts.path
        form = self._http.get(api)
        if form.status_code == 401:
            self._sign_in()
            form = self._http.get(api)
        assert form.status_code == 200, form.text
        status = self._http.get("/api/auth/status").json()
        reply = self._http.post(
            api, json={"values": dict(page.values)}, headers={CSRF_HEADER: status["csrf_token"]}
        )
        self.submitted.append((api, reply.status_code))
        assert reply.status_code == 200, reply.text

    def _admin_setup(self, url: str) -> None:
        """The admin setup page: set the password (which signs the browser in), then the key backup."""
        api, form = self.page(url)
        assert form.status_code == 200, form.text
        reply = self._http.post(api, json={"password": self.password})
        self.submitted.append((api, reply.status_code))
        assert reply.status_code == 201, reply.text
        assert reply.json()["authenticated"] is True
        csrf = {CSRF_HEADER: self._csrf()}
        download = self._http.post("/api/setup/master-key", headers=csrf)
        self.submitted.append(("/api/setup/master-key", download.status_code))
        if download.status_code == 200:  # offered once, only when MIA generated the key (ADR-0034)
            self.key_backup.append(download.content)
            confirmed = self._http.post("/api/setup/master-key/confirm", headers=csrf)
            self.submitted.append(("/api/setup/master-key/confirm", confirmed.status_code))
            assert confirmed.status_code == 200, confirmed.text
        grant = self.script.get("agent_grant")
        if grant is not None:  # P21.08: "Allow this agent", the page's last section
            allowed = self._http.put("/api/mcp/agent-grant", json=dict(grant.values), headers=csrf)
            self.submitted.append(("/api/mcp/agent-grant", allowed.status_code))
            assert allowed.status_code == 200, allowed.text

    def _reveal(self, url: str) -> None:
        """The reveal page: confirm the scopes and projects it shows; keep the token it shows once."""
        api, form = self.page(url)
        assert form.status_code == 200, form.text
        shown = form.json()
        reply = self._http.post(
            api,
            json={"scopes": shown["scopes"], "projects": shown["projects"]},
            headers={CSRF_HEADER: self._csrf()},
        )
        self.submitted.append((api, reply.status_code))
        assert reply.status_code == 200, reply.text
        self.revealed.append(str(reply.json()["token"]))

    def _form(self, url: str) -> str:
        """Open a page link's shell and its form (signing in when asked); the page's API path."""
        parts = urlsplit(url)
        assert f"{parts.scheme}://{parts.netloc}" == self.origin, f"not MIA's origin: {url}"
        self.opened.append(url)
        shell = self._http.get(parts.path)
        assert shell.status_code == 200, shell.text
        api = "/api" + parts.path
        form = self._http.get(api)
        if form.status_code == 401:
            self._sign_in()
            form = self._http.get(api)
        assert form.status_code == 200, form.text
        return api

    def _csrf(self) -> str:
        return str(self._http.get("/api/auth/status").json()["csrf_token"])

    def page(self, url: str) -> tuple[str, Any]:
        """Open a page link (signing in when asked) and read its form as it stands: ``(api path, reply)``;
        unlike ``open_url`` the form may be refused (a used link, a changed request)."""
        parts = urlsplit(url)
        assert f"{parts.scheme}://{parts.netloc}" == self.origin, f"not MIA's origin: {url}"
        self.opened.append(url)
        assert self._http.get(parts.path).status_code == 200
        api = "/api" + parts.path
        form = self._http.get(api)
        if form.status_code == 401:
            self._sign_in()
            form = self._http.get(api)
        return api, form

    def submit(self, url: str, body: Mapping[str, Any]) -> Any:
        """Post ``body`` to a page link's API as the page does (session and CSRF token); the reply as it is,
        so a scenario can assert a refusal (P17.27: the review page without re-authentication)."""
        api, _ = self.page(url)
        reply = self._http.post(api, json=dict(body), headers={CSRF_HEADER: self._csrf()})
        self.submitted.append((api, reply.status_code))
        return reply

    def start_sign_in(self, key: str, url: str) -> str:
        """Open an ``oauth`` link's page, enter the OAuth client and start the provider sign-in; returns the
        provider's consent URL the page redirects to."""
        page = self.script[key]
        api = self._form(url)
        reply = self._http.post(
            f"{api}/oauth/start",
            json={"values": dict(page.values), "redirect_uri": f"{self.origin}/oauth/callback"},
            headers={CSRF_HEADER: self._csrf()},
        )
        self.submitted.append((f"{api}/oauth/start", reply.status_code))
        assert reply.status_code == 200, reply.text
        return str(reply.json()["authorization_url"])

    def finish_sign_in(self, callback: str, *, expect: int = 200) -> dict[str, Any] | None:
        """The provider's redirect back: the callback page hands ``state`` and ``code`` to MIA."""
        parts = urlsplit(callback)
        assert f"{parts.scheme}://{parts.netloc}" == self.origin, f"not MIA's origin: {callback}"
        self.opened.append(parts.path)  # the panel SPA's callback page (not built in tests) posts the pair
        query = {k: v[0] for k, v in parse_qs(parts.query).items()}
        if self._http.get("/api/auth/status").json().get("authenticated") is not True:
            self._sign_in()
        reply = self._http.post(
            "/api/oauth/complete",
            json={"state": query["state"], "code": query["code"]},
            headers={CSRF_HEADER: self._csrf()},
        )
        self.submitted.append(("/api/oauth/complete", reply.status_code))
        assert reply.status_code == expect, reply.text
        return dict(reply.json()) if expect == 200 else None

    def answer_form(self, key: str, params: Mapping[str, Any]) -> dict[str, Any]:
        """Answer a form request (a reversible confirm) from the script; it never carries a secret."""
        page = self.script[key]
        self.opened.append(f"form:{key}")
        if page.action != "accept":
            return {"action": page.action}
        return {"action": "accept", "content": dict(page.values)}


@dataclass
class McpAgent:
    """An MCP client that calls tools over ``/mcp`` and lets its human finish any page a tool asks for."""

    client: TestClient
    token: str
    browser: HumanBrowser | None = None
    url_mode: bool = True
    form_mode: bool = True
    rounds: list[dict[str, Any]] = field(default_factory=list)

    @property
    def capabilities(self) -> dict[str, Any]:
        elicitation: dict[str, Any] = {}
        if self.url_mode:
            elicitation["url"] = {}
        if self.form_mode:
            elicitation["form"] = {}
        return {"elicitation": elicitation} if elicitation else {}

    def _meta(self) -> dict[str, Any]:
        return {
            "io.modelcontextprotocol/protocolVersion": PROTOCOL,
            "io.modelcontextprotocol/clientInfo": {"name": "scenario-agent", "version": "0"},
            "io.modelcontextprotocol/clientCapabilities": self.capabilities,
        }

    def _post(
        self, name: str, arguments: Mapping[str, Any], state: str | None, responses: Mapping[str, Any] | None
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"name": name, "arguments": dict(arguments), "_meta": self._meta()}
        if state is not None:
            params["requestState"] = state
        if responses is not None:
            params["inputResponses"] = dict(responses)
        reply = self.client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": len(self.rounds) + 1, "method": "tools/call", "params": params},
            headers={
                CLIENT_HEADER: AGENT,
                "Accept": "application/json, text/event-stream",
                "Authorization": f"Bearer {self.token}",
                "MCP-Protocol-Version": PROTOCOL,
                "Mcp-Method": "tools/call",
                "Mcp-Name": name,
            },
        )
        body: dict[str, Any] = reply.json()
        error = body.get("error")
        if (
            reply.status_code == 403
            and isinstance(error, dict)
            and error["data"]["error"] == "insufficient_scope"
        ):
            # the step-up refusal (P16.07) reaches the model as the client shows it: the JSON-RPC error's
            # message (P24.96), the text of a refused call
            refused = {"isError": True, "content": [{"type": "text", "text": error["message"]}]}
            self.rounds.append(refused)
            return refused
        assert "error" not in body, body
        result: dict[str, Any] = body["result"]
        self.rounds.append(result)
        return result

    def read_resource(self, uri: str) -> str:
        """``resources/read`` of one resource; its text."""
        reply = self.client.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": len(self.rounds) + 1,
                "method": "resources/read",
                "params": {"uri": uri, "_meta": self._meta()},
            },
            headers={
                CLIENT_HEADER: AGENT,
                "Accept": "application/json, text/event-stream",
                "Authorization": f"Bearer {self.token}",
                "MCP-Protocol-Version": PROTOCOL,
                "Mcp-Method": "resources/read",
                "Mcp-Name": uri,
            },
        )
        body: dict[str, Any] = reply.json()
        assert "error" not in body, body
        self.rounds.append(body["result"])
        return "".join(str(c.get("text", "")) for c in body["result"]["contents"])

    def get_prompt(self, name: str) -> str:
        """``prompts/get`` of one prompt; the text of its messages."""
        reply = self.client.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": len(self.rounds) + 1,
                "method": "prompts/get",
                "params": {"name": name, "_meta": self._meta()},
            },
            headers={
                CLIENT_HEADER: AGENT,
                "Accept": "application/json, text/event-stream",
                "Authorization": f"Bearer {self.token}",
                "MCP-Protocol-Version": PROTOCOL,
                "Mcp-Method": "prompts/get",
                "Mcp-Name": name,
            },
        )
        body: dict[str, Any] = reply.json()
        assert "error" not in body, body
        self.rounds.append(body["result"])
        return "".join(str(m["content"].get("text", "")) for m in body["result"]["messages"])

    def call(self, name: str, arguments: Mapping[str, Any]) -> dict[str, Any]:
        """Call ``name``; hand every input request to the browser and retry until a final result."""
        result = self._post(name, arguments, None, None)
        for _ in range(MAX_ROUNDS):
            if result.get("resultType") != "input_required":
                return result
            assert self.browser is not None, "a tool asked the human, but this agent has no browser"
            responses: dict[str, Any] = {}
            for key, request in (result.get("inputRequests") or {}).items():
                params = request["params"]
                if params.get("mode") == "url":
                    self.browser.open_url(key, params["url"])
                    responses[key] = {"action": "accept"}
                else:
                    responses[key] = self.browser.answer_form(key, params)
            result = self._post(name, arguments, result.get("requestState"), responses)
        raise AssertionError(f"the tool {name!r} kept asking after {MAX_ROUNDS} rounds")
