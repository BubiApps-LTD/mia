# SPDX-License-Identifier: AGPL-3.0-only

"""Backup and restore (P10.05): generation-boundary snapshot, local/full/incremental kinds, integrity check.

A demo data folder (one month) with a published generation and an MCP token is backed up, destroyed and
restored; the restored folder answers from the same generation with the same lake and the same token. A
tampered archive is refused before anything changes; a damaged generation or one restored at another path
is rebuilt from the lake. The writer barrier holds commits while a snapshot runs.
"""

import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import threading
import time
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import duckdb
import pytest

from mia.backup import (
    BackupError,
    BackupResult,
    create_backup,
    daily_backup,
    local_backups,
    restore_backup,
)
from mia.cli import main
from mia.datadir import ServiceRunningError, service_lock, service_stopped
from mia.demo.generator import write_demo
from mia.lake.barrier import BarrierTimeoutError, exclusive, publishing
from mia.lake.manifest import LakeIndex
from mia.lake.writer import sha256_file
from mia.mcp.tokens import TokenStore
from mia.state import open_state, state_path
from mia.state.generations import GenerationStore
from mia.state.projects import ProjectStore
from mia.state.settings import VERSION_KEY, set_backup_keep, set_setting
from mia.upgrade import prepare_startup

HOLD_WAREHOUSE = (
    "import sys, time, duckdb\n"
    "conn = duckdb.connect(sys.argv[1])\n"
    "print('holding', flush=True)\n"
    "time.sleep(60)\n"
)


def _build(folder: Path) -> None:
    engine = open_state(state_path(folder))
    try:
        write_demo(folder, ProjectStore(engine), start=date(2025, 10, 1), months=1)
        TokenStore(engine).create("desktop")
    finally:
        engine.dispose()
    assert main(["rebuild-warehouse", "--data-dir", str(folder)]) == 0


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("built") / "data"
    _build(folder)
    return folder


@pytest.fixture
def folder(built: Path, tmp_path: Path) -> Path:
    """A copy of the demo folder at a fixed path inside this test's tmp folder."""
    target = tmp_path / "data"
    shutil.copytree(built, target)
    # The generation's raw views name the lake by absolute path: rebuild at this path so they match.
    assert main(["rebuild-warehouse", "--data-dir", str(target)]) == 0
    return target


def _current(folder: Path) -> int:
    engine = open_state(state_path(folder))
    try:
        current = GenerationStore(engine).current()
    finally:
        engine.dispose()
    assert current is not None
    return current.n


def _rows(folder: Path) -> list[tuple[str, int]]:
    """Row counts of every table of the current generation (what the MCP server answers from)."""
    path = folder / "published" / f"gen-{_current(folder)}.duckdb"
    with duckdb.connect(str(path), read_only=True) as conn:
        tables = conn.execute(
            "SELECT schema_name, table_name FROM duckdb_tables() WHERE schema_name NOT IN ('meta')"
        ).fetchall()
        counts = [
            (f"{s}.{t}", int(conn.execute(f'SELECT count(*) FROM "{s}"."{t}"').fetchone()[0]))  # type: ignore[index] # noqa: S608
            for s, t in tables
        ]
        views = conn.execute("SELECT view_name FROM duckdb_views() WHERE schema_name = 'raw'").fetchall()
        counts += [
            (f"raw.{v}", int(conn.execute(f'SELECT count(*) FROM raw."{v}"').fetchone()[0]))  # type: ignore[index] # noqa: S608
            for (v,) in views
        ]
    return sorted(counts)


def _tokens(folder: Path) -> list[str]:
    engine = open_state(state_path(folder))
    try:
        return [t.name for t in TokenStore(engine).list()]
    finally:
        engine.dispose()


def _members(archive: Path) -> list[str]:
    with tarfile.open(archive) as tar:
        return tar.getnames()


# --- full backup: the volume is destroyed ---------------------------------------------------------------


def test_full_backup_restores_a_destroyed_volume(folder: Path, tmp_path: Path) -> None:
    before_rows, before_gen = _rows(folder), _current(folder)
    before_live = sorted(f.path for f in LakeIndex.read(folder / "lake").live_files())
    archive = tmp_path / "offsite" / "mia.tar"
    assert main(["backup", "--data-dir", str(folder), "--out", str(archive)]) == 0
    with tarfile.open(archive) as tar:
        manifest = json.loads(tar.extractfile("backup.json").read())  # type: ignore[union-attr]
    assert manifest["kind"] == "full"
    assert manifest["generation"] == before_gen
    assert "state.sqlite" in manifest["files"]
    assert f"published/gen-{before_gen}.duckdb" in manifest["files"]
    assert set(manifest["lake_files"]) == set(before_live)
    assert manifest["master_key_ids"] == []
    assert "mia_master_key" not in str(_members(archive))

    shutil.rmtree(folder)  # the original volume is gone
    assert main(["restore", str(archive), "--data-dir", str(folder)]) == 0

    assert _current(folder) == before_gen
    assert _rows(folder) == before_rows
    assert sorted(f.path for f in LakeIndex.read(folder / "lake").live_files()) == before_live
    assert _tokens(folder) == ["desktop"]
    assert (folder / "mia.duckdb").is_file()
    assert not list((folder / "backups").glob(".restore-*")), "the staging folder is removed"


def test_restore_at_another_path_rebuilds_from_the_lake(folder: Path, tmp_path: Path) -> None:
    before_rows = _rows(folder)
    archive = create_backup(folder, tmp_path / "full.tar").path
    elsewhere = tmp_path / "elsewhere"
    result = restore_backup(elsewhere, archive)
    assert result.rebuilt, "the generation's views name the old lake path: it is rebuilt"
    assert _rows(elsewhere) == before_rows


def test_damaged_generation_is_rebuilt(folder: Path, tmp_path: Path) -> None:
    before_rows = _rows(folder)
    archive = create_backup(folder, tmp_path / "full.tar").path
    damaged = tmp_path / "damaged.tar"
    with tarfile.open(archive) as src, tarfile.open(damaged, "w") as dst:
        for member in src.getmembers():
            data = src.extractfile(member).read()  # type: ignore[union-attr]
            if member.name.startswith("published/"):
                data = b"not a duckdb file" + data[17:]
            dst.addfile(member, io.BytesIO(data))
    shutil.rmtree(folder)
    result = restore_backup(folder, damaged)
    assert result.rebuilt
    assert any("rebuilt" in n for n in result.notes)
    assert _rows(folder) == before_rows


# --- integrity check ------------------------------------------------------------------------------------


def test_tampered_state_is_refused_and_nothing_changes(folder: Path, tmp_path: Path) -> None:
    archive = create_backup(folder, tmp_path / "full.tar").path
    tampered = tmp_path / "tampered.tar"
    with tarfile.open(archive) as src, tarfile.open(tampered, "w") as dst:
        for member in src.getmembers():
            data = src.extractfile(member).read()  # type: ignore[union-attr]
            if member.name == "state.sqlite":
                data = data[:-1] + bytes([data[-1] ^ 0xFF])
            dst.addfile(member, io.BytesIO(data))
    state_before = (folder / "state.sqlite").read_bytes()
    with pytest.raises(BackupError, match="integrity check"):
        restore_backup(folder, tampered)
    assert (folder / "state.sqlite").read_bytes() == state_before
    assert main(["restore", str(tampered), "--data-dir", str(folder)]) == 1


def test_not_a_backup_is_refused(folder: Path, tmp_path: Path) -> None:
    bogus = tmp_path / "bogus.tar"
    with tarfile.open(bogus, "w") as tar:
        info = tarfile.TarInfo("../escape.txt")
        info.size = 1
        tar.addfile(info, io.BytesIO(b"x"))
    with pytest.raises(BackupError, match="unexpected member"):
        restore_backup(folder, bogus)
    assert not (folder.parent / "escape.txt").exists()


def test_a_backup_without_the_lake_needs_its_lake(folder: Path, tmp_path: Path) -> None:
    local = create_backup(folder).path
    assert not [m for m in _members(local) if m.endswith(".parquet")], "a local backup holds no Parquet"
    empty = tmp_path / "empty"
    with pytest.raises(BackupError, match="missing"):
        restore_backup(empty, local)
    assert not (empty / "state.sqlite").exists()


# --- local and incremental kinds ------------------------------------------------------------------------


def test_local_backup_restores_onto_its_own_lake(folder: Path) -> None:
    before_rows, before_gen = _rows(folder), _current(folder)
    assert main(["backup", "--data-dir", str(folder)]) == 0
    (archive,) = local_backups(folder)
    assert archive.parent == folder / "backups"
    engine = open_state(state_path(folder))
    try:
        TokenStore(engine).create("later")  # a change after the backup
    finally:
        engine.dispose()
    result = restore_backup(folder, archive)
    assert not result.rebuilt
    assert result.generation == before_gen
    assert _tokens(folder) == ["desktop"], "state.sqlite is back to the backup"
    assert _rows(folder) == before_rows


def _at(moment: datetime) -> Callable[[], datetime]:
    return lambda: moment


def test_daily_backup_runs_once_a_day_and_keeps_the_newest(folder: Path) -> None:
    engine = open_state(state_path(folder))
    try:
        set_backup_keep(engine, 2)
    finally:
        engine.dispose()
    start = datetime(2026, 10, 1, 3, 0, tzinfo=UTC)
    made = []
    for day in range(4):
        moment = start + timedelta(days=day)
        result = daily_backup(folder, clock=_at(moment))
        assert result is not None
        made.append(result.path)
        stamp = moment.timestamp()
        os.utime(result.path, (stamp, stamp))
        assert daily_backup(folder, clock=_at(moment + timedelta(hours=1))) is None
    assert local_backups(folder) == [made[3], made[2]]


def test_incremental_backup_copies_only_new_lake_files(folder: Path, tmp_path: Path) -> None:
    before_rows = _rows(folder)
    target = tmp_path / "nas"
    target.mkdir()
    first = create_backup(folder, target)
    assert first.copied_lake_files == first.lake_files > 0
    second = create_backup(folder, target)
    assert second.copied_lake_files == 0, "the lake files are already on the target"
    assert len(list(target.glob("mia-backup-*.tar"))) == 2
    assert not [m for m in _members(second.path) if m.endswith(".parquet")]

    shutil.rmtree(folder)
    result = restore_backup(folder, target)  # the newest archive, the lake from target/lake
    assert result.lake_files_added > 0
    assert _rows(folder) == before_rows


def test_backup_never_overwrites(folder: Path, tmp_path: Path) -> None:
    out = tmp_path / "x.tar"
    out.write_bytes(b"keep")
    with pytest.raises(BackupError, match="already exists"):
        create_backup(folder, out)
    assert out.read_bytes() == b"keep"


# --- the writer barrier ---------------------------------------------------------------------------------


def test_barrier_holds_commits_while_a_snapshot_runs(tmp_path: Path) -> None:
    events: list[str] = []

    def commit() -> None:
        with publishing(tmp_path):
            events.append("commit")

    with exclusive(tmp_path):
        writer = threading.Thread(target=commit)
        writer.start()
        time.sleep(0.2)
        events.append("snapshot done")
    writer.join(5)
    assert events == ["snapshot done", "commit"]


def test_barrier_gives_up_when_a_commit_runs_too_long(tmp_path: Path) -> None:
    with publishing(tmp_path), pytest.raises(BarrierTimeoutError):  # noqa: SIM117
        with exclusive(tmp_path, timeout=0.2):
            pass
    with publishing(tmp_path), publishing(tmp_path):
        pass  # shared holders never wait for each other


def test_restore_refuses_while_the_writer_holds_the_warehouse(folder: Path, tmp_path: Path) -> None:
    archive = create_backup(folder, tmp_path / "full.tar").path
    holder = subprocess.Popen(  # noqa: S603 - our own interpreter, a fixed script
        [sys.executable, "-c", HOLD_WAREHOUSE, str(folder / "mia.duckdb")],
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert holder.stdout is not None
        assert holder.stdout.readline().strip() == "holding"
        with pytest.raises(BackupError, match="stop the MIA service"):
            restore_backup(folder, archive)
    finally:
        holder.kill()
        holder.wait()


def test_the_service_takes_the_daily_local_backup(data_dir: Path) -> None:
    from fastapi.testclient import TestClient

    from mia.app import create_app

    with TestClient(create_app(scheduler=True)):
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline and not local_backups(data_dir):
            time.sleep(0.05)
        assert len(local_backups(data_dir)) == 1
    with TestClient(create_app(scheduler=True)):
        time.sleep(0.5)
    assert len(local_backups(data_dir)) == 1, "one a day: a restart does not take another"


# --- P10 review rx: data-loss classes -------------------------------------------------------------------


def test_same_second_backups_each_publish_a_complete_archive(
    folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two backups in one UTC second never share a partial file: the one that finishes first publishes its
    own complete archive while the other is still writing, and the other gets the next name."""
    moment = datetime(2026, 10, 1, 3, 0, tzinfo=UTC)
    first_waiting, second_writing, first_done = threading.Event(), threading.Event(), threading.Event()
    original = tarfile.TarFile.add

    def add(self: tarfile.TarFile, name: str, arcname: str | None = None, **kwargs: object) -> None:
        who = threading.current_thread().name
        if arcname == "state.sqlite" and who == "first":
            first_waiting.set()
            second_writing.wait(20)
        elif arcname == "state.sqlite" and who == "second":
            second_writing.set()
            first_done.wait(20)
        original(self, name, arcname, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(tarfile.TarFile, "add", add)
    results: dict[str, object] = {}

    def run(who: str) -> None:
        try:
            results[who] = create_backup(folder, clock=_at(moment))
        except BaseException as exc:  # the assertions below report it
            results[who] = exc

    first = threading.Thread(target=run, args=("first",), name="first")
    second = threading.Thread(target=run, args=("second",), name="second")
    first.start()
    assert first_waiting.wait(20)
    second.start()
    first.join(30)
    try:
        done = results.get("first")
        assert isinstance(done, BackupResult), done
        # The first call reported success: what it names must be its complete archive right now.
        with tarfile.open(done.path) as tar:
            manifest = json.loads(tar.extractfile("backup.json").read())  # type: ignore[union-attr]
            assert set(manifest["files"]) <= set(tar.getnames())
    finally:
        first_done.set()
        second.join(30)
    other = results.get("second")
    assert isinstance(other, BackupResult), other
    assert other.path != done.path
    for archive in (done.path, other.path):
        with tarfile.open(archive) as tar:
            manifest = json.loads(tar.extractfile("backup.json").read())  # type: ignore[union-attr]
            for rel, info in manifest["files"].items():
                assert len(tar.extractfile(rel).read()) == info["bytes"]  # type: ignore[union-attr]
    assert sorted(local_backups(folder)) == sorted([done.path, other.path])
    assert not [p for p in (folder / "backups").iterdir() if p.name.endswith(".partial")]


def _with_state_revision(archive: Path, out: Path, revision: str, work: Path) -> Path:
    """A copy of ``archive`` whose state.sqlite is at ``revision`` (checksums kept consistent)."""
    with tarfile.open(archive) as src:
        manifest = json.loads(src.extractfile("backup.json").read())  # type: ignore[union-attr]
        src.extract("state.sqlite", work, filter="data")
        state = work / "state.sqlite"
        conn = sqlite3.connect(state)
        try:
            conn.execute("UPDATE alembic_version SET version_num = ?", (revision,))
            conn.commit()
        finally:
            conn.close()
        manifest["files"]["state.sqlite"] = {"sha256": sha256_file(state), "bytes": state.stat().st_size}
        body = json.dumps(manifest).encode()
        with tarfile.open(out, "w") as dst:
            info = tarfile.TarInfo("backup.json")
            info.size = len(body)
            dst.addfile(info, io.BytesIO(body))
            for member in src.getmembers():
                if member.name == "state.sqlite":
                    dst.add(state, arcname="state.sqlite")
                elif member.name != "backup.json":
                    dst.addfile(member, src.extractfile(member))
    return out


def test_a_backup_this_version_cannot_open_leaves_the_state_in_place(folder: Path, tmp_path: Path) -> None:
    archive = create_backup(folder, tmp_path / "full.tar").path
    newer = _with_state_revision(archive, tmp_path / "newer.tar", "ffffffffffff", tmp_path / "work")
    state = folder / "state.sqlite"
    before = (state.stat().st_ino, sha256_file(state))
    with pytest.raises(BackupError, match="does not know"):
        restore_backup(folder, newer)
    assert (state.stat().st_ino, sha256_file(state)) == before
    assert _tokens(folder) == ["desktop"], "this version still opens the data folder"
    assert not list((folder / "backups").glob(".restore-*"))


def test_restore_refuses_while_the_service_runs(folder: Path, tmp_path: Path, master_key_file: Path) -> None:
    """The running service holds state.sqlite and its published generation, not mia.duckdb: the data
    folder's service lock refuses the restore."""
    from fastapi.testclient import TestClient

    from mia.app import create_app

    archive = create_backup(folder, tmp_path / "full.tar").path
    state = folder / "state.sqlite"
    with TestClient(create_app(master_key_path=master_key_file, data_dir=folder)) as client:
        assert client.get("/healthz").status_code == 200
        inode = state.stat().st_ino
        with pytest.raises(BackupError, match="stop the MIA service"):
            restore_backup(folder, archive)
        assert state.stat().st_ino == inode, "state.sqlite was not replaced under the service"
        assert main(["restore", str(archive), "--data-dir", str(folder)]) == 1
    result = restore_backup(folder, archive)  # stopped: the restore runs
    assert result.generation == _current(folder)


def test_a_service_start_waits_while_a_restore_runs(tmp_path: Path) -> None:
    events: list[str] = []

    def start() -> None:
        with service_lock(tmp_path):
            events.append("service started")

    with service_stopped(tmp_path):
        service = threading.Thread(target=start)
        service.start()
        time.sleep(0.2)
        events.append("restore done")
    service.join(5)
    assert events == ["restore done", "service started"]
    with (  # shared holders never wait for each other; a restore is refused while one holds it
        service_lock(tmp_path),
        service_lock(tmp_path),
        pytest.raises(ServiceRunningError, match="stop the MIA service"),
        service_stopped(tmp_path),
    ):
        pass


def test_daily_retention_keeps_the_pre_upgrade_backup(folder: Path) -> None:
    """The upgrade rollback restores the pre-upgrade backup: retention never deletes the one the last
    upgrade names, even with backup.keep 1."""
    engine = open_state(state_path(folder))
    try:
        set_backup_keep(engine, 1)
        set_setting(engine, VERSION_KEY, "0.0.0-rc.1")  # the folder was last run by an older version
    finally:
        engine.dispose()
    start = datetime(2026, 10, 1, 3, 0, tzinfo=UTC)
    report = prepare_startup(folder, clock=_at(start))
    assert report.backup is not None
    os.utime(report.backup, (start.timestamp(), start.timestamp()))
    made = []
    for day in range(1, 5):
        moment = start + timedelta(days=day)
        result = daily_backup(folder, clock=_at(moment))
        assert result is not None
        made.append(result.path)
        os.utime(result.path, (moment.timestamp(), moment.timestamp()))
    assert local_backups(folder) == [made[-1], report.backup]
    assert main(["backup", "--data-dir", str(folder)]) == 0  # the manual local backup prunes the same way
    assert report.backup in local_backups(folder)
    assert len(local_backups(folder)) == 2


def test_a_restore_into_a_fresh_folder_keeps_the_erasure_a_pull_owed(
    folder: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # P17F-r2-backup-pending: a pull linked an id to an erased person (it is on the list and its earlier rows
    # are owed an erasure, P17 review r2) and the backup was taken before that erasure ran. Restored into a
    # fresh folder, the re-erasure must still owe it, so it follows the lake's source-reported links of the
    # id (an older raw row links it to another id) before it rewrites that row away.
    from mia.lake import erasure
    from mia.lake.suppression import add_suppression, id_hash, load_pending, owe_erasure

    add_suppression(folder, {id_hash("erased-1")})
    owe_erasure(folder, {"alias-2"})
    add_suppression(folder, {id_hash("alias-2")})
    archive = create_backup(folder, tmp_path / "full.tar").path
    seen: list[frozenset[str]] = []

    def reapply(data_dir: Path, **_kwargs: object) -> None:
        seen.append(load_pending(data_dir))

    monkeypatch.setattr(erasure, "reapply_suppression", reapply)
    restore_backup(tmp_path / "fresh", archive)
    assert seen == [{id_hash("alias-2")}]


def test_a_backup_never_pairs_a_newer_list_with_an_older_erasure_debt(
    folder: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # P17.37: a pull that links an id to an erased person owes its erasure first, then puts it on the list
    # (``link_erased``). If the backup linked pending.json before suppression.json and that pull ran between
    # the two links, the archive would hold the id on the list but not owed, and a restore would not follow
    # the lake's links of its earlier rows. The backup links the list first (P17 review r1: without the
    # erasure folder's lock), so a pull between the two links leaves it owed, at worst not yet listed.
    from mia import backup
    from mia.lake.suppression import (
        ERASURE_DIR,
        PENDING_FILE,
        SUPPRESSION_FILE,
        add_suppression,
        id_hash,
        link_erased,
        owe_erasure,
    )

    add_suppression(folder, {id_hash("erased-1")})
    owe_erasure(folder, {"alias-1"})  # an earlier pull's debt: pending.json exists before the backup
    real = backup._link_or_copy
    pull = threading.Thread(target=link_erased, args=(folder, {"alias-2"}))

    def link(src: Path, dst: Path) -> None:
        real(src, dst)
        if src.name in (PENDING_FILE, SUPPRESSION_FILE) and not pull.is_alive() and pull.ident is None:
            # the pull links its id while the backup is between the two hash files
            pull.start()
            pull.join(1.0)

    monkeypatch.setattr(backup, "_link_or_copy", link)
    archive = create_backup(folder, tmp_path / "full.tar").path
    pull.join(5)
    assert not pull.is_alive()

    def hashes(name: str) -> set[str]:
        with tarfile.open(archive) as tar:
            member = tar.extractfile(f"{ERASURE_DIR}/{name}")
            return set(json.load(member)["hashes"]) if member is not None else set()

    listed, owed = hashes(SUPPRESSION_FILE), hashes(PENDING_FILE)
    assert id_hash("erased-1") in listed
    # whatever the list gained from the pull, the archive owes its erasure too
    assert listed - {id_hash("erased-1")} <= owed


@pytest.mark.parametrize("moment", ["before the list check", "between the list and the debt"])
def test_a_backup_started_before_the_erasure_folder_exists_pairs_the_list_with_its_debt(
    folder: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, moment: str
) -> None:
    # P17.43: the backup starts while nobody was ever erased (no erasure/ folder, so no lock or file to
    # pair). An erasure inside the service then lists "erased-1" and pulls link its aliases (owe, then list)
    # while the backup links the hash files. Whenever the folder appears, the archive never holds a listed
    # alias without its debt, and it holds no debt the archive cannot seed (a listed id or a lake hash).
    from mia.lake.suppression import (
        ERASURE_DIR,
        PENDING_FILE,
        SUPPRESSION_FILE,
        add_suppression,
        id_hash,
        link_erased,
    )

    assert not (folder / ERASURE_DIR).exists()
    list_path = folder / ERASURE_DIR / SUPPRESSION_FILE
    real_is_file = Path.is_file
    fired: list[str] = []

    def erase_and_link() -> None:
        add_suppression(folder, {id_hash("erased-1")})  # the erasure creates the folder and the list
        link_erased(folder, {"alias-1"})  # a pull owes, then lists, an alias of the erased person

    def is_file(self: Path) -> bool:
        if self == list_path and not fired:
            fired.append(moment)
            if moment == "before the list check":
                erase_and_link()
                result = real_is_file(self)
                link_erased(folder, {"alias-2"})  # another pull between the list and the debt links
                return result
            result = real_is_file(self)  # absent: nothing to link
            erase_and_link()
            return result
        return real_is_file(self)

    monkeypatch.setattr(Path, "is_file", is_file)
    archive = create_backup(folder, tmp_path / "full.tar").path
    monkeypatch.setattr(Path, "is_file", real_is_file)
    assert fired == [moment]

    def hashes(name: str) -> set[str] | None:
        with tarfile.open(archive) as tar:
            try:
                member = tar.extractfile(f"{ERASURE_DIR}/{name}")
            except KeyError:
                return None
            assert member is not None
            return set(json.load(member)["hashes"])

    listed, owed = hashes(SUPPRESSION_FILE), hashes(PENDING_FILE)
    if moment == "before the list check":
        assert listed is not None
        assert owed is not None
        assert id_hash("erased-1") in listed
        assert {id_hash("alias-1"), id_hash("alias-2")} <= owed
        assert listed - {id_hash("erased-1")} <= owed  # no listed alias without its debt
    else:
        assert listed is None  # the list was linked as absent ...
        assert owed == {id_hash("alias-1")}  # ... so the alias is in the archive owed, its erasure still due
    from mia.lake import erasure
    from mia.lake.suppression import load_pending, load_suppression

    restored = tmp_path / "fresh"
    seen: list[tuple[frozenset[str], frozenset[str]]] = []

    monkeypatch.setattr(
        erasure,
        "reapply_suppression",
        lambda data_dir, **_kw: seen.append((load_suppression(data_dir), load_pending(data_dir))),
    )
    restore_backup(restored, archive)
    assert seen
    assert id_hash("alias-1") in seen[0][1]  # the restore still owes the alias's erasure


def test_a_backup_waiting_for_the_barrier_never_holds_the_erasure_folder_lock(
    folder: Path, tmp_path: Path
) -> None:
    # P17 review r1 (R4-1): a restore holds the writer barrier and then merges pending.json and the list
    # under the erasure folder's lock. A backup that took that lock first and then waited for the barrier
    # deadlocked with it until the backup's timeout. A backup holds no erasure lock while it waits.
    from mia.lake.suppression import add_pending, add_suppression, id_hash

    add_suppression(folder, {id_hash("erased-1")})
    in_barrier, merged = threading.Event(), threading.Event()
    took: list[float] = []

    def restore_like() -> None:
        with exclusive(folder, timeout=5):
            in_barrier.set()
            time.sleep(0.5)  # the backup is waiting for the barrier now
            started = time.monotonic()
            add_pending(folder, {id_hash("alias-1")})
            took.append(time.monotonic() - started)
            merged.set()

    holder = threading.Thread(target=restore_like, daemon=True)
    holder.start()
    assert in_barrier.wait(5)
    result = create_backup(folder, tmp_path / "full.tar", timeout=4)
    holder.join(10)
    assert merged.is_set()
    assert took
    assert took[0] < 2.0, took
    assert result.path.is_file()


def test_a_pending_merge_never_waits_for_a_backup_waiting_for_the_barrier(
    folder: Path, tmp_path: Path
) -> None:
    # P17 review r1 (R4-2): a pull on the event loop that links an alias of an erased person merges
    # pending.json (owe_erasure). A backup waiting for a long generation commit must not hold the erasure
    # folder's lock meanwhile, or the merge, and with it the service's event loop, waits for that commit.
    from mia.lake.suppression import add_suppression, id_hash, load_pending, owe_erasure

    add_suppression(folder, {id_hash("erased-1")})
    committing, done = threading.Event(), threading.Event()

    def long_commit() -> None:
        with publishing(folder):
            committing.set()
            done.wait(10)

    commit = threading.Thread(target=long_commit, daemon=True)
    commit.start()
    assert committing.wait(5)
    outcome: list[object] = []
    backup = threading.Thread(
        target=lambda: outcome.append(create_backup(folder, tmp_path / "full.tar", timeout=10)), daemon=True
    )
    backup.start()
    time.sleep(0.5)  # the backup is waiting for the barrier
    started = time.monotonic()
    owe_erasure(folder, {"alias-1"})
    waited = time.monotonic() - started
    done.set()
    backup.join(20)
    commit.join(5)
    assert waited < 1.0, waited
    assert id_hash("alias-1") in load_pending(folder)
    assert outcome
    assert not isinstance(outcome[0], BaseException)
