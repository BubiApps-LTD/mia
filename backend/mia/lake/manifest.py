# SPDX-License-Identifier: AGPL-3.0-only

"""Lake manifest records (V-01, V-08) and the index of which Parquet files are live.

Three kinds of write-once JSON records describe the lake; a Parquet file is visible only through them:

- **Pull** (``_manifest/source=…/stream=…/account=…/pull=<pulled_at>-<uuid>.json``, P1.04): one connector
  pull, its files, content hash and status (``written`` / ``unchanged`` with ``same_as`` / ``empty``).
- **Compaction** (``_manifest/source=…/stream=…/account=…/compact=<at>-<uuid>.json``, P1.15): the files of
  one closed month merged into one new file (``compact=<at>-<uuid>.parquet`` in the month folder). It names
  the files it replaces; their rows, provenance columns included, are all in the new file, except the rows
  of never-visible versions when it was run with ``versions`` (``thinned`` names the pulls that lost rows).
- **Retention** (``_retention/retention=<at>-<uuid>.json``, P1.15): files deleted under the user's retention
  policy, the V-01 exception; the record holds names and counts, never content (``meta.retention_log``).
- **Erasure** (``_retention/erasure=<at>-<uuid>.json``, P7.09): a personal data erasure (``mia purge``), the
  other V-01 exception. Each affected live file is replaced by a new file without the erased rows
  (``erase=<at>-<uuid>-<n>.parquet`` in the same month folder; none when no row is left) and deleted; files no
  record keeps live that held erased rows are deleted. Names and counts only, never content.

``LakeIndex`` derives the live files: the files of every pull and every compaction, minus the files a later
compaction replaced and the files a retention record removed; a file an erasure rewrote stands for its
replacement. Pull records are never rewritten, so a pull whose month was compacted or erased still lists its
original paths; readers go through the index.
"""

import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from pathlib import Path
from typing import Any, Final, Literal

MANIFEST_DIR: Final = "_manifest"
RETENTION_DIR: Final = "_retention"

Status = Literal["written", "unchanged", "empty"]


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
    store_app_ref: str | None = None
    """The one store app a per-app pull read (Play package, Apple app id; P14.03); ``None`` for an
    account-wide pull and for records written before the field existed (the key is then absent)."""
    data_start: date | None = None
    data_end: date | None = None
    """The oldest and newest ``source_date`` of the rows the pull delivered (P14.15): what the data covers,
    unlike the requested window. ``None`` for an empty pull, a stream without ``source_date`` (snapshots)
    and records written before the fields existed (the keys are then absent; ``meta.pulls`` fills those
    from the Parquet statistics of their files, ``mia.warehouse.lakemeta``)."""

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {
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
        if self.store_app_ref is not None:
            out["store_app_ref"] = self.store_app_ref
        if self.data_start is not None:
            out["data_start"] = self.data_start.isoformat()
        if self.data_end is not None:
            out["data_end"] = self.data_end.isoformat()
        return out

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
            store_app_ref=data.get("store_app_ref"),
            data_start=day(data.get("data_start")),
            data_end=day(data.get("data_end")),
        )


@dataclass(frozen=True)
class CompactionRecord:
    compaction_id: str
    source: str
    stream: str
    account_id: str
    month: str
    compacted_at: datetime
    file: LakeFile
    replaces: tuple[str, ...]
    """Lake-relative paths of the files merged into ``file`` (pull files or an earlier compaction file)."""
    pull_ids: tuple[str, ...]
    """The pulls whose rows ``file`` holds."""
    versions: bool
    """True when never-visible versions were dropped (``mia compact --versions``)."""
    dropped_rows: int
    thinned: tuple[str, ...]
    """Pulls that lost rows to ``versions``; such a pull is never an ``unchanged`` baseline again."""

    def to_json(self) -> dict[str, Any]:
        return {
            "compaction_id": self.compaction_id,
            "source": self.source,
            "stream": self.stream,
            "account_id": self.account_id,
            "month": self.month,
            "compacted_at": self.compacted_at.isoformat(),
            "file": self.file.__dict__,
            "replaces": list(self.replaces),
            "pull_ids": list(self.pull_ids),
            "versions": self.versions,
            "dropped_rows": self.dropped_rows,
            "thinned": list(self.thinned),
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> "CompactionRecord":
        return cls(
            compaction_id=data["compaction_id"],
            source=data["source"],
            stream=data["stream"],
            account_id=data["account_id"],
            month=data["month"],
            compacted_at=datetime.fromisoformat(data["compacted_at"]),
            file=LakeFile(**data["file"]),
            replaces=tuple(data["replaces"]),
            pull_ids=tuple(data["pull_ids"]),
            versions=data["versions"],
            dropped_rows=data["dropped_rows"],
            thinned=tuple(data["thinned"]),
        )


@dataclass(frozen=True)
class RetentionRecord:
    """One retention deletion (V-01 exception): what was removed and why, never the removed content."""

    retention_id: str
    at: datetime
    reason: str
    """``retention``: the user's retention setting (erasures are ``ErasureRecord``)."""
    setting: str
    months_kept: int
    source: str
    stream: str
    account_id: str
    months: tuple[str, ...]
    files: tuple[str, ...]
    rows: int
    bytes: int

    def to_json(self) -> dict[str, Any]:
        return {
            "retention_id": self.retention_id,
            "at": self.at.isoformat(),
            "reason": self.reason,
            "setting": self.setting,
            "months_kept": self.months_kept,
            "source": self.source,
            "stream": self.stream,
            "account_id": self.account_id,
            "months": list(self.months),
            "files": list(self.files),
            "rows": self.rows,
            "bytes": self.bytes,
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> "RetentionRecord":
        return cls(
            retention_id=data["retention_id"],
            at=datetime.fromisoformat(data["at"]),
            reason=data["reason"],
            setting=data["setting"],
            months_kept=data["months_kept"],
            source=data["source"],
            stream=data["stream"],
            account_id=data["account_id"],
            months=tuple(data["months"]),
            files=tuple(data["files"]),
            rows=data["rows"],
            bytes=data["bytes"],
        )


@dataclass(frozen=True)
class Rewrite:
    """One lake file an erasure replaced."""

    replaced: str
    """Lake-relative path of the file that held erased rows (deleted)."""
    file: LakeFile | None
    """The new file with the remaining rows; None when no row was left."""
    source: str
    stream: str
    account_id: str
    pull_ids: tuple[str, ...]
    """The pulls whose rows the replaced file held: they lost rows and are never an ``unchanged`` baseline."""
    rows_removed: int

    def to_json(self) -> dict[str, Any]:
        return {
            "replaced": self.replaced,
            "file": self.file.__dict__ if self.file else None,
            "source": self.source,
            "stream": self.stream,
            "account_id": self.account_id,
            "pull_ids": list(self.pull_ids),
            "rows_removed": self.rows_removed,
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> "Rewrite":
        return cls(
            replaced=data["replaced"],
            file=LakeFile(**data["file"]) if data["file"] else None,
            source=data["source"],
            stream=data["stream"],
            account_id=data["account_id"],
            pull_ids=tuple(data["pull_ids"]),
            rows_removed=data["rows_removed"],
        )


@dataclass(frozen=True)
class ErasureRecord:
    """One personal data erasure (V-01 exception): the files it rewrote or deleted and counts, no content."""

    erasure_id: str
    at: datetime
    setting: str
    """What triggered it: ``mia purge --user-key`` or the suppression list after a restore."""
    rewrites: tuple[Rewrite, ...]
    deleted: tuple[str, ...]
    """Files no record keeps live (a compaction replaced them) that held erased rows; deleted."""
    months: tuple[str, ...]
    rows: int
    """Rows erased from live files."""
    bytes: int
    """Bytes of the replaced and deleted files."""

    def to_json(self) -> dict[str, Any]:
        return {
            "erasure_id": self.erasure_id,
            "at": self.at.isoformat(),
            "setting": self.setting,
            "rewrites": [w.to_json() for w in self.rewrites],
            "deleted": list(self.deleted),
            "months": list(self.months),
            "rows": self.rows,
            "bytes": self.bytes,
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> "ErasureRecord":
        return cls(
            erasure_id=data["erasure_id"],
            at=datetime.fromisoformat(data["at"]),
            setting=data["setting"],
            rewrites=tuple(Rewrite.from_json(w) for w in data["rewrites"]),
            deleted=tuple(data["deleted"]),
            months=tuple(data["months"]),
            rows=data["rows"],
            bytes=data["bytes"],
        )


def _load(root: Path, pattern: str) -> list[dict[str, Any]]:
    if not root.is_dir():
        return []
    return [json.loads(p.read_text(encoding="utf-8")) for p in root.rglob(pattern)]


@dataclass(frozen=True)
class LakeIndex:
    """Every committed record of a lake and the live files they imply."""

    lake: Path
    pulls: tuple[PullRecord, ...]
    """Oldest first, by (``pulled_at``, ``pull_id``)."""
    compactions: tuple[CompactionRecord, ...] = field(default=())
    """Oldest first, by (``compacted_at``, ``compaction_id``)."""
    retentions: tuple[RetentionRecord, ...] = field(default=())
    erasures: tuple[ErasureRecord, ...] = field(default=())
    """Oldest first, by (``at``, ``erasure_id``)."""

    @classmethod
    def read(cls, lake: Path) -> "LakeIndex":
        manifest = lake / MANIFEST_DIR
        pulls = sorted(
            (PullRecord.from_json(d) for d in _load(manifest, "pull=*.json")),
            key=lambda r: (r.pulled_at, r.pull_id),
        )
        compactions = sorted(
            (CompactionRecord.from_json(d) for d in _load(manifest, "compact=*.json")),
            key=lambda c: (c.compacted_at, c.compaction_id),
        )
        retentions = sorted(
            (RetentionRecord.from_json(d) for d in _load(lake / RETENTION_DIR, "retention=*.json")),
            key=lambda r: (r.at, r.retention_id),
        )
        erasures = sorted(
            (ErasureRecord.from_json(d) for d in _load(lake / RETENTION_DIR, "erasure=*.json")),
            key=lambda e: (e.at, e.erasure_id),
        )
        return cls(lake, tuple(pulls), tuple(compactions), tuple(retentions), tuple(erasures))

    def superseded(self) -> frozenset[str]:
        """Paths a compaction replaced (their rows live on in the compaction file)."""
        return frozenset(p for c in self.compactions for p in c.replaces)

    def removed(self) -> frozenset[str]:
        """Paths deleted by a retention record."""
        return frozenset(p for r in self.retentions for p in r.files)

    def _gone(self) -> frozenset[str]:
        return self.superseded() | self.removed()

    def rewritten(self) -> Mapping[str, LakeFile | None]:
        """Path an erasure replaced -> its replacement (None: no row was left)."""
        return {w.replaced: w.file for e in self.erasures for w in e.rewrites}

    @staticmethod
    def _current(f: LakeFile, rewritten: Mapping[str, LakeFile | None]) -> LakeFile | None:
        """``f`` after every erasure that rewrote it."""
        current: LakeFile | None = f
        seen: set[str] = set()
        while current is not None and current.path in rewritten and current.path not in seen:
            seen.add(current.path)
            current = rewritten[current.path]
        return current

    def _live(
        self, f: LakeFile, gone: frozenset[str], rewritten: Mapping[str, LakeFile | None]
    ) -> LakeFile | None:
        if f.path in gone:
            return None
        current = self._current(f, rewritten)
        return current if current is not None and current.path not in gone else None

    def live_pull_files(self, record: PullRecord) -> tuple[LakeFile, ...]:
        gone, rewritten = self._gone(), self.rewritten()
        return tuple(g for f in record.files if (g := self._live(f, gone, rewritten)) is not None)

    def live_files_by_pull(self, records: Iterable[PullRecord]) -> dict[str, tuple[LakeFile, ...]]:
        """``live_pull_files`` of many records, with the compaction and erasure lookups built once."""
        gone, rewritten = self._gone(), self.rewritten()
        return {
            r.pull_id: tuple(g for f in r.files if (g := self._live(f, gone, rewritten)) is not None)
            for r in records
        }

    def live_compactions(self) -> tuple[CompactionRecord, ...]:
        """Live compactions; ``file`` is the erasure replacement when an erasure rewrote it."""
        gone, rewritten = self._gone(), self.rewritten()
        out = []
        for c in self.compactions:
            g = self._live(c.file, gone, rewritten)
            if g is not None:
                out.append(c if g is c.file else replace(c, file=g))
        return tuple(out)

    def live_files(self) -> tuple[LakeFile, ...]:
        """Every Parquet file of the lake that a record lists and nothing replaced or removed."""
        files = [f for r in self.pulls for f in self.live_pull_files(r)]
        files += [c.file for c in self.live_compactions()]
        return tuple(sorted(files, key=lambda f: f.path))

    def listed_paths(self) -> frozenset[str]:
        """Every Parquet path any record names, live or not (a sweep may delete the dead ones)."""
        return frozenset(
            [f.path for r in self.pulls for f in r.files]
            + [c.file.path for c in self.compactions]
            + [w.file.path for e in self.erasures for w in e.rewrites if w.file is not None]
        )

    def lost_rows(self) -> frozenset[str]:
        """Pulls whose rows are no longer all in the lake (retention, erasure, or thinned by ``versions``)."""
        removed = self.removed()
        rewritten = self.rewritten()

        def gone(f: LakeFile) -> bool:
            current = self._current(f, rewritten)
            return f.path in removed or (current is not None and current.path in removed)

        lost = {p for c in self.compactions for p in c.thinned}
        lost |= {p for e in self.erasures for w in e.rewrites if w.rows_removed for p in w.pull_ids}
        lost |= {r.pull_id for r in self.pulls if any(gone(f) for f in r.files)}
        for c in self.compactions:
            if gone(c.file):
                lost |= set(c.pull_ids)
        return frozenset(lost)

    def stream_files(self, pull_ids: Iterable[str]) -> dict[tuple[str, str], set[Path]]:
        """Live files holding the rows of ``pull_ids``, per (source, stream).

        A compaction file holds the rows of complete pulls only, so it belongs to every stream view.
        """
        wanted = set(pull_ids)
        out: dict[tuple[str, str], set[Path]] = {}
        for r in self.pulls:
            if r.pull_id in wanted:
                files = out.setdefault((r.source, r.stream), set())
                files.update(f.absolute(self.lake) for f in self.live_pull_files(r))
        for c in self.live_compactions():
            if wanted & set(c.pull_ids):
                out.setdefault((c.source, c.stream), set()).add(c.file.absolute(self.lake))
        return out


__all__ = [
    "MANIFEST_DIR",
    "RETENTION_DIR",
    "CompactionRecord",
    "ErasureRecord",
    "LakeFile",
    "LakeIndex",
    "PullRecord",
    "RetentionRecord",
    "Rewrite",
    "Status",
]
