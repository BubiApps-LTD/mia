# SPDX-License-Identifier: AGPL-3.0-only

"""migrations:test (T-05): acceptance test for P0.10.

Schema changes are versioned and forward-only, and they are tested with fixture data of the previous
version:

1. Static: no Alembic revision under ``backend/migrations/versions`` has a working ``downgrade`` (it may
   only be absent, ``pass`` or ``raise``); revision ids are unique.
2. Upgrading a database of the previous version (schema and data) reaches the same schema as a fresh
   upgrade, keeps every row and value, and a second upgrade is a no-op.

The checks run against a reference migration chain and must catch a downgrade, a migration that loses
data and a chain whose upgraded schema drifts from a fresh one. P1.03 creates
``mia.state.migrations.upgrade`` (``upgrade(conn)``) and the previous-version fixture
``tests/fixtures/state/previous.sql``; from then on the checks run against them.
"""

import ast
import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest

from tests.gates._real import real_impl

BACKEND = Path(__file__).resolve().parents[2]
Upgrade = Callable[[sqlite3.Connection], None]


# --- 1. static: forward-only Alembic revisions ------------------------------------------------------


def downgrade_violations(versions: Path) -> list[str]:
    found: list[str] = []
    revisions: dict[str, str] = {}
    for path in sorted(versions.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in tree.body:
            if isinstance(node, ast.FunctionDef) and node.name == "downgrade":
                body = [
                    n
                    for n in node.body
                    if not (isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant))
                ]
                if not all(isinstance(n, ast.Pass | ast.Raise) for n in body):
                    found.append(f"{path.name}: downgrade is implemented (migrations are forward-only)")
            if isinstance(node, ast.Assign | ast.AnnAssign):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                if any(isinstance(t, ast.Name) and t.id == "revision" for t in targets):
                    assert node.value is not None
                    rev = ast.literal_eval(node.value)
                    if rev in revisions:
                        found.append(f"{path.name}: revision {rev} also in {revisions[rev]}")
                    revisions[rev] = path.name
    return found


def test_alembic_revisions_are_forward_only() -> None:
    assert downgrade_violations(BACKEND / "migrations" / "versions") == []


@pytest.mark.parametrize(
    ("source", "caught"),
    [
        (
            'revision = "a1"\ndef upgrade():\n    pass\ndef downgrade():\n    op.drop_table("x")\n',
            "implemented",
        ),
        ('revision = "a1"\ndef downgrade():\n    """No way back."""\n    raise NotImplementedError\n', None),
    ],
)
def test_downgrade_check_fails_on_a_planted_downgrade(
    tmp_path: Path, source: str, caught: str | None
) -> None:
    (tmp_path / "0001_x.py").write_text(source, encoding="utf-8")
    (tmp_path / "0002_y.py").write_text('revision = "b2"\n', encoding="utf-8")
    found = downgrade_violations(tmp_path)
    if caught is None:
        assert found == []  # a downgrade that only raises is allowed
    else:
        assert [f for f in found if caught in f] == found != []


def test_downgrade_check_fails_on_a_duplicate_revision(tmp_path: Path) -> None:
    for name in ("0001_x.py", "0002_y.py"):
        (tmp_path / name).write_text('revision = "a1"\n', encoding="utf-8")
    assert downgrade_violations(tmp_path) == ["0002_y.py: revision a1 also in 0001_x.py"]


# --- 2. upgrade from the previous version's fixture data --------------------------------------------


def schema(conn: sqlite3.Connection) -> list[tuple[str, str]]:
    return sorted(
        conn.execute("SELECT name, sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'").fetchall()
    )


def snapshot(conn: sqlite3.Connection, columns: dict[str, list[str]]) -> dict[str, list[tuple[object, ...]]]:
    """Sorted rows of the given columns of each table."""
    out = {}
    for table, cols in columns.items():
        names = ", ".join(f'"{c}"' for c in cols)
        out[table] = sorted(conn.execute(f'SELECT {names} FROM "{table}"').fetchall())  # noqa: S608 - fixture names
    return out


def columns_of(conn: sqlite3.Connection) -> dict[str, list[str]]:
    tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
    return {t: [r[1] for r in conn.execute(f'PRAGMA table_info("{t}")')] for t in tables}


def violations(upgrade: Upgrade, previous_fixture: str) -> list[str]:
    """Upgrade a database built from ``previous_fixture`` (schema + data of the previous release)."""
    found: list[str] = []
    fresh = sqlite3.connect(":memory:")
    upgrade(fresh)
    old = sqlite3.connect(":memory:")
    old.executescript(previous_fixture)
    # The migration tool's own revision row is expected to change; every other row must survive.
    columns = {t: c for t, c in columns_of(old).items() if t != "alembic_version"}
    before = snapshot(old, columns)
    if not any(before.values()):
        found.append("fixture has no data")
    upgrade(old)
    if schema(old) != schema(fresh):
        found.append("upgraded schema differs from a fresh one")
    try:
        after = snapshot(old, columns)
        if any(not set(rows) <= set(after[t]) for t, rows in before.items()):
            found.append("fixture data not preserved")
    except sqlite3.OperationalError:
        found.append("fixture data not preserved")
    state = (schema(old), snapshot(old, columns_of(old)))
    upgrade(old)
    if (schema(old), snapshot(old, columns_of(old))) != state:
        found.append("second upgrade is not a no-op")
    return found


def chain(*steps: str) -> Upgrade:
    """A forward-only chain on ``PRAGMA user_version``."""

    def upgrade(conn: sqlite3.Connection) -> None:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        for number, sql in enumerate(steps, start=1):
            if number > version:
                conn.executescript(sql)
                conn.execute(f"PRAGMA user_version = {number}")

    return upgrade


V1 = "CREATE TABLE mcp_tokens (id TEXT PRIMARY KEY, token_hash TEXT NOT NULL);"
V2 = "ALTER TABLE mcp_tokens ADD COLUMN scope TEXT NOT NULL DEFAULT 'read';"
V3_KEEP = (
    "CREATE TABLE mcp_tokens_new (id TEXT PRIMARY KEY, token_hash TEXT NOT NULL, scope TEXT NOT NULL "
    "DEFAULT 'read', projects TEXT);"
    "INSERT INTO mcp_tokens_new (id, token_hash, scope) SELECT id, token_hash, scope FROM mcp_tokens;"
    "DROP TABLE mcp_tokens; ALTER TABLE mcp_tokens_new RENAME TO mcp_tokens;"
)
V3_LOSE = (
    "DROP TABLE mcp_tokens; CREATE TABLE mcp_tokens (id TEXT PRIMARY KEY, token_hash TEXT NOT NULL, "
    "scope TEXT NOT NULL DEFAULT 'read', projects TEXT);"
)
V3_DRIFT = "ALTER TABLE mcp_tokens ADD COLUMN projects TEXT;"  # fine on the fixture path ...
V2_DRIFT = "ALTER TABLE mcp_tokens ADD COLUMN scope TEXT;"  # ... but the fresh path differs

SEED = "PRAGMA user_version = 2; INSERT INTO mcp_tokens VALUES ('t1', 'h1', 'read'), ('t2', 'h2', 'propose');"
PREVIOUS = V1 + V2 + SEED  # the previous release: schema version 2 with data


def test_reference_chain_upgrades_the_previous_fixture() -> None:
    assert violations(chain(V1, V2, V3_KEEP), PREVIOUS) == []


def test_real_migrations_upgrade_the_previous_fixture() -> None:
    upgrade = real_impl("mia.state.migrations", "upgrade", "migrations:test")
    if upgrade is None:
        return  # P1.03 builds state.sqlite migrations; from then on they run against the fixture
    fixture = BACKEND / "tests" / "fixtures" / "state" / "previous.sql"
    assert fixture.is_file(), "migrations:test needs the previous version's fixture data"
    assert violations(upgrade, fixture.read_text(encoding="utf-8")) == []


@pytest.mark.parametrize(
    ("probe", "caught"),
    [
        (chain(V1, V2, V3_LOSE), "fixture data not preserved"),
        (chain(V1, V2_DRIFT, V3_DRIFT), "upgraded schema differs from a fresh one"),
    ],
)
def test_checks_fail_on_a_broken_chain(probe: Upgrade, caught: str) -> None:
    assert caught in violations(probe, PREVIOUS)


# --- 3. revision 0043 (P24.12): reject reason codes on older rows read NULL ---------------------------------


def _insert_minimal(conn: sqlite3.Connection, table: str, values: dict[str, object]) -> None:
    """One row with ``values`` and a placeholder in every other NOT NULL column without a default."""
    row = dict(values)
    for _, name, _, notnull, default, pk in conn.execute(f'PRAGMA table_info("{table}")'):
        if notnull and default is None and not pk and name not in row:
            row[name] = "x"
    names = ", ".join(f'"{n}"' for n in row)
    marks = ", ".join("?" for _ in row)
    conn.execute(f'INSERT INTO "{table}" ({names}) VALUES ({marks})', tuple(row.values()))  # noqa: S608


def test_older_rejections_upgrade_with_null_reason_codes(tmp_path: Path) -> None:
    from alembic import command

    from mia.state.db import create_state_engine
    from mia.state.migrations import _config, upgrade_engine

    path = tmp_path / "state.sqlite"
    old = create_state_engine(path)
    with old.connect() as alembic_conn:
        command.upgrade(_config(alembic_conn), "0042")
    old.dispose()
    with sqlite3.connect(path) as conn:
        conn.execute("PRAGMA foreign_keys = OFF")
        _insert_minimal(
            conn,
            "action_events",
            {
                "action_id": "act_old",
                "at": "2026-12-01T09:00:00Z",
                "from_status": "pending_approval",
                "to_status": "rejected",
                "actor": "panel:s1",
                "detail": "not now",
            },
        )
        _insert_minimal(
            conn,
            "memory_proposals",
            {
                "proposal_id": "mp_old",
                "project_id": "p1",
                "action": "create",
                "author_kind": "owner",
                "proposal_status": "rejected",
                "decision_note": "wrong note",
            },
        )
    engine = create_state_engine(path)
    upgrade_engine(engine)
    engine.dispose()
    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT detail, reason_code FROM action_events").fetchall() == [("not now", None)]
        assert conn.execute("SELECT decision_note, decision_code FROM memory_proposals").fetchall() == [
            ("wrong note", None)
        ]


# --- 4. revision 0044 (P24.03, X-23): calls audited before it read "project unknown" ------------------------


def test_older_calls_upgrade_with_a_null_project(tmp_path: Path) -> None:
    from alembic import command

    from mia.state.db import create_state_engine
    from mia.state.migrations import _config, upgrade_engine

    path = tmp_path / "state.sqlite"
    old = create_state_engine(path)
    with old.connect() as alembic_conn:
        command.upgrade(_config(alembic_conn), "0043")
    old.dispose()
    with sqlite3.connect(path) as conn:
        assert "project_id" not in {row[1] for row in conn.execute('PRAGMA table_info("mcp_calls")')}
        _insert_minimal(
            conn,
            "mcp_calls",
            {"called_at": "2026-12-01T09:00:00Z", "tool": "sql_query", "arguments": '{"project": "p1"}'},
        )
    engine = create_state_engine(path)
    upgrade_engine(engine)
    upgrade_engine(engine)  # a second upgrade is a no-op
    engine.dispose()
    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT tool, arguments, project_id FROM mcp_calls").fetchall() == [
            ("sql_query", '{"project": "p1"}', None)
        ]


# --- 5. revision 0045 (P24.28): events written before MIA kept the read-back read NULL ----------------------


def test_older_events_upgrade_with_a_null_read_back(tmp_path: Path) -> None:
    from alembic import command

    from mia.state.db import create_state_engine
    from mia.state.migrations import _config, upgrade_engine

    path = tmp_path / "state.sqlite"
    old = create_state_engine(path)
    with old.connect() as alembic_conn:
        command.upgrade(_config(alembic_conn), "0044")
    old.dispose()
    with sqlite3.connect(path) as conn:
        assert "read_back" not in {row[1] for row in conn.execute('PRAGMA table_info("action_events")')}
        conn.execute("PRAGMA foreign_keys = OFF")
        _insert_minimal(
            conn,
            "action_events",
            {
                "action_id": "act_old",
                "at": "2026-12-01T09:00:00Z",
                "from_status": "dispatching",
                "to_status": "applied",
                "actor": "system",
                "detail": "read-back at 2026-12-01T09:00:00Z matches every changed field",
            },
        )
    engine = create_state_engine(path)
    upgrade_engine(engine)
    upgrade_engine(engine)  # a second upgrade is a no-op
    engine.dispose()
    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT to_status, detail, read_back FROM action_events").fetchall() == [
            ("applied", "read-back at 2026-12-01T09:00:00Z matches every changed field", None)
        ]


# --- 6. revision 0046 (P24.18): jobs finished before MIA kept a pull's rows read NULL -----------------------


def test_older_jobs_upgrade_with_a_null_row_count(tmp_path: Path) -> None:
    from alembic import command

    from mia.state.db import create_state_engine
    from mia.state.migrations import _config, upgrade_engine

    path = tmp_path / "state.sqlite"
    old = create_state_engine(path)
    with old.connect() as alembic_conn:
        command.upgrade(_config(alembic_conn), "0045")
    old.dispose()
    with sqlite3.connect(path) as conn:
        assert "row_count" not in {row[1] for row in conn.execute('PRAGMA table_info("jobs")')}
        _insert_minimal(
            conn,
            "jobs",
            {
                "kind": "pull",
                "source_id": "conn-old",
                "stream": "insights_daily",
                "status": "done",
                "dedupe_key": "pull:conn-old:insights_daily",
                "started_at": "2026-12-01T09:00:00Z",
                "finished_at": "2026-12-01T09:00:30Z",
            },
        )
    engine = create_state_engine(path)
    upgrade_engine(engine)
    upgrade_engine(engine)  # a second upgrade is a no-op
    engine.dispose()
    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT source_id, status, row_count FROM jobs").fetchall() == [
            ("conn-old", "done", None)
        ]
