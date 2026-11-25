# SPDX-License-Identifier: AGPL-3.0-only

"""The user's own Google OAuth client for C-08 (docs/connectors/google-ads.md, framework "Authentication").

The user creates an OAuth client in their own Google Cloud project and enters its client ID and secret.
The panel sends the browser to Google's consent page with PKCE (S256) and a one-time ``state``; Google
redirects back to the panel (a loopback address, or the public URL of a remote install) with a code, which
MIA trades once for a refresh token (``access_type=offline``, ``prompt=consent``). Every run trades the
refresh token for a short access token, cached until shortly before it expires.

``invalid_grant`` means the refresh token no longer works. Its most common cause is an OAuth consent screen
left in "Testing" status, where Google expires refresh tokens after 7 days; the error names that first
(``INVALID_GRANT_HINT``). The developer token is not sent: Google ignores it since 2026-09-09.
No secret ever appears in a message (S-01).
"""

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Final, Protocol
from urllib.parse import urlencode

from mia.connectors.base import AuthError, BadResponse, HttpClient, RequestRejected
from mia.connectors.base.pkce import pkce_challenge, pkce_pair

AUTHORIZATION_URL: Final = "https://accounts.google.com/o/oauth2/v2/auth"
"""Opened by the user's browser only; MIA itself never calls it."""
TOKEN_URL: Final = "https://oauth2.googleapis.com/token"  # noqa: S105 - an endpoint, not a secret
SCOPE: Final = "https://www.googleapis.com/auth/adwords"
"""The only Google Ads scope; writing stays off per action until the user enables it (D-13)."""
RENEW_BEFORE: Final = timedelta(minutes=5)
INVALID_GRANT_HINT: Final = (
    "Google refused the refresh token (invalid_grant). Most likely cause: the OAuth consent screen of your "
    "Google Cloud project is in 'Testing' status, where refresh tokens expire after 7 days; set it to "
    "'In production' and sign in with Google again. Other causes: access was removed in the Google account, "
    "the password changed, or the OAuth client was deleted."
)
INVALID_CLIENT: Final = "Google rejected the OAuth client: check the client ID and the client secret."
__all__ = [
    "INVALID_GRANT_HINT",
    "RefreshTokens",
    "TokenProvider",
    "authorization_url",
    "exchange_code",
    "pkce_challenge",
    "pkce_pair",
]


class TokenProvider(Protocol):
    """Any Google Ads bearer token source (OAuth refresh token or service account JSON key)."""

    static: str | None

    async def bearer(self, client: HttpClient) -> str: ...


def authorization_url(client_id: str, redirect_uri: str, state: str, code_challenge: str) -> str:
    """Google's consent page for the read and write Google Ads scope, asking for a refresh token."""
    query = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": SCOPE,
        "access_type": "offline",
        "prompt": "consent",
        "include_granted_scopes": "false",
        "state": state,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
    }
    return f"{AUTHORIZATION_URL}?{urlencode(query)}"


def _token_answer(body: object) -> Mapping[str, object]:
    answer = body
    if isinstance(answer, bytes | bytearray):
        try:
            answer = json.loads(answer)
        except (UnicodeDecodeError, ValueError):
            answer = None
    if not isinstance(answer, Mapping):
        raise BadResponse("the token endpoint did not answer a JSON object")
    return answer


async def _post_token(client: HttpClient, form: Mapping[str, str], refused: str) -> Mapping[str, object]:
    """POST a grant to the token endpoint; HTTP 400 (``invalid_grant`` and kin) is ``AuthError(refused)``."""
    try:
        response = await client.request(
            "POST",
            TOKEN_URL,
            headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
            content=urlencode(form).encode("ascii"),
        )
    except AuthError:  # HTTP 401: Google answers invalid_client this way
        raise AuthError(INVALID_CLIENT) from None
    except RequestRejected as exc:
        if exc.status == 400:
            raise AuthError(refused) from None
        raise
    return _token_answer(response.body)


CODE_REFUSED: Final = (
    "Google refused the sign-in code (expired, used twice, or the redirect address differs from the one "
    "registered in the OAuth client); sign in with Google again."
)


async def exchange_code(
    client: HttpClient, client_id: str, client_secret: str, code: str, redirect_uri: str, verifier: str
) -> str:
    """The refresh token for the authorization code Google redirected back with (used once)."""
    answer = await _post_token(
        client,
        {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
            "client_id": client_id,
            "client_secret": client_secret,
            "code_verifier": verifier,
        },
        CODE_REFUSED,
    )
    refresh = answer.get("refresh_token")
    if not isinstance(refresh, str) or not refresh:
        raise AuthError(
            "Google returned no refresh token: remove MIA's access in your Google account "
            "(Security → Third-party access) and sign in with Google again."
        )
    scopes = str(answer.get("scope") or SCOPE).split()
    if SCOPE not in scopes:
        raise AuthError("the Google Ads scope was not granted; sign in again and allow Google Ads access")
    return refresh


@dataclass
class RefreshTokens:
    """Access tokens traded for the stored refresh token, cached until shortly before expiry.

    ``static`` is a fixed token that is never traded: a connector without a credential (contract suite,
    documentation fixtures) sends it, and only a fake API accepts it.
    """

    client_id: str | None
    client_secret: str | None
    refresh_token: str | None
    now: Callable[[], datetime]
    static: str | None = None
    _token: str | None = None
    _expires: datetime | None = None

    def __repr__(self) -> str:  # never a secret
        return f"RefreshTokens(client_id={self.client_id!r})"

    async def bearer(self, client: HttpClient) -> str:
        if self.static is not None:
            return f"Bearer {self.static}"
        moment = self.now()
        if self._token is None or self._expires is None or self._expires - moment < RENEW_BEFORE:
            self._token, self._expires = await self._trade(client, moment)
        return f"Bearer {self._token}"

    async def _trade(self, client: HttpClient, moment: datetime) -> tuple[str, datetime]:
        if not self.client_id or not self.client_secret:
            raise AuthError(
                "the credential needs a service account JSON key or the OAuth client ID and client secret"
            )
        if not self.refresh_token:
            raise AuthError("not signed in yet: use 'Sign in with Google' on the connection first")
        answer = await _post_token(
            client,
            {
                "grant_type": "refresh_token",
                "refresh_token": self.refresh_token,
                "client_id": self.client_id,
                "client_secret": self.client_secret,
            },
            INVALID_GRANT_HINT,
        )
        token = answer.get("access_token")
        expires_in = answer.get("expires_in", 3600)
        if not isinstance(token, str) or not token or isinstance(expires_in, bool):
            raise BadResponse("the token endpoint answered without an access token")
        try:
            seconds = int(str(expires_in))
        except (TypeError, ValueError):
            raise BadResponse("the token endpoint answered a malformed expires_in") from None
        return token, moment.astimezone(UTC) + timedelta(seconds=seconds)
