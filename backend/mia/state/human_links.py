# SPDX-License-Identifier: AGPL-3.0-only

"""Single-use links MIA sends a human, in ``state.sqlite`` (P16.08, revision 0034).

One durable store for every step that must stay with the human: credential entry (``credential``), OAuth
sign-in (``oauth``), admin setup (``admin_setup``), token reveal (``token_reveal``), action review
(``review``) and irreversible-operation confirm (``confirm``). A link survives a restart of the writer.

- ``create`` draws a random 256-bit ID and returns it in clear exactly once; only its SHA-256 is stored
  (U-08). A link expires after 15 minutes, an ``admin_setup`` link after 60.
- ``find`` reads a link in any state (the tool that made it checks its binding on a retry); ``live`` reads
  one only while it is unused and unexpired, for its own purpose (a page shows its form, P16.11).
- ``consume`` is a compare-and-set on ``used_at IS NULL AND expires_at > now`` for the link's own purpose:
  a link opens its one page once, and never the page of another purpose.
- ``consume_hash`` and ``record_outcome_hash`` do the same for a link known by its hash only (P17.08).
- ``replace`` (P16.29, P16 review r1) makes a printed replacement for an unused link, with the same binding
  and ``replaces`` naming the step's first link (revision 0042), in one statement that inserts nothing once
  that link was used, expired or retired, or once any link of its step was used (P16.31): a replacement
  never outlives the step it stands in for. It takes the write lock (``BEGIN IMMEDIATE``) before it reads
  the clock (P16.33), so a call that waited on another writer past the link's expiry inserts nothing.
- ``consume(..., retire_siblings=True)`` (P16.29) also ends every other unused link of the same step (the
  step's first link and its replacements), so a step that must run once (a token reveal) never runs again
  from a replacement printed link; an independent request with the same binding keeps its own link.
- ``record_outcome`` sets what the agent may learn about the step (``saved_and_tested``, ``rejected`` ...),
  once, on a used link; the reason is redacted (S-01). ``outcome`` reads it, ``expired`` for a link whose
  time ran out before the step finished, ``None`` for an unknown or swept link.
- ``latest`` reads the newest link one principal made for one purpose and subject, with its outcome
  (P16.10: a client without URL elicitation has no ``requestState``, so its next call finds the printed link
  this way and reports its outcome; the clear ID is never stored, so the link itself is never repeated).
  ``create(..., elicited=True)`` marks a link sent by URL elicitation (P16.26, revision 0040): a printed
  client never received it, so it never takes such a link, while unused, for its own.
- ``state`` reads one link by its clear ID with whether it was used (P16.15: the admin setup link is used
  when the password is set; its step goes on in the browser the page signed in).
- ``sweep`` deletes expired links together with any vault record sealed for them (``human_link.<hash>``,
  S-01), in one transaction. ``drop_sealed`` deletes only the sealed records of expired links. A link used
  in time counts as expired ``USED_GRACE`` later, so its step can still read its sealed record.
- ``sweep_expired`` is the writer's scheduled job (P16.23, on start and every ``SWEEP_EVERY``): the sealed
  record of an expired link goes at once, the link row after ``OUTCOME_KEEP``, so an agent's retry still
  reads the outcome of a confirmed job that ran past the link's time.
"""

import hashlib
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Final

from sqlalchemy import (
    ColumnElement,
    Engine,
    Select,
    and_,
    delete,
    exists,
    func,
    insert,
    literal,
    literal_column,
    or_,
    select,
    true,
    update,
)

from mia.state.db import immediate
from mia.state.schema import HUMAN_LINK_OUTCOMES, HUMAN_LINK_PURPOSES, human_links, vault_records
from mia.vault import REDACTOR

__all__ = [
    "ADMIN_SETUP_TTL",
    "DEFAULT_TTL",
    "OUTCOME_KEEP",
    "SWEEP_EVERY",
    "USED_GRACE",
    "WRITE_KEY_MARK",
    "CreatedLink",
    "HumanLink",
    "HumanLinkStore",
    "LinkState",
    "link_hash",
    "sealed_record_id",
    "sweep_expired",
]

DEFAULT_TTL: Final = timedelta(minutes=15)
ADMIN_SETUP_TTL: Final = timedelta(minutes=60)
MAX_REASON_CHARS: Final = 500
SWEEP_EVERY: Final = timedelta(minutes=5)
"""How often the writer sweeps expired links (P16.23); also once on start."""
USED_GRACE: Final = timedelta(minutes=15)
"""How long past its expiry a link used in time keeps its sealed record, for the step that used it."""
OUTCOME_KEEP: Final = timedelta(days=1)
"""How long an expired link's row (its outcome, never a sealed record) stays readable for an agent's retry."""
_SEALED_PREFIX: Final = "human_link."
WRITE_KEY_MARK: Final = "write_key"
"""``payload_digest`` of a ``credential`` link for a connection's write key (P17.10, D-13): its page stores
the write record, never the read credential, and the read-key tool answer never matches it."""


@dataclass(frozen=True)
class CreatedLink:
    link_id: str
    """The clear ID: returned here once, never stored and never readable again."""
    link_hash: str
    expires_at: datetime


@dataclass(frozen=True)
class HumanLink:
    link_hash: str
    purpose: str
    subject: str | None
    payload_digest: str | None
    principal: str
    project_id: str | None
    created_at: str
    expires_at: str


@dataclass(frozen=True)
class LinkState:
    """A link read back by its binding (``HumanLinkStore.latest``): never its clear ID."""

    link: HumanLink
    used: bool
    outcome: str
    """As ``HumanLinkStore.outcome``: ``expired`` once the time ran out before the step finished."""
    reason: str | None
    elicited: bool = False
    """Sent by URL elicitation (P16.26), not printed: a client without URL mode never received it."""
    used_at: str | None = None
    """When the link was opened (ISO 8601 UTC), ``None`` while unused."""
    replaces: str | None = None
    """The hash of the step's first link this link is a replacement for (revision 0042), else ``None``."""

    @property
    def step(self) -> str:
        """The step the link belongs to: the hash of its first link."""
        return self.replaces or self.link.link_hash


def link_hash(link_id: str) -> str:
    """The hex SHA-256 a link is stored under."""
    return hashlib.sha256(link_id.encode()).hexdigest()


def sealed_record_id(hash_: str) -> str:
    """The vault record sealed for one link (e.g. a token shown once on its reveal page)."""
    return f"{_SEALED_PREFIX}{hash_}"


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _now(now: datetime | None) -> datetime:
    return datetime.now(UTC) if now is None else now


class HumanLinkStore:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def create(
        self,
        purpose: str,
        *,
        principal: str,
        subject: str | None = None,
        payload_digest: str | None = None,
        project_id: str | None = None,
        elicited: bool = False,
        now: datetime | None = None,
    ) -> CreatedLink:
        """A new link; ``elicited`` when the client's URL elicitation sends it, not a printed result."""
        if purpose not in HUMAN_LINK_PURPOSES:
            raise ValueError(f"unknown human link purpose {purpose!r}")
        moment = _now(now)
        expires = moment + (ADMIN_SETUP_TTL if purpose == "admin_setup" else DEFAULT_TTL)
        link_id = secrets.token_urlsafe(32)
        hashed = link_hash(link_id)
        with self._engine.begin() as conn:
            conn.execute(
                insert(human_links).values(
                    link_hash=hashed,
                    purpose=purpose,
                    subject=subject,
                    payload_digest=payload_digest,
                    principal=principal,
                    project_id=project_id,
                    created_at=_iso(moment),
                    expires_at=_iso(expires),
                    outcome="pending",
                    elicited=1 if elicited else 0,
                )
            )
        return CreatedLink(link_id=link_id, link_hash=hashed, expires_at=expires)

    def replace(
        self, replaced: str, *, now: datetime | None = None, clock: Callable[[], datetime] | None = None
    ) -> CreatedLink | None:
        """A printed replacement (``elicited`` 0) for the unused link stored under the hash ``replaced``, with
        its binding and step; ``None``, and nothing inserted, once that link was used, expired (or retired)
        or is unknown, or once any link of its step was used (P16.31: another poll's replacement finished it).

        One ``INSERT ... SELECT`` checks and inserts, so a human who finishes the replaced link while the
        replacement is being made either sees it retired with the step or never gets it (P16 review r1).

        The transaction takes the write lock first (``BEGIN IMMEDIATE``) and reads the clock after it
        (P16.33): a call that waits on another writer past the link's expiry finds it expired. A caller with
        its own clock passes ``clock``, read under the lock, never a time it read before (P16.35)."""
        h = human_links.c
        link_id = secrets.token_urlsafe(32)
        hashed = link_hash(link_id)
        used = human_links.alias("used")
        with immediate(self._engine).begin() as conn:
            moment = clock() if clock is not None else _now(now)
            source = select(
                literal(hashed),
                h.purpose,
                h.subject,
                h.payload_digest,
                h.principal,
                h.project_id,
                literal(_iso(moment)),
                literal(_iso(moment + DEFAULT_TTL)),
                literal("pending"),
                literal(0),
                func.coalesce(h.replaces, h.link_hash),
            ).where(
                h.link_hash == replaced,
                h.used_at.is_(None),
                h.expires_at > _iso(moment),
                h.purpose != "admin_setup",
                # P16.31: no link of the step was used, so a step another poll's replacement finished (its
                # siblings retired with ``used_at`` null) never gets a second live link
                ~exists(
                    select(literal(1))
                    .select_from(used)
                    .where(
                        used.c.used_at.is_not(None),
                        or_(
                            used.c.link_hash == func.coalesce(h.replaces, h.link_hash),
                            used.c.replaces == func.coalesce(h.replaces, h.link_hash),
                        ),
                    )
                ),
            )
            made = conn.execute(
                insert(human_links).from_select(
                    [
                        "link_hash",
                        "purpose",
                        "subject",
                        "payload_digest",
                        "principal",
                        "project_id",
                        "created_at",
                        "expires_at",
                        "outcome",
                        "elicited",
                        "replaces",
                    ],
                    source,
                )
            ).rowcount
        if made != 1:
            return None
        return CreatedLink(link_id=link_id, link_hash=hashed, expires_at=moment + DEFAULT_TTL)

    def _read(self, link_id: str, *conditions: object) -> HumanLink | None:
        h = human_links.c
        with self._engine.connect() as conn:
            row = conn.execute(
                select(
                    h.link_hash,
                    h.purpose,
                    h.subject,
                    h.payload_digest,
                    h.principal,
                    h.project_id,
                    h.created_at,
                    h.expires_at,
                ).where(h.link_hash == link_hash(link_id), *conditions)  # type: ignore[arg-type]
            ).one_or_none()
        return None if row is None else HumanLink(*row)

    def find(self, link_id: str) -> HumanLink | None:
        """The link in any state (used, expired or open); ``None`` when unknown or swept."""
        return self._read(link_id)

    def live(self, link_id: str, *, purpose: str, now: datetime | None = None) -> HumanLink | None:
        """The link while it can still be used for ``purpose``: unused and unexpired; it is not used up."""
        h = human_links.c
        return self._read(link_id, h.purpose == purpose, h.used_at.is_(None), h.expires_at > _iso(_now(now)))

    def consume(
        self, link_id: str, *, purpose: str, retire_siblings: bool = False, now: datetime | None = None
    ) -> HumanLink | None:
        """Use the link once; ``None`` when it is unknown, of another purpose, used or expired.

        ``retire_siblings`` (P16.29) ends, in the same transaction, every other unused link of the same step
        (its first link and every replacement ``replace`` made for it, with the same binding): a step that
        must happen once (a token reveal) is done, so a replacement link printed for it never runs it a
        second time. An independent request with the same arguments is another step and keeps its link."""
        return self.consume_hash(
            link_hash(link_id), purpose=purpose, retire_siblings=retire_siblings, now=now
        )

    def consume_hash(
        self, hashed: str, *, purpose: str, retire_siblings: bool = False, now: datetime | None = None
    ) -> HumanLink | None:
        """``consume`` for a link known by its hash only (an OAuth sign-in started from an agent's link,
        P17.08, keeps the agent link's hash, never its clear ID)."""
        h = human_links.c
        at = _iso(_now(now))
        with self._engine.begin() as conn:
            won = conn.execute(
                update(human_links)
                .where(
                    and_(
                        h.link_hash == hashed,
                        h.purpose == purpose,
                        h.used_at.is_(None),
                        h.expires_at > at,
                    )
                )
                .values(used_at=at)
            ).rowcount
            if won != 1:
                return None
            row = conn.execute(
                select(
                    h.link_hash,
                    h.purpose,
                    h.subject,
                    h.payload_digest,
                    h.principal,
                    h.project_id,
                    h.created_at,
                    h.expires_at,
                    h.replaces,
                ).where(h.link_hash == hashed)
            ).one()
            link = HumanLink(*row[:8])
            step = row[8] or hashed
            if retire_siblings:
                conn.execute(
                    update(human_links)
                    .where(
                        h.link_hash != hashed,
                        h.used_at.is_(None),
                        h.expires_at > at,
                        or_(h.link_hash == step, h.replaces == step),
                        *_same_binding(link),
                    )
                    .values(expires_at=at)
                )
        return link

    def release(self, link_id: str, *, purpose: str) -> bool:
        """Give a used link back unused while its step has no outcome yet (P24 review r1): the step was
        refused before anything happened (ad account changes turned off between the route's check and the
        approval), so the link stays usable until it expires. False when it is unknown, unused or decided."""
        h = human_links.c
        with self._engine.begin() as conn:
            return (
                conn.execute(
                    update(human_links)
                    .where(
                        h.link_hash == link_hash(link_id),
                        h.purpose == purpose,
                        h.used_at.is_not(None),
                        h.outcome == "pending",
                    )
                    .values(used_at=None)
                ).rowcount
                == 1
            )

    def record_outcome(self, link_id: str, outcome: str, *, reason: str | None = None) -> bool:
        """Set the outcome of a used link once; False when the link is unused, unknown or already decided."""
        return self.record_outcome_hash(link_hash(link_id), outcome, reason=reason)

    def record_outcome_hash(self, hashed: str, outcome: str, *, reason: str | None = None) -> bool:
        """``record_outcome`` for a link known by its hash only."""
        if outcome not in HUMAN_LINK_OUTCOMES or outcome in ("pending", "expired"):
            raise ValueError(f"not a recordable human link outcome {outcome!r}")
        h = human_links.c
        clean = None if reason is None else REDACTOR.redact(reason)[:MAX_REASON_CHARS]
        with self._engine.begin() as conn:
            return (
                conn.execute(
                    update(human_links)
                    .where(h.link_hash == hashed, h.used_at.is_not(None), h.outcome == "pending")
                    .values(outcome=outcome, outcome_reason=clean)
                ).rowcount
                == 1
            )

    def outcome(self, link_id: str, *, now: datetime | None = None) -> str | None:
        """The link's outcome; ``expired`` once its time ran out before the step finished."""
        h = human_links.c
        with self._engine.connect() as conn:
            row = conn.execute(
                select(h.outcome, h.expires_at).where(h.link_hash == link_hash(link_id))
            ).one_or_none()
        if row is None:
            return None
        outcome, expires_at = row
        if outcome == "pending" and expires_at <= _iso(_now(now)):
            return "expired"
        return str(outcome)

    def latest(
        self,
        *,
        purposes: tuple[str, ...],
        principal: str,
        subject: str | None,
        payload_digest: str | None = None,
        project_id: str | None = None,
        used_only: bool = False,
        step: str | None = None,
        now: datetime | None = None,
    ) -> LinkState | None:
        """The newest link ``principal`` made for one of ``purposes`` and ``subject`` (same ``payload_digest``
        and ``project_id``), in any state (only an opened one with ``used_only``, only one of the step whose
        first link has the hash ``step`` when given); ``None`` when there is none (or it was swept)."""
        h = human_links.c
        with self._engine.connect() as conn:
            row = conn.execute(
                select(
                    h.link_hash,
                    h.purpose,
                    h.subject,
                    h.payload_digest,
                    h.principal,
                    h.project_id,
                    h.created_at,
                    h.expires_at,
                    h.used_at,
                    h.outcome,
                    h.outcome_reason,
                    h.elicited,
                    h.replaces,
                )
                .where(
                    h.purpose.in_(purposes),
                    h.principal == principal,
                    h.subject.is_(None) if subject is None else h.subject == subject,
                    h.payload_digest.is_(None)
                    if payload_digest is None
                    else h.payload_digest == payload_digest,
                    h.project_id.is_(None) if project_id is None else h.project_id == project_id,
                    h.used_at.is_not(None) if used_only else true(),
                    true() if step is None else or_(h.link_hash == step, h.replaces == step),
                )
                .order_by(h.created_at.desc(), literal_column("rowid").desc())
                .limit(1)
            ).one_or_none()
        if row is None:
            return None
        link = HumanLink(*row[:8])
        used_at, outcome, reason = row[8], str(row[9]), row[10]
        if outcome == "pending" and link.expires_at <= _iso(_now(now)):
            outcome = "expired"
        return LinkState(
            link=link,
            used=used_at is not None,
            outcome=outcome,
            reason=reason,
            elicited=bool(row[11]),
            used_at=used_at,
            replaces=row[12],
        )

    def state(self, link_id: str, *, now: datetime | None = None) -> LinkState | None:
        """One link by its clear ID, with whether it was used and its outcome (``expired`` once its time ran
        out before the step finished); ``None`` when unknown or swept."""
        h = human_links.c
        with self._engine.connect() as conn:
            row = conn.execute(
                select(
                    h.link_hash,
                    h.purpose,
                    h.subject,
                    h.payload_digest,
                    h.principal,
                    h.project_id,
                    h.created_at,
                    h.expires_at,
                    h.used_at,
                    h.outcome,
                    h.outcome_reason,
                    h.elicited,
                    h.replaces,
                ).where(h.link_hash == link_hash(link_id))
            ).one_or_none()
        if row is None:
            return None
        link = HumanLink(*row[:8])
        used_at, outcome, reason = row[8], str(row[9]), row[10]
        if outcome == "pending" and link.expires_at <= _iso(_now(now)):
            outcome = "expired"
        return LinkState(
            link=link,
            used=used_at is not None,
            outcome=outcome,
            reason=reason,
            elicited=bool(row[11]),
            used_at=used_at,
            replaces=row[12],
        )

    def outcome_reason(self, link_id: str) -> str | None:
        """The redacted reason of a failed step (untrusted source text, S-08)."""
        with self._engine.connect() as conn:
            reason = conn.execute(
                select(human_links.c.outcome_reason).where(human_links.c.link_hash == link_hash(link_id))
            ).scalar_one_or_none()
        return None if reason is None else str(reason)

    def sweep(
        self,
        *,
        now: datetime | None = None,
        principal_prefix: str | None = None,
        used_grace: timedelta = USED_GRACE,
    ) -> int:
        """Delete every expired link and the vault records sealed for them; returns the links removed.

        ``principal_prefix`` limits the sweep to the links of one kind of principal (P17.08: the pending
        OAuth sign-ins, ``sign_in:...``), so an agent's decided link keeps its outcome. A link used before
        it expired is kept ``used_grace`` longer, so the step that just used it can still read its sealed
        record (an OAuth callback's PKCE verifier)."""
        h = human_links.c
        conditions = [_expired(_now(now), used_grace)]
        if principal_prefix is not None:
            conditions.append(h.principal.startswith(principal_prefix, autoescape=True))
        with self._engine.begin() as conn:
            # Subqueries, never an ``IN`` list of bound IDs: a backlog stays above SQLite's variable limit.
            conn.execute(delete(vault_records).where(vault_records.c.record_id.in_(_sealed_of(*conditions))))
            return conn.execute(delete(human_links).where(*conditions)).rowcount

    def drop_sealed(self, *, now: datetime | None = None) -> int:
        """Delete the vault records sealed for every expired link; the link rows (their outcome) stay.

        A link used before it expired keeps its record ``USED_GRACE`` longer (see ``sweep``)."""
        with self._engine.begin() as conn:
            return conn.execute(
                delete(vault_records).where(
                    vault_records.c.record_id.in_(_sealed_of(_expired(_now(now), USED_GRACE)))
                )
            ).rowcount


def _same_binding(link: HumanLink) -> list[ColumnElement[bool]]:
    """The links with the binding of ``link``: purpose, principal, subject, payload digest, project."""
    h = human_links.c
    return [
        h.purpose == link.purpose,
        h.principal == link.principal,
        h.subject.is_(None) if link.subject is None else h.subject == link.subject,
        h.payload_digest.is_(None)
        if link.payload_digest is None
        else h.payload_digest == link.payload_digest,
        h.project_id.is_(None) if link.project_id is None else h.project_id == link.project_id,
    ]


def _expired(moment: datetime, used_grace: timedelta) -> ColumnElement[bool]:
    """Links whose time ran out by ``moment``; a used one only ``used_grace`` after its expiry."""
    h = human_links.c
    return or_(
        and_(h.used_at.is_(None), h.expires_at <= _iso(moment)),
        and_(h.used_at.is_not(None), h.expires_at <= _iso(moment - used_grace)),
    )


def _sealed_of(*conditions: ColumnElement[bool]) -> Select[str]:
    """The vault record IDs sealed for the links matching ``conditions``."""
    return select(literal(_SEALED_PREFIX) + human_links.c.link_hash).where(*conditions)


def sweep_expired(engine: Engine, *, now: datetime | None = None) -> tuple[int, int]:
    """The writer's scheduled sweep (P16.23): ``(sealed records dropped, expired links removed)``.

    A sealed record goes as soon as its link expires (S-01, U-08; a used link's ``USED_GRACE`` later); the
    link row goes ``OUTCOME_KEEP`` later, with any record sealed for it."""
    moment = _now(now)
    store = HumanLinkStore(engine)
    dropped = store.drop_sealed(now=moment)
    removed = store.sweep(now=moment - OUTCOME_KEEP, used_grace=timedelta(0))  # no step runs a day late
    return dropped, removed
