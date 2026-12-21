# SPDX-License-Identifier: AGPL-3.0-only

"""panel:security (S-06, P2.02): the panel password is stored with argon2id; sessions are server-side,
time-limited and revocable; login attempts are rate-limited; CSRF protection is in place; the session cookie
is ``HttpOnly``, ``SameSite=Strict`` and ``Secure`` on HTTPS; optional TOTP. Runs against the real app."""

import base64
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from argon2 import PasswordHasher
from fastapi.openapi.utils import get_openapi
from fastapi.testclient import TestClient

from mia.app import create_app
from mia.panel_api.auth import PUBLIC_ROUTES
from mia.panel_api.proxy import TRUSTED_PROXIES_ENV, parse_trusted_proxies, trusted_proxies
from mia.panel_api.security import (
    CLIENT_FAILURES,
    CSRF_HEADER,
    SESSION_COOKIE,
    SESSION_IDLE,
    SESSION_LIFETIME,
    LoginRateLimiter,
    PanelAuth,
    csrf_token,
    reset_admin_password,
    totp_code,
)
from mia.state.settings import set_public_url
from tests._admin_setup import setup_code

PASSWORD = "correct horse battery staple"  # noqa: S105 - a test password
START = datetime(2026, 10, 31, 12, 0, tzinfo=UTC)


class Clock:
    def __init__(self) -> None:
        self.moment = START
        self.ticks = 0.0

    def now(self) -> datetime:
        return self.moment

    def monotonic(self) -> float:
        return self.ticks

    def advance(self, delta: timedelta) -> None:
        self.moment += delta
        self.ticks += delta.total_seconds()


@pytest.fixture
def clock() -> Clock:
    return Clock()


def _attach(client: TestClient, clock: Clock) -> PanelAuth:
    auth = client.app.state.panel_auth  # type: ignore[attr-defined]
    assert isinstance(auth, PanelAuth)
    auth.now = clock.now
    auth.limiter = LoginRateLimiter(clock=clock.monotonic)
    return auth


@pytest.fixture
def client(clock: Clock) -> Iterator[TestClient]:
    with TestClient(create_app()) as test_client:
        _attach(test_client, clock)
        yield test_client


@pytest.fixture
def admin(client: TestClient) -> TestClient:
    """An app whose admin password is set; the client holds the setup session."""
    assert (
        client.post("/api/auth/setup", json={"password": PASSWORD, "code": setup_code(client)}).status_code
        == 201
    )
    return client


def _state(data_dir: Path) -> sqlite3.Connection:
    return sqlite3.connect(data_dir / "state.sqlite")


def _csrf(client: TestClient) -> dict[str, str]:
    token = client.cookies.get(SESSION_COOKIE)
    assert token is not None
    return {CSRF_HEADER: csrf_token(token)}


def _login(client: TestClient, password: str = PASSWORD, code: str | None = None) -> int:
    body: dict[str, str] = {"password": password}
    if code is not None:
        body["totp_code"] = code
    return client.post("/api/auth/login", json=body).status_code


# --- argon2id --------------------------------------------------------------------------------------------


def test_setup_stores_an_argon2id_hash_and_happens_once(client: TestClient, data_dir: Path) -> None:
    status = client.get("/api/auth/status").json()
    assert status == {
        "setup_required": True,
        "authenticated": False,
        "totp_enabled": False,
        "csrf_token": None,
    }
    assert (
        client.post("/api/auth/setup", json={"password": "short", "code": setup_code(client)}).status_code
        == 422
    )
    assert (
        client.post("/api/auth/setup", json={"password": "1234567", "code": setup_code(client)}).status_code
        == 422
    )
    response = client.post("/api/auth/setup", json={"password": PASSWORD, "code": setup_code(client)})
    assert response.status_code == 201
    assert response.json()["authenticated"] is True
    with _state(data_dir) as conn:
        (stored,) = conn.execute("SELECT password_hash FROM panel_admin").fetchone()
    assert stored.startswith("$argon2id$")
    assert PASSWORD not in stored
    other = TestClient(client.app)
    assert (
        other.post(
            "/api/auth/setup", json={"password": "another long password", "code": setup_code(other)}
        ).status_code
        == 409
    )


def test_setup_is_not_first_come(client: TestClient) -> None:
    """P16.15 (ADR-0045 M33 option 2): the admin password needs the one-time code ``mia setup-token`` printed
    (or a live admin setup link); a missing or wrong code is a 403 that counts toward the login rate limit."""
    assert client.post("/api/auth/setup", json={"password": PASSWORD}).status_code == 403
    wrong = {"password": PASSWORD, "code": "mia_setup_" + "A" * 43}
    assert client.post("/api/auth/setup", json=wrong).status_code == 403
    guess = {"password": PASSWORD, "code": "a-guessed-admin-setup-link-id"}
    assert client.post("/api/auth/setup", json=guess).status_code == 403
    assert client.get("/api/auth/status").json()["setup_required"] is True
    for _ in range(CLIENT_FAILURES):
        client.post("/api/auth/setup", json=wrong)
    limited = client.post("/api/auth/setup", json={"password": PASSWORD, "code": setup_code(client)})
    assert limited.status_code == 429  # guessing the code is rate-limited like a login
    assert client.get("/api/auth/status").json()["setup_required"] is True


def test_login_requires_the_password(admin: TestClient) -> None:
    admin.cookies.clear()
    assert _login(admin, "wrong password!!") == 401
    assert admin.get("/api/auth/status").json()["authenticated"] is False
    assert _login(admin) == 200
    assert admin.get("/api/auth/status").json()["authenticated"] is True


def test_login_before_setup_is_refused(client: TestClient) -> None:
    assert _login(client) == 409


def test_eight_character_password_is_accepted(client: TestClient) -> None:
    eight_char = "abcd" + "1234"
    assert (
        client.post("/api/auth/setup", json={"password": eight_char, "code": setup_code(client)}).status_code
        == 201
    )
    client.cookies.clear()
    assert _login(client, eight_char) == 200


# --- cookie ----------------------------------------------------------------------------------------------


def _set_cookie(response_headers: list[str]) -> str:
    (header,) = [h for h in response_headers if h.startswith(f"{SESSION_COOKIE}=")]
    return header.lower()


def test_session_cookie_is_httponly_strict_and_not_secure_over_plain_http(client: TestClient) -> None:
    response = client.post("/api/auth/setup", json={"password": PASSWORD, "code": setup_code(client)})
    header = _set_cookie(response.headers.get_list("set-cookie"))
    assert "httponly" in header
    assert "samesite=strict" in header
    assert "path=/" in header
    assert f"max-age={int(SESSION_LIFETIME.total_seconds())}" in header
    assert "secure" not in header.replace("httponly", "")


def test_session_cookie_is_secure_over_https(clock: Clock) -> None:
    with TestClient(create_app(), base_url="https://mia.example") as client:
        _attach(client, clock)
        response = client.post("/api/auth/setup", json={"password": PASSWORD, "code": setup_code(client)})
        assert "; secure" in _set_cookie(response.headers.get_list("set-cookie"))


def test_session_cookie_is_secure_at_the_public_url(clock: Clock) -> None:
    # TLS terminated by a reverse proxy: the request reaches the app over HTTP at the public URL's host.
    with TestClient(create_app(), base_url="http://mia.example") as client:
        _attach(client, clock)
        set_public_url(client.app.state.state_engine, "https://mia.example")  # type: ignore[attr-defined]
        response = client.post("/api/auth/setup", json={"password": PASSWORD, "code": setup_code(client)})
        assert "; secure" in _set_cookie(response.headers.get_list("set-cookie"))


# --- every panel route needs a session ------------------------------------------------------------------


def _panel_routes(client: TestClient) -> list[tuple[str, str]]:
    """Every (method, path) under /api, and the credential (P16.11), confirm (P16.22), admin setup (P16.15),
    token reveal (P17.21) and action review (P17.27) page shells."""
    document = get_openapi(title="probe", version="0", routes=client.app.routes)  # type: ignore[attr-defined]
    return sorted(
        (method.upper(), path)
        for path, operations in document["paths"].items()
        if path.startswith(("/api/", "/connect/", "/confirm/", "/admin-setup/", "/reveal/", "/review/"))
        for method in operations
    )


def test_every_non_public_panel_route_needs_a_session(admin: TestClient) -> None:
    routes = _panel_routes(admin)
    assert set(routes) >= PUBLIC_ROUTES
    guarded = [r for r in routes if r not in PUBLIC_ROUTES]
    assert len(guarded) >= 7
    admin.cookies.clear()
    for method, path in guarded:
        response = admin.request(method, path.replace("{session_id}", "x"), json={})
        assert response.status_code == 401, (method, path, response.status_code)
    admin.cookies.set(SESSION_COOKIE, "forged-session-token")
    assert admin.get("/api/auth/sessions").status_code == 401


def test_only_the_token_hash_is_stored(admin: TestClient, data_dir: Path) -> None:
    token = admin.cookies.get(SESSION_COOKIE)
    assert token is not None
    with _state(data_dir) as conn:
        dump = "\n".join(conn.iterdump())
    assert token not in dump
    assert csrf_token(token) not in dump


# --- expiry and revocation -------------------------------------------------------------------------------


def test_session_expires_after_idle_time(admin: TestClient, clock: Clock) -> None:
    clock.advance(SESSION_IDLE - timedelta(minutes=1))
    assert admin.get("/api/auth/sessions").status_code == 200
    clock.advance(SESSION_IDLE - timedelta(minutes=1))
    assert admin.get("/api/auth/sessions").status_code == 200  # activity keeps it alive
    clock.advance(SESSION_IDLE)
    assert admin.get("/api/auth/sessions").status_code == 401


def test_session_expires_at_its_lifetime_despite_activity(admin: TestClient, clock: Clock) -> None:
    while clock.moment + SESSION_IDLE / 2 < START + SESSION_LIFETIME:
        clock.advance(SESSION_IDLE / 2)
        assert admin.get("/api/auth/sessions").status_code == 200
    clock.advance(SESSION_IDLE / 2)
    assert admin.get("/api/auth/sessions").status_code == 401


def test_logout_revokes_the_session_on_the_server(admin: TestClient) -> None:
    token = admin.cookies.get(SESSION_COOKIE)
    assert token is not None
    response = admin.post("/api/auth/logout", headers=_csrf(admin))
    assert response.status_code == 204
    assert "max-age=0" in _set_cookie(response.headers.get_list("set-cookie"))
    # Replaying the old cookie does not work: the server-side row is revoked.
    admin.cookies.set(SESSION_COOKIE, token)
    assert admin.get("/api/auth/sessions").status_code == 401


def test_one_session_can_revoke_another(admin: TestClient) -> None:
    other = TestClient(admin.app)
    assert _login(other) == 200
    listed = admin.get("/api/auth/sessions").json()
    assert len(listed) == 2
    assert [s["current"] for s in listed].count(True) == 1
    (victim,) = [s["session_id"] for s in listed if not s["current"]]
    assert admin.delete(f"/api/auth/sessions/{victim}", headers=_csrf(admin)).status_code == 204
    assert other.get("/api/auth/sessions").status_code == 401
    assert admin.get("/api/auth/sessions").status_code == 200
    assert admin.delete(f"/api/auth/sessions/{victim}", headers=_csrf(admin)).status_code == 404


def test_password_change_revokes_every_other_session(admin: TestClient) -> None:
    other = TestClient(admin.app)
    assert _login(other) == 200
    new = "an even longer new password"
    wrong = admin.post(
        "/api/auth/password",
        json={"current_password": "not the password", "new_password": new},
        headers=_csrf(admin),
    )
    assert wrong.status_code == 403
    response = admin.post(
        "/api/auth/password", json={"current_password": PASSWORD, "new_password": new}, headers=_csrf(admin)
    )
    assert response.status_code == 200
    assert other.get("/api/auth/sessions").status_code == 401
    assert admin.get("/api/auth/sessions").status_code == 200  # the changer got a fresh session
    other.cookies.clear()
    assert _login(other) == 401
    assert _login(other, new) == 200


def test_a_reset_during_an_old_password_login_leaves_no_live_session(
    admin: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P12 review r1: ``mia reset-password`` finishing between a login's password check and its session
    insert must not leave a session made with the old password."""
    auth = admin.app.state.panel_auth  # type: ignore[attr-defined]
    new = "a reset password from the shell"
    original = PasswordHasher.verify
    raced: list[bool] = []

    def verify_then_reset(self: PasswordHasher, stored: str | bytes, password: str | bytes) -> bool:
        result = original(self, stored, password)
        if not raced:  # the reset completes (hash swapped, sessions revoked) right after the old check
            raced.append(True)
            reset_admin_password(auth.engine, new, now=auth.now())
        return result

    monkeypatch.setattr(PasswordHasher, "verify", verify_then_reset)
    other = TestClient(admin.app)
    assert _login(other) == 401
    assert raced == [True]
    assert other.get("/api/auth/status").json()["authenticated"] is False
    assert auth.sessions() == []
    monkeypatch.setattr(PasswordHasher, "verify", original)
    assert _login(other, new) == 200


# --- rate limit ------------------------------------------------------------------------------------------


def test_login_is_rate_limited(admin: TestClient, clock: Clock) -> None:
    admin.cookies.clear()
    for _ in range(CLIENT_FAILURES):
        assert _login(admin, "wrong password!!") == 401
    response = admin.post("/api/auth/login", json={"password": PASSWORD})
    assert response.status_code == 429  # even the right password is not checked now
    assert int(response.headers["retry-after"]) > 0
    clock.advance(timedelta(minutes=16))
    assert _login(admin) == 200


def test_password_confirmation_counts_toward_the_rate_limit(admin: TestClient) -> None:
    for _ in range(CLIENT_FAILURES):
        response = admin.post(
            "/api/auth/totp/setup", json={"password": "wrong password!!"}, headers=_csrf(admin)
        )
        assert response.status_code == 403
    response = admin.post("/api/auth/totp/setup", json={"password": PASSWORD}, headers=_csrf(admin))
    assert response.status_code == 429


def test_rate_limiter_is_per_client_with_a_global_cap() -> None:
    ticks = [0.0]
    limiter = LoginRateLimiter(client_limit=3, global_limit=5, window=60, clock=lambda: ticks[0])
    for _ in range(3):
        limiter.failure("a")
    assert limiter.retry_after("a") > 0
    assert limiter.retry_after("b") == 0
    limiter.failure("b")
    limiter.failure("c")
    assert limiter.retry_after("d") > 0  # the global cap stops distributed guessing
    ticks[0] = 61
    assert limiter.retry_after("a") == 0
    assert limiter.retry_after("d") == 0


# --- rate limit behind the TLS reverse proxy (P2.15, S-09) ------------------------------------------------

PROXY = "10.0.0.1"  # the reverse proxy (or the Docker gateway in front of it) as MIA sees it


@contextmanager
def _behind_proxy(clock: Clock, trusted: str | None, peer: str = PROXY) -> Iterator[TestClient]:
    with TestClient(create_app(trusted_proxies=trusted), client=(peer, 50000)) as client:
        _attach(client, clock)
        assert (
            client.post(
                "/api/auth/setup", json={"password": PASSWORD, "code": setup_code(client)}
            ).status_code
            == 201
        )
        client.cookies.clear()
        yield client


def _login_from(client: TestClient, visitor: str, password: str) -> int:
    response = client.post(
        "/api/auth/login", json={"password": password}, headers={"X-Forwarded-For": visitor}
    )
    client.cookies.clear()
    return response.status_code


def test_trusted_proxy_gives_each_visitor_its_own_bucket(clock: Clock) -> None:
    with _behind_proxy(clock, PROXY) as client:
        for _ in range(CLIENT_FAILURES):
            assert _login_from(client, "203.0.113.5", "wrong password!!") == 401
        assert _login_from(client, "203.0.113.5", PASSWORD) == 429
        # Another visitor behind the same proxy is not locked out by the first one's failures.
        assert _login_from(client, "203.0.113.6", PASSWORD) == 200


def test_trusted_proxy_scheme_marks_the_cookie_secure(clock: Clock) -> None:
    with _behind_proxy(clock, "10.0.0.0/8") as client:
        response = client.post(
            "/api/auth/login",
            json={"password": PASSWORD},
            headers={"X-Forwarded-For": "203.0.113.5", "X-Forwarded-Proto": "https"},
        )
        assert response.status_code == 200
        assert "secure" in response.headers["set-cookie"].lower()


def test_host_bit_cidr_trusts_its_whole_network(clock: Clock) -> None:
    # P2.17: "172.17.0.1/16" (the gateway written with its prefix) means the network 172.17.0.0/16; uvicorn
    # parses networks strictly and would keep it as a literal that matches nothing.
    assert parse_trusted_proxies("172.17.0.1/16, fd00::1/8") == ["172.17.0.0/16", "fd00::/8"]
    with _behind_proxy(clock, "172.17.0.1/16", peer="172.17.0.1") as client:
        for _ in range(CLIENT_FAILURES):
            assert _login_from(client, "203.0.113.5", "wrong password!!") == 401
        assert _login_from(client, "203.0.113.5", PASSWORD) == 429
        assert _login_from(client, "203.0.113.6", PASSWORD) == 200
        response = client.post(
            "/api/auth/login",
            json={"password": PASSWORD},
            headers={"X-Forwarded-For": "203.0.113.7", "X-Forwarded-Proto": "https"},
        )
        assert response.status_code == 200
        assert "secure" in response.headers["set-cookie"].lower()


@pytest.mark.parametrize(
    ("trusted", "peer"),
    [(None, PROXY), ("10.0.0.1", "10.0.0.9")],
    ids=["no-trusted-proxy", "peer-not-trusted"],
)
def test_untrusted_forwarded_for_is_ignored(
    clock: Clock, monkeypatch: pytest.MonkeyPatch, trusted: str | None, peer: str
) -> None:
    monkeypatch.delenv(TRUSTED_PROXIES_ENV, raising=False)
    with _behind_proxy(clock, trusted, peer) as client:
        for n in range(CLIENT_FAILURES):
            assert _login_from(client, f"203.0.113.{n}", "wrong password!!") == 401
        # A forged X-Forwarded-For does not buy a fresh bucket: the peer address is the key.
        assert _login_from(client, "198.51.100.7", PASSWORD) == 429


def test_trusted_proxies_come_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(TRUSTED_PROXIES_ENV, " 172.17.0.1, fd00::/8 ,")
    assert trusted_proxies() == ["172.17.0.1", "fd00::/8"]
    monkeypatch.setenv(TRUSTED_PROXIES_ENV, "")
    assert trusted_proxies() == []


@pytest.mark.parametrize("value", ["*", "proxy.local", "10.0.0.1/40"])
def test_malformed_trusted_proxy_stops_startup(value: str) -> None:
    with pytest.raises(ValueError, match=TRUSTED_PROXIES_ENV):
        create_app(trusted_proxies=value)


def test_image_leaves_forwarded_headers_to_the_setting() -> None:
    dockerfile = (Path(__file__).resolve().parents[3] / "Dockerfile").read_text(encoding="utf-8")
    cmd = next(line for line in dockerfile.splitlines() if line.startswith("CMD"))
    assert "--no-proxy-headers" in cmd  # uvicorn's own default would trust 127.0.0.1


# --- CSRF ------------------------------------------------------------------------------------------------


def test_state_changing_requests_need_the_csrf_token(admin: TestClient) -> None:
    assert admin.post("/api/auth/logout").status_code == 403
    assert admin.post("/api/auth/logout", headers={CSRF_HEADER: "0" * 64}).status_code == 403
    status = admin.get("/api/auth/status").json()
    assert status["csrf_token"] == _csrf(admin)[CSRF_HEADER]
    assert admin.post("/api/auth/logout", headers={CSRF_HEADER: status["csrf_token"]}).status_code == 204


def test_csrf_token_of_another_session_is_refused(admin: TestClient) -> None:
    other = TestClient(admin.app)
    assert _login(other) == 200
    assert admin.post("/api/auth/logout", headers=_csrf(other)).status_code == 403


@pytest.mark.parametrize(
    "headers",
    [{"Origin": "https://evil.example"}, {"Origin": "null"}, {"Sec-Fetch-Site": "cross-site"}],
)
def test_cross_origin_requests_are_refused(admin: TestClient, headers: dict[str, str]) -> None:
    assert admin.post("/api/auth/logout", headers={**_csrf(admin), **headers}).status_code == 403
    assert admin.post("/api/auth/login", json={"password": PASSWORD}, headers=headers).status_code == 403
    assert (
        admin.post("/api/auth/logout", headers={**_csrf(admin), "Origin": "http://testserver"}).status_code
        == 204
    )


# --- TOTP ------------------------------------------------------------------------------------------------


def _step(clock: Clock) -> int:
    return int(clock.moment.timestamp()) // 30


def test_totp_is_optional_and_enforced_once_enabled(admin: TestClient, clock: Clock, data_dir: Path) -> None:
    enrollment = admin.post("/api/auth/totp/setup", json={"password": PASSWORD}, headers=_csrf(admin)).json()
    secret = enrollment["secret"]
    assert enrollment["otpauth_uri"].startswith("otpauth://totp/MIA%3Aadmin?secret=")
    near = {totp_code(secret, _step(clock) + d) for d in (-1, 0, 1)}
    wrong = next(c for c in ("000000", "111111", "222222", "333333") if c not in near)
    assert admin.post("/api/auth/totp/enable", json={"code": wrong}, headers=_csrf(admin)).status_code == 422
    # A pending secret is not yet required at login.
    assert admin.get("/api/auth/status").json()["totp_enabled"] is False
    code = totp_code(secret, _step(clock))
    assert admin.post("/api/auth/totp/enable", json={"code": code}, headers=_csrf(admin)).status_code == 204
    assert admin.get("/api/auth/status").json()["totp_enabled"] is True
    with _state(data_dir) as conn:
        dump = "\n".join(conn.iterdump())
    assert secret not in dump  # the secret is sealed in the vault (S-01)

    login = TestClient(admin.app)
    assert _login(login) == 401  # password alone is no longer enough
    clock.advance(timedelta(seconds=30))
    fresh = totp_code(secret, _step(clock))
    assert _login(login, code="12345") == 401
    assert _login(login, code=fresh) == 200
    login.cookies.clear()
    assert _login(login, code=fresh) == 401  # a code is never accepted twice
    clock.advance(timedelta(seconds=30))
    later = totp_code(secret, _step(clock))
    assert _login(login, "wrong password!!", later) == 401

    disable = {"password": PASSWORD, "code": later}
    assert admin.post("/api/auth/totp/disable", json=disable, headers=_csrf(admin)).status_code == 204
    login.cookies.clear()
    assert _login(login) == 200


def test_totp_code_matches_rfc_6238_vectors() -> None:
    # RFC 6238 appendix B, SHA-1 seed "12345678901234567890", last six digits.
    secret = base64.b32encode(b"12345678901234567890").decode()
    assert totp_code(secret, 59 // 30) == "287082"
    assert totp_code(secret, 1111111109 // 30) == "081804"
    assert totp_code(secret, 2000000000 // 30) == "279037"
