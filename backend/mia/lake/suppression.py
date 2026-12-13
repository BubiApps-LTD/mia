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

**A link first reported after the erasure** (P17 review R0-2). The erasure's link scan sees only the links
the lake held then; a pull that starts later (after an offline ``mia purge``, or one whose file was parsed
after the scan) can be the first to report that an erased id has an alias or another id. So the writer
follows the stream's source-reported identity link (``IDENTITY_LINKS``: the raw columns the
``link.user_alias`` relation ``alias`` and ``link.user_identity`` read): when a row reports a suppressed id
in one of those columns, the other usable ids it reports there are the same person's (``drop_linked``); they
are followed from row to row, the rows that carry any of them are dropped, and they are added to the list
(``extend_suppression``) before the pull's manifest is committed, so later pulls drop them too. Pulls hold
the list lock shared, so the file itself is read, merged and replaced under a short exclusive ``flock`` on
the erasure folder (every change of the list takes it) and two pulls never lose each other's ids. Nothing else
links two ids (V-07): a TRANSFER event's ``transferred_from``/``transferred_to`` ids and a subscription's
original purchaser are other people, an equal value in any other column is another record's data, and the
all-zero advertising id identifies nobody. A newly linked id's own links that an earlier batch of the same
pull reported are followed at once (``linked_elsewhere`` over the pull's link columns, P17 review round 1).

**A pull never commits an id on the list** (P17 review r2, root-cause round). The list may grow after a row
was staged (this pull links its id later, or a pull beside it does). The writer keeps the hashes of the ids
of its staged rows (``personal_hashes``: exactly the values ``matching_rows`` matches) and checks them
against the list, and commits its manifest, inside ``frozen_list``: the erasure folder's exclusive lock that
every change of the list takes, so the list cannot grow between the check and the commit. A staged row that
carries an id the list gained is never read back and filtered on the event loop: the pull discards what it
staged and raises ``SuppressedMeanwhileError`` (transient: the job is retried, and the retry drops the row as
delivered, since the id is on the list by then).

**The erasure a pull owes** (P17 review r2). The rows of a newly linked id that the lake already held (an
earlier pull, or a pull beside it that read the list first) and the ids the lake's links tie to it (B linked
to C in an earlier file, then a later file links the erased A to B) are not the writer's to find: it runs on
the event loop and never reads the lake's files. It records the ids as owed (``owe_erasure``: their hashes
in ``erasure/pending.json``, the ids only in this process's memory) before it puts them on the list
(``link_erased``), so a kill between the two never leaves a suppressed id nothing owes, and the service's
publisher runs ``mia.lake.erasure.erase_pending_in_service`` in its worker thread: ``person_purge``'s
erasure seeded with them, following the lake's links too (``mia.lake.erasure.lake_links``). A backup carries
``pending.json`` and a restore keeps the union, like the list.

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
import threading
from collections.abc import AsyncIterator, Callable, Collection, Iterable, Iterator, Mapping
from contextlib import asynccontextmanager, contextmanager, nullcontext, suppress
from contextvars import ContextVar
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Final, TypeGuard

import pyarrow as pa
import pyarrow.compute as pc

ERASURE_DIR: Final = "erasure"
SUPPRESSION_FILE: Final = "suppression.json"
PENDING_FILE: Final = "pending.json"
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
    return _load_file(data_dir, SUPPRESSION_FILE)


class PullLockBusyError(RuntimeError):
    """A pull on the event loop found the erasure list locked (an erasure is running): it does not wait on
    the loop. A transient error: the scheduler retries the job later."""


class SuppressedMeanwhileError(PullLockBusyError):
    """The list gained an id after a row that carries it was staged (this pull linked it later, or a pull
    beside it did): the pull committed nothing and discarded what it staged; its retry drops the row as it
    is delivered (module docstring). Transient, like a busy list."""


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
        return _merge_list(data_dir, hashes)


def link_erased(data_dir: Path, ids: Collection[str]) -> frozenset[str]:
    """Put the ids a running pull found linked to an erased id (``drop_linked``) on the list; returns the
    whole list. They are owed first (``owe_erasure``), then suppressed: a process killed between the two
    leaves an owed id that is not on the list yet, which the owed erasure puts there, never a suppressed id
    whose earlier rows nothing will erase (a retry of the same link finds nothing new to link)."""
    owe_erasure(data_dir, ids)
    return extend_suppression(data_dir, {id_hash(i) for i in ids})


@contextmanager
def frozen_list(data_dir: Path) -> Iterator[frozenset[str]]:
    """The list, read under the erasure folder's exclusive ``flock`` that every change of the list takes:
    it cannot grow until the block ends. A pull checks its staged rows against it and commits its manifest
    inside the block (module docstring); nothing in the block may change the list or the pending file. A
    backup takes no erasure folder lock (P17 review r1) and does not use this block: it links the list
    before ``pending.json``, each file as it is at its link, so the pair stays consistent also when the
    ``erasure/`` folder appears during the backup (P17.43; a pull owes an id before it lists it).

    Without an ``erasure/`` folder there is no list and nothing to freeze: the block yields the empty list
    and creates no folder. The list can only appear through an erasure (which waits for admitted pulls,
    ``erasure_lock``) or through a pull linking an id already on it, so it cannot appear inside the block.

    On an event loop thread it never waits (P17.40): another holder (a list change off the loop) may hold it,
    so the block takes the lock without blocking or raises ``PullLockBusyError``
    (transient: the pull discards what it staged and the scheduler retries it). Off the loop it waits."""
    if not (data_dir / ERASURE_DIR).is_dir():
        yield frozenset()
        return
    if _on_event_loop():
        maybe = _lock_now(data_dir / ERASURE_DIR, fcntl.LOCK_EX)
        if maybe is None:
            raise PullLockBusyError("the erasure list is locked (a backup or a list change); retry later")
        fd = maybe
    else:
        fd = _lock_wait(data_dir / ERASURE_DIR, fcntl.LOCK_EX)
    try:
        yield load_suppression(data_dir)
    finally:
        os.close(fd)


def extend_suppression(data_dir: Path, hashes: Collection[str]) -> frozenset[str]:
    """Add the ids a running pull found linked to an erased id (``drop_linked``); returns the whole list.

    The pull holds the list lock shared, and so may other pulls that extend the list at the same time: the
    file itself is read, merged and replaced under its own short lock (module docstring)."""
    return _merge_list(data_dir, hashes)


def _merge_list(data_dir: Path, hashes: Collection[str]) -> frozenset[str]:
    return _merge_file(data_dir, SUPPRESSION_FILE, hashes, require_file=True)


def _load_file(data_dir: Path, name: str) -> frozenset[str]:
    path = data_dir / ERASURE_DIR / name
    if not path.is_file():
        return frozenset()
    return frozenset(json.loads(path.read_text(encoding="utf-8")).get("hashes", []))


def _merge_file(
    data_dir: Path,
    name: str,
    hashes: Collection[str],
    *,
    remove: Collection[str] = (),
    require_file: bool = False,
) -> frozenset[str]:
    """Merge ``hashes`` into (and take ``remove`` out of) the hash file ``name`` of the erasure folder under
    an exclusive ``flock`` on that folder: held only to read, merge and replace the file, so two writers
    never lose each other's ids. ``require_file``: the file is written even when nothing changed."""
    folder = data_dir / ERASURE_DIR
    fd = _lock_wait(folder, fcntl.LOCK_EX)  # creates the folder (0700)
    try:
        current = _load_file(data_dir, name)
        merged = (current | frozenset(hashes)) - frozenset(remove)
        if merged == current and (not require_file or (folder / name).is_file()):
            return merged
        final = folder / name
        tmp = folder / f".{name}.tmp"
        with tmp.open("w", encoding="utf-8") as fh:
            json.dump({"version": 1, "hashes": sorted(merged)}, fh)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, final)
        return merged
    finally:
        os.close(fd)


# --- the erasure a pull owes for the rows the lake held of an id it linked (P17 review r2) ------------------

_PENDING_IDS: dict[str, str] = {}
"""Hash → id of the owed ids this process linked: the id is never written as text, so the erasure job finds
it here, or by its hash in the lake after a restart (``mia.lake.erasure.recover_ids``)."""
_PENDING_LOCK: Final = threading.Lock()


def pending_path(data_dir: Path) -> Path:
    return data_dir / ERASURE_DIR / PENDING_FILE


def load_pending(data_dir: Path) -> frozenset[str]:
    """The hashes of the ids a pull linked to an erased person whose earlier rows are not erased yet."""
    return _load_file(data_dir, PENDING_FILE)


def owe_erasure(data_dir: Path, ids: Collection[str]) -> None:
    """Record that the rows the lake already holds of ``ids`` (and of the ids the lake links to them) are
    owed an erasure (module docstring): their hashes go to ``erasure/pending.json`` (durable, so a restart
    still owes it), the ids themselves only to this process's memory."""
    wanted = {id_hash(i): i for i in ids}
    if not wanted:
        return
    with _PENDING_LOCK:
        _PENDING_IDS.update(wanted)
    _merge_file(data_dir, PENDING_FILE, wanted)


def add_pending(data_dir: Path, hashes: Collection[str]) -> frozenset[str]:
    """Merge owed hashes into ``erasure/pending.json`` (a restore keeps the union, P17 review r2); returns
    the whole set."""
    return _merge_file(data_dir, PENDING_FILE, hashes) if hashes else load_pending(data_dir)


def pending_ids(hashes: Collection[str]) -> dict[str, str]:
    """Hash → id of the owed ids among ``hashes`` this process still knows as text."""
    with _PENDING_LOCK:
        return {h: _PENDING_IDS[h] for h in hashes if h in _PENDING_IDS}


def settle_pending(data_dir: Path, hashes: Collection[str]) -> None:
    """The erasure owed for ``hashes`` ran: they leave the pending file and this process's memory."""
    with _PENDING_LOCK:
        for h in hashes:
            _PENDING_IDS.pop(h, None)
    if hashes and pending_path(data_dir).is_file():
        _merge_file(data_dir, PENDING_FILE, (), remove=hashes)


# --- source-reported identity links of a raw row (P17 review R0-2) ----------------------------------------


@dataclass(frozen=True)
class IdentityLink:
    """The raw columns of one stream whose ids its source reports as one person's on one record, as the
    identity links the erasure follows read them (``link.user_alias`` relation ``alias``,
    ``link.user_identity``)."""

    columns: tuple[str, ...]
    """String or list-of-string columns: every id they hold on one row is the same person's."""
    attribute_columns: tuple[str, ...] = ()
    """``(name, value)`` columns of a row that is one attribute of the person in ``columns``."""
    attributes: frozenset[str] = frozenset()
    """The attribute names whose value is an id of that person (RevenueCat's ``$idfv``, ``$appsflyerId``)."""
    unless: tuple[str, str] | None = None
    """``(column, value)``: a row with this value links nothing (a RevenueCat ``TEST`` event)."""


_RC_ID_ATTRIBUTES: Final = frozenset(
    {
        "$idfa", "$idfv", "$gpsAdId", "$androidId", "$firebaseAppInstanceId", "$appsflyerId", "$adjustId",
        "$tenjinId", "$kochavaDeviceId", "$mparticleId", "$amplitudeDeviceId", "$amplitudeUserId",
        "$mixpanelDistinctId", "$onesignalId", "$onesignalUserId", "$airshipChannelId", "$clevertapId",
        "$brazeAliasName", "$iterableUserId", "$posthogUserId",
    }
)  # fmt: skip
_MMP_IDS: Final = ("appsflyer_id", "customer_user_id", "idfa", "idfv", "advertising_id", "android_id")
_APPSFLYER_RAW: Final = (
    "installs", "organic_installs", "in_app_events", "organic_in_app_events", "uninstalls", "ad_revenue"
)  # fmt: skip
IDENTITY_LINKS: Final[Mapping[tuple[str, str], IdentityLink]] = {
    # link.user_alias, relation alias. A TRANSFER event's transferred_from / transferred_to ids are other
    # people and are not listed; neither is a REST subscription's original purchaser (original_user_key)
    ("revenuecat", "webhook_events"): IdentityLink(
        ("original_app_user_id", "app_user_id", "aliases"), unless=("event_type", "TEST")
    ),
    ("revenuecat", "transactions"): IdentityLink(
        ("rc_original_app_user_id", "rc_last_seen_app_user_id_alias")
    ),
    # link.user_identity: the ids one record of the source reports together
    ("revenuecat", "customer_attributes"): IdentityLink(
        ("customer_id",), attribute_columns=("name", "value"), attributes=_RC_ID_ATTRIBUTES
    ),
    ("applovin_max", "user_revenue_daily"): IdentityLink(("user_id", "idfv", "idfa")),
    **{("appsflyer", stream): IdentityLink(_MMP_IDS) for stream in _APPSFLYER_RAW},
    ("adjust", "raw_activities"): IdentityLink(("adid", "gps_adid", "idfa", "idfv", "android_id")),
    ("bigquery_bridge", "events"): IdentityLink(("user_pseudo_id", "user_id")),
    ("adapty", "events"): IdentityLink(
        ("profile_id", "customer_user_id", "idfa", "idfv", "advertising_id", "android_id")
    ),
}
"""Raw (source, stream) → the identity link its rows report (``warehouse/sql/link/user_alias.sql`` and
``user_identity.sql`` read the same columns). Nothing else links two ids (V-07)."""


def usable_id(value: object) -> TypeGuard[str]:
    """Whether ``value`` can identify anybody: not empty and not the all-zero advertising id."""
    return isinstance(value, str) and value.strip("0-") != ""


def _record_ids(batch: pa.RecordBatch | pa.Table, link: IdentityLink) -> list[set[str]]:
    """The usable ids each row of ``batch`` reports together under ``link``."""
    names = set(batch.schema.names)
    groups: list[set[str]] = [set() for _ in range(batch.num_rows)]
    for column in link.columns:
        if column not in names:
            continue
        for group, value in zip(groups, batch.column(column).to_pylist(), strict=True):
            group.update(v for v in (value if isinstance(value, list) else [value]) if usable_id(v))
    if link.attribute_columns and names.issuperset(link.attribute_columns):
        label, held = (batch.column(c).to_pylist() for c in link.attribute_columns)
        for group, name, value in zip(groups, label, held, strict=True):
            if name in link.attributes and usable_id(value):
                group.add(value)
    if link.unless is not None and link.unless[0] in names:
        column, value = link.unless
        for group, seen in zip(groups, batch.column(column).to_pylist(), strict=True):
            if seen == value:
                group.clear()
    return groups


def _close(groups: Collection[set[str]], ids: Collection[str]) -> set[str]:
    """The ids ``groups`` tie to one of ``ids``, followed from group to group, without ``ids`` themselves."""
    found = set(ids)
    grown = True
    while grown:
        grown = False
        for group in groups:
            if not group <= found and not group.isdisjoint(found):
                found |= group
                grown = True
    return found - set(ids)


def linked_to(batch: pa.RecordBatch, ids: Collection[str], link: IdentityLink) -> set[str]:
    """The ids ``batch`` reports linked to one of ``ids`` under ``link``, followed from row to row (an alias
    of an alias, as the erasure's link scan follows them), without ``ids`` themselves."""
    return _close([g for g in _record_ids(batch, link) if len(g) > 1], ids)


def link_columns(link: IdentityLink) -> tuple[str, ...]:
    """The raw columns ``link`` reads (its id, attribute and ``unless`` columns)."""
    extra = (link.unless[0],) if link.unless is not None else ()
    return tuple(dict.fromkeys((*link.columns, *link.attribute_columns, *extra)))


def _touching(table: pa.Table | pa.RecordBatch, link: IdentityLink, ids: Collection[str]) -> Any:
    """The rows of ``table`` that hold one of ``ids`` in a column ``link`` reads (a cheap filter before the
    rows are read as Python values)."""
    wanted = pa.array(sorted(ids), pa.string())
    mask: Any = pa.array([False] * table.num_rows)
    for column in (*link.columns, *link.attribute_columns):
        if column not in table.schema.names:
            continue
        held: Any = table.column(column)
        arr: Any = held.combine_chunks() if isinstance(held, pa.ChunkedArray) else held
        if pa.types.is_list(arr.type) or pa.types.is_large_list(arr.type):
            parents = pc.list_parent_indices(arr)
            hit = pc.fill_null(pc.is_in(pc.list_flatten(arr), value_set=wanted), False)
            flags = [False] * table.num_rows
            for row in parents.filter(hit).to_pylist():
                flags[row] = True
            mask = pc.or_(mask, pa.array(flags))
        elif pa.types.is_string(arr.type) or pa.types.is_large_string(arr.type):
            mask = pc.or_(mask, pc.fill_null(pc.is_in(arr.cast(pa.string()), value_set=wanted), False))
    return mask


def linked_elsewhere(
    tables: Callable[[], Iterable[tuple[IdentityLink, pa.Table | pa.RecordBatch]]], ids: Collection[str]
) -> set[str]:
    """The ids the rows of ``tables`` (each with its stream's identity link) report linked to one of ``ids``,
    followed from row to row and from table to table, without ``ids`` themselves (P17 review round 1: a
    link the lake, or an earlier batch of the same pull, held before one of ``ids`` was linked to an erased
    person). ``tables`` is called again for every pass until a pass finds nothing new."""
    found = set(ids)
    if not found:
        return set()
    grown = True
    while grown:
        grown = False
        for link, table in tables():
            if table.num_rows == 0:
                continue
            rows = table.filter(_touching(table, link, found))
            if rows.num_rows == 0:
                continue
            more = _close([g for g in _record_ids(rows, link) if len(g) > 1], found)
            if more:
                found |= more
                grown = True
    return found - set(ids)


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
    only the payloads whose text contains one of them, or a ``\\u`` escape (JSON may spell any character of
    a plain id that way, so the plain text need not contain it, P17.39), are parsed."""
    looks: Any = pc.fill_null(pc.match_substring_regex(values, _JSON_START), False)
    where = pc.indices_nonzero(looks)
    if len(where) == 0:
        return
    texts = values.take(where).to_pylist()
    marks = [personal] * len(texts) if isinstance(personal, bool) else personal.take(where).to_pylist()
    parsed: dict[tuple[str, bool], frozenset[str]] = {}
    for i, text, mark in zip(where.to_pylist(), texts, marks, strict=True):
        if needles is not None and "\\u" not in text and not any(n in text for n in needles):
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


def personal_hashes(table: pa.Table | pa.RecordBatch) -> set[str]:
    """The suppression hash of every personal id value of ``table``, also inside JSON payloads: exactly the
    values ``matching_rows`` matches, so a row of ``table`` holds a suppressed id only when its hash is
    here (the writer checks its staged rows against the list with it)."""
    found: set[str] = set()
    for values, _, personal in personal_leaves(table):
        if personal is not False:
            plain = values if personal is True else values.filter(personal)
            found.update(id_hash(v) for v in pc.unique(plain).to_pylist() if v is not None)
        for _, ids in _payload_ids(values, personal, None):
            found.update(id_hash(v) for v in ids)
    return found


def matching_rows(table: pa.Table | pa.RecordBatch, ids: Collection[str]) -> set[int]:
    """Row indices of ``table`` with one of ``ids`` as a personal id value, also inside a JSON payload."""
    hit: set[int] = set()
    wanted = sorted({i for i in ids if i})
    if not wanted or table.num_rows == 0:
        return hit
    value_set = pa.array(wanted, pa.string())
    targets = set(wanted)
    # an id of these characters reads the same inside JSON text unless escaped as \uXXXX: payloads without
    # it or an escape need no parsing (P17.39: otherwise the writer stages a row its staged-id check rejects)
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
    return drop_linked(batch, hashes, None)[0]


def drop_linked[T: (pa.RecordBatch, pa.Table)](
    batch: T,
    hashes: Collection[str],
    link: IdentityLink | None,
    elsewhere: Callable[[set[str]], set[str]] | None = None,
) -> tuple[T, frozenset[str]]:
    """``batch`` without the rows that carry a suppressed id or an id its rows report linked to one under
    ``link`` (the stream's ``IDENTITY_LINKS`` entry), and those linked ids that are not on the list yet: the
    caller adds them (``extend_suppression``), so a later pull drops them too (module docstring).

    ``elsewhere`` returns the ids that rows outside ``batch`` (the lake, earlier batches of the pull) report
    linked to newly linked ids; they are linked too, and the batch's rows are followed from them again."""
    if not hashes or batch.num_rows == 0:
        return batch, frozenset()
    ids = hashed_values(batch, hashes)
    found: set[str] = set()
    if ids and link is not None:
        groups = [g for g in _record_ids(batch, link) if len(g) > 1]
        new = _close(groups, ids)
        while new:
            found |= new
            if elsewhere is not None:
                found |= elsewhere(new) - ids
            new = _close(groups, ids | found)
    linked = frozenset(found)
    rows = matching_rows(batch, ids | linked)
    if not rows:
        return batch, linked
    return batch.filter(pa.array([i not in rows for i in range(batch.num_rows)])), linked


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
    "IDENTITY_LINKS",
    "ID_VALUE_FIELDS",
    "PENDING_FILE",
    "PERSONAL_ID_FIELDS",
    "PERSONAL_ID_SUFFIXES",
    "SUPPRESSION_FILE",
    "IdentityLink",
    "PullLockBusyError",
    "SuppressedMeanwhileError",
    "add_pending",
    "add_suppression",
    "drop_linked",
    "drop_suppressed",
    "erasure_lock",
    "extend_suppression",
    "field_name",
    "frozen_list",
    "hashed_values",
    "id_hash",
    "id_value_field",
    "link_columns",
    "link_erased",
    "linked_elsewhere",
    "linked_to",
    "load_pending",
    "load_suppression",
    "matching_rows",
    "owe_erasure",
    "pending_ids",
    "pending_path",
    "personal_hashes",
    "personal_id_field",
    "personal_leaves",
    "pull_admission",
    "pull_lock",
    "row_values",
    "settle_pending",
    "string_leaves",
    "suppression_path",
    "usable_id",
]
