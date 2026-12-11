# SPDX-License-Identifier: AGPL-3.0-only

"""Authorization codes, grants and tokens of the OAuth 2.1 server in ``state.sqlite`` (P10.01, S-03, U-08).

- Codes, access tokens and refresh tokens carry 256 random bits; only their SHA-256 is stored.
- A code is bound to its client, redirect URI, PKCE ``S256`` challenge, scopes and resource (RFC 8707); it
  lives ``CODE_LIFETIME`` and is single-use. A replayed code revokes the grant issued from it.
- Refresh tokens rotate on every use; presenting a rotated one again revokes the whole grant (replay).
- A code and its grant carry the projects chosen on the consent page (P17.23, U-09): ``None`` = every project
  (the default, portfolio included), else ``oauth_grant_projects``. A refresh keeps the grant, so it keeps
  the restriction; a project deleted since the consent drops out, and a grant with no project left is dead.
- ``verify`` turns a presented access token into a ``MiaAccessToken`` (grant ID as token ID, the grant's
  projects, every table) only when the grant is live, the token unexpired and its resource the expected one.
"""

import base64
import hashlib
import hmac
import json
import secrets
import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Final

from sqlalchemy import Connection, Engine, insert, select, update

from mia.mcp.tokens import MiaAccessToken
from mia.state.schema import oauth_codes, oauth_grant_projects, oauth_grants, oauth_tokens
from mia.state.schema import projects as projects_table

__all__ = [
    "ACCESS_LIFETIME",
    "ACCESS_PREFIX",
    "CODE_LIFETIME",
    "REFRESH_LIFETIME",
    "SCOPES",
    "GrantError",
    "IssuedTokens",
    "OAuthStore",
    "pkce_matches",
]

SCOPES: Final = ("read", "sync", "propose", "memory", "configure", "secrets", "admin")
SCOPE_REQUIRES: Final = {"memory": ("read",)}
"""As ``mia.mcp.tokens.SCOPE_REQUIRES`` (ADR-0051, P18.12): a grant holds ``memory`` only with ``read``."""
DEFAULT_SCOPES: Final = ("read",)
CODE_PREFIX: Final = "mia_ac_"
ACCESS_PREFIX: Final = "mia_at_"
REFRESH_PREFIX: Final = "mia_rt_"
CODE_LIFETIME: Final = timedelta(minutes=5)
ACCESS_LIFETIME: Final = timedelta(hours=1)
REFRESH_LIFETIME: Final = timedelta(days=30)


class _ReplayError(Exception):
    """A used code or rotated refresh token came back; its grant is revoked after the rollback."""

    def __init__(self, grant_id: str | None, what: str) -> None:
        super().__init__(what)
        self.grant_id = grant_id
        self.what = what


class GrantError(ValueError):
    """A token request the server refuses; ``error`` is the RFC 6749 §5.2 code."""

    def __init__(self, error: str, description: str) -> None:
        super().__init__(description)
        self.error = error
        self.description = description


@dataclass(frozen=True)
class IssuedTokens:
    """A token response: the only moment the tokens exist outside the client."""

    access_token: str
    refresh_token: str
    expires_in: int
    scopes: tuple[str, ...]

    def __repr__(self) -> str:  # never print a token by accident (S-01)
        return f"IssuedTokens(expires_in={self.expires_in}, scopes={self.scopes!r}, tokens='***')"


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)


def pkce_matches(verifier: str, challenge: str) -> bool:
    """RFC 7636 ``S256``: ``BASE64URL(SHA256(verifier)) == challenge`` (verifier: 43-128 characters)."""
    if not 43 <= len(verifier) <= 128 or any(
        not (c.isascii() and (c.isalnum() or c in "-._~")) for c in verifier
    ):
        return False
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    computed = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
    return hmac.compare_digest(computed, challenge)


def parse_scopes(value: str | None) -> tuple[str, ...]:
    """The requested scopes in canonical order; absent = ``read``; unknown ones, or ``memory`` without
    ``read`` (``SCOPE_REQUIRES``): ``invalid_scope``."""
    if value is None or not value.strip():
        return DEFAULT_SCOPES
    chosen = set(value.split())
    unknown = sorted(chosen - set(SCOPES))
    if unknown:
        raise GrantError("invalid_scope", f"unknown scope(s): {' '.join(unknown)}")
    for scope, needs in SCOPE_REQUIRES.items():
        missing = [n for n in needs if scope in chosen and n not in chosen]
        if missing:
            raise GrantError("invalid_scope", f"the {scope} scope needs the {' and '.join(missing)} scope")
    return tuple(s for s in SCOPES if s in chosen)


class OAuthStore:
    """The code and token lifecycle of the authorization server."""

    def __init__(self, engine: Engine, *, clock: Callable[[], datetime] | None = None) -> None:
        self._engine = engine
        self._clock = clock or (lambda: datetime.now(UTC))

    def issue_code(
        self,
        *,
        client_id: str,
        redirect_uri: str,
        code_challenge: str,
        scopes: Iterable[str],
        resource: str,
        projects: Iterable[str] | None = None,
    ) -> str:
        """A single-use code; ``projects=None`` = every project, else a non-empty list of known projects."""
        chosen = None if projects is None else sorted(set(projects))
        if chosen is not None and not chosen:
            raise GrantError("invalid_request", "a project-restricted grant needs at least one project")
        code = CODE_PREFIX + secrets.token_urlsafe(32)
        now = self._clock()
        with self._engine.begin() as conn:
            if chosen is not None:
                known = set(
                    conn.execute(
                        select(projects_table.c.project_id).where(projects_table.c.project_id.in_(chosen))
                    ).scalars()
                )
                missing = [p for p in chosen if p not in known]
                if missing:
                    raise GrantError("invalid_request", f"unknown project(s): {', '.join(missing)}")
            conn.execute(
                insert(oauth_codes).values(
                    code_hash=_hash(code),
                    client_id=client_id,
                    redirect_uri=redirect_uri,
                    code_challenge=code_challenge,
                    scopes=json.dumps(list(scopes)),
                    resource=resource,
                    created_at=_iso(now),
                    expires_at=_iso(now + CODE_LIFETIME),
                    projects=None if chosen is None else json.dumps(chosen),
                )
            )
        return code

    def project_choices(self) -> list[tuple[str, str]]:
        """(project ID, name) of every project, for the consent page's project selection."""
        p = projects_table.c
        with self._engine.connect() as conn:
            rows = conn.execute(select(p.project_id, p.name).order_by(p.name, p.project_id)).all()
        return [(r.project_id, r.name) for r in rows]

    def exchange_code(self, **request: str | None) -> IssuedTokens:
        """Exchange a code (``code``, ``client_id``, ``redirect_uri``, ``code_verifier``, ``resource``)."""
        try:
            return self._exchange_code(**request)  # type: ignore[arg-type]
        except _ReplayError as exc:
            self._replayed(exc)
            raise AssertionError("unreachable") from exc  # pragma: no cover

    def refresh(self, **request: str | None) -> IssuedTokens:
        """Rotate a refresh token (``refresh_token``, ``client_id``, ``scope``, ``resource``)."""
        try:
            return self._refresh(**request)  # type: ignore[arg-type]
        except _ReplayError as exc:
            self._replayed(exc)
            raise AssertionError("unreachable") from exc  # pragma: no cover

    def _replayed(self, exc: _ReplayError) -> None:
        if exc.grant_id is not None:
            self.revoke_grant(exc.grant_id)  # its own transaction: the refused request rolled back
        raise GrantError("invalid_grant", exc.what) from None

    def _exchange_code(
        self,
        *,
        code: str,
        client_id: str,
        redirect_uri: str | None,
        code_verifier: str | None,
        resource: str | None,
    ) -> IssuedTokens:
        now = self._clock()
        with self._engine.begin() as conn:
            row = conn.execute(
                select(oauth_codes).where(oauth_codes.c.code_hash == _hash(code))
            ).one_or_none()
            if row is None or row.client_id != client_id:
                raise GrantError("invalid_grant", "unknown or foreign authorization code")
            if row.used_at is not None:
                # RFC 9700 §4.5: a replayed code revokes what it issued.
                raise _ReplayError(row.grant_id, "the authorization code was already used")
            if _parse(row.expires_at) <= now:
                raise GrantError("invalid_grant", "the authorization code expired")
            if redirect_uri != row.redirect_uri:
                raise GrantError("invalid_grant", "redirect_uri does not match the authorization request")
            if code_verifier is None or not pkce_matches(code_verifier, row.code_challenge):
                raise GrantError("invalid_grant", "PKCE verification failed")
            if resource is not None and resource != row.resource:
                raise GrantError("invalid_target", "resource does not match the authorization request")
            grant_id = f"oag_{uuid.uuid4().hex[:16]}"
            scopes = tuple(json.loads(row.scopes))
            chosen = None if row.projects is None else list(json.loads(row.projects))
            if chosen is not None:
                # a project deleted since the consent drops out; none left: nothing to grant (U-09)
                chosen = sorted(
                    conn.execute(
                        select(projects_table.c.project_id).where(projects_table.c.project_id.in_(chosen))
                    ).scalars()
                )
                if not chosen:
                    raise GrantError("invalid_grant", "every project chosen at consent was deleted")
            conn.execute(
                insert(oauth_grants).values(
                    grant_id=grant_id,
                    client_id=client_id,
                    scopes=json.dumps(list(scopes)),
                    resource=row.resource,
                    created_at=_iso(now),
                    revoked_at=None,
                    all_projects=1 if chosen is None else 0,
                )
            )
            if chosen is not None:
                conn.execute(
                    insert(oauth_grant_projects), [{"grant_id": grant_id, "project_id": p} for p in chosen]
                )
            claimed = conn.execute(
                update(oauth_codes)
                .where(oauth_codes.c.code_hash == row.code_hash)
                .where(oauth_codes.c.used_at.is_(None))
                .values(used_at=_iso(now), grant_id=grant_id)
            )
            if claimed.rowcount != 1:  # pragma: no cover - a concurrent exchange of the same code
                raise GrantError("invalid_grant", "the authorization code was already used")
            return self._tokens(conn, grant_id, scopes, now)

    def _refresh(
        self, *, refresh_token: str, client_id: str, scope: str | None, resource: str | None
    ) -> IssuedTokens:
        now = self._clock()
        with self._engine.begin() as conn:
            row = conn.execute(
                select(
                    oauth_tokens,
                    oauth_grants.c.client_id,
                    oauth_grants.c.scopes,
                    oauth_grants.c.resource,
                    oauth_grants.c.revoked_at,
                )
                .select_from(
                    oauth_tokens.join(oauth_grants, oauth_grants.c.grant_id == oauth_tokens.c.grant_id)
                )
                .where(oauth_tokens.c.token_hash == _hash(refresh_token))
                .where(oauth_tokens.c.kind == "refresh")
            ).one_or_none()
            if row is None or row.client_id != client_id or row.revoked_at is not None:
                raise GrantError("invalid_grant", "unknown, foreign or revoked refresh token")
            if row.used_at is not None:
                raise _ReplayError(row.grant_id, "the refresh token was already used")
            if _parse(row.expires_at) <= now:
                raise GrantError("invalid_grant", "the refresh token expired")
            if resource is not None and resource != row.resource:
                raise GrantError("invalid_target", "resource does not match the grant")
            granted = tuple(json.loads(row.scopes))
            scopes = granted if scope is None else parse_scopes(scope)
            if not set(scopes) <= set(granted):
                raise GrantError("invalid_scope", "a refresh cannot widen the granted scopes")
            claimed = conn.execute(
                update(oauth_tokens)
                .where(oauth_tokens.c.token_hash == row.token_hash)
                .where(oauth_tokens.c.used_at.is_(None))
                .values(used_at=_iso(now))
            )
            if claimed.rowcount != 1:  # pragma: no cover - a concurrent refresh with the same token
                raise GrantError("invalid_grant", "the refresh token was already used")
            return self._tokens(conn, row.grant_id, scopes, now)

    def verify(self, token: str, resource: str | None) -> MiaAccessToken | None:
        """The access token for a presented OAuth access token, or ``None``."""
        if resource is None or not isinstance(token, str) or not token.startswith(ACCESS_PREFIX):
            return None
        now = self._clock()
        with self._engine.connect() as conn:
            row = conn.execute(
                select(
                    oauth_tokens.c.expires_at,
                    oauth_tokens.c.grant_id,
                    oauth_tokens.c.used_at,
                    oauth_grants.c.client_id,
                    oauth_grants.c.scopes,
                    oauth_grants.c.resource,
                    oauth_grants.c.revoked_at,
                    oauth_grants.c.all_projects,
                )
                .select_from(
                    oauth_tokens.join(oauth_grants, oauth_grants.c.grant_id == oauth_tokens.c.grant_id)
                )
                .where(oauth_tokens.c.token_hash == _hash(token))
                .where(oauth_tokens.c.kind == "access")
            ).one_or_none()
            if row is None or row.revoked_at is not None or row.used_at is not None:
                return None
            expires = _parse(row.expires_at)
            if expires <= now or row.resource != resource:
                return None
            restricted = None
            if not row.all_projects:
                restricted = sorted(
                    conn.execute(
                        select(oauth_grant_projects.c.project_id).where(
                            oauth_grant_projects.c.grant_id == row.grant_id
                        )
                    ).scalars()
                )
                if not restricted:  # never a grant of nothing that a later project could join (U-09)
                    return None
        scopes = json.loads(row.scopes)
        return MiaAccessToken(
            token=row.grant_id,
            client_id=row.client_id,
            token_id=row.grant_id,
            scopes=list(scopes),
            expires_at=int(expires.timestamp()),
            resource=row.resource,
            projects=restricted,
            tables=None,
            user_level_tables=True,
        )

    def revoke_grant(self, grant_id: str) -> bool:
        with self._engine.begin() as conn:
            return self._revoke(conn, grant_id, self._clock())

    def _revoke(self, conn: Connection, grant_id: str, now: datetime) -> bool:
        result = conn.execute(
            update(oauth_grants)
            .where(oauth_grants.c.grant_id == grant_id)
            .where(oauth_grants.c.revoked_at.is_(None))
            .values(revoked_at=_iso(now))
        )
        return result.rowcount == 1

    def _tokens(
        self, conn: Connection, grant_id: str, scopes: tuple[str, ...], now: datetime
    ) -> IssuedTokens:
        access = ACCESS_PREFIX + secrets.token_urlsafe(32)
        refresh = REFRESH_PREFIX + secrets.token_urlsafe(32)
        # The previous access tokens of the grant end with the rotation; only the newest one works.
        conn.execute(
            update(oauth_tokens)
            .where(oauth_tokens.c.grant_id == grant_id)
            .where(oauth_tokens.c.kind == "access")
            .where(oauth_tokens.c.used_at.is_(None))
            .values(used_at=_iso(now))
        )
        conn.execute(
            insert(oauth_tokens),
            [
                {
                    "token_hash": _hash(access),
                    "grant_id": grant_id,
                    "kind": "access",
                    "created_at": _iso(now),
                    "expires_at": _iso(now + ACCESS_LIFETIME),
                    "used_at": None,
                },
                {
                    "token_hash": _hash(refresh),
                    "grant_id": grant_id,
                    "kind": "refresh",
                    "created_at": _iso(now),
                    "expires_at": _iso(now + REFRESH_LIFETIME),
                    "used_at": None,
                },
            ],
        )
        if scopes != tuple(json.loads(self._grant_scopes(conn, grant_id))):
            # A narrowed refresh narrows the grant for every later token (never widened again).
            conn.execute(
                update(oauth_grants)
                .where(oauth_grants.c.grant_id == grant_id)
                .values(scopes=json.dumps(list(scopes)))
            )
        return IssuedTokens(access, refresh, int(ACCESS_LIFETIME.total_seconds()), scopes)

    @staticmethod
    def _grant_scopes(conn: Connection, grant_id: str) -> str:
        return str(
            conn.execute(
                select(oauth_grants.c.scopes).where(oauth_grants.c.grant_id == grant_id)
            ).scalar_one()
        )
