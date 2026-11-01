# SPDX-License-Identifier: AGPL-3.0-only

"""The erasure suppression list and row matching on personal ids (P7.09; V-01 exception).

``mia purge --user-key`` (``mia.lake.erasure``) erases every record of one person. The ids it erased (the
user key and the ids the identity links tie to it) are kept as salted SHA-256 hashes, never as text, in
``<data dir>/erasure/suppression.json``:

- the lake writer drops every delivered row that carries one of them, so a re-pull of the same window does
  not ingest the record again (``drop_suppressed``);
- after a restore of a backup taken before the purge, ``mia.lake.erasure.reapply_suppression`` erases them
  once more ("suppress on restore").

The list lives next to the lake, not in it, so a restore of an older lake does not take it back; a restore
keeps the union of the current list and the backup's list (P10.05).

A row matches an id when one of its string values, at any depth (struct fields, list elements, map
entries), equals the id exactly, or contains it as a JSON string (``"<id>"``, a raw payload column). Only
exact values count: no case folding, no partial or similar ids (V-07). The provenance columns are not
personal and are never matched.
"""

import hashlib
import json
import os
from collections.abc import Collection, Iterator
from pathlib import Path
from typing import Any, Final

import pyarrow as pa
import pyarrow.compute as pc

ERASURE_DIR: Final = "erasure"
SUPPRESSION_FILE: Final = "suppression.json"
_SALT: Final = b"mia-erasure-v1\x00"
_NOT_PERSONAL: Final = frozenset(
    {"source", "stream", "account_id", "pulled_at", "pull_id", "source_revision"}
)


def id_hash(value: str) -> str:
    """The suppression hash of one id."""
    return hashlib.sha256(_SALT + value.encode("utf-8")).hexdigest()


def suppression_path(data_dir: Path) -> Path:
    return data_dir / ERASURE_DIR / SUPPRESSION_FILE


def load_suppression(data_dir: Path) -> frozenset[str]:
    """The suppressed id hashes of the data folder (empty when nobody was erased)."""
    path = suppression_path(data_dir)
    if not path.is_file():
        return frozenset()
    data = json.loads(path.read_text(encoding="utf-8"))
    return frozenset(data.get("hashes", []))


def add_suppression(data_dir: Path, hashes: Collection[str]) -> frozenset[str]:
    """Add ``hashes`` to the list (tmp → fsync → rename); returns the whole list."""
    merged = load_suppression(data_dir) | frozenset(hashes)
    folder = data_dir / ERASURE_DIR
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    final = folder / SUPPRESSION_FILE
    tmp = folder / f".{SUPPRESSION_FILE}.tmp"
    with tmp.open("w", encoding="utf-8") as fh:
        json.dump({"version": 1, "hashes": sorted(merged)}, fh)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, final)
    return merged


# --- string values of a table at any depth ---------------------------------------------------------------


def _leaves(arr: Any, rows: list[int]) -> Iterator[tuple[Any, list[int]]]:
    """Every string leaf of ``arr`` with the table row of each of its elements."""
    kind = arr.type
    if pa.types.is_dictionary(kind):
        yield from _leaves(arr.dictionary_decode(), rows)
    elif pa.types.is_string(kind) or pa.types.is_large_string(kind):
        yield arr, rows
    elif pa.types.is_struct(kind):
        for child in arr.flatten():
            yield from _leaves(child, rows)
    elif pa.types.is_list(kind) or pa.types.is_large_list(kind) or pa.types.is_map(kind):
        parents = pc.list_parent_indices(arr).to_pylist()
        yield from _leaves(pc.list_flatten(arr), [rows[p] for p in parents])


def string_leaves(table: pa.Table | pa.RecordBatch) -> Iterator[tuple[Any, list[int]]]:
    """The personal-candidate string values of ``table``: (values, row index of each value)."""
    rows = list(range(table.num_rows))
    for name in table.column_names:
        if name in _NOT_PERSONAL:
            continue
        column = table.column(name)
        arr = column.combine_chunks() if isinstance(column, pa.ChunkedArray) else column
        yield from _leaves(arr, rows)


def hashed_values(table: pa.Table | pa.RecordBatch, hashes: Collection[str]) -> set[str]:
    """The string values of ``table`` whose hash is in ``hashes`` (recovers erased ids after a restore)."""
    found: set[str] = set()
    if not hashes:
        return found
    for values, _ in string_leaves(table):
        for v in pc.unique(values).to_pylist():
            if v is not None and id_hash(v) in hashes:
                found.add(v)
    return found


def matching_rows(table: pa.Table | pa.RecordBatch, ids: Collection[str]) -> set[int]:
    """Row indices of ``table`` holding one of ``ids`` exactly, or as a JSON string inside a value."""
    hit: set[int] = set()
    wanted = sorted(i for i in ids if i)
    if not wanted or table.num_rows == 0:
        return hit
    value_set = pa.array(wanted, pa.string())
    for values, rows in string_leaves(table):
        typed = values.cast(pa.string()) if pa.types.is_large_string(values.type) else values
        matches: Any = pc.fill_null(pc.is_in(typed, value_set=value_set), False)
        for mark in wanted:
            quoted: Any = pc.fill_null(pc.match_substring(typed, json.dumps(mark, ensure_ascii=False)), False)
            matches = pc.or_(matches, quoted)
        for i, m in enumerate(matches.to_pylist()):
            if m:
                hit.add(rows[i])
    return hit


def drop_suppressed(batch: pa.RecordBatch, hashes: Collection[str]) -> pa.RecordBatch:
    """``batch`` without the rows that carry a suppressed id (a re-pull never ingests an erased record)."""
    if not hashes or batch.num_rows == 0:
        return batch
    ids = hashed_values(batch, hashes)
    rows = matching_rows(batch, ids)
    if not rows:
        return batch
    return batch.filter(pa.array([i not in rows for i in range(batch.num_rows)]))


def row_values(table: pa.Table, rows: Collection[int]) -> set[str]:
    """Every string value of the given rows."""
    wanted = set(rows)
    out: set[str] = set()
    for values, owners in string_leaves(table):
        for i, v in enumerate(values.to_pylist()):
            if v is not None and owners[i] in wanted:
                out.add(v)
    return out


__all__ = [
    "ERASURE_DIR",
    "SUPPRESSION_FILE",
    "add_suppression",
    "drop_suppressed",
    "hashed_values",
    "id_hash",
    "load_suppression",
    "matching_rows",
    "row_values",
    "string_leaves",
    "suppression_path",
]
