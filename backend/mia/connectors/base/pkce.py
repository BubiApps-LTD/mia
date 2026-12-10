# SPDX-License-Identifier: AGPL-3.0-only

"""PKCE (RFC 7636) for the user-OAuth sign-in of ``oauth2_user`` connectors: a fresh verifier and its S256
challenge. The verifier is sealed in the vault until the code comes back (``mia.manage.user_oauth``,
P17.08); it is never logged."""

import base64
import hashlib
import secrets


def pkce_challenge(verifier: str) -> str:
    """The S256 challenge of ``verifier``: base64url(SHA-256(verifier)) without padding."""
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def pkce_pair() -> tuple[str, str]:
    """A fresh code verifier (64 URL-safe characters) and its S256 challenge."""
    verifier = secrets.token_urlsafe(48)
    return verifier, pkce_challenge(verifier)
