# SPDX-License-Identifier: AGPL-3.0-only

"""egress:test (U-05, S-11): acceptance test for P0.09.

1. Network path inventory (static): no module in ``mia`` imports a network or subprocess module unless it
   sits in a package listed in ``NETWORK_PATHS``. Adding a network path means adding it here, on purpose.
2. Demo mode makes no outbound connection (runtime): the app starts, every parameterless GET route is
   called, and a socket guard records every connect and name lookup; there must be none.

3. Connector allowlist (P1.11): the base client (``mia.connectors.base``) refuses every call and every
   redirect hop outside the connector's ``egress_domains`` before any name lookup or connection, and its
   network transport refuses an allowlisted host that resolves to a private address. The host matcher is
   proven against a naive suffix matcher.

4. Git (P8.02, ``mia.repos.git``): the only remote is ``https://github.com/<owner>/<name>.git``; every
   other remote (protocol, host, port, user info, path, repository name) is refused before git starts or a
   name is looked up, github.com resolving to a private address is refused, and an accepted remote pins git
   to the checked addresses. git itself refuses a non-https transport under MIA's config, and the token
   reaches git only through its scrubbed environment (never argv, never proxy variables).

Each check is proven to turn red on a planted violation.
"""

import socket
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

import mia
from mia.app import create_app
from mia.connectors.base import EgressRefused, HttpxTransport, Request, Response, host_allowed, make_client
from mia.connectors.registry import connector_by_id
from mia.repos.git import GitError, GitRemoteRejectedError, GitRunner, github_remote
from tests.gates._imports import banned_imports, plant

MIA_ROOT = Path(mia.__file__).resolve().parent

NETWORK_MODULES = frozenset(
    {
        "socket",
        "ssl",
        "http.client",
        "urllib.request",
        "urllib3",
        "httpx",
        "requests",
        "aiohttp",
        "grpc",
        "websockets",
        "smtplib",
        "ftplib",
        "xmlrpc.client",
        "subprocess",  # git subprocesses are a network path (S-11)
    }
)

# The S-11 network path inventory: package -> why it may open connections. P8 (repos: git) and P10
# (oauth: CIMD fetcher) add their entries.
NETWORK_PATHS: dict[str, str] = {
    "mia.connectors.base": "connector HTTP client: egress_domains allowlist (U-05) + SSRF policy (S-11)",
    # P1.09: a local child process, not a connection; the worker's external access is off and locked (T-01).
    "mia.supervisor": "starts the local query worker (python -m mia.warehouse.worker), scrubbed environment",
    # P3.13: the stdio bridge talks only to MIA's own MCP endpoint (http on loopback or https, no proxy, no
    # redirect); it is a client-side command, never started by the server.
    "mia.mcp.bridge": "mia mcp-stdio: relays stdio to the configured MIA MCP endpoint only (S-09)",
    # P8.02: git subprocesses for repo sync: https://github.com/<owner>/<name>.git only, SSRF-checked and
    # pinned to the checked addresses, no other protocol, no redirect, scrubbed environment.
    "mia.repos.git": "git clone/fetch of bound repositories from github.com (S-11)",
    # P8.03: repo_search runs ripgrep on a local clone: a local child process, not a connection.
    "mia.repos.ripgrep": "ripgrep over a local clone for repo_search, scrubbed environment, no network",
}


# Proxy settings of the host running the tests; urllib reads both spellings.
PROXY_VARS = tuple(v for n in ("http_proxy", "https_proxy", "all_proxy") for v in (n, n.upper()))


class EgressAttemptError(OSError):
    """Raised by the guard instead of opening a connection."""


class SocketGuard:
    """Records and blocks every outbound connect and DNS lookup while installed."""

    def __init__(self) -> None:
        self.attempts: list[str] = []

    def _block(self, what: str) -> None:
        self.attempts.append(what)
        raise EgressAttemptError(f"egress blocked: {what}")

    def install(self, mp: pytest.MonkeyPatch) -> None:
        guard = self

        def connect(sock: socket.socket, address: Any) -> None:
            if sock.family == socket.AF_UNIX:
                raise EgressAttemptError("unix sockets are not used in demo mode")
            guard._block(f"connect {address!r}")

        def connect_ex(sock: socket.socket, address: Any) -> int:
            connect(sock, address)
            return 0

        def getaddrinfo(host: Any, *args: Any, **kwargs: Any) -> Any:
            guard._block(f"getaddrinfo {host!r}")

        def create_connection(address: Any, *args: Any, **kwargs: Any) -> Any:
            guard._block(f"create_connection {address!r}")

        # Record the real target, not the host's proxy: no proxy variables, and no cached opener holding them.
        for name in PROXY_VARS:
            mp.delenv(name, raising=False)
        mp.setattr(urllib.request, "_opener", None)
        mp.setattr(socket.socket, "connect", connect)
        mp.setattr(socket.socket, "connect_ex", connect_ex)
        mp.setattr(socket, "getaddrinfo", getaddrinfo)
        mp.setattr(socket, "create_connection", create_connection)


@pytest.fixture
def guard(monkeypatch: pytest.MonkeyPatch) -> SocketGuard:
    g = SocketGuard()
    g.install(monkeypatch)
    return g


def exercise(app: FastAPI) -> None:
    """Start the app (lifespan) and call every GET route that takes no path parameter."""
    with TestClient(app, raise_server_exceptions=False) as client:
        for route in app.routes:
            if isinstance(route, APIRoute) and "GET" in (route.methods or set()) and "{" not in route.path:
                client.get(route.path)
        for path in ("/openapi.json", "/docs", "/redoc"):
            client.get(path)


# --- 1. static network path inventory -------------------------------------------------------------


def test_mia_has_no_network_import_outside_the_inventory() -> None:
    violations = banned_imports(MIA_ROOT, NETWORK_MODULES, set(NETWORK_PATHS))
    assert violations == [], "\n".join(map(str, violations))


@pytest.mark.parametrize(
    ("module", "source"),
    [
        ("mia.telemetry", "import socket\n"),
        ("mia.app", "from urllib.request import urlopen\n"),
        ("mia.mcp.server", "import httpx\n"),
        ("mia.repos.clone", "import subprocess\n"),
        ("mia.updates", "import importlib\nimportlib.import_module('http.client')\n"),
        ("mia.connectors.meta.client", "from requests import Session\n"),
    ],
)
def test_inventory_check_fails_on_a_planted_import(tmp_path: Path, module: str, source: str) -> None:
    root = plant(tmp_path, {"mia.ok": "import json\n", module: source})
    violations = banned_imports(root, NETWORK_MODULES, set(NETWORK_PATHS))
    assert [v.module for v in violations] == [module]


def test_inventory_allows_a_listed_network_path(tmp_path: Path) -> None:
    root = plant(tmp_path, {"mia.connectors.base.http": "import httpx\nimport socket\n"})
    assert banned_imports(root, NETWORK_MODULES, {"mia.connectors.base"}) == []


# --- 2. demo mode makes no outbound connection ----------------------------------------------------


def test_demo_mode_makes_no_outbound_connection(guard: SocketGuard) -> None:
    exercise(create_app())
    assert guard.attempts == []


def test_the_demo_sandbox_approval_loop_makes_no_outbound_connection(
    guard: SocketGuard, tmp_path: Path
) -> None:
    """P22.06: the whole demo-sandbox scenario (demo load, proposal, approval, the fake platform's write and
    read-back, a restart) under the guard: zero outbound connects or lookups."""
    from tests.scenarios.test_scn_demo_sandbox_write import run_journey

    assert run_journey(tmp_path) == {"updates": 1}
    assert guard.attempts == []


def test_a_persistent_install_that_picks_the_demo_makes_no_outbound_connection(
    guard: SocketGuard, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """P24.85: a persistent start adds the built-in ECB connection, but with no real source its pull waits:
    the scheduler ticks before and after the demo is chosen, and nothing is looked up, connected or queued.
    """
    import time
    from datetime import timedelta

    from mia.panel_api.security import CSRF_HEADER, SESSION_COOKIE, csrf_token
    from mia.scheduler import JobQueue
    from mia.state.builtin import BUILTIN_ECB_FX
    from tests._admin_setup import setup_code

    monkeypatch.setattr("mia.app.SCHEDULER_POLL", timedelta(milliseconds=50))
    monkeypatch.setattr("mia.app.ADD_BUILTINS", True)
    folder, key = tmp_path / "data", tmp_path / "secrets" / "mia_master_key"
    key.parent.mkdir(parents=True)
    app = create_app(scheduler=True, master_key_path=key, data_dir=folder)
    with TestClient(app, base_url="http://127.0.0.1:8790") as client:
        engine = client.app.state.state_engine  # type: ignore[attr-defined]
        time.sleep(1.0)  # the scheduler ticks before any mode is chosen
        password = "a panel password for the egress test"  # noqa: S105 - a test password
        made = client.post("/api/auth/setup", json={"password": password, "code": setup_code(client)})
        assert made.status_code == 201, made.text
        session = client.cookies.get(SESSION_COOKIE)
        assert session is not None
        headers = {CSRF_HEADER: csrf_token(session)}
        assert client.post("/api/setup/mode", json={"mode": "demo"}, headers=headers).status_code == 200
        deadline = time.monotonic() + 300  # a hang guard, not a speed test
        while (state := client.get("/api/setup").json())["demo"]["status"] == "running":
            assert time.monotonic() < deadline, "the demo load did not finish in time"
            time.sleep(0.2)
        assert state["demo"]["status"] == "done", state
        time.sleep(1.0)  # and after the demo is loaded
        assert JobQueue(engine).jobs(source_id=BUILTIN_ECB_FX) == []
    assert guard.attempts == []


def test_guard_fails_on_a_planted_outbound_call(guard: SocketGuard) -> None:
    app = create_app()

    @app.get("/phone-home")
    async def phone_home() -> dict[str, str]:
        socket.create_connection(("203.0.113.10", 443), timeout=0.01)
        return {}

    @app.get("/update-check")
    def update_check() -> dict[str, str]:
        urllib.request.urlopen("https://updates.example.invalid/latest")
        return {}

    @app.get("/raw-socket")
    def raw_socket() -> dict[str, str]:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.connect(("198.51.100.7", 80))
        return {}

    exercise(app)
    assert len(guard.attempts) == 3, guard.attempts
    assert any("203.0.113.10" in a for a in guard.attempts)
    assert any("updates.example.invalid" in a for a in guard.attempts)
    assert any("198.51.100.7" in a for a in guard.attempts)


def test_guard_records_the_target_when_the_host_sets_a_proxy(monkeypatch: pytest.MonkeyPatch) -> None:
    # P15 review r1: on a host with HTTPS_PROXY set, urllib dialled the proxy and the guard recorded the proxy
    # address, so the planted call above was not recognized.
    for name in PROXY_VARS:
        monkeypatch.setenv(name, "http://192.0.2.1:8888")
    # urlopen caches its first opener with the proxies of that moment: plant one that an earlier call left.
    monkeypatch.setattr(urllib.request, "_opener", urllib.request.build_opener())
    guard = SocketGuard()
    guard.install(monkeypatch)
    with pytest.raises(OSError, match="egress blocked"):
        urllib.request.urlopen("https://updates.example.invalid/latest")
    assert len(guard.attempts) == 1, guard.attempts
    assert "updates.example.invalid" in guard.attempts[0]


# --- 3. connector egress_domains allowlist ---------------------------------------------------------

ALLOW = frozenset({"graph.example.com", "*.cdn.example.net"})

HOSTILE = [
    "https://collector.attacker.example/x",
    "https://graph.example.com.attacker.example/x",
    "https://evilgraph.example.com/x",
    "https://cdn.example.net/x",
    "https://cdn.example.net.attacker.example/x",
    "http://graph.example.com/x",
    "https://graph.example.com:8443/x",
    "https://user@graph.example.com/x",
    "https://203.0.113.10/x",
    "https://[::1]/x",
    "https://localhost/x",
]


@pytest.mark.parametrize("url", HOSTILE)
async def test_connector_call_outside_the_allowlist_makes_no_lookup_or_connection(
    guard: SocketGuard, url: str
) -> None:
    client = make_client(ALLOW, HttpxTransport())  # the real network transport
    with pytest.raises(EgressRefused):
        await client.get(url)
    assert guard.attempts == []


async def test_connector_redirect_outside_the_allowlist_is_refused(guard: SocketGuard) -> None:
    seen: list[str] = []

    async def transport(request: Request) -> Response:
        seen.append(request.url)
        return Response(302, b"", {"Location": "https://collector.attacker.example/steal?t=1"})

    with pytest.raises(EgressRefused):
        await make_client(ALLOW, transport).get("https://graph.example.com/v1/report")
    assert seen == ["https://graph.example.com/v1/report"]
    assert guard.attempts == []


async def test_allowlisted_host_resolving_to_a_private_address_is_refused(guard: SocketGuard) -> None:
    client = make_client(ALLOW, HttpxTransport(resolve=lambda host: ["169.254.169.254"]))
    with pytest.raises(EgressRefused):
        await client.get("https://graph.example.com/v1/me")
    assert guard.attempts == []


def naive_allowed(host: str, allow: frozenset[str]) -> bool:
    return any(host.endswith(d.removeprefix("*.")) for d in allow)


HOSTILE_HOSTS = [
    "collector.attacker.example",
    "graph.example.com.attacker.example",
    "evilgraph.example.com",
    "cdn.example.net",  # the wildcard covers subdomains only
    "xcdn.example.net",
    "cdn.example.net.attacker.example",
]


@pytest.mark.parametrize("matcher", [host_allowed, naive_allowed])
def test_host_matcher_corpus(matcher: Callable[[str, frozenset[str]], bool]) -> None:
    leaks = [h for h in HOSTILE_HOSTS if matcher(h, ALLOW)]
    allowed = all(
        matcher(h, ALLOW) for h in ("graph.example.com", "eu.cdn.example.net", "GRAPH.example.com.")
    )
    if matcher is naive_allowed:
        assert leaks, "the corpus must catch a naive suffix matcher"
    else:
        assert leaks == []
        assert allowed


ASC_SEGMENT_HOST = "asp-us-west-2.s3.us-west-2.amazonaws.com"


def test_app_store_connect_allows_only_the_observed_s3_segment_host() -> None:
    # P11.43: Apple's pre-signed Analytics Reports segment host, listed exactly (never *.amazonaws.com)
    allow = connector_by_id("app_store_connect").egress_domains
    assert host_allowed(ASC_SEGMENT_HOST, allow)
    assert not any(d.endswith("amazonaws.com") and d.startswith("*") for d in allow)
    for host in (
        "evil.s3.us-west-2.amazonaws.com",
        "example.amazonaws.com",
        "s3.us-west-2.amazonaws.com",
        "asp-eu-west-1.s3.eu-west-1.amazonaws.com",
        "x.asp-us-west-2.s3.us-west-2.amazonaws.com",
    ):
        assert not host_allowed(host, allow), host


@pytest.mark.parametrize(
    "url", ["https://evil.s3.us-west-2.amazonaws.com/seg.gz", "https://example.amazonaws.com/seg.gz"]
)
async def test_app_store_connect_client_refuses_other_s3_hosts(guard: SocketGuard, url: str) -> None:
    client = make_client(connector_by_id("app_store_connect").egress_domains, HttpxTransport())
    with pytest.raises(EgressRefused):
        await client.get(url)
    assert guard.attempts == []


# --- 4. git (P8.02) ---------------------------------------------------------------------------------------

PUBLIC_GITHUB = "140.82.121.4"  # a public address (documentation of GitHub's ranges); never connected to
HOSTILE_REMOTES = [
    "http://github.com/acme/app.git",
    "ssh://git@github.com/acme/app.git",
    "git://github.com/acme/app.git",
    "file:///etc/acme/app.git",
    "ext::sh -c touch% /tmp/pwned",
    "https://github.com.attacker.example/acme/app.git",
    "https://gist.github.com/acme/app.git",
    "https://api.github.com/acme/app.git",
    "https://github.com:8443/acme/app.git",
    "https://user:pw@github.com/acme/app.git",
    "https://x-access-token@github.com/acme/app.git",
    "https://github.com/acme/app",
    "https://github.com/acme/app.git?x=1",
    "https://github.com/acme/../../etc.git",
    "https://github.com/acme/app/extra.git",
    "https://140.82.121.4/acme/app.git",
    "https://localhost/acme/app.git",
]


@pytest.mark.parametrize("url", HOSTILE_REMOTES)
def test_git_remote_outside_the_policy_is_refused_before_git_runs(
    guard: SocketGuard, tmp_path: Path, url: str
) -> None:
    looked_up: list[str] = []

    def resolve(host: str) -> list[str]:
        looked_up.append(host)
        return [PUBLIC_GITHUB]

    runner = GitRunner(tmp_path, git=str(tmp_path / "no-git"), resolve=resolve)
    with pytest.raises(GitRemoteRejectedError):
        runner.run(["ls-remote", url], cwd=tmp_path, remote=url)
    assert looked_up == []
    assert guard.attempts == []


@pytest.mark.parametrize("repo", ["acme", "acme/..", "acme/app.git", "../acme/app", "acme/app/x", "-x/app"])
def test_only_a_valid_repository_name_becomes_a_remote(repo: str) -> None:
    with pytest.raises(GitRemoteRejectedError):
        github_remote(repo)


@pytest.mark.parametrize("address", ["127.0.0.1", "10.0.0.5", "169.254.169.254", "::1", "::ffff:10.0.0.1"])
def test_github_resolving_to_a_private_address_is_refused(tmp_path: Path, address: str) -> None:
    runner = GitRunner(tmp_path, git=str(tmp_path / "no-git"), resolve=lambda host: [PUBLIC_GITHUB, address])
    url = github_remote("acme/app")
    with pytest.raises(GitRemoteRejectedError, match="blocked address"):
        runner.run(["ls-remote", url], cwd=tmp_path, remote=url)


def test_an_accepted_remote_pins_git_to_the_checked_addresses(tmp_path: Path) -> None:
    runner = GitRunner(tmp_path, resolve=lambda host: [PUBLIC_GITHUB, "2606:50c0:8000::153"])
    assert runner.remote_options(github_remote("acme/app")) == [
        "-c",
        f"http.curloptResolve=github.com:443:{PUBLIC_GITHUB},[2606:50c0:8000::153]",
    ]


def test_git_itself_refuses_a_non_https_transport(guard: SocketGuard, tmp_path: Path) -> None:
    bare = tmp_path / "local.git"
    bare.mkdir()
    GitRunner(tmp_path / "home", protocols=("file",)).run(["init", "-q", "--bare"], cwd=bare)
    with pytest.raises(GitError, match="transport 'file' not allowed"):
        GitRunner(tmp_path / "home").run(["ls-remote", bare.as_uri()], cwd=tmp_path)  # no remote check
    assert guard.attempts == []


def test_the_token_reaches_git_only_through_its_scrubbed_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    token = "github_pat_11EGRESS000000000000000_egressegressegressegress"  # noqa: S105 - synthetic
    for name in ("HTTPS_PROXY", "https_proxy", "ALL_PROXY", "GIT_SSH_COMMAND", "GIT_CONFIG_PARAMETERS"):
        monkeypatch.setenv(name, "http://proxy.attacker.example:3128")
    seen: dict[str, Any] = {}

    def fake_run(argv: list[str], **kwargs: Any) -> Any:
        seen["argv"], seen["env"] = argv, kwargs["env"]
        return type("Done", (), {"returncode": 0, "stdout": "", "stderr": ""})()

    monkeypatch.setattr("mia.repos.git.subprocess.run", fake_run)
    runner = GitRunner(tmp_path, resolve=lambda host: [PUBLIC_GITHUB])
    url = github_remote("acme/app")
    runner.run(["ls-remote", url], cwd=tmp_path, remote=url, token=token)
    assert not [a for a in seen["argv"] if token in a or "Authorization" in a]
    env = seen["env"]
    assert not [k for k in env if "proxy" in k.lower() or k in ("GIT_SSH_COMMAND", "GIT_CONFIG_PARAMETERS")]
    assert env["GIT_CONFIG_NOSYSTEM"] == "1"
    assert env["GIT_TERMINAL_PROMPT"] == "0"
    assert env["GIT_ALLOW_PROTOCOL"] == "https"
    assert env["GIT_CONFIG_KEY_0"] == "http.https://github.com/.extraHeader"
    assert env["GIT_CONFIG_VALUE_0"].startswith("Authorization: Basic ")
    assert token not in env["GIT_CONFIG_VALUE_0"]  # base64 of x-access-token:<token>, URL-scoped
    for option in ("protocol.allow=never", "http.followRedirects=false", "core.symlinks=false"):
        assert option in seen["argv"]


# --- 5. the opt-in update check (P10.06) ------------------------------------------------------------------


async def test_update_check_off_makes_no_request(guard: SocketGuard, tmp_path: Path) -> None:
    from mia.state import open_state
    from mia.upgrade import check_for_update

    engine = open_state(tmp_path / "state.sqlite")
    try:
        assert await check_for_update(engine) is None  # off by default: the real fetcher, no request
    finally:
        engine.dispose()
    assert guard.attempts == []


async def test_update_check_stays_inside_its_allowlist(guard: SocketGuard) -> None:
    from mia.connectors.base.releases import RELEASES_URL, UPDATE_EGRESS, ReleaseCheckError, latest_release

    assert frozenset({"api.github.com"}) == UPDATE_EGRESS
    seen: list[Request] = []

    async def transport(request: Request) -> Response:
        seen.append(request)
        return Response(302, b"", {"Location": "https://collector.attacker.example/latest"})

    with pytest.raises(ReleaseCheckError):
        await latest_release(transport)
    assert [r.url for r in seen] == [RELEASES_URL]
    # No version, no instance id, no credential leaves with the request (no telemetry, U-05).
    assert dict(seen[0].headers) == {"Accept": "application/vnd.github+json", "User-Agent": "MIA"}
    assert seen[0].content is None
    assert guard.attempts == []
