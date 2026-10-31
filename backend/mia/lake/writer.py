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
  the Arrow schema and the IPC serialization of the batches as delivered. An empty complete pull is an
  explicit ``empty`` record (V-02). An incomplete pull (truncated pagination) is written and flagged
  ``complete = false``; it is never an ``unchanged`` baseline and never published (P1.05).

Only the writer process calls this (T-01); writes of one stream are not concurrent.
"""

import hashlib
import json
import os
import re
import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Final, Literal
from urllib.parse import quote

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

MANIFEST_DIR: Final = "_manifest"
PROVENANCE: Final = ("source", "stream", "account_id", "pulled_at", "pull_id")
REVISION_COLUMN: Final = "source_revision"
DATE_COLUMN: Final = "source_date"
FORBIDDEN: Final = frozenset({*PROVENANCE, "project_id"})
COMPRESSION: Final = "zstd"
FILE_MODE: Final = 0o440
FOLDER_MODE: Final = 0o700
_NAME = re.compile(r"[a-z][a-z0-9_]*")
_STAMP: Final = "%Y%m%dT%H%M%S%fZ"

Status = Literal["written", "unchanged", "empty"]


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


@dataclass(frozen=True)
class LakeFile:
    path: str
    """Posix path relative to the lake folder."""
    month: str
    rows: int
    bytes: int
    sha256: str

    def absolute(self, lake: Path) -> Path:
        return lake / self.path


@dataclass(frozen=True)
class PullRecord:
    pull_id: str
    source: str
    stream: str
    account_id: str
    pulled_at: datetime
    window_start: date | None
    window_end: date | None
    source_revision: str | None
    complete: bool
    api_version: str | None
    content_hash: str
    rows: int
    status: Status
    same_as: str | None
    files: tuple[LakeFile, ...] = field(default=())

    def to_json(self) -> dict[str, Any]:
        return {
            "pull_id": self.pull_id,
            "source": self.source,
            "stream": self.stream,
            "account_id": self.account_id,
            "pulled_at": self.pulled_at.isoformat(),
            "window_start": self.window_start.isoformat() if self.window_start else None,
            "window_end": self.window_end.isoformat() if self.window_end else None,
            "source_revision": self.source_revision,
            "complete": self.complete,
            "api_version": self.api_version,
            "content_hash": self.content_hash,
            "rows": self.rows,
            "status": self.status,
            "same_as": self.same_as,
            "files": [f.__dict__ for f in self.files],
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> "PullRecord":
        def day(value: str | None) -> date | None:
            return date.fromisoformat(value) if value else None

        return cls(
            pull_id=data["pull_id"],
            source=data["source"],
            stream=data["stream"],
            account_id=data["account_id"],
            pulled_at=datetime.fromisoformat(data["pulled_at"]),
            window_start=day(data["window_start"]),
            window_end=day(data["window_end"]),
            source_revision=data["source_revision"],
            complete=data["complete"],
            api_version=data["api_version"],
            content_hash=data["content_hash"],
            rows=data["rows"],
            status=data["status"],
            same_as=data["same_as"],
            files=tuple(LakeFile(**f) for f in data["files"]),
        )


def _segment(value: str) -> str:
    """Hive path segment for a free-form id: percent-encoded, never empty or a dot name."""
    if value in {"", ".", ".."}:
        raise LakeWriteError(f"unsafe partition value {value!r}")
    return quote(value, safe="._-")


def _check_name(kind: str, value: str) -> None:
    if not _NAME.fullmatch(value):
        raise LakeWriteError(f"{kind} must match [a-z][a-z0-9_]*, got {value!r}")


def _fsync_dir(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _commit_file(tmp: Path, final: Path) -> None:
    """fsync, make read-only and rename ``tmp`` to ``final``; ``final`` must not exist (write-once)."""
    with tmp.open("rb") as fh:
        os.fsync(fh.fileno())
    os.chmod(tmp, FILE_MODE)
    if final.exists():
        raise LakeWriteError(f"{final.name} already exists; lake files are written once")
    os.rename(tmp, final)
    _fsync_dir(final.parent)


def _sha256(path: Path) -> str:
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

    # -- reading the manifest -------------------------------------------------------------------------------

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
        """Every Parquet file a committed manifest entry lists."""
        return sorted(f.absolute(self.lake) for r in self.pulls() for f in r.files)

    def sweep(self) -> list[Path]:
        """Remove what a crash left behind: temporary files and Parquet files no manifest entry lists."""
        if not self.lake.is_dir():
            return []
        committed = set(self.visible_files())
        removed = []
        for path in sorted(self.lake.rglob("*")):
            if not path.is_file():
                continue
            leftover = path.name.startswith(".") and path.name.endswith(".tmp")
            unlisted = path.suffix == ".parquet" and path not in committed
            if leftover or unlisted:
                path.unlink()
                removed.append(path)
        return removed

    # -- writing a pull -------------------------------------------------------------------------------------

    def write_pull(self, meta: PullMeta, schema: pa.Schema, batches: Iterable[pa.RecordBatch]) -> PullRecord:
        _check_name("source", meta.source)
        _check_name("stream", meta.stream)
        partition = self._partition(meta.source, meta.stream, meta.account_id)
        reserved = sorted(FORBIDDEN & set(schema.names))
        if reserved:
            raise LakeWriteError(f"reserved columns in the pull schema: {', '.join(reserved)}")
        if DATE_COLUMN in schema.names and not pa.types.is_date(schema.field(DATE_COLUMN).type):
            raise LakeWriteError(f"{DATE_COLUMN} must be a date column")
        pulled_at = self._clock()
        if pulled_at.utcoffset() != timedelta(0):
            raise LakeWriteError("pulled_at must be an aware UTC datetime")
        pulled_at = pulled_at.astimezone(UTC)
        pull_id = self._new_id()
        name = f"pull={pulled_at.strftime(_STAMP)}-{pull_id}"
        out_schema = self._output_schema(schema)

        digest = hashlib.sha256(schema.serialize().to_pybytes())
        parts: dict[str, _Part] = {}
        committed: list[Path] = []
        rows = 0
        try:
            for b in batches:
                if not b.schema.equals(schema):
                    raise LakeWriteError("a batch does not match the declared pull schema")
                digest.update(b.serialize().to_pybytes())
                rows += b.num_rows
                for month, sub in self._by_month(b, pulled_at):
                    part = parts.get(month) or self._open_part(parts, partition, month, name, out_schema)
                    part.writer.write_batch(self._with_provenance(sub, meta, pulled_at, pull_id, out_schema))
                    part.rows += sub.num_rows
            for part in parts.values():
                part.writer.close()
            content_hash = digest.hexdigest()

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
                    _commit_file(part.tmp, part.final)
                    committed.append(part.final)
                    files_list.append(
                        LakeFile(
                            path=part.final.relative_to(self.lake).as_posix(),
                            month=month,
                            rows=part.rows,
                            bytes=part.final.stat().st_size,
                            sha256=_sha256(part.final),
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
            )
            self._commit_manifest(partition, name, record)
            return record
        except BaseException:
            self._discard(parts)
            for path in committed:  # renamed but never listed: not part of the lake
                path.unlink(missing_ok=True)
            raise

    # -- internals ------------------------------------------------------------------------------------------

    @staticmethod
    def _partition(source: str, stream: str, account_id: str) -> Path:
        return Path(f"source={source}", f"stream={stream}", f"account={_segment(account_id)}")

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
        """The newest earlier complete pull of the same window, if its content is identical."""
        same_window = [
            r
            for r in self.pulls(meta.source, meta.stream, meta.account_id)
            if r.complete and (r.window_start, r.window_end) == (meta.window_start, meta.window_end)
        ]
        if same_window and same_window[-1].content_hash == content_hash:
            return same_window[-1]
        return None

    def _commit_manifest(self, partition: Path, name: str, record: PullRecord) -> None:
        folder = self.lake / MANIFEST_DIR / partition
        folder.mkdir(mode=FOLDER_MODE, parents=True, exist_ok=True)
        final = folder / f"{name}.json"
        tmp = folder / f".{final.name}.tmp"
        tmp.write_text(json.dumps(record.to_json(), sort_keys=True), encoding="utf-8")
        try:
            _commit_file(tmp, final)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
