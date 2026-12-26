# SPDX-License-Identifier: AGPL-3.0-only

"""Panel auth services (P2.02, S-06, docs/panel/panel.md#authentication).

- **Password:** the single admin's password is stored as an argon2id hash (``argon2-cffi``, RFC 9106
  low-memory parameters) in ``state.sqlite`` -> ``panel_admin``. 8 to 1,024 characters.
- **Sessions:** server-side rows in ``panel_sessions``. The cookie carries 256 random bits; only their
  SHA-256 is stored. A session ends after ``SESSION_IDLE`` without a request or ``SESSION_LIFETIME`` after
  login, whichever comes first, and is revocable one by one, all at once, and on every password change.
- **CSRF:** the token is ``HMAC-SHA256(cookie value, "mia-panel-csrf")``: bound to the session, never stored,
  sent back by the panel in the ``X-CSRF-Token`` header on every state-changing request.
- **Rate limit:** ``LoginRateLimiter`` refuses a client after ``CLIENT_FAILURES`` failed password checks in
  ``FAILURE_WINDOW`` and everyone after ``GLOBAL_FAILURES`` (a distributed guess cap).
- **TOTP (optional):** RFC 6238 (SHA-1, 6 digits, 30 s, one step of clock skew). The secret is kept in the
  vault (record ``panel.totp``, S-01); a code's time step is never accepted twice.
"""

import base64
import contextlib
import hashlib
import hmac
import logging
import re
import secrets
import struct
import threading
import time
import uuid
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Final
from urllib.parse import quote, urlencode

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from sqlalchemy import Connection, Engine, delete, exists, insert, literal, select, update
from sqlalchemy.exc import SQLAlchemyError

from mia.state.records import SqliteRecordStore
from mia.state.schema import panel_admin, panel_sessions
from mia.vault import MasterKey, Vault, VaultError

__all__ = [
    "CSRF_HEADER",
    "SESSION_COOKIE",
    "SESSION_IDLE",
    "SESSION_LIFETIME",
    "UNKNOWN_LENGTH_CANDIDATES",
    "UNKNOWN_LENGTH_WINDOWS",
    "AuthError",
    "LoginRateLimiter",
    "PanelAuth",
    "PanelSession",
    "csrf_token",
    "password_candidates",
    "reset_admin_password",
    "totp_code",
    "word_window_count",
]

_log = logging.getLogger(__name__)

SESSION_COOKIE: Final = "mia_session"
CSRF_HEADER: Final = "X-CSRF-Token"
SESSION_LIFETIME: Final = timedelta(days=7)
SESSION_IDLE: Final = timedelta(hours=12)
PASSWORD_MIN: Final = 8
PASSWORD_MAX: Final = 1024
CLIENT_FAILURES: Final = 5
GLOBAL_FAILURES: Final = 50
FAILURE_WINDOW: Final = 15 * 60.0  # seconds
TOTP_PERIOD: Final = 30
TOTP_DIGITS: Final = 6
TOTP_RECORD: Final = "panel.totp"
TOTP_PENDING_RECORD: Final = "panel.totp.pending"
PASSWORD_LENGTH_RECORD: Final = "panel.password.length"  # noqa: S105 - a vault record ID, not a secret
"""The admin password's length (P24.13), so a rejection note is checked against the hash only at spans of
that length. A labelled value, never a bare number: every vault value is also matched by the redactor."""
_LENGTH_LABEL: Final = "mia-panel-password-length:"
UNKNOWN_LENGTH_WINDOWS: Final = 96
"""The most word windows a note is checked at while the password's length is unknown (P24.44): each window,
counted as typed (:func:`word_window_count`), costs at least one Argon2id check, so a note with more is
refused (:class:`PasswordCheckTooLongError`) until the next sign-in stores the length. The P24.71 end-trimmed
variants do not count here (P24.92), so they never push an ordinary note over it."""
UNKNOWN_LENGTH_CANDIDATES: Final = 2 * UNKNOWN_LENGTH_WINDOWS
"""The most spans, end-trimmed variants included, a note is checked at while the length is unknown (P24.92):
a bound on the Argon2id work for notes with long punctuation runs at the ends of their words."""
_CSRF_CONTEXT: Final = b"mia-panel-csrf"
_SEEN_RESOLUTION: Final = timedelta(minutes=1)  # last_seen_at is written at most once a minute
_USER_AGENT_MAX: Final = 200

# The panel and its stored hashes use one parameter set; ``check_needs_rehash`` upgrades older hashes.
_HASHER: Final = PasswordHasher()


class AuthError(ValueError):
    """A refused auth request; the message is safe to show (it never echoes a password or code)."""


class PasswordCheckTooLongError(ValueError):
    """A note has more word windows than :data:`UNKNOWN_LENGTH_WINDOWS` while the password's length is
    unknown (P24.44), so it cannot be checked for the panel password in reasonable time."""


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def csrf_token(session_token: str) -> str:
    """The CSRF token of a session: derived from the cookie value, so it is neither stored nor guessable."""
    return hmac.new(session_token.encode(), _CSRF_CONTEXT, hashlib.sha256).hexdigest()


def check_password_policy(password: str) -> None:
    if not PASSWORD_MIN <= len(password) <= PASSWORD_MAX:
        raise AuthError(f"the password must be {PASSWORD_MIN} to {PASSWORD_MAX} characters long")


def _bounded(text: str, start: int, end: int) -> bool:
    """``text[start:end]`` starts and ends at a word boundary and has no space at either end."""
    span = text[start:end]
    return (
        span == span.strip()
        and (start == 0 or not text[start - 1].isalnum())
        and (end == len(text) or not text[end].isalnum())
    )


def _cuttable(char: str) -> bool:
    return not char.isalnum() and not char.isspace()


def _end_variants(span: str) -> list[str]:
    """``span`` with any part of the punctuation and symbols at either end cut off ("staple!," -> "staple!,",
    "staple!", "staple"), so a password that itself ends (or starts) in punctuation is still a variant when
    the note adds more after it (P24.71). A cut stops at whitespace (P24.92): a word window as typed never
    starts or ends with a space, so a variant that does ("(week 3) -" -> "(week 3) ") is never it."""
    lead = 0
    while lead < len(span) and _cuttable(span[lead]):
        lead += 1
    if lead == len(span):
        return [span]
    tail = len(span)
    while _cuttable(span[tail - 1]):
        tail -= 1
    if span[lead].isspace():  # the first word is all punctuation: keep it
        lead = 0
    if span[tail - 1].isspace():  # so is the last word
        tail = len(span)
    starts, ends = range(lead + 1), range(len(span), tail - 1, -1)
    return [span[start:end] for start in starts for end in ends]


def _words(text: str) -> list[tuple[int, int]]:
    return [(match.start(), match.end()) for match in re.finditer(r"\S+", text)]


def word_window_count(text: str) -> int:
    """How many distinct windows of whole whitespace-separated words, as typed and inside the password
    policy's lengths, ``text`` has (P24.44): what :data:`UNKNOWN_LENGTH_WINDOWS` limits (P24.92)."""
    words = _words(text)
    found: set[str] = set()
    for first, (start, _) in enumerate(words):
        for _, end in words[first:]:
            if end - start > PASSWORD_MAX:
                break
            if end - start >= PASSWORD_MIN:
                found.add(text[start:end])
    return len(found)


def password_candidates(text: str, length: int | None) -> list[str]:
    """The spans of ``text`` a pasted password could be (P24.13), each once, in order.

    With the password's ``length`` known: every word-bounded span of exactly that length, so a word-based
    password inside a sentence ("my password is correct horse battery staple, sorry") is one candidate.
    Without it (a password set before P24.13 and not checked since): every window of whole
    whitespace-separated words as typed (P24.44), which covers the whole text and each line, and each
    window again with any part of the punctuation at its ends cut off (P24.71). Spans outside the password
    policy's lengths are left out."""
    found: dict[str, None] = {}
    if length is not None:
        if PASSWORD_MIN <= length <= PASSWORD_MAX:
            for start in range(len(text) - length + 1):
                if _bounded(text, start, start + length):
                    found.setdefault(text[start : start + length])
        return list(found)
    words = _words(text)
    for first, (start, _) in enumerate(words):
        for _, end in words[first:]:
            span = text[start:end]
            if len(span) > PASSWORD_MAX:
                break
            for candidate in _end_variants(span):
                if PASSWORD_MIN <= len(candidate) <= PASSWORD_MAX:
                    found.setdefault(candidate)
    return list(found)


def _revoke_sessions(conn: Connection, moment: datetime) -> None:
    conn.execute(
        update(panel_sessions).where(panel_sessions.c.revoked_at.is_(None)).values(revoked_at=_iso(moment))
    )


def _revoke_all_sessions(engine: Engine, moment: datetime) -> None:
    with engine.begin() as conn:
        _revoke_sessions(conn, moment)


def reset_admin_password(engine: Engine, new_password: str, *, now: datetime | None = None) -> None:
    """``mia reset-password`` (P12.16, R-22): set a new admin password without the old one or a TOTP code.

    Shell access to the container is the authority, so no master key is needed. Every panel session is
    revoked; TOTP stays as it was (enabled with the same secret). Refused before the setup wizard set the
    first password.
    """
    check_password_policy(new_password)
    moment = now if now is not None else datetime.now(UTC)
    with engine.begin() as conn:
        result = conn.execute(
            update(panel_admin)
            .where(panel_admin.c.admin_id == 1)
            .values(password_hash=_HASHER.hash(new_password), updated_at=_iso(moment))
        )
        if result.rowcount != 1:
            raise AuthError("no admin password is set yet: open the panel and finish the setup wizard")
        # Same transaction as the hash swap: an in-flight login that checked the old password is refused by
        # ``create_session`` (credential version), and no session survives in between.
        _revoke_sessions(conn, moment)


# --- TOTP (RFC 6238) ------------------------------------------------------------------------------------


def _secret_bytes(secret: str) -> bytes:
    padded = secret.upper() + "=" * (-len(secret) % 8)
    return base64.b32decode(padded)


def totp_code(secret: str, step: int) -> str:
    """The RFC 6238 code of ``secret`` (base32) for time step ``step``."""
    digest = hmac.new(_secret_bytes(secret), struct.pack(">Q", step), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    value = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return str(value % 10**TOTP_DIGITS).zfill(TOTP_DIGITS)


def _totp_step(moment: datetime) -> int:
    return int(moment.timestamp()) // TOTP_PERIOD


def _matching_step(secret: str, code: str, moment: datetime, last_step: int | None) -> int | None:
    """The time step ``code`` belongs to (now, one before or one after), unless already used."""
    if len(code) != TOTP_DIGITS or not code.isdigit():
        return None
    now = _totp_step(moment)
    for step in (now - 1, now, now + 1):
        if last_step is not None and step <= last_step:
            continue
        if hmac.compare_digest(totp_code(secret, step), code):
            return step
    return None


# --- rate limit -----------------------------------------------------------------------------------------


class LoginRateLimiter:
    """Failed password checks per client and in total over a sliding window (in memory, one process)."""

    def __init__(
        self,
        *,
        client_limit: int = CLIENT_FAILURES,
        global_limit: int = GLOBAL_FAILURES,
        window: float = FAILURE_WINDOW,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._client_limit = client_limit
        self._global_limit = global_limit
        self._window = window
        self._clock = clock
        self._lock = threading.Lock()
        self._clients: dict[str, deque[float]] = {}
        self._all: deque[float] = deque()

    def _prune(self, now: float) -> None:
        horizon = now - self._window
        while self._all and self._all[0] <= horizon:
            self._all.popleft()
        for client in list(self._clients):
            failures = self._clients[client]
            while failures and failures[0] <= horizon:
                failures.popleft()
            if not failures:
                del self._clients[client]

    def retry_after(self, client: str) -> int:
        """Seconds until ``client`` may try again; 0 when it may try now."""
        with self._lock:
            now = self._clock()
            self._prune(now)
            waits = [0.0]
            failures = self._clients.get(client)
            if failures is not None and len(failures) >= self._client_limit:
                waits.append(failures[-self._client_limit] + self._window - now)
            if len(self._all) >= self._global_limit:
                waits.append(self._all[-self._global_limit] + self._window - now)
            wait = max(waits)
            return 0 if wait <= 0 else int(wait) + 1

    def failure(self, client: str) -> None:
        with self._lock:
            now = self._clock()
            self._prune(now)
            self._clients.setdefault(client, deque()).append(now)
            self._all.append(now)

    def success(self, client: str) -> None:
        with self._lock:
            self._clients.pop(client, None)


# --- admin, sessions, TOTP --------------------------------------------------------------------------------


@dataclass(frozen=True)
class PanelSession:
    session_id: str
    created_at: str
    last_seen_at: str
    expires_at: str
    user_agent: str | None


@dataclass(frozen=True)
class TotpEnrollment:
    secret: str
    otpauth_uri: str


class PanelAuth:
    """The single admin's password, TOTP and sessions in ``state.sqlite``; the TOTP secret in the vault."""

    def __init__(
        self,
        engine: Engine,
        master: MasterKey,
        *,
        limiter: LoginRateLimiter | None = None,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.engine = engine
        self._vault = Vault(master, SqliteRecordStore(engine))
        self.limiter = limiter if limiter is not None else LoginRateLimiter()
        self.now = now
        self._length_warned = False

    # admin ------------------------------------------------------------------------------------------------

    def _admin(self) -> dict[str, object] | None:
        with self.engine.connect() as conn:
            row = conn.execute(select(panel_admin).where(panel_admin.c.admin_id == 1)).mappings().first()
        return dict(row) if row is not None else None

    def setup_required(self) -> bool:
        return self._admin() is None

    def totp_enabled(self) -> bool:
        admin = self._admin()
        return admin is not None and bool(admin["totp_enabled"])

    def set_initial_password(self, password: str) -> None:
        """First launch only (wizard step 2); refused once an admin exists."""
        check_password_policy(password)
        stamp = _iso(self.now())
        # The slow argon2id hash runs before the transaction, and the transaction writes first: a read before
        # the write would hold a snapshot that a commit of another connection (the scheduler's planning
        # thread, P11.35) makes stale, and SQLite refuses its upgrade at once with "database is locked".
        password_hash = _HASHER.hash(password)
        with self.engine.begin() as conn:
            inserted = conn.execute(
                insert(panel_admin)
                .prefix_with("OR IGNORE")
                .values(
                    admin_id=1,
                    password_hash=password_hash,
                    totp_enabled=0,
                    totp_last_step=None,
                    created_at=stamp,
                    updated_at=stamp,
                )
            )
            if inserted.rowcount != 1:
                raise AuthError("the admin password is already set")
        self._remember_length(password)

    def check_password(self, password: str) -> str | None:
        """argon2id check; returns the credential version verified (the stored hash), ``None`` on a miss.

        Pass the version to ``create_session`` so a password change or reset that lands after this check
        refuses the session. The stored hash is upgraded when the parameters changed."""
        for _ in range(2):  # a second pass only when another request upgraded the hash meanwhile
            admin = self._admin()
            if admin is None or len(password) > PASSWORD_MAX:
                _HASHER.hash("x" * PASSWORD_MIN)  # spend the same time either way
                return None
            stored = str(admin["password_hash"])
            try:
                _HASHER.verify(stored, password)
            except (VerifyMismatchError, VerificationError, InvalidHashError):
                return None
            self._remember_length(password)
            if not _HASHER.check_needs_rehash(stored):
                return stored
            upgraded = _HASHER.hash(password)
            with self.engine.begin() as conn:
                result = conn.execute(
                    update(panel_admin)
                    .where(panel_admin.c.admin_id == 1)
                    .where(panel_admin.c.password_hash == stored)
                    .values(password_hash=upgraded)
                )
            if result.rowcount == 1:
                return upgraded
        return None

    def verify_password(self, password: str) -> bool:
        """argon2id check; the stored hash is upgraded when the parameters changed."""
        return self.check_password(password) is not None

    def change_password(self, new_password: str) -> str:
        """Set a new password and revoke every session (the caller logs the admin in again).

        Returns the new credential version for the caller's fresh ``create_session``."""
        check_password_policy(new_password)
        stamp = _iso(self.now())
        hashed = _HASHER.hash(new_password)
        with self.engine.begin() as conn:
            conn.execute(update(panel_admin).values(password_hash=hashed, updated_at=stamp))
            _revoke_sessions(conn, self.now())
        self._remember_length(new_password)
        return hashed

    def _password_length(self) -> int | None:
        """The length kept by :meth:`_remember_length`; ``None`` when missing or not readable (a record
        sealed under another master key after a rotation included)."""
        try:
            if not self._vault.exists(PASSWORD_LENGTH_RECORD):
                return None
            value = self._vault.get(PASSWORD_LENGTH_RECORD).reveal()
        except VaultError:
            return None
        digits = value.removeprefix(_LENGTH_LABEL)
        return int(digits) if value.startswith(_LENGTH_LABEL) and digits.isdigit() else None

    def _remember_length(self, password: str) -> None:
        """Keep the password's length in the vault (P24.13); written only when it changed.

        Best effort: it never decides a sign-in or a password change. The vault refuses the write while a
        master key rotation runs and until the restart after it; the length is then not kept, and a stored
        one is dropped, because the length of an earlier password would hide the current one from
        :meth:`text_holds_password`, while a missing one only makes it check every word window."""
        try:
            if self._password_length() != len(password):
                self._vault.put(PASSWORD_LENGTH_RECORD, f"{_LENGTH_LABEL}{len(password)}")
        except (VaultError, SQLAlchemyError) as exc:
            with contextlib.suppress(SQLAlchemyError):
                self._vault.delete(PASSWORD_LENGTH_RECORD)
            if not self._length_warned:  # once per process, the error's type only: never a value
                self._length_warned = True
                _log.warning(
                    "the panel password's length was not kept in the vault (%s); sign-in and password "
                    "changes go on. After `mia rotate-key`, restart MIA with the new master key",
                    type(exc).__name__,
                )

    def text_holds_password(self, text: str) -> bool:
        """Whether ``text`` holds the admin password (P24.13): its candidate spans are checked against the
        Argon2id hash. The password matches no credential shape, so a rejection note that ``actions_get``
        returns to read tokens is refused this way. Never logs or returns the span.

        Raises :class:`PasswordCheckTooLongError` when the length is unknown and the note has more than
        :data:`UNKNOWN_LENGTH_WINDOWS` word windows (P24.44) or more than
        :data:`UNKNOWN_LENGTH_CANDIDATES` spans with their end-trimmed variants (P24.92)."""
        admin = self._admin()
        if admin is None or not text:
            return False
        stored = str(admin["password_hash"])
        length = self._password_length()
        candidates = password_candidates(text, length)
        if length is None and (
            word_window_count(text) > UNKNOWN_LENGTH_WINDOWS or len(candidates) > UNKNOWN_LENGTH_CANDIDATES
        ):
            raise PasswordCheckTooLongError("too many word windows to check while the length is unknown")
        for candidate in candidates:
            try:
                if _HASHER.verify(stored, candidate):
                    return True
            except (VerifyMismatchError, VerificationError, InvalidHashError):
                continue
        return False

    # TOTP -------------------------------------------------------------------------------------------------

    def verify_totp(self, code: str) -> bool:
        """Check ``code`` against the enabled TOTP secret and burn its time step (no replay)."""
        admin = self._admin()
        if admin is None or not admin["totp_enabled"]:
            return False
        last = admin["totp_last_step"]
        step = _matching_step(
            self._vault.get(TOTP_RECORD).reveal(), code, self.now(), last if isinstance(last, int) else None
        )
        if step is None:
            return False
        with self.engine.begin() as conn:
            # Compare-and-set: two requests with the same code cannot both pass.
            result = conn.execute(
                update(panel_admin)
                .where(panel_admin.c.admin_id == 1)
                .where((panel_admin.c.totp_last_step.is_(None)) | (panel_admin.c.totp_last_step < step))
                .values(totp_last_step=step)
            )
        return result.rowcount == 1

    def begin_totp(self) -> TotpEnrollment:
        """A new secret, kept pending until ``enable_totp`` confirms a code from the authenticator app."""
        secret = base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")
        self._vault.put(TOTP_PENDING_RECORD, secret)
        query = urlencode({"secret": secret, "issuer": "MIA", "algorithm": "SHA1", "digits": 6, "period": 30})
        return TotpEnrollment(secret=secret, otpauth_uri=f"otpauth://totp/{quote('MIA:admin')}?{query}")

    def enable_totp(self, code: str) -> None:
        try:
            secret = self._vault.get(TOTP_PENDING_RECORD).reveal()
        except VaultError:
            raise AuthError("start the TOTP setup first") from None
        step = _matching_step(secret, code, self.now(), None)
        if step is None:
            raise AuthError("the code does not match; check the authenticator app's clock")
        self._vault.put(TOTP_RECORD, secret)
        self._vault.delete(TOTP_PENDING_RECORD)
        with self.engine.begin() as conn:
            conn.execute(
                update(panel_admin).values(totp_enabled=1, totp_last_step=step, updated_at=_iso(self.now()))
            )

    def disable_totp(self) -> None:
        with self.engine.begin() as conn:
            conn.execute(
                update(panel_admin).values(totp_enabled=0, totp_last_step=None, updated_at=_iso(self.now()))
            )
        self._vault.delete(TOTP_RECORD)
        self._vault.delete(TOTP_PENDING_RECORD)

    # sessions ---------------------------------------------------------------------------------------------

    def create_session(
        self, user_agent: str | None, credential: str | None = None
    ) -> tuple[str, PanelSession]:
        """A new session; returns the cookie value (shown to the browser only) and the stored row.

        ``credential`` is the version ``check_password`` (or ``change_password``) returned: the insert is a
        single guarded statement that writes nothing unless the stored hash is still that version, so a
        password change or ``mia reset-password`` that committed after the check refuses the session
        (``AuthError``) instead of leaving a live session made with the old password."""
        self.purge_expired()
        token = secrets.token_urlsafe(32)
        now = self.now()
        session = PanelSession(
            session_id=uuid.uuid4().hex,
            created_at=_iso(now),
            last_seen_at=_iso(now),
            expires_at=_iso(now + SESSION_LIFETIME),
            user_agent=user_agent[:_USER_AGENT_MAX] if user_agent else None,
        )
        values = {
            "session_id": session.session_id,
            "token_hash": _token_hash(token),
            "created_at": session.created_at,
            "last_seen_at": session.last_seen_at,
            "expires_at": session.expires_at,
            "revoked_at": None,
            "user_agent": session.user_agent,
        }
        with self.engine.begin() as conn:
            if credential is None:
                conn.execute(insert(panel_sessions).values(**values))
            else:
                row = select(*(literal(value, panel_sessions.c[name].type) for name, value in values.items()))
                guarded = row.where(
                    exists()
                    .where(panel_admin.c.admin_id == 1)
                    .where(panel_admin.c.password_hash == credential)
                )
                result = conn.execute(insert(panel_sessions).from_select(list(values), guarded))
                if result.rowcount != 1:
                    raise AuthError("the password changed during sign-in; sign in again")
        return token, session

    def authenticate(self, token: str | None) -> PanelSession | None:
        """The live session of a cookie value; ``None`` when unknown, revoked, idle too long or expired."""
        if not token:
            return None
        now = self.now()
        with self.engine.connect() as conn:
            row = (
                conn.execute(select(panel_sessions).where(panel_sessions.c.token_hash == _token_hash(token)))
                .mappings()
                .first()
            )
        if row is None or row["revoked_at"] is not None:
            return None
        last_seen = _parse(row["last_seen_at"])
        if now >= _parse(row["expires_at"]) or now >= last_seen + SESSION_IDLE:
            return None
        seen = row["last_seen_at"]
        if now - last_seen >= _SEEN_RESOLUTION:
            seen = _iso(now)
            with self.engine.begin() as conn:
                conn.execute(
                    update(panel_sessions)
                    .where(panel_sessions.c.session_id == row["session_id"])
                    .values(last_seen_at=seen)
                )
        return PanelSession(
            session_id=row["session_id"],
            created_at=row["created_at"],
            last_seen_at=seen,
            expires_at=row["expires_at"],
            user_agent=row["user_agent"],
        )

    def sessions(self) -> list[PanelSession]:
        """Live sessions, newest first."""
        now = self.now()
        with self.engine.connect() as conn:
            rows = (
                conn.execute(
                    select(panel_sessions)
                    .where(panel_sessions.c.revoked_at.is_(None))
                    .order_by(panel_sessions.c.created_at.desc(), panel_sessions.c.session_id)
                )
                .mappings()
                .all()
            )
        return [
            PanelSession(
                session_id=row["session_id"],
                created_at=row["created_at"],
                last_seen_at=row["last_seen_at"],
                expires_at=row["expires_at"],
                user_agent=row["user_agent"],
            )
            for row in rows
            if now < _parse(row["expires_at"]) and now < _parse(row["last_seen_at"]) + SESSION_IDLE
        ]

    def revoke(self, session_id: str) -> bool:
        with self.engine.begin() as conn:
            result = conn.execute(
                update(panel_sessions)
                .where(panel_sessions.c.session_id == session_id)
                .where(panel_sessions.c.revoked_at.is_(None))
                .values(revoked_at=_iso(self.now()))
            )
        return result.rowcount == 1

    def revoke_all(self) -> None:
        _revoke_all_sessions(self.engine, self.now())

    def purge_expired(self) -> int:
        """Delete sessions that can no longer authenticate (expired or revoked more than a day ago)."""
        cutoff = _iso(self.now() - timedelta(days=1))
        with self.engine.begin() as conn:
            result = conn.execute(
                delete(panel_sessions).where(
                    (panel_sessions.c.expires_at < cutoff) | (panel_sessions.c.revoked_at < cutoff)
                )
            )
        return result.rowcount
