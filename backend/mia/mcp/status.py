# SPDX-License-Identifier: AGPL-3.0-only

"""One stream status per (connection, stream) (P14.15): the pull summary of ``meta.pulls`` attributed to the
connection that owns each lake account.

``meta.pulls`` is keyed by connector and lake account, the scheduler's jobs by connection. ``attribute_pulls``
gives every per-account pull summary (``GenerationMeta.account_pulls``) to the connections whose recorded lake
accounts (``connection_lake_accounts``) hold it, so ``sync_status``, ``mia_overview``, ``project_overview``
and the panel's Data page read one row per connection and stream with the jobs of the same connection:

- An account belongs to a connection that recorded it or any account it is a part of
  (``mia.lake.accounts.account_family``): a GA4 ``agent_reports`` pull of ``<property>:<report>`` belongs to
  the property's connection.
- A connection with no recorded account owns every account of its connector while it is that connector's
  only connection (pulls before revision 0023).
- A pull no connection claims (a deleted connection's account) has no connection: ``connection_id`` is
  ``None``; only a scope that sees every connection (portfolio) lists it.

Freshness fields (V-02): ``last_complete`` is the newest complete pull (truncated pulls are never published);
``covered_through`` is the newest ``source_date`` complete pulls wrote (``meta.pulls.data_end``), never the
requested window end and never a day of an empty pull; ``requested_through`` is how far MIA asked.
"""

from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Final

from sqlalchemy import Engine, select

from mia.connectors.base.errors import AUTH
from mia.connectors.base.jobs import AUTH_ERROR, DISCONNECTED
from mia.connectors.base.scope import NOTHING_BOUND_TEXT
from mia.lake.accounts import account_family
from mia.state.holds import StreamHoldStore
from mia.state.projects import ProjectSnapshot
from mia.state.schema import connections, gaps, jobs, stream_schedule

HISTORY_KINDS: Final = frozenset({"backfill", "gap_fill"})
MAX_OPEN_GAPS: Final = 20
"""Open gap days listed per stream (newest first); ``open_gap_count`` counts them all."""
STOPPED_STATUSES: Final = frozenset({AUTH_ERROR, DISCONNECTED})
"""Connection statuses that stop every stream of the connection (P15.07): the scheduler plans none of them."""
RECENT_HISTORY: Final = timedelta(days=7)
"""The window of ``history_failed_recent`` (backfill and gap-fill failures of the last week) and of each
stream's ``jobs_recent`` (P15.09)."""


@dataclass(frozen=True)
class StreamPulls:
    source: str
    stream: str
    pulls: int
    last_pull: datetime | None
    last_complete: datetime | None
    last_status: str | None
    covered_through: str | None
    truncated: int
    account_id: str | None = None
    """The lake account of a per-account row (``GenerationMeta.account_pulls``); ``None`` when merged."""
    requested_through: str | None = None
    """The newest day complete pulls asked for: the window end, capped at the day of the pull."""


def merge_pulls(rows: Iterable[StreamPulls]) -> list[StreamPulls]:
    """Per-account pull summaries merged per ``(source, stream)`` (the newest pull's status wins)."""
    groups: dict[tuple[str, str], list[StreamPulls]] = {}
    for r in rows:
        groups.setdefault((r.source, r.stream), []).append(r)
    out: list[StreamPulls] = []
    for (source, stream), group in sorted(groups.items()):
        newest = max(
            group, key=lambda r: (r.last_pull is not None, r.last_pull or datetime.min.replace(tzinfo=UTC))
        )
        last = [r.last_pull for r in group if r.last_pull is not None]
        complete = [r.last_complete for r in group if r.last_complete is not None]
        covered = [r.covered_through for r in group if r.covered_through is not None]
        requested = [r.requested_through for r in group if r.requested_through is not None]
        out.append(
            StreamPulls(
                source,
                stream,
                sum(r.pulls for r in group),
                max(last) if last else None,
                max(complete) if complete else None,
                newest.last_status,
                max(covered) if covered else None,
                sum(r.truncated for r in group),
                requested_through=max(requested) if requested else None,
            )
        )
    return out


@dataclass(frozen=True)
class OwnAccounts:
    """The lake accounts a set of connections wrote (``connection_lake_accounts``, P11.47, U-09).

    A connection with no recorded account (pulls before revision 0023) owns every account of its connector
    only while it is that connector's one connection: no other project can own one of them then. An account
    that is a part of an owned account (``<account>:<part>``) is owned too (P14.15)."""

    accounts: frozenset[tuple[str, str]]
    whole_sources: frozenset[str]
    sources: frozenset[str] = frozenset()
    """The connectors of the connections (also one that has recorded no account yet, P14.17)."""

    @classmethod
    def of(
        cls,
        snapshot: ProjectSnapshot,
        connection_ids: Collection[str],
        recorded: Mapping[str, frozenset[tuple[str, str]]],
    ) -> "OwnAccounts":
        accounts: set[tuple[str, str]] = set()
        whole: set[str] = set()
        sources: set[str] = set()
        for c in snapshot.connections:
            if c.connection_id not in connection_ids:
                continue
            sources.add(c.source)
            mine = recorded.get(c.connection_id, frozenset())
            accounts |= mine
            if not mine and sum(1 for o in snapshot.connections if o.source == c.source) == 1:
                whole.add(c.source)
        return cls(frozenset(accounts), frozenset(whole), frozenset(sources))

    def covers(self, source: str) -> bool:
        """Whether any owned account (or the whole connector) is of ``source``: the scope's project has a
        connection of it, so a missing pull means 'not pulled yet', not 'not bound' (P14.17)."""
        return (
            source in self.sources
            or source in self.whole_sources
            or any(s == source for s, _ in self.accounts)
        )

    def holds(self, source: str, account_id: str | None) -> bool:
        if source in self.whole_sources:
            return True
        if account_id is None:
            return False
        return any((source, a) in self.accounts for a in account_family(account_id))


StatusKey = tuple[str | None, str, str]
"""(connection ID or ``None`` for an unclaimed pull, connector, stream)."""


def attribute_pulls(
    snapshot: ProjectSnapshot,
    account_pulls: Iterable[StreamPulls],
    recorded: Mapping[str, frozenset[tuple[str, str]]],
    connection_ids: Collection[str] | None = None,
) -> dict[StatusKey, StreamPulls]:
    """The pull summary per (connection, connector, stream) of ``connection_ids`` (``None`` = every
    connection, and the pulls none claims under a ``None`` connection)."""
    owners = [
        (c.connection_id, OwnAccounts.of(snapshot, {c.connection_id}, recorded))
        for c in sorted(snapshot.connections, key=lambda c: c.connection_id)
        if connection_ids is None or c.connection_id in connection_ids
    ]
    groups: dict[StatusKey, list[StreamPulls]] = {}
    for p in account_pulls:
        claimed: list[str | None] = [cid for cid, own in owners if own.holds(p.source, p.account_id)]
        if not claimed and connection_ids is None:
            claimed = [None]
        for cid in claimed:
            groups.setdefault((cid, p.source, p.stream), []).append(p)
    out: dict[StatusKey, StreamPulls] = {}
    for key, rows in groups.items():
        [merged] = merge_pulls(rows)
        out[key] = merged
    return out


# --- one stream health for sync_status, the overviews and doctor (P14.16) ---------------------------------

StateKey = tuple[str, str]
"""(jobs/schedule/gaps ``source_id`` (a connection ID, or a connector ID for older records), stream)."""


def _when(value: object) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(UTC)
    except ValueError:
        return None


def _stamp(moment: datetime | None) -> str | None:
    return None if moment is None else moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def blank_health() -> dict[str, Any]:
    """The state fields of a stream no job, schedule, hold or gap mentions yet."""
    return {
        "next_due": None,
        "jobs": {},
        "jobs_recent": {},
        "last_error": None,
        "gaps": {},
        "health": "never_synced",
        "history": {"done": 0, "failed": 0, "pending": 0},
        "error_kind": None,
        "hold": None,
        "stopped": None,
        "open_gaps": [],
        "open_gap_count": 0,
        "coverage": "complete",
        "history_last_error": None,
        "history_error_kind": None,
    }


@dataclass
class StreamHealth:
    """The current state of every visible stream, read once from ``state.sqlite`` (P14.16).

    ``health`` is the incremental lane's (P11.37): the newest finished scheduled or manual pull. Holds
    (P11.39) are ``needs_attention``. A pull that stopped only because nothing was bound (P11.51/P11.61) is a
    binding wait, never a failed feed. Backfill and gap fill are the history: ``history_last_error`` is the
    newest failed one since the newest done one, and each open gap day lists its gap fills. This is status
    reading only: no metric is computed (U-01)."""

    streams: dict[StateKey, dict[str, Any]] = field(default_factory=dict)
    failing: dict[StateKey, int] = field(default_factory=dict)
    """Streams whose newest finished pull failed (not held): their failed pulls since the last success."""
    held: dict[StateKey, int] = field(default_factory=dict)
    """Held streams, with their failed pulls since the last success."""
    binding_waits: set[StateKey] = field(default_factory=set)
    """Streams whose newest finished pull stopped only because nothing of the connection is bound."""
    stopped: dict[StateKey, str] = field(default_factory=dict)
    """Streams of a connection whose credential the source rejected or that was disconnected (not held),
    with the connection status (P15.07): the cause is the connection, so they are not counted as failing."""
    open_gap_days: int = 0
    history_failed_recent: int = 0
    lifetime: dict[str, int] = field(default_factory=dict)
    """Every job ever, by status (doctor's info line only; it is history, not health)."""

    @property
    def failed_jobs(self) -> int:
        """Failed scheduled or manual pulls since the last successful pull of the failing and the held
        streams; a held stream counts at least one (the permanent error that held it)."""
        return sum(self.failing.values()) + sum(max(n, 1) for n in self.held.values())

    @property
    def stopped_streams(self) -> int:
        return len(self.stopped)

    def stopped_by_connection(self) -> dict[str, tuple[str, int]]:
        """Per stopped connection (``source_id``): its status and how many of its streams are stopped."""
        out: dict[str, tuple[str, int]] = {}
        for (sid, _), status in sorted(self.stopped.items()):
            out[sid] = (status, out.get(sid, (status, 0))[1] + 1)
        return out


def stream_health(
    engine: Engine,
    *,
    now: datetime,
    visible: Callable[[str], bool] | None = None,
    clean: Callable[[str], str] = lambda text: text,
) -> StreamHealth:
    """The shared stream health of ``sync_status``, ``mia_overview``, ``project_overview`` and ``mia doctor``.

    ``visible`` filters ``source_id`` (U-09); ``clean`` scrubs and escapes every stored error text before it
    is kept (S-08)."""
    out = StreamHealth()
    seen = visible or (lambda _sid: True)
    since = now - RECENT_HISTORY

    def entry(key: StateKey) -> dict[str, Any]:
        return out.streams.setdefault(key, blank_health())

    # gap fills per (source_id, stream): (finished, status, error, kind, window) in completion order
    fills: dict[StateKey, list[tuple[datetime | None, str, str | None, str | None, str, str]]] = {}
    failed_since_ok: dict[StateKey, int] = {}
    retrying: set[StateKey] = set()
    auth_stops: dict[str, datetime | None] = {}
    with engine.connect() as conn:
        statuses = {
            str(r.connection_id): str(r.status)
            for r in conn.execute(select(connections.c.connection_id, connections.c.status)).all()
        }
        for r in conn.execute(select(stream_schedule)).all():
            if seen(r.source_id):
                entry((r.source_id, r.stream))["next_due"] = r.next_due
        completion = select(jobs).order_by(jobs.c.finished_at.nulls_first(), jobs.c.job_id)
        for r in conn.execute(completion).all():
            out.lifetime[r.status] = out.lifetime.get(r.status, 0) + 1
            if not seen(r.source_id):
                continue
            if r.status == "failed" and r.error_kind == AUTH:
                auth_stops[r.source_id] = _when(r.finished_at)  # completion order: the newest wins
            key = (r.source_id, r.stream)
            e = entry(key)
            counter = f"{r.kind}_{r.status}"
            e["jobs"][counter] = e["jobs"].get(counter, 0) + 1
            # P15.09: the last week's jobs (finished in the window, or still queued or running) next to the
            # lifetime counts, which keep every old run (no job row is ever deleted)
            ended = _when(r.finished_at)
            if r.status in ("queued", "running") or (ended is not None and ended >= since):
                e["jobs_recent"][counter] = e["jobs_recent"].get(counter, 0) + 1
            if r.kind in HISTORY_KINDS:
                part = "pending" if r.status in ("queued", "running") else r.status
                if part in e["history"]:
                    e["history"][part] += 1
                finished = _when(r.finished_at)
                if r.status == "failed":
                    e["history_last_error"] = None if r.error is None else clean(str(r.error))
                    e["history_error_kind"] = r.error_kind
                    if finished is not None and finished >= since:
                        out.history_failed_recent += 1
                elif r.status == "done":
                    e["history_last_error"] = None
                    e["history_error_kind"] = None
                if r.kind == "gap_fill" and r.status in ("done", "failed") and r.window_start:
                    end = r.window_end or r.window_start
                    fill = (finished, r.status, r.error, r.error_kind, r.window_start, end)
                    fills.setdefault(key, []).append(fill)
                continue
            if r.kind != "pull":
                continue
            if r.status in ("queued", "running"):
                retrying.add(key)
            elif r.status == "failed" and NOTHING_BOUND_TEXT in (r.error or ""):
                out.binding_waits.add(key)
            elif r.status == "failed":
                out.binding_waits.discard(key)
                e["last_error"] = None if r.error is None else clean(str(r.error))
                e["error_kind"] = r.error_kind
                e["health"] = "failed"
                failed_since_ok[key] = failed_since_ok.get(key, 0) + 1
            elif r.status == "done":
                out.binding_waits.discard(key)
                e["last_error"] = None
                e["error_kind"] = None
                e["health"] = "ok"
                failed_since_ok.pop(key, None)
        out.failing = dict(failed_since_ok)
        for again in retrying & set(out.failing):
            out.streams[again]["health"] = "retrying"
        # P11.39: a permanent error holds only its stream; it needs attention and is not a failed feed
        for key, hold in StreamHoldStore(engine).holds().items():
            if not seen(key[0]):
                continue
            e = entry(key)
            e["health"] = "needs_attention"
            e["hold"] = {"kind": hold.kind, "reason": clean(hold.reason), "held_at": hold.held_at}
            out.held[key] = out.failing.pop(key, 0)
            out.binding_waits.discard(key)
        # P15.07: a rejected or disconnected credential stops every stream of the connection (a hold wins)
        for key, e in out.streams.items():
            status = statuses.get(key[0])
            if status not in STOPPED_STATUSES or key in out.held:
                continue
            e["health"] = "stopped"
            e["stopped"] = {"connection_status": status, "since": _stamp(auth_stops.get(key[0]))}
            out.stopped[key] = status
            out.failing.pop(key, None)
            out.binding_waits.discard(key)
        open_days: dict[StateKey, list[Any]] = {}
        for r in conn.execute(select(gaps).order_by(gaps.c.source_date)).all():
            if not seen(r.source_id):
                continue
            key = (r.source_id, r.stream)
            e = entry(key)
            e["gaps"][r.status] = e["gaps"].get(r.status, 0) + 1
            if r.status == "open":
                out.open_gap_days += 1
                open_days.setdefault(key, []).append(r)
    for key, days in open_days.items():
        e = out.streams[key]
        e["open_gap_count"] = len(days)
        e["coverage"] = "gaps_open"
        listed = []
        for r in sorted(days, key=lambda g: g.source_date, reverse=True)[:MAX_OPEN_GAPS]:
            mine = [f for f in fills.get(key, []) if f[4] <= r.source_date <= f[5]]
            last = mine[-1] if mine else None
            failing_since: datetime | None = None
            for finished, status, *_ in mine:
                if status == "done":
                    failing_since = None
                elif failing_since is None:
                    failing_since = finished
            failed = last is not None and last[1] == "failed"
            listed.append(
                {
                    "source_date": r.source_date,
                    "detected_at": r.detected_at,
                    "reason": clean(str(r.reason)),
                    "fill_attempts": len(mine),
                    "last_fill_error": clean(str(last[2])) if failed and last and last[2] else None,
                    "last_fill_error_kind": last[3] if failed and last else None,
                    "fill_failing_since": _stamp(failing_since) if failed else None,
                }
            )
        e["open_gaps"] = listed
    return out


def gap_warning(name: str, e: Mapping[str, Any]) -> str | None:
    """The overview warning of a stream's open gap days: the dates, and since when their gap fill fails."""
    count = int(e.get("open_gap_count") or 0)
    if not count:
        return None
    listed = list(e.get("open_gaps") or ())
    dates = ", ".join(str(g["source_date"]) for g in sorted(listed, key=lambda g: g["source_date"])[:5])
    more = f" and {count - min(len(listed), 5)} more" if count > min(len(listed), 5) else ""
    text = f"stream {name}: {count} open gap day{'s' if count != 1 else ''}: {dates}{more}"
    failing = [g for g in listed if g.get("fill_failing_since")]
    if failing:
        oldest = min(failing, key=lambda g: g["fill_failing_since"])
        kind = oldest.get("last_fill_error_kind") or "error"
        text += f", gap fill failing since {oldest['fill_failing_since']}: {kind}"
    return text


def writers_of(connector: object | None) -> dict[str, str]:
    """A connector's ``written_by`` (P15.09): stream -> the stream whose job writes its pulls (RevenueCat's
    scan sub-streams are written by the ``customers`` job). Empty when the connector declares none."""
    declared = getattr(connector, "written_by", None)
    if not isinstance(declared, Mapping):
        return {}
    return {str(k): str(v) for k, v in declared.items() if k != v}


def stopped_reason(connection_id: str, status: str) -> str:
    """``will_not_sync`` of a stream of a rejected or disconnected connection (P15.07)."""
    if status == DISCONNECTED:
        return (
            f"connection {connection_id} is {status}: its saved credential was removed, so this stream is "
            "not pulled until a new credential is saved and the connection test passes"
        )
    return (
        f"connection {connection_id} is {status}: the source rejected the saved credential, so this "
        "stream is not pulled until the credential is renewed or the connection test passes"
    )


def hold_warning(name: str, hold: Mapping[str, Any]) -> str:
    """The overview warning of a held stream (P11.39); the reason is stored source text (S-08)."""
    return (
        f"stream {name}: needs attention (held: {hold['kind']}) since {hold['held_at']}: {hold['reason']}; "
        "fix the cause in the panel, then press Test or Sync now (see sync_status)"
    )
