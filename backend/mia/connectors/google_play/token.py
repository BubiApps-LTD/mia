# SPDX-License-Identifier: AGPL-3.0-only

"""Google service-account access tokens (docs/connectors/google-play.md).

The user pastes the service account's JSON key. MIA signs a short RS256 assertion with its private key
(``iss`` = the account's e-mail, ``scope`` = the three read scopes, ``aud`` = Google's token endpoint) and
trades it at ``oauth2.googleapis.com/token`` (JWT bearer grant, RFC 7523) for an access token of about one
hour. The token is cached and traded anew shortly before it expires. The private key stays in memory only
for signing and never appears in a message (S-01).
"""

import base64
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Final
from urllib.parse import urlencode

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.serialization import load_pem_private_key

from mia.connectors.base import AuthError, BadResponse, HttpClient, RequestRejected

TOKEN_URL: Final = "https://oauth2.googleapis.com/token"  # noqa: S105 - an endpoint, not a secret
GRANT_TYPE: Final = "urn:ietf:params:oauth:grant-type:jwt-bearer"
SCOPES: Final = (
    "https://www.googleapis.com/auth/devstorage.read_only",
    "https://www.googleapis.com/auth/playdeveloperreporting",
    "https://www.googleapis.com/auth/androidpublisher",
)
"""Read scopes only: the report bucket, the Reporting API and the Android Publisher API (D-13)."""
ASSERTION_LIFETIME: Final = timedelta(hours=1)
"""Google's ceiling for the assertion's ``exp - iat``."""
RENEW_BEFORE: Final = timedelta(minutes=5)
"""A cached access token is traded anew once less than this is left."""


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


@dataclass(frozen=True)
class ServiceAccountKey:
    """The parts of a service account JSON key MIA uses (the private key is never shown)."""

    client_email: str
    key: rsa.RSAPrivateKey
    key_id: str | None = None

    def __repr__(self) -> str:  # never the key
        return f"ServiceAccountKey(client_email={self.client_email!r})"


def load_service_account(text: str) -> ServiceAccountKey:
    """The pasted JSON key; ``AuthError`` naming what is wrong (never the key) otherwise."""
    try:
        document = json.loads(text)
    except (TypeError, ValueError):
        raise AuthError("the service account key is not the JSON key file Google created") from None
    if not isinstance(document, Mapping) or document.get("type") != "service_account":
        raise AuthError("the JSON key is not a service account key (type service_account)")
    email = document.get("client_email")
    pem = document.get("private_key")
    if not isinstance(email, str) or "@" not in email or not isinstance(pem, str) or not pem.strip():
        raise AuthError("the service account key lacks client_email or private_key")
    uri = document.get("token_uri")
    if uri is not None and uri != TOKEN_URL:
        raise AuthError("the service account key names another token endpoint than Google's")
    try:
        key = load_pem_private_key(pem.replace("\\n", "\n").encode("utf-8"), password=None)
    except (ValueError, TypeError):
        raise AuthError("the private key of the service account key is not readable") from None
    if not isinstance(key, rsa.RSAPrivateKey):
        raise AuthError("the private key of the service account key is not an RSA key")
    key_id = document.get("private_key_id")
    return ServiceAccountKey(email, key, key_id if isinstance(key_id, str) and key_id else None)


def sign_assertion(account: ServiceAccountKey, issued_at: datetime, scopes: tuple[str, ...] = SCOPES) -> str:
    """The RS256 JWT the token endpoint trades for an access token (``scopes``: Play's read scopes unless
    another Google connector, such as GA4, names its own)."""
    header: dict[str, Any] = {"alg": "RS256", "typ": "JWT"}
    if account.key_id:
        header["kid"] = account.key_id
    claims = {
        "iss": account.client_email,
        "scope": " ".join(scopes),
        "aud": TOKEN_URL,
        "iat": int(issued_at.timestamp()),
        "exp": int((issued_at + ASSERTION_LIFETIME).timestamp()),
    }
    signing_input = ".".join(
        _b64(json.dumps(part, separators=(",", ":"), sort_keys=True).encode()) for part in (header, claims)
    )
    signature = account.key.sign(signing_input.encode("ascii"), padding.PKCS1v15(), hashes.SHA256())
    return f"{signing_input}.{_b64(signature)}"


@dataclass
class AccessTokens:
    """The access token of one service account, traded at the token endpoint and cached.

    ``static`` is a fixed token that is never traded: a connector without a key (contract suite,
    documentation fixtures) sends it, and only a fake API accepts it.
    """

    account: ServiceAccountKey | None
    now: Callable[[], datetime]
    static: str | None = None
    scopes: tuple[str, ...] = SCOPES
    """The read scopes the assertion asks for (GA4 asks ``analytics.readonly`` only)."""
    _token: str | None = None
    _expires: datetime | None = None

    async def bearer(self, client: HttpClient) -> str:
        """``Bearer <token>``, traded anew when the cached one is close to expiry."""
        if self.static is not None:
            return f"Bearer {self.static}"
        moment = self.now()
        if self._token is None or self._expires is None or self._expires - moment < RENEW_BEFORE:
            self._token, self._expires = await self._trade(client, moment)
        return f"Bearer {self._token}"

    async def _trade(self, client: HttpClient, moment: datetime) -> tuple[str, datetime]:
        if self.account is None:
            raise AuthError("no service account key")
        body = urlencode(
            {"grant_type": GRANT_TYPE, "assertion": sign_assertion(self.account, moment, self.scopes)}
        )
        try:
            response = await client.request(
                "POST",
                TOKEN_URL,
                headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
                content=body.encode("ascii"),
            )
        except RequestRejected as exc:
            if exc.status == 400:  # invalid_grant: a deleted or disabled key, or a wrong clock
                raise AuthError(
                    "Google rejected the service account key (deleted, disabled or a wrong system clock)"
                ) from None
            raise
        answer: object = response.body
        if isinstance(answer, bytes | bytearray):
            try:
                answer = json.loads(answer)
            except (UnicodeDecodeError, ValueError):
                answer = None
        if not isinstance(answer, Mapping):
            raise BadResponse("the token endpoint did not answer a JSON object")
        token = answer.get("access_token")
        expires_in = answer.get("expires_in", 3600)
        if not isinstance(token, str) or not token or isinstance(expires_in, bool):
            raise BadResponse("the token endpoint answered without an access token")
        try:
            seconds = int(str(expires_in))
        except (TypeError, ValueError):
            raise BadResponse("the token endpoint answered a malformed expires_in") from None
        return token, moment.astimezone(UTC) + timedelta(seconds=seconds)
