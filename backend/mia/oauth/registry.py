# SPDX-License-Identifier: AGPL-3.0-only

"""Client registration of the OAuth 2.1 server (P10.02, S-03, U-08, ADR-0018).

Three ways a client becomes known, checked in this order by ``client_lookup``:

1. **CIMD** (``mia.oauth.cimd``): an https ``client_id`` names its own metadata document, fetched through the
   restricted fetcher. Nothing is stored.
2. **Pre-registration** (``kind = registered``): the owner adds the client in the panel (name, redirect URIs,
   public or confidential). MIA generates the ``client_id`` and, for a confidential client, a secret that is
   shown once; only its SHA-256 is stored.
3. **DCR** (``kind = dynamic``, RFC 7591): only while the ``oauth.dcr`` setting is on; at most
   ``MAX_DYNAMIC_CLIENTS`` live dynamic clients. A dynamic client registered while DCR was on keeps working
   after it is turned off, until the owner revokes it.

Revoking a stored client revokes every grant it holds, so its tokens stop at once.
"""

import json
import secrets
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final

import anyio.to_thread
from sqlalchemy import Connection, Engine, func, insert, select, update

from mia.oauth.cimd import REDIRECT_URI_MAX, CimdResolver, is_metadata_client_id
from mia.oauth.clients import ClientLookup, OAuthClient, hash_secret, redirect_uri_allowed
from mia.state.schema import oauth_clients, oauth_grants

__all__ = [
    "CLIENT_ID_PREFIX",
    "MAX_DYNAMIC_CLIENTS",
    "ClientRegistry",
    "GrantInfo",
    "RegisteredClient",
    "RegistrationError",
    "client_lookup",
]

CLIENT_ID_PREFIX: Final = "mia_client_"
SECRET_PREFIX: Final = "mia_cs_"  # noqa: S105 - a prefix, not a secret
NAME_MAX: Final = 100
MAX_REDIRECT_URIS: Final = 10
MAX_DYNAMIC_CLIENTS: Final = 100
KINDS: Final = ("registered", "dynamic")


class RegistrationError(ValueError):
    """Client metadata the server refuses; ``error`` is the RFC 7591 §3.2.2 code."""

    def __init__(self, error: str, description: str) -> None:
        super().__init__(description)
        self.error = error
        self.description = description


@dataclass(frozen=True)
class RegisteredClient:
    """A stored client as the panel lists it: never the secret or its hash."""

    client_id: str
    kind: str
    name: str
    redirect_uris: tuple[str, ...]
    confidential: bool
    created_at: str
    revoked_at: str | None

    @property
    def active(self) -> bool:
        return self.revoked_at is None


@dataclass(frozen=True)
class GrantInfo:
    """A live grant: what the owner allowed one client."""

    grant_id: str
    client_id: str
    scopes: tuple[str, ...]
    created_at: str


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def check_name(name: object) -> str:
    if not isinstance(name, str) or not name.strip():
        raise RegistrationError("invalid_client_metadata", "the client name must not be empty")
    name = name.strip()
    if len(name) > NAME_MAX or any(not c.isprintable() for c in name):
        raise RegistrationError(
            "invalid_client_metadata", f"the client name must be at most {NAME_MAX} printable characters"
        )
    return name


def check_redirect_uris(uris: object) -> tuple[str, ...]:
    if not isinstance(uris, list | tuple) or not 1 <= len(uris) <= MAX_REDIRECT_URIS:
        raise RegistrationError(
            "invalid_redirect_uri", f"redirect_uris must list 1 to {MAX_REDIRECT_URIS} URIs"
        )
    for uri in uris:
        if not isinstance(uri, str) or len(uri) > REDIRECT_URI_MAX or not redirect_uri_allowed(uri):
            raise RegistrationError(
                "invalid_redirect_uri",
                "a redirect URI must be https (or http on a loopback host), no fragment",
            )
    return tuple(dict.fromkeys(uris))


class ClientRegistry:
    """Stored clients (``oauth_clients``) and the live grants the panel can revoke."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def register(
        self, *, name: object, redirect_uris: object, confidential: bool, kind: str = "registered"
    ) -> tuple[RegisteredClient, str | None]:
        """Store a client; returns it and its secret (``None`` for a public client), the secret only now."""
        if kind not in KINDS:
            raise ValueError(f"unknown client kind {kind!r}")
        checked_name = check_name(name)
        uris = check_redirect_uris(redirect_uris)
        client_id = CLIENT_ID_PREFIX + secrets.token_urlsafe(18)
        secret = SECRET_PREFIX + secrets.token_urlsafe(32) if confidential else None
        created = _now()
        with self._engine.begin() as conn:
            if kind == "dynamic":
                live = conn.execute(
                    select(func.count())
                    .select_from(oauth_clients)
                    .where(oauth_clients.c.kind == "dynamic")
                    .where(oauth_clients.c.revoked_at.is_(None))
                ).scalar_one()
                if live >= MAX_DYNAMIC_CLIENTS:
                    raise RegistrationError(
                        "invalid_client_metadata",
                        f"at most {MAX_DYNAMIC_CLIENTS} dynamic clients; revoke unused ones in the panel",
                    )
            conn.execute(
                insert(oauth_clients).values(
                    client_id=client_id,
                    kind=kind,
                    name=checked_name,
                    redirect_uris=json.dumps(list(uris)),
                    secret_hash=hash_secret(secret) if secret is not None else None,
                    created_at=created,
                    revoked_at=None,
                )
            )
        info = RegisteredClient(client_id, kind, checked_name, uris, secret is not None, created, None)
        return info, secret

    def clients(self) -> list[RegisteredClient]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                select(oauth_clients).order_by(oauth_clients.c.created_at, oauth_clients.c.client_id)
            ).all()
        return [
            RegisteredClient(
                r.client_id,
                r.kind,
                r.name,
                tuple(json.loads(r.redirect_uris)),
                r.secret_hash is not None,
                r.created_at,
                r.revoked_at,
            )
            for r in rows
        ]

    def get(self, client_id: str) -> OAuthClient | None:
        """The active stored client, or ``None``."""
        with self._engine.connect() as conn:
            row = conn.execute(
                select(oauth_clients)
                .where(oauth_clients.c.client_id == client_id)
                .where(oauth_clients.c.revoked_at.is_(None))
            ).one_or_none()
        if row is None:
            return None
        return OAuthClient(
            client_id=row.client_id,
            name=row.name,
            redirect_uris=tuple(json.loads(row.redirect_uris)),
            secret_hash=row.secret_hash,
            kind=row.kind,
        )

    def revoke(self, client_id: str) -> bool:
        """Revoke a stored client and all its grants; ``False`` when it is unknown or already revoked."""
        now = _now()
        with self._engine.begin() as conn:
            result = conn.execute(
                update(oauth_clients)
                .where(oauth_clients.c.client_id == client_id)
                .where(oauth_clients.c.revoked_at.is_(None))
                .values(revoked_at=now)
            )
            if result.rowcount != 1:
                return False
            self._revoke_grants(conn, (client_id,), now)
        return True

    def grants(self) -> list[GrantInfo]:
        """Every live grant, newest first (CIMD clients included: they are revoked here)."""
        with self._engine.connect() as conn:
            rows = conn.execute(
                select(oauth_grants)
                .where(oauth_grants.c.revoked_at.is_(None))
                .order_by(oauth_grants.c.created_at.desc(), oauth_grants.c.grant_id)
            ).all()
        return [GrantInfo(r.grant_id, r.client_id, tuple(json.loads(r.scopes)), r.created_at) for r in rows]

    def revoke_grant(self, grant_id: str) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                update(oauth_grants)
                .where(oauth_grants.c.grant_id == grant_id)
                .where(oauth_grants.c.revoked_at.is_(None))
                .values(revoked_at=_now())
            )
        return result.rowcount == 1

    @staticmethod
    def _revoke_grants(conn: Connection, client_ids: Iterable[str], now: str) -> None:
        conn.execute(
            update(oauth_grants)
            .where(oauth_grants.c.client_id.in_(list(client_ids)))
            .where(oauth_grants.c.revoked_at.is_(None))
            .values(revoked_at=now)
        )


def client_lookup(engine: Callable[[], Engine | None], cimd: CimdResolver | None = None) -> ClientLookup:
    """The app's lookup: CIMD for an https client ID, else an active stored client."""
    resolver = cimd or CimdResolver()

    async def lookup(client_id: str) -> OAuthClient | None:
        if is_metadata_client_id(client_id):
            return await resolver(client_id)
        current = engine()
        if current is None or not client_id.startswith(CLIENT_ID_PREFIX):
            return None
        return await anyio.to_thread.run_sync(ClientRegistry(current).get, client_id)

    return lookup
