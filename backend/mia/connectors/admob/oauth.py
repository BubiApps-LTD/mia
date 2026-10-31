# SPDX-License-Identifier: AGPL-3.0-only

"""The user's own Google OAuth client for C-12 (docs/connectors/admob.md, framework "Authentication").

The same sign-in as Google Ads (``google_ads.oauth``: PKCE S256, one-time ``state``, ``access_type=offline``,
``prompt=consent``, refresh token traded for cached access tokens) with the two read-only AdMob scopes.
AdMob has no service-account access (SP-13). ``invalid_grant`` names the "Testing" consent screen first.
No secret ever appears in a message (S-01).
"""

from typing import Final
from urllib.parse import urlencode

from mia.connectors.base import AuthError, HttpClient
from mia.connectors.google_ads.oauth import (
    INVALID_GRANT_HINT,
    TOKEN_URL,
    RefreshTokens,
)
from mia.connectors.google_ads.oauth import (
    _post_token as post_token,
)

AUTHORIZATION_URL: Final = "https://accounts.google.com/o/oauth2/v2/auth"
"""Opened by the user's browser only; MIA itself never calls it."""
SCOPES: Final = (
    "https://www.googleapis.com/auth/admob.readonly",
    "https://www.googleapis.com/auth/admob.report",
)
"""Read-only AdMob scopes; AdMob has no write in v1."""
CODE_REFUSED: Final = (
    "Google refused the sign-in code (expired, used twice, or the redirect address differs from the one "
    "registered in the OAuth client); sign in with Google again."
)
__all__ = ["INVALID_GRANT_HINT", "SCOPES", "TOKEN_URL", "RefreshTokens", "authorization_url", "exchange_code"]


def authorization_url(client_id: str, redirect_uri: str, state: str, code_challenge: str) -> str:
    """Google's consent page for the AdMob read scopes, asking for a refresh token."""
    query = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": " ".join(SCOPES),
        "access_type": "offline",
        "prompt": "consent",
        "include_granted_scopes": "false",
        "state": state,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
    }
    return f"{AUTHORIZATION_URL}?{urlencode(query)}"


async def exchange_code(
    client: HttpClient, client_id: str, client_secret: str, code: str, redirect_uri: str, verifier: str
) -> str:
    """The refresh token for the authorization code Google redirected back with (used once)."""
    answer = await post_token(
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
    granted = str(answer.get("scope") or " ".join(SCOPES)).split()
    missing = [s for s in SCOPES if s not in granted]
    if missing:
        raise AuthError("the AdMob scopes were not all granted; sign in again and allow AdMob access")
    return refresh
