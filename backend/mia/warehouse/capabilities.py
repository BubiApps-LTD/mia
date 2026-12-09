# SPDX-License-Identifier: AGPL-3.0-only

"""``meta.capabilities``: source x platform x question type per project (P5.06, docs/data/meta-layer.md).

What each connected source can answer, so an agent checks before it answers (``instructions.md``,
"Attribution and capabilities"). Nothing here is computed from data (U-01): every row is a connector's
declared entry (``CAPABILITIES`` on the connector class) placed on the projects that use the connection.

- **Connections:** a project uses a connection it owns (project level) or one bound to it
  (``core.project_bindings``). Each entry of the connection's connector becomes one row per platform, with the
  connection's id and status, so a broken connection is visible next to what it would answer.
- **Platforms:** an entry names one platform (``ios``/``android``) or none (both). A project with apps keeps
  only the platforms of its apps; a project without apps keeps the declared ones.
- **Plan detection:** an entry with a ``plan`` key applies only when that plan was detected for the
  connection (``plans``: connection id → detected plan labels); its row has ``basis`` ``plan_detection``,
  every other row ``connection``. Entries of a source whose plan decides access (MMP plans, P6) use it.
  ``detected_plans`` reads them from the lake: a source that tests its plan writes a ``plan_access`` stream
  (``account_id``, ``checked_stream``, ``access``, ``checked_at``; AppsFlyer since P6.05, ADR-0030). The
  newest row of each account and stream gives the label ``<stream>`` (``access`` ``available``) or
  ``<stream>:denied``; the account reaches its connections through the bindings whose value it is.
- **Configuration (P14.14):** an entry with a ``requires`` key (a stream of its connector) depends on how
  the connection is configured. The connector's own ``plannable`` hook decides from the connection's saved
  credential field names only (``ProjectSnapshot.credential_fields``; never a value, U-08), so the panel,
  ``sync_status.will_not_sync`` and this table give one answer. A plannable stream keeps the entry's status
  and reason; otherwise the row has ``unmet_status`` (default ``unavailable``) and the hook's reason. Both
  rows have ``basis`` ``configuration``. Unknown field names (saved before P11.52) keep the entry's status.
- **Pull state (P15.10):** an entry with a ``fed_by`` key (a stream of its connector) answers from a table
  that stream fills. Until ``meta.pulls`` holds a complete pull of that stream for one of the connection's
  own lake accounts (a binding's selector value, or a part of it; another project's account never counts,
  U-09) the row is ``unavailable`` with a 'not pulled yet' reason pointing to ``sync_status``; after it the
  entry's status applies. Both rows have ``basis`` ``pull_state``. A complete pull with zero rows counts as
  fed (the read ran; the table is truthfully empty). An unmet ``requires`` comes first (basis
  ``configuration``): such a stream is never pulled. Only pull metadata is read, never a value (U-01).
- **Project scope:** every row carries ``project_id``, so the sandbox filters it by project (U-09).

Written from Python on every warehouse build, also with no project, so a rebuild yields the same rows (T-04).
"""

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Final

import duckdb

from mia.connectors.base.plannable import ConnectionFacts, not_plannable
from mia.lake.accounts import account_family
from mia.state.projects import PLATFORMS, ProjectSnapshot
from mia.warehouse.builder import ALL, Partitions

CAPABILITIES_TABLE: Final = "meta.capabilities"
STATUSES: Final = ("available", "restricted", "observed", "vendor_modeled", "unavailable")
"""The answer of an entry, as the blueprint names them (§8.8)."""
BASIS_CONNECTION: Final = "connection"
BASIS_PLAN: Final = "plan_detection"
BASIS_CONFIGURATION: Final = "configuration"
BASIS_PULL_STATE: Final = "pull_state"
PLAN_ACCESS_STREAM: Final = "plan_access"
ACCESS_AVAILABLE: Final = "available"

_QUESTION: Final = re.compile(r"[a-z][a-z0-9_]{0,63}")
_TABLE: Final = re.compile(r"\bcore\.[a-z][a-z0-9_]*")
_KEYS: Final = frozenset(
    {
        "question_type",
        "status",
        "reason",
        "evidence",
        "platform",
        "effective_date",
        "measurement",
        "plan",
        "requires",
        "unmet_status",
        "fed_by",
    }
)
_REQUIRED: Final = frozenset({"question_type", "status", "reason", "evidence"})
_DDL: Final = """CREATE OR REPLACE TABLE meta.capabilities (
    project_id VARCHAR NOT NULL, source VARCHAR NOT NULL, connection_id VARCHAR NOT NULL,
    connection_status VARCHAR NOT NULL, platform VARCHAR NOT NULL, question_type VARCHAR NOT NULL,
    status VARCHAR NOT NULL, effective_date DATE, measurement VARCHAR, reason VARCHAR NOT NULL,
    evidence VARCHAR NOT NULL, basis VARCHAR NOT NULL, plan VARCHAR)"""


class CapabilityError(ValueError):
    """A connector declares a capability entry ``meta.capabilities`` cannot hold."""


@dataclass(frozen=True, slots=True)
class Capability:
    """One declared entry of a connector, checked."""

    source: str
    question_type: str
    status: str
    reason: str
    evidence: str
    platforms: tuple[str, ...]
    effective_date: date | None = None
    measurement: str | None = None
    plan: str | None = None
    requires: str | None = None
    """A stream of the connector that must be plannable for the connection (basis ``configuration``)."""
    unmet_status: str = "unavailable"
    """The row's status when ``requires`` is not plannable."""
    fed_by: str | None = None
    """The stream that fills the answering table: unavailable until it has a complete pull."""
    table: str | None = None
    """The answering table named first in ``reason`` (``core.<name>``), for the 'not pulled yet' reason."""


def parse_entry(source: str, entry: Mapping[str, str]) -> Capability:
    """Check one ``CAPABILITIES`` entry of ``source``; ``CapabilityError`` names what is wrong."""
    where = f"{source} capability {entry.get('question_type')!r}"
    unknown = set(entry) - _KEYS
    missing = _REQUIRED - set(entry)
    if unknown or missing:
        raise CapabilityError(f"{where}: unknown keys {sorted(unknown)}, missing keys {sorted(missing)}")
    if not _QUESTION.fullmatch(entry["question_type"]):
        raise CapabilityError(f"{where}: the question type must be a lower-case identifier")
    if entry["status"] not in STATUSES:
        raise CapabilityError(f"{where}: status must be one of {', '.join(STATUSES)}")
    if not entry["reason"].strip():
        raise CapabilityError(f"{where}: the reason is empty")
    if not entry["evidence"].startswith("https://"):
        raise CapabilityError(f"{where}: the evidence must be an https link")
    platform = entry.get("platform")
    if platform is not None and platform not in PLATFORMS:
        raise CapabilityError(f"{where}: platform must be one of {', '.join(PLATFORMS)}")
    requires = entry.get("requires")
    if requires is not None and not _QUESTION.fullmatch(requires):
        raise CapabilityError(f"{where}: requires must name a stream of the connector")
    unmet = entry.get("unmet_status", "unavailable")
    if "unmet_status" in entry and requires is None:
        raise CapabilityError(f"{where}: unmet_status needs requires")
    if unmet not in STATUSES:
        raise CapabilityError(f"{where}: unmet_status must be one of {', '.join(STATUSES)}")
    if requires is not None and "plan" in entry:
        raise CapabilityError(f"{where}: an entry depends on a plan or on the configuration, not both")
    fed_by = entry.get("fed_by")
    if fed_by is not None and not _QUESTION.fullmatch(fed_by):
        raise CapabilityError(f"{where}: fed_by must name a stream of the connector")
    if fed_by is not None and "plan" in entry:
        raise CapabilityError(f"{where}: an entry fed_by a stream cannot also depend on a plan")
    effective: date | None = None
    if "effective_date" in entry:
        try:
            effective = date.fromisoformat(entry["effective_date"])
        except ValueError:
            raise CapabilityError(f"{where}: effective_date must be YYYY-MM-DD") from None
    return Capability(
        source=source,
        question_type=entry["question_type"],
        status=entry["status"],
        reason=entry["reason"],
        evidence=entry["evidence"],
        platforms=(platform,) if platform else PLATFORMS,
        effective_date=effective,
        measurement=entry.get("measurement"),
        plan=entry.get("plan"),
        requires=requires,
        unmet_status=unmet,
        fed_by=fed_by,
        table=(m.group(0) if (m := _TABLE.search(entry["reason"])) else None),
    )


def declared_capabilities(connectors: Iterable[object] | None = None) -> dict[str, tuple[Capability, ...]]:
    """Source id → its checked entries, for every connector that declares ``CAPABILITIES``."""
    if connectors is None:
        from mia.connectors.registry import CONNECTORS  # the connectors load lazily

        connectors = [factory() for factory in CONNECTORS]
    out: dict[str, tuple[Capability, ...]] = {}
    for connector in connectors:
        source = str(getattr(connector, "id"))  # noqa: B009 - every connector has an id
        entries: Sequence[Mapping[str, str]] = getattr(connector, "CAPABILITIES", ())
        parsed = tuple(parse_entry(source, e) for e in entries)
        keys = [(c.question_type, c.platforms, c.plan) for c in parsed]
        if len(keys) != len(set(keys)):
            raise CapabilityError(
                f"{source}: a question type is declared twice for the same platform and plan"
            )
        if parsed:
            out[source] = parsed
    return out


Row = tuple[str, str, str, str, str, str, str, date | None, str | None, str, str, str, str | None]


def capability_rows(
    snapshot: ProjectSnapshot,
    declared: Mapping[str, Sequence[Capability]],
    plans: Mapping[str, Iterable[str]] | None = None,
    connectors: Mapping[str, object] | None = None,
    fed: Mapping[str, Iterable[str]] | None = None,
) -> list[Row]:
    """The rows of ``meta.capabilities`` for ``snapshot``, sorted (deterministic, T-04).

    ``connectors`` (source id → connector) answer the ``requires`` entries; by default the shipped ones.
    ``fed`` (connection id → streams with a complete pull, ``fed_streams``) answers the ``fed_by`` entries;
    a connection missing from it has no such pull yet."""
    filled = {cid: frozenset(streams) for cid, streams in (fed or {}).items()}
    detected = {cid: frozenset(labels) for cid, labels in (plans or {}).items()}
    if connectors is None and any(c.requires for caps in declared.values() for c in caps):
        from mia.connectors.registry import CONNECTORS  # the connectors load lazily

        shipped = [factory() for factory in CONNECTORS]
        connectors = {str(getattr(c, "id")): c for c in shipped}  # noqa: B009 - every connector has an id
    bound_kinds: dict[str, set[str]] = {}
    for b in snapshot.bindings:
        bound_kinds.setdefault(b.connection_id, set()).add(b.selector_type)
    connections = {c.connection_id: c for c in snapshot.connections}
    used: dict[str, set[str]] = {p.project_id: set() for p in snapshot.projects}
    for c in snapshot.connections:
        if c.owner_project_id in used:
            used[c.owner_project_id].add(c.connection_id)
    for b in snapshot.bindings:
        if b.project_id in used and b.connection_id in connections:
            used[b.project_id].add(b.connection_id)
    app_platforms: dict[str, set[str]] = {}
    for a in snapshot.apps:
        app_platforms.setdefault(a.project_id, set()).add(a.platform)

    rows: set[Row] = set()
    for project_id, connection_ids in used.items():
        for cid in connection_ids:
            connection = connections[cid]
            for cap in declared.get(connection.source, ()):
                if cap.plan is not None and cap.plan not in detected.get(cid, frozenset()):
                    continue
                platforms = [
                    p for p in cap.platforms if p in app_platforms.get(project_id, set(cap.platforms))
                ]
                status, reason = cap.status, cap.reason
                basis = BASIS_PLAN if cap.plan is not None else BASIS_CONNECTION
                unmet: str | None = None
                if cap.requires is not None:
                    basis = BASIS_CONFIGURATION
                    facts = ConnectionFacts(
                        cid, snapshot.fields_of(cid), frozenset(bound_kinds.get(cid, set()))
                    )
                    unmet = not_plannable((connectors or {}).get(connection.source), cap.requires, facts)
                    if unmet is not None:
                        status, reason = cap.unmet_status, unmet
                if cap.fed_by is not None and unmet is None:  # an unmet requires is never pulled
                    basis = BASIS_PULL_STATE
                    if cap.fed_by not in filled.get(cid, frozenset()):
                        status, reason = "unavailable", _not_pulled(connection.source, cap)
                for platform in platforms:
                    rows.add(
                        (
                            project_id,
                            connection.source,
                            cid,
                            connection.status,
                            platform,
                            cap.question_type,
                            status,
                            cap.effective_date,
                            cap.measurement,
                            reason,
                            cap.evidence,
                            basis,
                            cap.plan,
                        )
                    )
    return sorted(rows, key=lambda r: tuple("" if v is None else str(v) for v in r))


def _not_pulled(source: str, cap: Capability) -> str:
    table = cap.table or "its table"
    return (
        f"no complete pull of {source}/{cap.fed_by} yet, so {table} is empty: it fills on the stream's next "
        "successful run (see sync_status)"
    )


def fed_streams(conn: duckdb.DuckDBPyConnection, snapshot: ProjectSnapshot) -> dict[str, frozenset[str]]:
    """Connection id → the streams with at least one complete ``meta.pulls`` row of its own lake accounts.

    An account is the connection's when a binding of it names the account (or the account is a part of
    that one, ``account_family``); another connection's account, even of the same source, never counts
    (U-09). Without ``meta.pulls`` (a build that has none) nothing is fed."""
    present = conn.execute(
        "SELECT count(*) FROM information_schema.tables WHERE table_schema = 'meta' AND table_name = 'pulls'"
    ).fetchone()
    if not present or not present[0]:
        return {}
    owners: dict[tuple[str, str], set[str]] = {}
    for b in snapshot.bindings:
        owners.setdefault((b.source, b.selector_value), set()).add(b.connection_id)
    out: dict[str, set[str]] = {}
    for source, stream, account in conn.execute(
        "SELECT DISTINCT source, stream, account_id FROM meta.pulls WHERE complete ORDER BY ALL"
    ).fetchall():
        for family in account_family(str(account)):
            for cid in owners.get((str(source), family), ()):
                out.setdefault(cid, set()).add(str(stream))
    return {cid: frozenset(streams) for cid, streams in out.items()}


def detected_plans(conn: duckdb.DuckDBPyConnection, snapshot: ProjectSnapshot) -> dict[str, set[str]]:
    """Connection id → the plan labels its sources' ``plan_access`` streams detected (newest row wins)."""
    suffix = f"__{PLAN_ACCESS_STREAM}"
    views = [
        name
        for (name,) in conn.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema = 'raw' ORDER BY table_name"
        ).fetchall()
        if str(name).endswith(suffix)
    ]
    plans: dict[str, set[str]] = {}
    for view in views:
        source = str(view).removesuffix(suffix)
        rows = conn.execute(
            f"SELECT account_id, checked_stream, access FROM raw.{view} "  # noqa: S608 - a raw view name
            "QUALIFY row_number() OVER (PARTITION BY account_id, checked_stream "
            "ORDER BY checked_at DESC, pulled_at DESC, pull_id DESC) = 1"
        ).fetchall()
        for account, stream, access in rows:
            label = str(stream) if access == ACCESS_AVAILABLE else f"{stream}:denied"
            for b in snapshot.bindings:
                if b.source == source and b.selector_value == account:
                    plans.setdefault(b.connection_id, set()).add(label)
    return plans


def publish_capabilities(
    conn: duckdb.DuckDBPyConnection,
    snapshot: ProjectSnapshot | None = None,
    plans: Mapping[str, Iterable[str]] | None = None,
    declared: Mapping[str, Sequence[Capability]] | None = None,
) -> dict[str, Partitions]:
    """(Re)write ``meta.capabilities`` in one transaction; returns it as changed (``ALL``).

    Without ``plans`` the labels come from the lake's ``plan_access`` streams (``detected_plans``)."""
    snapshot = snapshot or ProjectSnapshot()
    if plans is None:
        plans = detected_plans(conn, snapshot)
    rows = capability_rows(
        snapshot,
        declared_capabilities() if declared is None else declared,
        plans,
        fed=fed_streams(conn, snapshot),
    )
    conn.execute("BEGIN TRANSACTION")
    try:
        conn.execute("CREATE SCHEMA IF NOT EXISTS meta")
        conn.execute(_DDL)
        if rows:
            marks = ", ".join("?" for _ in rows[0])
            conn.executemany(f"INSERT INTO {CAPABILITIES_TABLE} VALUES ({marks})", rows)  # noqa: S608 - fixed name
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")
    return {CAPABILITIES_TABLE: ALL}
