# SPDX-License-Identifier: AGPL-3.0-only

"""Apple Ads OAuth client credentials (docs/connectors/apple-ads.md): the client secret JWT and access tokens.

The user creates an ES256 (P-256) key pair, uploads the public key in Apple Ads (Account Settings → API)
and gives MIA the private key with the client ID, team ID and key ID Apple shows next to it. MIA signs the
**client secret** itself: a JWT with header ``alg=ES256, kid=<key id>`` and claims ``sub=<client id>``,
``iss=<team id>``, ``aud=https://appleid.apple.com``, ``iat``, ``exp``. Apple accepts a client secret of
less than 180 days; MIA signs a short one (``CLIENT_SECRET_LIFETIME``) and signs it anew shortly before it
expires, so it never runs out while the key stays valid. The client secret is traded at
``appleid.apple.com/auth/oauth2/token`` (``grant_type=client_credentials``, ``scope=searchadsorg``) for an
access token of one hour, cached until shortly before it expires. The private key and both tokens never
appear in a message (S-01).
"""

import base64
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Final
from urllib.parse import urlencode

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

from mia.connectors.app_store_connect.token import load_key
from mia.connectors.base import AuthError, BadResponse, HttpClient, RequestRejected

TOKEN_HOST: Final = "appleid.apple.com"  # noqa: S105 - a host name
TOKEN_URL: Final = f"https://{TOKEN_HOST}/auth/oauth2/token"
AUDIENCE: Final = "https://appleid.apple.com"
SCOPE: Final = "searchadsorg"
CLIENT_SECRET_LIFETIME: Final = timedelta(days=1)
"""Far below Apple's 180-day ceiling: a leaked client secret is useless after a day."""
CLIENT_SECRET_RENEW_BEFORE: Final = timedelta(hours=1)
ACCESS_RENEW_BEFORE: Final = timedelta(minutes=5)
INVALID_CLIENT: Final = (
    "Apple refused the client secret (invalid_client): check the client ID, team ID and key ID shown in "
    "Apple Ads → Account Settings → API, and that the uploaded public key belongs to this private key"
)


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def sign_client_secret(
    client_id: str, team_id: str, key_id: str, key: ec.EllipticCurvePrivateKey, issued_at: datetime
) -> tuple[str, datetime]:
    """A signed client secret and its expiry."""
    expires = issued_at + CLIENT_SECRET_LIFETIME
    header = {"alg": "ES256", "kid": key_id, "typ": "JWT"}
    claims = {
        "sub": client_id,
        "iss": team_id,
        "aud": AUDIENCE,
        "iat": int(issued_at.timestamp()),
        "exp": int(expires.timestamp()),
    }
    signing_input = ".".join(
        _b64(json.dumps(part, separators=(",", ":"), sort_keys=True).encode()) for part in (header, claims)
    )
    der = key.sign(signing_input.encode("ascii"), ec.ECDSA(hashes.SHA256()))
    r, s = decode_dss_signature(der)
    signature = r.to_bytes(32, "big") + s.to_bytes(32, "big")  # JWS form: r || s, not DER
    return f"{signing_input}.{_b64(signature)}", expires


@dataclass
class AccessTokens:
    """Client secrets signed and access tokens traded for one API user, both cached until near expiry.

    ``static`` is a fixed token that is never traded: a connector without a credential (contract suite,
    documentation fixtures) sends it, and only a fake API accepts it.
    """

    client_id: str | None
    team_id: str | None
    key_id: str | None
    key: ec.EllipticCurvePrivateKey | None
    now: Callable[[], datetime]
    static: str | None = None
    _secret: str | None = None
    _secret_expires: datetime | None = None
    _token: str | None = None
    _expires: datetime | None = None

    def __repr__(self) -> str:  # never a secret
        return f"AccessTokens(client_id={self.client_id!r})"

    @classmethod
    def from_credential(cls, credential: Mapping[str, str], now: Callable[[], datetime]) -> "AccessTokens":
        values = {k: str(credential.get(k) or "").strip() for k in ("client_id", "team_id", "key_id")}
        pem = str(credential.get("private_key") or "")
        if not all(values.values()) or not pem.strip():
            raise AuthError("the credential needs the client ID, team ID, key ID and the private key")
        return cls(values["client_id"], values["team_id"], values["key_id"], load_key(pem), now)

    @property
    def client_secret_expires_at(self) -> datetime | None:
        return self._secret_expires

    def client_secret(self) -> str:
        """The cached client secret, signed anew when it is close to expiry."""
        if self.client_id is None or self.team_id is None or self.key_id is None or self.key is None:
            raise AuthError("the credential needs the client ID, team ID, key ID and the private key")
        moment = self.now()
        if (
            self._secret is None
            or self._secret_expires is None
            or self._secret_expires - moment < CLIENT_SECRET_RENEW_BEFORE
        ):
            self._secret, self._secret_expires = sign_client_secret(
                self.client_id, self.team_id, self.key_id, self.key, moment
            )
        return self._secret

    def forget(self) -> None:
        """Drop the cached access token (Apple refused it): the next call trades a new one."""
        self._token = self._expires = None

    async def bearer(self, client: HttpClient) -> str:
        if self.static is not None:
            return f"Bearer {self.static}"
        moment = self.now()
        if self._token is None or self._expires is None or self._expires - moment < ACCESS_RENEW_BEFORE:
            self._token, self._expires = await self._trade(client, moment)
        return f"Bearer {self._token}"

    async def _trade(self, client: HttpClient, moment: datetime) -> tuple[str, datetime]:
        form = {
            "grant_type": "client_credentials",
            "client_id": self.client_id or "",
            "client_secret": self.client_secret(),
            "scope": SCOPE,
        }
        try:
            response = await client.request(
                "POST",
                TOKEN_URL,
                headers={
                    "Content-Type": "application/x-www-form-urlencoded",
                    "Accept": "application/json",
                },
                content=urlencode(form).encode("ascii"),
            )
        except AuthError:
            raise AuthError(INVALID_CLIENT) from None
        except RequestRejected as exc:
            if exc.status == 400:
                raise AuthError(INVALID_CLIENT) from None
            raise
        answer: object = response.body
        if isinstance(answer, bytes | bytearray):
            try:
                answer = json.loads(answer)
            except (UnicodeDecodeError, ValueError):
                answer = None
        if not isinstance(answer, Mapping):
            raise BadResponse("the Apple token endpoint did not answer a JSON object")
        token = answer.get("access_token")
        expires_in = answer.get("expires_in", 3600)
        if not isinstance(token, str) or not token or isinstance(expires_in, bool):
            raise BadResponse("the Apple token endpoint answered without an access token")
        try:
            seconds = int(str(expires_in))
        except (TypeError, ValueError):
            raise BadResponse("the Apple token endpoint answered a malformed expires_in") from None
        return token, moment.astimezone(UTC) + timedelta(seconds=seconds)
