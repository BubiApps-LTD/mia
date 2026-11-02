# SPDX-License-Identifier: AGPL-3.0-only

"""scn_backup_restore_upgrade (J-10, P10.06): backup, restore on a new machine and upgrade.

In the order an owner lives it:

1. a demo data folder runs on version A; ``mia backup --out FILE`` writes a full archive;
2. the original volume is destroyed; ``mia restore`` on a new machine (another path) brings it back;
3. a new image (version B, with one more state migration) starts on it: the startup takes a pre-upgrade
   backup, migrates ``state.sqlite``, records the upgrade, and the service answers from the same data;
4. the startup after a model change rebuilds the warehouse in the background while the old generation keeps
   serving.

Zero raw data loss: every live lake file of the original volume is present with the same SHA-256 at the end.
A failing migration puts ``state.sqlite`` back from the pre-upgrade backup and names the image to return
to; the previous image then starts on the folder. Crashes between ingestion steps (a pull's Parquet file
committed but its manifest record not, a pull recorded but no generation published) lose nothing a backup
and a restore promise, and the interrupted pull is simply written again (T-02).
"""

import hashlib
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import textwrap
import time
from datetime import UTC, date, datetime
from pathlib import Path

import duckdb
import pyarrow as pa
import pytest
from fastapi.testclient import TestClient

import mia.upgrade
from mia.app import create_app
from mia.backup import local_backups
from mia.cli import main
from mia.demo.generator import write_demo
from mia.lake.manifest import LakeIndex
from mia.lake.writer import LakeWriter, PullMeta
from mia.mcp.tokens import TokenStore
from mia.state import open_state, state_path
from mia.state.generations import GenerationStore
from mia.state.migrations import script_location
from mia.state.projects import ProjectStore
from mia.state.settings import LAST_UPGRADE_KEY, MODELS_DIGEST_KEY, VERSION_KEY, get_setting, set_setting
from mia.upgrade import LAKE_FORMAT_FILE, UpgradeError, lake_format, models_changed, prepare_startup
from mia.warehouse.graph import models_digest

OLD, NEW = "1.4.2", "1.5.0"
EXTRA_REVISION = "9001"


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _lake_files(folder: Path) -> dict[str, str]:
    """Every live lake file with its SHA-256 as found on disk (raises if one is missing)."""
    lake = folder / "lake"
    return {f.path: _sha(lake / f.path) for f in LakeIndex.read(lake).live_files()}


def _setting(folder: Path, key: str) -> object:
    engine = open_state(state_path(folder))
    try:
        return get_setting(engine, key)
    finally:
        engine.dispose()


def _revision(folder: Path) -> str | None:
    conn = sqlite3.connect(f"file:{folder / 'state.sqlite'}?mode=ro", uri=True)
    try:
        row = conn.execute("SELECT version_num FROM alembic_version").fetchone()
    finally:
        conn.close()
    return None if row is None else str(row[0])


def _current(folder: Path) -> int:
    engine = open_state(state_path(folder))
    try:
        current = GenerationStore(engine).current()
    finally:
        engine.dispose()
    assert current is not None
    return current.n


def _new_image(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, *, failing: bool = False) -> None:
    """Version B: one more state revision on top of this version's head (failing: it raises midway)."""
    from mia.state.migrations import head_revision

    head = head_revision()
    scripts = tmp_path / "image-b-migrations"
    shutil.copytree(script_location(), scripts, ignore=shutil.ignore_patterns("__pycache__"))
    body = (
        'op.execute("CREATE TABLE upgrade_probe (id INTEGER)")\n'
        '    raise RuntimeError("probe migration broke")'
        if failing
        else 'op.create_table("upgrade_probe", sa.Column("id", sa.Integer(), primary_key=True))'
    )
    source = (
        '"""Image B\'s new revision (test only)."""\n\n'
        "import sqlalchemy as sa\nfrom alembic import op\n\n"
        f'revision = "{EXTRA_REVISION}"\ndown_revision = "{head}"\n'
        "branch_labels = None\ndepends_on = None\n\n\n"
        f"def upgrade() -> None:\n    {body}\n\n\n"
        "def downgrade() -> None:\n    raise NotImplementedError\n"
    )
    (scripts / "versions" / f"{EXTRA_REVISION}_probe.py").write_text(source, encoding="utf-8")
    monkeypatch.setattr("mia.state.migrations.script_location", lambda: scripts)
    monkeypatch.setattr(mia.upgrade, "__version__", NEW)


def _version_a(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A demo data folder that version A initialised and served."""
    monkeypatch.setattr(mia.upgrade, "__version__", OLD)
    engine = open_state(state_path(folder))
    try:
        write_demo(folder, ProjectStore(engine), start=date(2025, 10, 1), months=1)
        TokenStore(engine).create("desktop")
    finally:
        engine.dispose()
    assert main(["rebuild-warehouse", "--data-dir", str(folder)]) == 0
    report = prepare_startup(folder)
    assert not report.upgraded  # a folder already at the head revision, first version record
    assert _setting(folder, VERSION_KEY) == OLD


@pytest.fixture(scope="module")
def version_a(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("machine-a") / "data"
    with pytest.MonkeyPatch.context() as mp:
        _version_a(folder, mp)
    return folder


@pytest.fixture
def machine_a(version_a: Path, tmp_path: Path) -> Path:
    target = tmp_path / "machine-a" / "data"
    shutil.copytree(version_a, target)
    assert main(["rebuild-warehouse", "--data-dir", str(target)]) == 0  # raw views name the lake by path
    return target


# --- J-10 ------------------------------------------------------------------------------------------------


def test_backup_destroy_restore_on_a_new_machine_then_upgrade(
    machine_a: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, master_key_file: Path
) -> None:
    lake_before = _lake_files(machine_a)
    archive = tmp_path / "offsite" / "mia-full.tar"
    archive.parent.mkdir()
    assert main(["backup", "--data-dir", str(machine_a), "--out", str(archive)]) == 0

    shutil.rmtree(machine_a)  # the original volume is gone
    machine_b = tmp_path / "machine-b" / "data"
    assert main(["restore", str(archive), "--data-dir", str(machine_b)]) == 0
    assert _lake_files(machine_b) == lake_before
    assert lake_format(machine_b / "lake") == 1  # the lake format travels with the lake records
    head_a = _revision(machine_b)

    _new_image(monkeypatch, tmp_path)
    app = create_app(master_key_path=master_key_file, data_dir=machine_b)
    with TestClient(app) as client:
        assert client.get("/healthz").json() == {"status": "ok"}
        report = app.state.upgrade
    assert report.upgraded
    assert (report.from_version, report.to_version) == (OLD, NEW)
    assert (report.from_revision, report.to_revision) == (head_a, EXTRA_REVISION)
    assert _revision(machine_b) == EXTRA_REVISION

    # The pre-upgrade backup holds the state as version A left it: restoring it is the way back.
    assert report.backup is not None
    assert report.backup in local_backups(machine_b)
    with tarfile.open(report.backup) as tar:
        tar.extract("state.sqlite", tmp_path / "pre", filter="data")
    assert _revision(tmp_path / "pre") == head_a

    assert _setting(machine_b, VERSION_KEY) == NEW
    last = _setting(machine_b, LAST_UPGRADE_KEY)
    assert isinstance(last, dict)
    assert (last["from"], last["to"], last["backup"]) == (OLD, NEW, report.backup.name)

    # Zero raw data loss, the same token, and the generation still answers.
    assert _lake_files(machine_b) == lake_before
    engine = open_state(state_path(machine_b))
    try:
        assert [t.name for t in TokenStore(engine).list()] == ["desktop"]
    finally:
        engine.dispose()
    assert (machine_b / "published" / f"gen-{_current(machine_b)}.duckdb").is_file()

    # A second start of the same image is not an upgrade again.
    again = prepare_startup(machine_b)
    assert not again.upgraded
    assert again.backup is None


def test_a_failed_migration_puts_the_state_back_and_names_the_previous_image(
    machine_a: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, master_key_file: Path
) -> None:
    lake_before = _lake_files(machine_a)
    head_a = _revision(machine_a)
    _new_image(monkeypatch, tmp_path, failing=True)

    with pytest.raises(UpgradeError) as caught:
        prepare_startup(machine_a)
    message = str(caught.value)
    assert f"ghcr.io/bubiapps-ltd/mia:{OLD}" in message
    assert "probe migration broke" in message
    backups = local_backups(machine_a)
    assert len(backups) == 1
    assert str(backups[0]) in message

    # state.sqlite is the pre-upgrade copy: version A's revision and record, nothing of the failed run.
    assert _revision(machine_a) == head_a
    conn = sqlite3.connect(f"file:{machine_a / 'state.sqlite'}?mode=ro", uri=True)
    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    finally:
        conn.close()
    assert "upgrade_probe" not in tables
    assert _lake_files(machine_a) == lake_before

    # The service with the broken image does not start ...
    app = create_app(master_key_path=master_key_file, data_dir=machine_a)
    with pytest.raises(UpgradeError), TestClient(app):
        pass
    # ... and the previous image starts on the same folder.
    monkeypatch.undo()
    monkeypatch.setattr(mia.upgrade, "__version__", OLD)
    report = prepare_startup(machine_a)
    assert not report.upgraded
    assert _revision(machine_a) == head_a
    assert _setting(machine_a, VERSION_KEY) == OLD


def test_a_lake_from_a_newer_format_is_refused_before_anything_changes(machine_a: Path) -> None:
    fmt = machine_a / "lake" / LAKE_FORMAT_FILE
    fmt.chmod(0o600)
    fmt.write_text('{"lake_format_version": 99}\n', encoding="utf-8")
    state = _sha(machine_a / "state.sqlite")
    with pytest.raises(UpgradeError, match="lake_format_version 99"):
        prepare_startup(machine_a)
    assert _sha(machine_a / "state.sqlite") == state
    assert local_backups(machine_a) == []


def test_an_older_lake_format_is_converted_after_the_pre_upgrade_backup(
    machine_a: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[tuple[int, int]] = []

    def convert(lake: Path) -> None:
        seen.append((lake_format(lake) or 1, len(local_backups(lake.parent))))

    monkeypatch.setattr(mia.upgrade, "__version__", OLD)
    monkeypatch.setattr(mia.upgrade, "LAKE_FORMAT_VERSION", 2)
    monkeypatch.setitem(mia.upgrade.CONVERTERS, 1, convert)
    report = prepare_startup(machine_a)
    assert seen == [(1, 1)]  # format 1 lake, converted after the backup was written
    assert report.converted == (1,)
    assert report.upgraded
    assert lake_format(machine_a / "lake") == 2


def test_changed_models_are_rebuilt_in_the_background_while_the_old_generation_serves(
    machine_a: Path, master_key_file: Path
) -> None:
    engine = open_state(state_path(machine_a))
    try:
        set_setting(engine, MODELS_DIGEST_KEY, "models-of-version-a")
    finally:
        engine.dispose()
    before = _current(machine_a)
    app = create_app(master_key_path=master_key_file, data_dir=machine_a, scheduler=True)
    with TestClient(app):
        assert (machine_a / "published" / f"gen-{before}.duckdb").is_file()  # serving until the switch
        deadline = time.monotonic() + 120
        while _current(machine_a) == before and time.monotonic() < deadline:
            time.sleep(0.2)
    assert _current(machine_a) > before
    assert _setting(machine_a, MODELS_DIGEST_KEY) == models_digest()
    # Up to date now: the next start does not rebuild.
    engine = open_state(state_path(machine_a))
    try:
        assert not models_changed(engine)
    finally:
        engine.dispose()


# --- crashes between ingestion steps ----------------------------------------------------------------------

CRASH_PULL = textwrap.dedent(
    """\
    import os, sys
    from datetime import UTC, date, datetime
    from pathlib import Path
    import pyarrow as pa
    from mia.lake import writer as w

    def crash(*args, **kwargs):
        os._exit(17)  # killed after the Parquet file was committed, before its manifest record

    w.LakeWriter._commit_manifest = crash
    schema = pa.schema([pa.field("source_date", pa.date32()), pa.field("value", pa.int64())])
    batch = pa.record_batch([pa.array([date(2025, 10, 3)]), pa.array([7])], schema=schema)
    w.LakeWriter(Path(sys.argv[1])).write_pull(
        w.PullMeta("ecb_fx", "crash_probe", "acct-1"), schema, [batch]
    )
    """
)


PROBE_FIELDS: "list[pa.Field[pa.DataType]]" = [
    pa.field("source_date", pa.date32()),
    pa.field("value", pa.int64()),
]


def _probe_pull(lake: Path) -> None:
    schema = pa.schema(PROBE_FIELDS)
    batch = pa.record_batch([pa.array([date(2025, 10, 3)]), pa.array([7])], schema=schema)
    LakeWriter(lake, clock=lambda: datetime(2025, 10, 4, tzinfo=UTC)).write_pull(
        PullMeta("ecb_fx", "crash_probe", "acct-1"), schema, [batch]
    )


def test_a_crash_between_the_parquet_commit_and_the_manifest_loses_nothing_and_reruns(
    machine_a: Path, tmp_path: Path
) -> None:
    lake = machine_a / "lake"
    lake_before = _lake_files(machine_a)
    crashed = subprocess.run(  # noqa: S603 - our own interpreter and script
        [sys.executable, "-c", CRASH_PULL, str(lake)], capture_output=True, check=False
    )
    assert crashed.returncode == 17, crashed.stderr.decode()
    orphans = [p for p in lake.rglob("*.parquet") if "crash_probe" in p.as_posix()]
    assert orphans, "the crash left the committed Parquet file without a record"
    assert _lake_files(machine_a) == lake_before  # an unlisted file is not part of the lake

    # A backup and a restore taken now carry the lake as it was; the orphan never travels.
    archive = tmp_path / "after-crash.tar"
    assert main(["backup", "--data-dir", str(machine_a), "--out", str(archive)]) == 0
    restored = tmp_path / "restored" / "data"
    assert main(["restore", str(archive), "--data-dir", str(restored)]) == 0
    assert _lake_files(restored) == lake_before
    assert not [p for p in (restored / "lake").rglob("*.parquet") if "crash_probe" in p.as_posix()]

    # The next start sweeps the leftover and the pull is written again (T-02).
    assert LakeWriter(lake).sweep() == sorted(orphans)
    _probe_pull(lake)
    after = _lake_files(machine_a)
    assert set(after) - set(lake_before)
    assert {k: after[k] for k in lake_before} == lake_before


def test_a_crash_after_the_pull_record_before_the_publish_restores_the_pull(
    machine_a: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    generation = _current(machine_a)
    _probe_pull(machine_a / "lake")  # recorded in the lake; the warehouse run never happened
    lake_with_pull = _lake_files(machine_a)
    archive = tmp_path / "between.tar"
    assert main(["backup", "--data-dir", str(machine_a), "--out", str(archive)]) == 0
    shutil.rmtree(machine_a)

    restored = tmp_path / "restored" / "data"
    assert main(["restore", str(archive), "--data-dir", str(restored)]) == 0
    assert _lake_files(restored) == lake_with_pull  # the pull is there, nothing was lost
    assert _current(restored) >= generation
    # The next warehouse run picks the pull up from the lake.
    monkeypatch.setattr(mia.upgrade, "__version__", OLD)
    prepare_startup(restored)
    assert main(["rebuild-warehouse", "--data-dir", str(restored)]) == 0
    path = restored / "published" / f"gen-{_current(restored)}.duckdb"
    with duckdb.connect(str(path), read_only=True) as conn:
        rows = conn.execute("SELECT view_name FROM duckdb_views() WHERE schema_name = 'raw'").fetchall()
        views = {r[0] for r in rows}
        assert "ecb_fx__crash_probe" in views
        value = conn.execute('SELECT value FROM raw."ecb_fx__crash_probe"').fetchall()
    assert value == [(7,)]
