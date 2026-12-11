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

A row matches an id when one of its **personal id values** equals the id exactly: no case folding, no
partial or similar ids (V-07). Any other value that happens to be equal (a campaign id, a country, a
custom attribute, a timestamp) is another record's data and never matches (P7 review rx: over-matching is
data loss, U-04). A value is a personal id value when its own field names a personal id
(``personal_id_field``), or it is the id held by such a field, at any depth:

- columns, struct fields, list elements and map entries (an element has the name of its list);
- a name/value pair (a struct, a map entry, a JSON object, or a row with ``name`` and ``value`` columns such
  as a RevenueCat customer attribute): ``value`` is named by the pair's ``key`` or ``name``
  (``$idfv``, ``user_id``);
- the id held by a personal id field is the scalar itself, every element of its list, or, for an object
  (a struct, a JSON object), only its id value child (``ID_VALUE_FIELDS``: ``value``, ``id``, GA4's
  ``string_value``/``int_value``), again at any depth. The object's other children are its metadata
  (``updated_at_ms``, flags, sources) and are not ids unless their own name is one (P7 review rx2: a
  subscriber attribute's ``updated_at_ms`` equal to another person's numeric user key is not an id);
- a raw JSON payload in a string value (``extra_columns``, ``fields_json``, a subscriber attribute object):
  it is parsed and its keys name its values the same way; an id reported as a JSON number counts as text.

An integer leaf (an Arrow integer column, struct field or list element) under a personal mark is an id as
its decimal text (GA4's ``int_value`` of a ``user_id`` parameter, a numeric ``user_id`` column, P7.17); an
integer leaf without one (a timestamp, a count, an id's metadata such as ``set_timestamp_micros``) never is.

The provenance columns are not personal and are never matched.

**A pull beside an erasure** (P17 review r1, r2). ``person_purge`` erases inside the running service while
pulls run. A pull holds ``list_lock`` shared from its read of the list until its manifest is committed
(``pull_lock``); the erasure holds it exclusive from its identity step (the warehouse rebuild and the link
scan) until the new ids are on the list (``erasure_lock``). So the erasure waits for every running pull,
its link scan sees each one's rows (an alias a running pull is the first to report is found and erased
too), and every pull that starts later drops the erased ids. A gate taken before the list lock (``flock``
on the lake's manifest folder) keeps new pulls out while an erasure waits, so a stream of overlapping pulls
cannot hold it off.

**Never waited for on the event loop** (P17 root cause). The erasure holds the lock for a warehouse rebuild
and a link scan, and connectors call ``LakeWriter.write_pull`` synchronously from their async pulls on the
service's event loop: a blocking wait there would stop every panel, MCP and ``/healthz`` request until the
erasure ends. So an async pull takes the lock with ``pull_admission`` before its connector runs: it waits
by polling without blocking (``flock`` with ``LOCK_NB`` and ``asyncio.sleep``), holds the lock shared for
the whole pull (download included, so the erasure also waits for a pull that is still downloading) and
marks it held in a context variable, which every ``write_pull`` of that pull reads instead of locking
again. A ``write_pull`` on an event loop thread without an admission never waits either: it takes the lock
without blocking or raises ``PullLockBusyError`` (a transient error; the scheduler retries the job later).
"""

import asyncio
import fcntl
import hashlib
import json
import os
import re
from collections.abc import AsyncIterator, Collection, Iterator
from contextlib import asynccontextmanager, contextmanager, nullcontext, suppress
from contextvars import ContextVar
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Final

import pyarrow as pa
import pyarrow.compute as pc

ERASURE_DIR: Final = "erasure"
SUPPRESSION_FILE: Final = "suppression.json"
_SALT: Final = b"mia-erasure-v1\x00"
_GATE_DIR: Final = "_manifest"  # mia.lake.manifest.MANIFEST_DIR: a folder every lake has
_POLL_FIRST: Final = 0.05
_POLL_MAX: Final = 1.0
_NOT_PERSONAL: Final = frozenset(
    {"source", "stream", "account_id", "pulled_at", "pull_id", "source_revision"}
)
PERSONAL_ID_FIELDS: Final = frozenset(
    {
        # device and advertising ids
        "idfa", "idfv", "gaid", "adid", "gps_adid", "gps_ad_id", "fire_adid", "oaid", "imei", "android_id",
        "android_app_set_id", "advertising_id", "amazon_advertising_id", "amazon_fire_id", "vendor_id",
        # attribution, analytics and messaging SDK ids of one install or person
        "appsflyer_id", "apps_flyer_id", "adjust_id", "adjust_adid", "tenjin_id", "onesignal_id",
        "clevertap_id", "mparticle_id", "airship_channel_id", "braze_alias_name", "user_pseudo_id",
        # contact details a source may use as the user key
        "email", "email_address", "user_email", "phone", "phone_number",
        # RevenueCat aliases and transfers of an app user id; MIA's own user key columns
        "aliases", "alias_key", "transferred_from", "transferred_to", "rc_last_seen_app_user_id_alias",
        "user_key", "original_user_key",
    }
)  # fmt: skip
"""Field names (``field_name`` form) that hold a person's or an install's id."""
PERSONAL_ID_SUFFIXES: Final = (
    ("user", "id"),
    ("customer", "id"),
    ("subscriber", "id"),
    ("profile", "id"),
    ("device", "id"),
    ("distinct", "id"),
    ("alias", "id"),
    ("app", "instance", "id"),
)
"""A field name ending in these words names a personal id too (``customer_user_id``, ``kochava_device_id``,
``Subscriber ID``, the plural ``user_ids``); ``ad_id``, ``instance_id`` or ``developer_id`` do not."""
ID_VALUE_FIELDS: Final = frozenset({"value", "id", "string_value", "int_value"})
"""The children (``field_name`` form) of an object under a personal id field that hold its id; the other
children are the id's metadata."""
_CAMEL: Final = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_SEPARATORS: Final = re.compile(r"[^a-z0-9]+")
_JSON_START: Final = r"^\s*[\[{]"
_MAX_DEPTH: Final = 64
_PLAIN: Final = re.compile(r"[A-Za-z0-9_.:@+\-]+")
_Leaf = tuple[Any, list[int], Any]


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


class PullLockBusyError(RuntimeError):
    """A pull on the event loop found the erasure list locked (an erasure is running): it does not wait on
    the loop. A transient error: the scheduler retries the job later."""


@dataclass
class _Admission:
    folder: str
    active: bool = True


_ADMITTED: ContextVar[tuple[_Admission, ...]] = ContextVar("mia_pull_admitted", default=())


def _key(data_dir: Path) -> str:
    return os.path.realpath(data_dir)


def _admitted(data_dir: Path) -> bool:
    """Whether this context runs inside a ``pull_admission`` of ``data_dir`` that still holds the lock."""
    key = _key(data_dir)
    return any(a.active and a.folder == key for a in _ADMITTED.get())


def _on_event_loop() -> bool:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return False
    return True


@contextmanager
def list_lock(data_dir: Path, *, exclusive: bool = False) -> Iterator[None]:
    """An advisory ``flock`` on the lake folder (no lock file): a running pull holds it shared, a change of
    the list exclusive (module docstring). It holds across processes and threads (one descriptor each)."""
    fd = _lock_wait(data_dir / "lake", fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH)
    try:
        yield
    finally:
        os.close(fd)  # closing the descriptor releases the lock


def _open_dir(path: Path) -> int:
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return os.open(path, os.O_RDONLY | os.O_DIRECTORY)


def _lock_now(path: Path, mode: int) -> int | None:
    """A descriptor of the folder ``path`` holding a ``flock`` in ``mode``, or None at once when another
    descriptor holds a lock that conflicts (never waits)."""
    fd = _open_dir(path)
    try:
        fcntl.flock(fd, mode | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        return None
    except BaseException:
        os.close(fd)
        raise
    return fd


def _lock_wait(path: Path, mode: int) -> int:
    """A descriptor of the folder ``path`` holding a ``flock`` in ``mode``; waits for it (off the loop)."""
    fd = _open_dir(path)
    try:
        fcntl.flock(fd, mode)
    except BaseException:
        os.close(fd)
        raise
    return fd


def _gate_path(data_dir: Path) -> Path:
    """The gate (module docstring): a pull passes it, an erasure holds it exclusive."""
    return data_dir / "lake" / _GATE_DIR


def _take_pull_lock(data_dir: Path, *, wait: bool) -> int | None:
    """The lake folder's descriptor holding the pull's shared lock, taken through the gate; ``wait=False``:
    None at once when an erasure waits or runs."""
    if not wait:
        gate = _lock_now(_gate_path(data_dir), fcntl.LOCK_EX)
        if gate is None:
            return None
        try:
            return _lock_now(data_dir / "lake", fcntl.LOCK_SH)
        finally:
            os.close(gate)
    gate = _lock_wait(_gate_path(data_dir), fcntl.LOCK_EX)  # waits while an erasure waits or runs
    try:
        return _lock_wait(data_dir / "lake", fcntl.LOCK_SH)
    finally:
        os.close(gate)


@contextmanager
def pull_lock(data_dir: Path) -> Iterator[None]:
    """Held by ``LakeWriter.write_pull`` from its read of the list until its manifest is committed (module
    docstring). Inside a ``pull_admission`` it is held already; on an event loop thread it never waits."""
    if _admitted(data_dir):
        yield
        return
    on_loop = _on_event_loop()
    fd = _take_pull_lock(data_dir, wait=not on_loop)
    if fd is None:
        raise PullLockBusyError("an erasure is running; the pull is written after it (retry later)")
    try:
        yield
    finally:
        os.close(fd)


@asynccontextmanager
async def pull_admission(data_dir: Path) -> AsyncIterator[None]:
    """Held by an async pull (a scheduled job, an agent's GA4 report) around its whole connector call: the
    lock ``write_pull`` needs, waited for without blocking the event loop (module docstring)."""
    if _admitted(data_dir):
        yield
        return
    delay = _POLL_FIRST
    while (fd := _take_pull_lock(data_dir, wait=False)) is None:
        await asyncio.sleep(delay)  # an erasure waits or runs: poll, the loop serves everything else
        delay = min(delay * 2, _POLL_MAX)
    admission = _Admission(_key(data_dir))
    token = _ADMITTED.set((*_ADMITTED.get(), admission))
    try:
        yield
    finally:
        admission.active = False  # a task the pull started and left running does not count as admitted
        with suppress(ValueError):  # the generator was closed in another context
            _ADMITTED.reset(token)
        os.close(fd)


@contextmanager
def erasure_lock(data_dir: Path) -> Iterator[None]:
    """Held by an erasure from its identity step until its ids are on the list (``add_suppression`` with
    ``held=True``): no pull runs meanwhile (module docstring). Taken in a worker thread, never on the loop."""
    gate = _lock_wait(_gate_path(data_dir), fcntl.LOCK_EX)
    try:
        with list_lock(data_dir, exclusive=True):
            yield
    finally:
        os.close(gate)


def add_suppression(data_dir: Path, hashes: Collection[str], *, held: bool = False) -> frozenset[str]:
    """Add ``hashes`` to the list (tmp → fsync → rename); returns the whole list. ``held``: the caller holds
    ``erasure_lock`` already."""
    with nullcontext() if held else list_lock(data_dir, exclusive=True):  # no pull is running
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


# --- personal id values of a table at any depth -----------------------------------------------------------


@lru_cache(maxsize=4096)
def field_name(name: str) -> str:
    """``name`` in snake case: ``Customer User ID``, ``customerUserId`` and ``$customer_user_id`` are all
    ``customer_user_id``."""
    return _SEPARATORS.sub("_", _CAMEL.sub("_", name).lower()).strip("_")


@lru_cache(maxsize=4096)
def personal_id_field(name: str) -> bool:
    """Whether a field (column, struct field, JSON key, attribute name) ``name`` holds a personal id."""
    norm = field_name(name)
    if norm in PERSONAL_ID_FIELDS:
        return True
    words = tuple(norm.split("_"))
    if words[-1] == "ids":  # a list of ids: ``user_ids``, ``device_ids``
        words = (*words[:-1], "id")
    return any(words[-len(suffix) :] == suffix for suffix in PERSONAL_ID_SUFFIXES)


@lru_cache(maxsize=4096)
def id_value_field(name: str) -> bool:
    """Whether the child ``name`` of an object under a personal id field holds the id (ID_VALUE_FIELDS)."""
    return field_name(name) in ID_VALUE_FIELDS


def _either(a: Any, b: Any) -> Any:
    """The union of two personal marks: True, False or a boolean array with one flag per element."""
    if a is True or b is True:
        return True
    if a is False:
        return b
    if b is False:
        return a
    return pc.or_(a, b)


def _pair_mask(children: list[tuple[str, Any]]) -> Any:
    """For a name/value pair: the elements whose ``key`` or ``name`` names a personal id (for ``value``)."""
    named = dict(children)
    if "value" not in named:
        return False
    mask: Any = False
    for label in ("key", "name"):
        arr = named.get(label)
        if arr is None:
            continue
        if pa.types.is_dictionary(arr.type):
            arr = arr.dictionary_decode()
        if not (pa.types.is_string(arr.type) or pa.types.is_large_string(arr.type)):
            continue
        personal = [v for v in pc.unique(arr).to_pylist() if v is not None and personal_id_field(v)]
        if personal:
            mask = _either(mask, pc.fill_null(pc.is_in(arr, value_set=pa.array(personal, arr.type)), False))
    return mask


def _fields(children: list[tuple[str, Any]], rows: list[int], personal: Any) -> Iterator[_Leaf]:
    """The leaves of an object's (a struct's, a row's) children: under a personal mark only its id value
    children inherit the mark, the others are its metadata."""
    pair = _pair_mask(children)
    for name, arr in children:
        mark = _either(personal if id_value_field(name) else False, personal_id_field(name))
        if name == "value":
            mark = _either(mark, pair)
        yield from _leaves(arr, rows, mark)


def _leaves(arr: Any, rows: list[int], personal: Any) -> Iterator[_Leaf]:
    """Every string leaf of ``arr``, and every integer leaf under a personal mark as its decimal text: its
    values, the table row and the personal mark of each value."""
    kind = arr.type
    if pa.types.is_dictionary(kind):
        yield from _leaves(arr.dictionary_decode(), rows, personal)
    elif pa.types.is_string(kind) or pa.types.is_large_string(kind):
        yield arr, rows, personal
    elif pa.types.is_integer(kind):  # P7.17: an id sent as a number (GA4 ``int_value``, an integer id column)
        if personal is not False:  # an unmarked integer (a timestamp, a count, metadata) is never an id
            yield arr.cast(pa.string()), rows, personal
    elif pa.types.is_struct(kind):
        yield from _fields([(kind.field(i).name, c) for i, c in enumerate(arr.flatten())], rows, personal)
    elif pa.types.is_map(kind):  # a map is a list of key/value pairs
        entry = pa.struct([pa.field("key", kind.key_type, nullable=False), pa.field("value", kind.item_type)])
        yield from _leaves(arr.cast(pa.list_(entry)), rows, personal)
    elif pa.types.is_list(kind) or pa.types.is_large_list(kind):
        parents = pc.list_parent_indices(arr)
        mark = personal if isinstance(personal, bool) else personal.take(parents)
        yield from _leaves(pc.list_flatten(arr), [rows[p] for p in parents.to_pylist()], mark)


def _columns(table: pa.Table | pa.RecordBatch) -> list[tuple[str, Any]]:
    out = []
    for name in table.column_names:
        if name in _NOT_PERSONAL:
            continue
        column = table.column(name)
        out.append((name, column.combine_chunks() if isinstance(column, pa.ChunkedArray) else column))
    return out


def personal_leaves(table: pa.Table | pa.RecordBatch) -> Iterator[_Leaf]:
    """Every string leaf of ``table`` but the provenance columns, and every personal integer leaf as text:
    (values, row index of each value, personal mark: True, False or one flag per value). A row is one
    name/value pair too (``name``, ``value``)."""
    return _fields(_columns(table), list(range(table.num_rows)), False)


def string_leaves(table: pa.Table | pa.RecordBatch) -> Iterator[tuple[Any, list[int]]]:
    """Every string value of ``table`` but the provenance columns, and every personal integer value as text:
    (values, row index of each value)."""
    for values, rows, _ in personal_leaves(table):
        yield values, rows


def _parse(text: str) -> Any:
    try:
        return json.loads(text)
    except (ValueError, RecursionError):
        return None


def _json_ids(value: Any, personal: bool, out: set[str], depth: int = 0) -> None:
    """Add the personal id values of the parsed JSON ``value`` to ``out`` (module docstring)."""
    if depth > _MAX_DEPTH:
        return
    if isinstance(value, str):
        if personal:
            out.add(value)
        if value.lstrip()[:1] in ("{", "["):  # a JSON document inside a JSON string
            _json_ids(_parse(value), personal, out, depth + 1)
    elif isinstance(value, bool) or value is None:
        return
    elif isinstance(value, int):
        if personal:
            out.add(str(value))
    elif isinstance(value, list):
        for item in value:
            _json_ids(item, personal, out, depth + 1)
    elif isinstance(value, dict):
        label = value.get("key", value.get("name"))
        pair = "value" in value and isinstance(label, str) and personal_id_field(label)
        for key, item in value.items():
            name = str(key)
            mark = (personal and id_value_field(name)) or personal_id_field(name) or (pair and key == "value")
            _json_ids(item, mark, out, depth + 1)


def _payload_ids(
    values: Any, personal: Any, needles: Collection[str] | None
) -> Iterator[tuple[int, frozenset[str]]]:
    """(index, personal id values) of every JSON payload among ``values`` that holds one; with ``needles``
    only the payloads whose text contains one of them are parsed."""
    looks: Any = pc.fill_null(pc.match_substring_regex(values, _JSON_START), False)
    where = pc.indices_nonzero(looks)
    if len(where) == 0:
        return
    texts = values.take(where).to_pylist()
    marks = [personal] * len(texts) if isinstance(personal, bool) else personal.take(where).to_pylist()
    parsed: dict[tuple[str, bool], frozenset[str]] = {}
    for i, text, mark in zip(where.to_pylist(), texts, marks, strict=True):
        if needles is not None and not any(n in text for n in needles):
            continue
        key = (text, bool(mark))
        found = parsed.get(key)
        if found is None:
            out: set[str] = set()
            _json_ids(_parse(text), bool(mark), out)
            found = parsed[key] = frozenset(out)
        if found:
            yield i, found


def hashed_values(table: pa.Table | pa.RecordBatch, hashes: Collection[str]) -> set[str]:
    """The personal id values of ``table`` whose hash is in ``hashes``, also inside JSON payloads (recovers
    erased ids from a re-pulled batch or a restored lake)."""
    found: set[str] = set()
    if not hashes or table.num_rows == 0:
        return found
    suppressed = set(hashes)
    for values, _, personal in personal_leaves(table):
        if personal is not False:
            plain = values if personal is True else values.filter(personal)
            found.update(
                v for v in pc.unique(plain).to_pylist() if v is not None and id_hash(v) in suppressed
            )
        for _, ids in _payload_ids(values, personal, None):
            found.update(v for v in ids if id_hash(v) in suppressed)
    return found


def matching_rows(table: pa.Table | pa.RecordBatch, ids: Collection[str]) -> set[int]:
    """Row indices of ``table`` with one of ``ids`` as a personal id value, also inside a JSON payload."""
    hit: set[int] = set()
    wanted = sorted({i for i in ids if i})
    if not wanted or table.num_rows == 0:
        return hit
    value_set = pa.array(wanted, pa.string())
    targets = set(wanted)
    # an id of these characters reads the same inside JSON text: payloads without it need no parsing
    needles = wanted if all(_PLAIN.fullmatch(i) for i in wanted) else None
    for values, rows, personal in personal_leaves(table):
        typed = values.cast(pa.string()) if pa.types.is_large_string(values.type) else values
        if personal is not False:
            found: Any = pc.fill_null(pc.is_in(typed, value_set=value_set), False)
            if personal is not True:
                found = pc.and_(found, personal)
            hit.update(rows[i] for i in pc.indices_nonzero(found).to_pylist())
        for i, payload_ids in _payload_ids(typed, personal, needles):
            if payload_ids & targets:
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
    "ID_VALUE_FIELDS",
    "PERSONAL_ID_FIELDS",
    "PERSONAL_ID_SUFFIXES",
    "SUPPRESSION_FILE",
    "PullLockBusyError",
    "add_suppression",
    "drop_suppressed",
    "erasure_lock",
    "field_name",
    "hashed_values",
    "id_hash",
    "id_value_field",
    "load_suppression",
    "matching_rows",
    "personal_id_field",
    "personal_leaves",
    "pull_admission",
    "pull_lock",
    "row_values",
    "string_leaves",
    "suppression_path",
]
