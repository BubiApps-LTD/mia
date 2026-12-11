# SPDX-License-Identifier: AGPL-3.0-only

"""The lake writer: Arrow batches of one pull → ZSTD Parquet in the hive layout (V-01, V-08).

Layout (docs/architecture/overview.md, docs/data/storage.md)::

    <lake>/source=<source>/stream=<stream>/account=<account>/month=<YYYY-MM>/pull=<pulled_at>-<uuid>.parquet
    <lake>/_manifest/source=<source>/stream=<stream>/account=<account>/pull=<pulled_at>-<uuid>.json

- One file per pull and month partition: the month comes from the ``source_date`` column, or from
  ``pulled_at`` for a stream without one (entity snapshots). ``source_date`` is never null.
- Every row gets the provenance columns ``source``, ``stream``, ``account_id``, ``pulled_at`` (UTC),
  ``pull_id`` and ``source_revision`` (V-02); the source's own ``source_revision`` column is kept if it has
  one. ``project_id`` is never written to raw (U-09): models derive it from bindings.
- Files are written as ``.<name>.tmp`` in the target folder, fsynced, made read-only and renamed. The pull
  manifest entry is committed last, the same way; only files listed in the manifest are visible. A failed
  pull removes its own files; ``sweep`` removes what a crash left behind (temporary files and files that no
  manifest entry lists). Committed files are never rewritten here (V-01).
- No file for unchanged content (V-08): a complete pull whose content hash equals that of the newest earlier
  complete pull of the same source, stream, account and window writes no file; the manifest records it as
  ``unchanged`` with ``same_as`` pointing to the pull that holds the data. The content hash is SHA-256 over
  the Arrow schema and the IPC serialization of the batches as kept: as delivered, less the rows the
  erasure list dropped (below), so a pull's ``same_as`` always holds exactly the rows the pull kept (P17
  review r2, root-cause round; a pull that dropped nothing hashes its delivery). An empty complete pull is an
  explicit ``empty`` record (V-02). Every pull record carries the ``source_date`` range of the rows it
  delivered (``data_start``/``data_end``, P14.15; none for an empty pull or a stream without ``source_date``):
  an ``unchanged`` pull delivered the same rows as its ``same_as`` record, so it carries the same range. An
  incomplete pull (truncated pagination) is written and flagged ``complete = false``; it is never an
  ``unchanged`` baseline and never published (P1.05). A pull whose rows retention or ``compact --versions``
  removed is no baseline either (P1.15).

Erased people (P7.09): a delivered row that carries an id of the erasure suppression list
(``<data dir>/erasure/suppression.json``, ``mia.lake.suppression``) is dropped before it is written, so a
re-pull never ingests an erased record again. A row that reports a suppressed id together with another id
through the stream's source-reported identity link (an alias, an install's other ids) also drops the rows of
that id, which is owed an erasure of the rows the lake already held of it and then joins the list
(``mia.lake.suppression.link_erased``, P17 review R0-2, r2; the erasure runs off the event loop). The list
can grow while a pull runs (an id this pull links later, or one a pull beside it links): the pull keeps the
hashes of the ids it staged, and a staged row that carries an id the list gained is never committed. The
check runs, and the manifest is committed, while the list cannot grow (``frozen_list``); a pull that finds
such a row discards what it staged and raises ``SuppressedMeanwhileError``, a transient error: its retry
drops the row as delivered. The writer never reads a Parquet file back, its own or the lake's: it runs on
the event loop (P17 review r2, root-cause round).

Compaction and retention (P1.15, ``mia.lake.compaction``) and erasure (P7.09, ``mia.lake.erasure``) add
their own records; the live files are those
of ``LakeIndex`` (``mia.lake.manifest``), which ``visible_files`` and ``sweep`` follow.

Baseline cache (P11.53): finding the baseline no longer reads the whole manifest per pull. The writer process
keeps, per lake partition, the newest complete pull of each window, the partition's compaction records and the
lake's retention and erasure records. A pull adds its own record to the cache; a folder that something else
changed (its inode or modification time moved, or a compaction, retention or erasure record was committed in
this process) is listed again and only the records not yet seen are parsed. So a write costs about the same at
13,000 files as at 10. A record that disappeared (a restore) resets the entry. The dedupe rule is unchanged.

Only the writer process calls this (T-01); writes of one stream are not concurrent.
"""

import hashlib
import json
import os
import re
import threading
import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Final
from urllib.parse import quote

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from mia.lake.barrier import publishing
from mia.lake.manifest import (
    MANIFEST_DIR,
    RETENTION_DIR,
    CompactionRecord,
    ErasureRecord,
    LakeFile,
    LakeIndex,
    PullRecord,
    RetentionRecord,
    Status,
)
from mia.lake.suppression import (
    IDENTITY_LINKS,
    IdentityLink,
    SuppressedMeanwhileError,
    drop_linked,
    erasure_lock,
    frozen_list,
    id_hash,
    link_columns,
    link_erased,
    linked_elsewhere,
    load_suppression,
    personal_hashes,
    pull_lock,
)

PROVENANCE: Final = ("source", "stream", "account_id", "pulled_at", "pull_id")
REVISION_COLUMN: Final = "source_revision"
DATE_COLUMN: Final = "source_date"
FORBIDDEN: Final = frozenset({*PROVENANCE, "project_id"})
COMPRESSION: Final = "zstd"
FILE_MODE: Final = 0o440
FOLDER_MODE: Final = 0o700
_NAME = re.compile(r"[a-z][a-z0-9_]*")
_STAMP: Final = "%Y%m%dT%H%M%S%fZ"
_MEANWHILE: Final = "a staged row carries an id the erasure list gained meanwhile; the pull is retried"


class LakeWriteError(Exception):
    """A pull that the lake does not accept (unsafe names, reserved columns, schema mismatch)."""


@dataclass(frozen=True)
class PullMeta:
    source: str
    stream: str
    account_id: str
    window_start: date | None = None
    window_end: date | None = None
    source_revision: str | None = None
    complete: bool = True
    """False when pagination was truncated: the pull is kept but never published (V-02)."""
    api_version: str | None = None
    store_app_ref: str | None = None
    """The one store app a per-app pull reads (P14.03): project scope shows the pull where that app is bound;
    ``None`` for an account-wide pull."""


def _segment(value: str) -> str:
    """Hive path segment for a free-form id: percent-encoded, never empty or a dot name."""
    if value in {"", ".", ".."}:
        raise LakeWriteError(f"unsafe partition value {value!r}")
    return quote(value, safe="._-")


def _check_name(kind: str, value: str) -> None:
    if not _NAME.fullmatch(value):
        raise LakeWriteError(f"{kind} must match [a-z][a-z0-9_]*, got {value!r}")


def fsync_dir(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def commit_file(tmp: Path, final: Path) -> None:
    """fsync, make read-only and rename ``tmp`` to ``final``; ``final`` must not exist (write-once).

    A JSON record committed here (compaction, retention, erasure) makes the baseline cache check its folders
    again (P11.53).
    """
    _commit(tmp, final)
    if final.suffix == ".json":
        _BASELINES.changed()


def _commit(tmp: Path, final: Path) -> None:
    with tmp.open("rb") as fh:
        os.fsync(fh.fileno())
    os.chmod(tmp, FILE_MODE)
    if final.exists():
        raise LakeWriteError(f"{final.name} already exists; lake files are written once")
    os.rename(tmp, final)
    fsync_dir(final.parent)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


@dataclass
class _Part:
    month: str
    tmp: Path
    final: Path
    writer: pq.ParquetWriter
    rows: int = 0


class LakeWriter:
    def __init__(
        self,
        lake: Path,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        new_id: Callable[[], str] = lambda: str(uuid.uuid4()),
    ) -> None:
        self.lake = lake
        self._clock = clock
        self._new_id = new_id
        self._token: int | None = None  # the baseline cache's token of the running pull (P11.53)

    # -- reading the manifest -------------------------------------------------------------------------------

    def index(self) -> LakeIndex:
        """Every committed pull, compaction and retention record of the lake."""
        return LakeIndex.read(self.lake)

    def pulls(
        self, source: str | None = None, stream: str | None = None, account_id: str | None = None
    ) -> list[PullRecord]:
        """Committed pulls, oldest first; optionally of one source, stream and account."""
        root = self.lake / MANIFEST_DIR
        if source is not None and stream is not None and account_id is not None:
            root = root / self._partition(source, stream, account_id)
        if not root.is_dir():
            return []
        records = [
            PullRecord.from_json(json.loads(p.read_text(encoding="utf-8"))) for p in root.rglob("pull=*.json")
        ]
        records = [
            r
            for r in records
            if (source is None or r.source == source)
            and (stream is None or r.stream == stream)
            and (account_id is None or r.account_id == account_id)
        ]
        return sorted(records, key=lambda r: (r.pulled_at, r.pull_id))

    def visible_files(self) -> list[Path]:
        """Every live Parquet file: listed by a pull or compaction record, not replaced or removed since."""
        return [f.absolute(self.lake) for f in self.index().live_files()]

    def sweep(self) -> list[Path]:
        """Remove what a crash left behind.

        Temporary files, Parquet files no record lists, and listed files that a committed retention record
        removed (the record is committed before the deletion). Files a compaction replaced are left alone:
        a warehouse or published generation may still read them; ``release_replaced`` deletes them.

        A running pull's staged parts look the same (a temporary file, or a renamed file its manifest does
        not list yet), so the sweep holds ``erasure_lock``: it waits for every running pull and no pull
        starts until it ends (P17 review r2, P17F-r2-erasure-sweep). Never call it on the event loop or
        with that lock held.
        """
        if not self.lake.is_dir():
            return []
        with erasure_lock(self.lake.parent), publishing(self.lake.parent):
            return self._sweep()

    def _sweep(self) -> list[Path]:
        index = self.index()
        live = {f.absolute(self.lake) for f in index.live_files()}
        live |= {self.lake / p for p in index.superseded()}
        removed = []
        for path in sorted(self.lake.rglob("*")):
            if not path.is_file():
                continue
            leftover = path.name.startswith(".") and path.name.endswith(".tmp")
            dead = path.suffix == ".parquet" and path not in live
            if leftover or dead:
                path.unlink()
                removed.append(path)
        return removed

    # -- writing a pull -------------------------------------------------------------------------------------

    def now(self) -> datetime:
        """The writer's clock as an aware UTC datetime: what ``write_pull`` stamps as ``pulled_at``."""
        moment = self._clock()
        if moment.utcoffset() != timedelta(0):
            raise LakeWriteError("pulled_at must be an aware UTC datetime")
        return moment.astimezone(UTC)

    def write_pull(
        self,
        meta: PullMeta,
        schema: pa.Schema,
        batches: Iterable[pa.RecordBatch],
        *,
        pulled_at: datetime | None = None,
        stored: list[pa.RecordBatch] | None = None,
    ) -> PullRecord:
        """Write one pull (module docstring) and commit its manifest record.

        ``pulled_at`` (default: ``now()``) is when the source answered, taken from ``now()`` by a caller that
        waits between the answer and the write (an agent's GA4 report waits for its lake admission): the
        pull ranks by it (V-02), so an answer that waited never outranks a newer one written meanwhile (P17
        review round 2). ``stored``, when given, receives every batch as written, after the erasure list and
        the identity links dropped rows: the rows the lake holds for this pull (for an ``unchanged`` pull, the
        rows of its ``same_as``, which hashed the same), never the batches as delivered; a pull that raises
        leaves nothing of its own in it (P17 review round 2, root-cause round)."""
        _check_name("source", meta.source)
        _check_name("stream", meta.stream)
        partition = self._partition(meta.source, meta.stream, meta.account_id)
        reserved = sorted(FORBIDDEN & set(schema.names))
        if reserved:
            raise LakeWriteError(f"reserved columns in the pull schema: {', '.join(reserved)}")
        if DATE_COLUMN in schema.names and not pa.types.is_date(schema.field(DATE_COLUMN).type):
            raise LakeWriteError(f"{DATE_COLUMN} must be a date column")
        if pulled_at is None:
            pulled_at = self.now()
        elif pulled_at.utcoffset() != timedelta(0):
            raise LakeWriteError("pulled_at must be an aware UTC datetime")
        pulled_at = pulled_at.astimezone(UTC)
        pull_id = self._new_id()
        self._token = None
        name = f"pull={pulled_at.strftime(_STAMP)}-{pull_id}"
        out_schema = self._output_schema(schema)

        # P17 review r1, r2: held from the read of the erasure list until the manifest is committed, so an
        # erasure waits for this pull and its link scan sees the rows (mia.lake.suppression)
        with pull_lock(self.lake.parent):
            digest = hashlib.sha256(schema.serialize().to_pybytes())
            suppressed = load_suppression(self.lake.parent)  # the data folder holds the lake and the list
            # an empty list stays empty while this pull holds the pull lock (only an erasure, which waits for
            # it, starts a list); a list that is not empty may grow, so the staged ids are kept as hashes
            watch = bool(suppressed)
            link = IDENTITY_LINKS.get((meta.source, meta.stream))
            parts: dict[str, _Part] = {}
            committed: list[Path] = []
            rows = 0
            days: list[date] = []  # the oldest and newest source_date delivered (P14.15)
            earlier: list[tuple[IdentityLink, pa.RecordBatch]] = []  # this pull's links (P17 review round 1)
            staged: set[str] = set()  # the hashes of the personal ids of the staged rows (root-cause round)
            first = len(stored) if stored is not None else 0  # where this pull's stored batches begin

            def elsewhere(ids: set[str]) -> set[str]:
                # P17 review r2 (P17F-r1-P17-04): only this pull's own rows, never the lake's files: this runs
                # on the event loop. The lake's links are followed by the erasure the pull owes
                return linked_elsewhere(lambda: earlier, ids)

            try:
                for b in batches:
                    if not b.schema.equals(schema):
                        raise LakeWriteError("a batch does not match the declared pull schema")
                    delivered = b
                    b, linked = drop_linked(b, suppressed, link, elsewhere)
                    if linked:  # P17 review R0-2: an id the source reports as an erased person's own
                        suppressed = link_erased(self.lake.parent, linked)  # owed first, then on the list
                        if staged & {id_hash(i) for i in linked}:
                            raise SuppressedMeanwhileError(_MEANWHILE)  # a staged row carries one of them
                    if suppressed and link is not None and delivered.num_rows:
                        columns = [c for c in link_columns(link) if c in schema.names]
                        earlier.append((link, delivered.select(columns)))
                    # V-08: the hash is over the rows this pull keeps, so an unchanged pull's same_as holds
                    # exactly them (P17F-r1-P17-02); a pull that dropped nothing hashes its delivery
                    digest.update(b.serialize().to_pybytes())
                    if watch and b.num_rows:
                        staged |= personal_hashes(b)
                    if stored is not None:
                        stored.append(b)
                    rows += b.num_rows
                    if b.num_rows and DATE_COLUMN in b.schema.names:
                        bounds = pc.min_max(b.column(DATE_COLUMN))
                        days += [d for d in (bounds["min"].as_py(), bounds["max"].as_py()) if d is not None]
                    for month, sub in self._by_month(b, pulled_at):
                        part = parts.get(month) or self._open_part(parts, partition, month, name, out_schema)
                        part.writer.write_batch(
                            self._with_provenance(sub, meta, pulled_at, pull_id, out_schema)
                        )
                        part.rows += sub.num_rows
                for part in parts.values():
                    part.writer.close()
                # Root-cause round (P17F-r1-P17-01, -04): the list cannot grow from this check to the manifest
                # commit, and a staged row that carries an id it gained is never read back on the loop: the
                # pull is discarded and retried, and its retry drops the row as delivered
                with frozen_list(self.lake.parent) as current:
                    if (staged & current) or (not watch and current and rows):
                        raise SuppressedMeanwhileError(_MEANWHILE)
                    record = self._commit_pull(
                        meta, partition, name, pull_id, pulled_at, parts, committed, digest.hexdigest(),
                        rows, days,
                    )  # fmt: skip
                return record
            except BaseException:
                self._discard(parts)
                for path in committed:  # renamed but never listed: not part of the lake
                    path.unlink(missing_ok=True)
                if stored is not None:  # nothing of a pull that was not committed is handed back
                    del stored[first:]
                raise

    def _commit_pull(
        self,
        meta: PullMeta,
        partition: Path,
        name: str,
        pull_id: str,
        pulled_at: datetime,
        parts: dict[str, _Part],
        committed: list[Path],
        content_hash: str,
        rows: int,
        days: list[date],
    ) -> PullRecord:
        """Commit the staged parts (or none for an unchanged pull) and then the pull's manifest record."""
        baseline = self._baseline(meta, content_hash) if meta.complete else None
        if baseline is not None:
            self._discard(parts)
            status: Status = "unchanged"
            same_as = baseline.same_as or baseline.pull_id
            files: tuple[LakeFile, ...] = ()
        else:
            status = "empty" if rows == 0 else "written"
            same_as = None
            files_list = []
            for month in sorted(parts):
                part = parts[month]
                commit_file(part.tmp, part.final)
                committed.append(part.final)
                files_list.append(
                    LakeFile(
                        path=part.final.relative_to(self.lake).as_posix(),
                        month=month,
                        rows=part.rows,
                        bytes=part.final.stat().st_size,
                        sha256=sha256_file(part.final),
                    )
                )
            files = tuple(files_list)
        record = PullRecord(
            pull_id=pull_id,
            source=meta.source,
            stream=meta.stream,
            account_id=meta.account_id,
            pulled_at=pulled_at,
            window_start=meta.window_start,
            window_end=meta.window_end,
            source_revision=meta.source_revision,
            complete=meta.complete,
            api_version=meta.api_version,
            content_hash=content_hash,
            rows=rows,
            status=status,
            same_as=same_as,
            files=files,
            store_app_ref=meta.store_app_ref,
            data_start=min(days) if days else None,
            data_end=max(days) if days else None,
        )
        self._commit_manifest(partition, name, record)
        return record

    # -- internals ------------------------------------------------------------------------------------------

    @staticmethod
    def _partition(source: str, stream: str, account_id: str) -> Path:
        return Path(f"source={source}", f"stream={stream}", f"account={_segment(account_id)}")

    @staticmethod
    def output_schema(schema: pa.Schema) -> pa.Schema:
        """The schema of the lake files of a pull of ``schema``: its columns plus the provenance columns."""
        return LakeWriter._output_schema(schema)

    @staticmethod
    def _output_schema(schema: pa.Schema) -> pa.Schema:
        out = schema
        for col in PROVENANCE:
            typ = pa.timestamp("us", tz="UTC") if col == "pulled_at" else pa.string()
            out = out.append(pa.field(col, typ, nullable=False))
        if REVISION_COLUMN not in schema.names:
            out = out.append(pa.field(REVISION_COLUMN, pa.string()))
        return out

    @staticmethod
    def _by_month(b: pa.RecordBatch, pulled_at: datetime) -> list[tuple[str, pa.RecordBatch]]:
        if b.num_rows == 0:
            return []
        if DATE_COLUMN not in b.schema.names:
            return [(pulled_at.strftime("%Y-%m"), b)]
        days: Any = b.column(DATE_COLUMN)
        if days.null_count:
            raise LakeWriteError(f"{DATE_COLUMN} must not be null")
        keys = pc.add(pc.multiply(pc.year(days), 100), pc.month(days))
        out = []
        for key in sorted(pc.unique(keys).to_pylist()):
            sub = b.filter(pc.equal(keys, key))
            out.append((f"{key // 100:04d}-{key % 100:02d}", sub))
        return out

    @staticmethod
    def _with_provenance(
        b: pa.RecordBatch, meta: PullMeta, pulled_at: datetime, pull_id: str, out_schema: pa.Schema
    ) -> pa.RecordBatch:
        n = b.num_rows
        values: dict[str, Any] = {
            "source": meta.source,
            "stream": meta.stream,
            "account_id": meta.account_id,
            "pulled_at": pulled_at,
            "pull_id": pull_id,
        }
        columns = list(b.columns)
        for col in PROVENANCE:
            columns.append(pa.repeat(pa.scalar(values[col], out_schema.field(col).type), n))
        if REVISION_COLUMN not in b.schema.names:
            columns.append(pa.repeat(pa.scalar(meta.source_revision, pa.string()), n))
        return pa.RecordBatch.from_arrays(columns, schema=out_schema)

    def _open_part(
        self, parts: dict[str, _Part], partition: Path, month: str, name: str, schema: pa.Schema
    ) -> _Part:
        folder = self.lake / partition / f"month={month}"
        folder.mkdir(mode=FOLDER_MODE, parents=True, exist_ok=True)
        final = folder / f"{name}.parquet"
        tmp = folder / f".{final.name}.tmp"
        part = _Part(month, tmp, final, pq.ParquetWriter(tmp, schema, compression=COMPRESSION))
        parts[month] = part
        return part

    @staticmethod
    def _discard(parts: dict[str, _Part]) -> None:
        for part in parts.values():
            part.writer.close()
            part.tmp.unlink(missing_ok=True)

    def _baseline(self, meta: PullMeta, content_hash: str) -> PullRecord | None:
        """The newest earlier complete pull of the same window, if its content is identical.

        A pull whose rows are no longer all in the lake (deleted by retention, or thinned by ``compact
        --versions``) is never a baseline: the new pull then writes its own file. Served from the baseline
        cache (P11.53); the full manifest read is the fallback when the cache cannot decide.
        """
        partition = self._partition(meta.source, meta.stream, meta.account_id)
        window = (meta.window_start, meta.window_end)
        found = _BASELINES.lookup(self.lake, partition, window)
        if found is None:
            return self._baseline_full(meta, content_hash)
        newest, index, self._token = found
        if newest is None or newest.content_hash != content_hash:
            return None
        lost = index.lost_rows()
        if newest.pull_id in lost or (newest.same_as is not None and newest.same_as in lost):
            return None
        return newest

    def _baseline_full(self, meta: PullMeta, content_hash: str) -> PullRecord | None:
        """``_baseline`` over the whole manifest (the pre-P11.53 path)."""
        lost = self.index().lost_rows()
        same_window = [
            r
            for r in self.pulls(meta.source, meta.stream, meta.account_id)
            if r.complete and (r.window_start, r.window_end) == (meta.window_start, meta.window_end)
        ]
        if same_window and same_window[-1].content_hash == content_hash:
            newest = same_window[-1]
            if newest.pull_id in lost or (newest.same_as is not None and newest.same_as in lost):
                return None
            return newest
        return None

    def _commit_manifest(self, partition: Path, name: str, record: PullRecord) -> None:
        folder = self.lake / MANIFEST_DIR / partition
        folder.mkdir(mode=FOLDER_MODE, parents=True, exist_ok=True)
        final = folder / f"{name}.json"
        tmp = folder / f".{final.name}.tmp"
        before = _sig(folder)  # before the temporary file, which changes the folder too
        tmp.write_text(json.dumps(record.to_json(), sort_keys=True), encoding="utf-8")
        try:
            with publishing(self.lake.parent):  # P10.05: a backup snapshot never sees half a pull
                _commit(tmp, final)
                after = _sig(folder)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
        if self._token is not None:
            _BASELINES.committed(self.lake, partition, final.name, record, self._token, before, after)


# -- baseline cache (P11.53) ---------------------------------------------------------------------------------

_Window = tuple[date | None, date | None]
_Sig = tuple[int, int] | None


def _order(r: PullRecord) -> tuple[datetime, str]:
    return (r.pulled_at, r.pull_id)


def _sig(folder: Path) -> _Sig:
    """The folder's inode and modification time: it changes when a record is added or the folder replaced."""
    try:
        st = os.stat(folder)
    except FileNotFoundError:
        return None
    return (st.st_ino, st.st_mtime_ns)


def _new_records(folder: Path, seen: set[str]) -> tuple[list[tuple[str, dict[str, Any]]], bool]:
    """The committed JSON records of ``folder`` not in ``seen``, and whether every seen one is still there.

    One directory listing; only the new records are read.
    """
    try:
        names = {n for n in os.listdir(folder) if n.endswith(".json") and not n.startswith(".")}
    except FileNotFoundError:
        names = set()
    intact = seen <= names
    fresh = sorted(names if not intact else names - seen)
    return [(n, json.loads((folder / n).read_text(encoding="utf-8"))) for n in fresh], intact


@dataclass
class _Partition:
    """What the baseline needs of one (source, stream, account) partition."""

    sig: _Sig = None
    epoch: int = -1
    seen: set[str] = field(default_factory=set)
    newest: dict[_Window, PullRecord] = field(default_factory=dict)
    """The newest complete pull of each window."""
    holder: dict[_Window, PullRecord] = field(default_factory=dict)
    """The newest complete pull of each window that holds its data (status other than ``unchanged``)."""
    compactions: list[CompactionRecord] = field(default_factory=list)

    def add(self, name: str, data: dict[str, Any]) -> None:
        if name.startswith("compact="):
            self.compactions.append(CompactionRecord.from_json(data))
        elif name.startswith("pull="):
            self.add_pull(name, PullRecord.from_json(data))
        self.seen.add(name)

    def add_pull(self, name: str, r: PullRecord) -> None:
        self.seen.add(name)
        if not r.complete:
            return
        window = (r.window_start, r.window_end)
        if (cur := self.newest.get(window)) is None or _order(r) > _order(cur):
            self.newest[window] = r
        if r.status != "unchanged" and ((h := self.holder.get(window)) is None or _order(r) > _order(h)):
            self.holder[window] = r


@dataclass
class _Records:
    """The lake's retention and erasure records (few; the V-01 exceptions)."""

    sig: _Sig = None
    epoch: int = -1
    seen: set[str] = field(default_factory=set)
    retentions: list[RetentionRecord] = field(default_factory=list)
    erasures: list[ErasureRecord] = field(default_factory=list)

    def add(self, name: str, data: dict[str, Any]) -> None:
        if name.startswith("retention="):
            self.retentions.append(RetentionRecord.from_json(data))
        elif name.startswith("erasure="):
            self.erasures.append(ErasureRecord.from_json(data))
        self.seen.add(name)


class _BaselineCache:
    """Per writer process: the baseline facts of each lake partition, refreshed incrementally (P11.53).

    An entry is trusted while its folder's inode and modification time are unchanged and no other record
    (compaction, retention, erasure: anything committed through ``commit_file``) was committed in this
    process since it was read; otherwise the folder is listed again and only the new records are parsed. A
    record that vanished (a restore) resets the entry. A pull of this writer adds its own record without a
    listing when nothing else changed the folder meanwhile.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._epoch = 0
        self._partitions: dict[tuple[str, Path], _Partition] = {}
        self._records: dict[str, _Records] = {}

    def changed(self) -> None:
        """Another record was committed: every entry is checked against its folder again."""
        with self._lock:
            self._epoch += 1

    def lookup(
        self, lake: Path, partition: Path, window: _Window
    ) -> tuple[PullRecord | None, LakeIndex, int] | None:
        """The newest complete pull of ``window``, an index that decides whether it lost rows, and a token.

        The index holds that pull (and the pull holding its data), the partition's compactions and the lake's
        retention and erasure records: exactly what ``LakeIndex.lost_rows`` reads for those pulls. None when
        the cache cannot tell which pull holds the newest pull's data (the full read decides then).
        """
        root = os.path.abspath(lake)
        with self._lock:
            part = self._refresh(
                self._partitions, (root, partition), lake / MANIFEST_DIR / partition, _Partition
            )
            records = self._refresh(self._records, root, lake / RETENTION_DIR, _Records)
            newest = part.newest.get(window)
            pulls: tuple[PullRecord, ...] = ()
            if newest is not None:
                pulls = (newest,)
                if newest.same_as is not None:
                    holder = part.holder.get(window)
                    if holder is None or holder.pull_id != newest.same_as:
                        return None
                    pulls = (newest, holder)
            index = LakeIndex(
                lake,
                pulls,
                tuple(sorted(part.compactions, key=lambda c: (c.compacted_at, c.compaction_id))),
                tuple(records.retentions),
                tuple(sorted(records.erasures, key=lambda e: (e.at, e.erasure_id))),
            )
            return newest, index, self._epoch

    def committed(
        self,
        lake: Path,
        partition: Path,
        name: str,
        record: PullRecord,
        token: int,
        before: _Sig,
        after: _Sig,
    ) -> None:
        """This writer committed ``record``; ``before``/``after``: the folder signature around the commit."""
        with self._lock:
            part = self._partitions.get((os.path.abspath(lake), partition))
            if part is None or token != self._epoch or part.epoch != token or part.sig != before:
                return  # something else changed the folder meanwhile: the next lookup lists it
            part.add_pull(name, record)
            part.sig = after

    def _refresh[E: (_Partition, _Records)](
        self, entries: dict[Any, E], key: Any, folder: Path, make: Callable[[], E]
    ) -> E:
        sig = _sig(folder)  # taken before the listing: a record added after it changes the signature
        entry = entries.get(key)
        if entry is not None and entry.sig == sig and entry.epoch == self._epoch:
            return entry
        if entry is None:
            entry = make()
        fresh, intact = _new_records(folder, entry.seen)
        if not intact:  # a record vanished (a restore): start over
            entry = make()
        for name, data in fresh:
            entry.add(name, data)
        entry.sig, entry.epoch = sig, self._epoch
        entries[key] = entry
        return entry

    def clear(self) -> None:
        with self._lock:
            self._partitions.clear()
            self._records.clear()


_BASELINES: Final = _BaselineCache()
