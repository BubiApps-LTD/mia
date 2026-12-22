# SPDX-License-Identifier: AGPL-3.0-only

"""Which records ``mia demo`` made, and whether this install has ever held real data (P21.04, ADR-0058).

Settings keys in ``state.sqlite`` (no migration):

- ``demo.connections`` (sorted list of connection IDs): the connections ``register_projects``
  (``mia.demo.generator``) created itself. Only that function writes it, and only for IDs it created in the
  same call: an existing connection with the same ID is never marked. P22.03, P22.05 and P22.06 reuse it.
- ``demo.projects`` (sorted list of project IDs): the projects ``register_projects`` created itself, the
  only projects the setup principal's demo reads reach (P21 review r1). Written like ``demo.connections``.
- ``demo.repositories`` (sorted list of ``owner/name``): the demo's own repository bindings (P22.05).
- ``setup.real_data_seen`` (timestamp): set, and never cleared, when a credential (read or write) is sealed
  for a connection outside ``demo.connections``, a repository outside ``demo.repositories`` is bound, or the
  first pull of a connection outside ``demo.connections`` is recorded. A key saved and then removed still
  counts. Records that ``mia demo`` writes itself never set it.

Built-in connections (P14.06: ``builtin-<connector>``, owned by no project, no credential: today the public
ECB rates) hold public reference data, never the owner's. A persistent start adds them before the agent picks
the demo, so ``demo_only`` and ``holds_non_demo_data`` leave them out and their pulls set no marker (P21
review r1). A credential sealed for one still sets it.

A demo connection takes no credential: ``refuse_demo_credential`` answers ``DEMO_CREDENTIAL_REFUSAL`` to the
panel's and MCP's credential entry (P22.06); its ad reads and writes run on the demo sandbox.

``demo_only`` is the one condition the setup principal's demo reads are admitted under (checked on every
call): setup mode ``demo``, the demo load ``done`` (or still ``running``, when a read answers as on any
install without a generation), no connection outside the demo set and the marker unset. Under it the reads
reach only ``demo.projects``, and ``portfolio`` only while ``only_demo_projects`` holds (P21.11).
"""

import json
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Final

from sqlalchemy import Connection, Engine, select
from sqlalchemy.dialects.sqlite import insert

from mia.state.db import immediate
from mia.state.schema import connections, projects, settings

DEMO_CONNECTIONS_KEY: Final = "demo.connections"
DEMO_REPOSITORIES_KEY: Final = "demo.repositories"
DEMO_PROJECTS_KEY: Final = "demo.projects"
REAL_DATA_KEY: Final = "setup.real_data_seen"
_MODE_KEY: Final = "setup.mode"  # mia.state.setup.MODE_KEY (not imported: records.py imports this module)
_DEMO_KEY: Final = "setup.demo"  # mia.state.setup.DEMO_KEY
_BUILTIN_PREFIX: Final = "builtin-"  # mia.state.builtin.BUILTIN_PREFIX (not imported: an import cycle)
DEMO_CREDENTIAL_REFUSAL: Final = "demo connection: runs on a sandbox platform"
"""The answer to a credential entered for a demo connection, panel and MCP alike (P22.06)."""
DEMO_READ_STATUSES: Final = ("running", "done")
"""Demo load states under which the demo reads are admitted; ``failed`` or no load refuses them."""


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _read(conn: Connection, key: str) -> object | None:
    value = conn.execute(select(settings.c.value).where(settings.c.key == key)).scalar_one_or_none()
    return None if value is None else json.loads(value)


def _ids(conn: Connection, key: str) -> frozenset[str]:
    value = _read(conn, key)
    if not isinstance(value, list):
        return frozenset()
    return frozenset(v for v in value if isinstance(v, str))


def demo_connections(engine: Engine) -> frozenset[str]:
    """The connection IDs ``mia demo`` created itself."""
    with engine.connect() as conn:
        return _ids(conn, DEMO_CONNECTIONS_KEY)


class DemoConnectionError(ValueError):
    """A credential (read or write) was entered for a connection ``mia demo`` created (P22.06)."""


def refuse_demo_credential(engine: Engine, connection_id: str) -> None:
    """Raise ``DemoConnectionError`` when ``connection_id`` is a demo connection: its reads and writes run on
    the demo sandbox (``mia.demo.sandbox``), so no credential is ever saved for it (P22.06)."""
    if connection_id in demo_connections(engine):
        raise DemoConnectionError(DEMO_CREDENTIAL_REFUSAL)


def demo_projects(engine: Engine) -> frozenset[str]:
    """The project IDs ``mia demo`` created itself: the only projects a demo read reaches."""
    with engine.connect() as conn:
        return _ids(conn, DEMO_PROJECTS_KEY)


def only_demo_projects(engine: Engine) -> bool:
    """Every project on this install is one ``mia demo`` created (P21.11): the setup principal may then read
    ``portfolio``. One project outside ``demo.projects`` (even one with only a note) makes this false."""
    with engine.connect() as conn:
        present = set(conn.execute(select(projects.c.project_id)).scalars())
        return present <= _ids(conn, DEMO_PROJECTS_KEY)


def demo_repositories(engine: Engine) -> frozenset[str]:
    """The repositories (lower-case ``owner/name``) ``mia demo`` bound itself (P22.05)."""
    with engine.connect() as conn:
        return frozenset(r.lower() for r in _ids(conn, DEMO_REPOSITORIES_KEY))


def _add(engine: Engine, key: str, values: Iterable[str]) -> None:
    new = set(values)
    if not new:
        return
    # reads, then writes: an immediate transaction waits for another writer (the demo load runs beside the
    # service) instead of failing on a stale WAL snapshot (P21 review r1)
    with immediate(engine).begin() as conn:
        merged = sorted(_ids(conn, key) | new)
        stmt = insert(settings).values(key=key, value=json.dumps(merged), updated_at=_now())
        conn.execute(
            stmt.on_conflict_do_update(
                index_elements=[settings.c.key],
                set_={"value": stmt.excluded.value, "updated_at": stmt.excluded.updated_at},
            )
        )


def mark_demo_connections(engine: Engine, connection_ids: Iterable[str]) -> None:
    """Record connections ``mia demo`` has just created (only ``register_projects`` calls this)."""
    _add(engine, DEMO_CONNECTIONS_KEY, connection_ids)


def mark_demo_projects(engine: Engine, project_ids: Iterable[str]) -> None:
    """Record projects ``mia demo`` has just created (only ``register_projects`` calls this)."""
    _add(engine, DEMO_PROJECTS_KEY, project_ids)


def mark_demo_repositories(engine: Engine, repos: Iterable[str]) -> None:
    """Record repositories ``mia demo`` has just bound (P22.05)."""
    _add(engine, DEMO_REPOSITORIES_KEY, repos)


def mark_real_data_in(conn: Connection) -> None:
    """Set the sticky ``setup.real_data_seen`` marker in the caller's transaction; a set marker is kept."""
    stmt = insert(settings).values(key=REAL_DATA_KEY, value=json.dumps(_now()), updated_at=_now())
    conn.execute(stmt.on_conflict_do_nothing(index_elements=[settings.c.key]))


def note_connection_data_in(conn: Connection, connection_id: str) -> None:
    """A credential or a pull for ``connection_id``: real data unless ``mia demo`` created it."""
    if connection_id not in _ids(conn, DEMO_CONNECTIONS_KEY):
        mark_real_data_in(conn)


def note_pull_in(conn: Connection, connection_id: str) -> None:
    """A pull for ``connection_id``: real data unless ``mia demo`` created it or it is a built-in one."""
    if connection_id not in _reference_connections(conn):
        note_connection_data_in(conn, connection_id)


def _reference_connections(conn: Connection) -> frozenset[str]:
    """The built-in connections: a ``builtin-`` id and no owner project (public reference data)."""
    c = connections.c
    rows = conn.execute(
        select(c.connection_id).where(
            c.connection_id.startswith(_BUILTIN_PREFIX, autoescape=True), c.owner_project_id.is_(None)
        )
    ).scalars()
    return frozenset(rows)


def _non_demo_connections(conn: Connection) -> set[str]:
    present = set(conn.execute(select(connections.c.connection_id)).scalars())
    return present - _ids(conn, DEMO_CONNECTIONS_KEY) - _reference_connections(conn)


def note_repository_in(conn: Connection, repo: str) -> None:
    """A repository binding: real data unless it is the demo's own repository."""
    demo = {r.lower() for r in _ids(conn, DEMO_REPOSITORIES_KEY)}
    if repo.lower() not in demo:
        mark_real_data_in(conn)


def real_data_seen(engine: Engine) -> bool:
    with engine.connect() as conn:
        return _read(conn, REAL_DATA_KEY) is not None


def holds_non_demo_data(engine: Engine) -> bool:
    """Real data could exist: the marker is set, or a connection outside the demo set exists."""
    with engine.connect() as conn:
        if _read(conn, REAL_DATA_KEY) is not None:
            return True
        return bool(_non_demo_connections(conn))


def demo_only(engine: Engine) -> bool:
    """The install holds only the synthetic demo: the condition of the setup principal's demo reads."""
    with engine.connect() as conn:
        if _read(conn, _MODE_KEY) != "demo":
            return False
        demo_state = _read(conn, _DEMO_KEY)
        # a load still running is admitted too: its reads answer as on any install without a generation
        if not isinstance(demo_state, dict) or demo_state.get("status") not in DEMO_READ_STATUSES:
            return False
        if _read(conn, REAL_DATA_KEY) is not None:
            return False
        return not _non_demo_connections(conn)
