# SPDX-License-Identifier: AGPL-3.0-only

"""App Store Connect API tokens: ES256 JWTs signed with the team's ``.p8`` key.

See docs/connectors/app-store-connect.md.

Apple rejects a token that lives longer than 20 minutes on most endpoints, so MIA signs its own short token
(``TOKEN_LIFETIME``) and signs a new one shortly before it expires; a long pull never sends a stale one.
``iat`` lies ``IAT_LEEWAY`` in the past so a host clock slightly ahead of Apple's never puts it in Apple's
future, and :meth:`TokenSource.renew` signs a new token when Apple rejects one (a stray 401 is re-signed and
sent once more, ADR-0047). The private key stays in memory only for signing and never appears in a
message (S-01).
"""

import base64
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Final

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.serialization import load_pem_private_key

from mia.connectors.base import AuthError

AUDIENCE: Final = "appstoreconnect-v1"
TOKEN_LIFETIME: Final = timedelta(minutes=15)
"""``exp - now``; with ``IAT_LEEWAY`` the signed span ``exp - iat`` is 16 minutes, below Apple's 20."""
IAT_LEEWAY: Final = timedelta(seconds=60)
"""``iat`` is signed this far before the local ``now`` (clock skew toward Apple, ADR-0047)."""
RENEW_BEFORE: Final = timedelta(minutes=1)
"""A cached token is replaced once less than this is left."""


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def load_key(pem: str) -> ec.EllipticCurvePrivateKey:
    """The P-256 private key of a ``.p8`` file's text; ``AuthError`` (never the text) otherwise."""
    text = pem.strip().replace("\\n", "\n")
    try:
        key = load_pem_private_key(text.encode("utf-8"), password=None)
    except (ValueError, TypeError):
        raise AuthError("the private key is not a readable .p8 (PEM) key") from None
    if not isinstance(key, ec.EllipticCurvePrivateKey) or key.curve.name != "secp256r1":
        raise AuthError("the private key is not an ES256 (P-256) key")
    return key


def sign_token(
    issuer_id: str, key_id: str, key: ec.EllipticCurvePrivateKey, issued_at: datetime
) -> tuple[str, datetime]:
    """A signed token and its expiry: header ``alg=ES256, kid``, claims ``iss, iat, exp, aud``, with
    ``iat = issued_at - IAT_LEEWAY`` and ``exp = issued_at + TOKEN_LIFETIME``."""
    expires = issued_at + TOKEN_LIFETIME
    header = {"alg": "ES256", "kid": key_id, "typ": "JWT"}
    claims = {
        "iss": issuer_id,
        "iat": int((issued_at - IAT_LEEWAY).timestamp()),
        "exp": int(expires.timestamp()),
        "aud": AUDIENCE,
    }
    signing_input = ".".join(
        _b64(json.dumps(part, separators=(",", ":"), sort_keys=True).encode()) for part in (header, claims)
    )
    der = key.sign(signing_input.encode("ascii"), ec.ECDSA(hashes.SHA256()))
    r, s = decode_dss_signature(der)
    signature = r.to_bytes(32, "big") + s.to_bytes(32, "big")  # JWS form: r || s, not DER
    return f"{signing_input}.{_b64(signature)}", expires


@dataclass
class TokenSource:
    """Signs and caches the token of one API key."""

    issuer_id: str
    key_id: str
    key: ec.EllipticCurvePrivateKey
    now: Callable[[], datetime]
    _token: str | None = None
    _expires: datetime | None = None

    @classmethod
    def from_credential(
        cls, credential: Mapping[str, str], now: Callable[[], datetime] | None = None
    ) -> "TokenSource":
        issuer = str(credential.get("issuer_id") or "").strip()
        key_id = str(credential.get("key_id") or "").strip()
        pem = str(credential.get("private_key") or "")
        if not issuer or not key_id or not pem.strip():
            raise AuthError("the credential needs an issuer id, a key id and the .p8 private key")
        return cls(issuer, key_id, load_key(pem), now or (lambda: datetime.now(UTC)))

    def bearer(self) -> str:
        """``Bearer <token>``, signed anew when the cached one is close to expiry."""
        moment = self.now()
        if self._token is None or self._expires is None or self._expires - moment < RENEW_BEFORE:
            self._token, self._expires = sign_token(self.issuer_id, self.key_id, self.key, moment)
        return f"Bearer {self._token}"

    def renew(self) -> str:
        """``Bearer <token>`` of a newly signed token, the cached one dropped (after Apple rejected it)."""
        self._token = self._expires = None
        return self.bearer()
