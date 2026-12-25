# SPDX-License-Identifier: AGPL-3.0-only

"""``mia doctor``: a shareable health report of one installation (docs/operations/upgrade-diagnostics.md).

Checks disk, memory, clock sync, master key access, the state database, DuckDB integrity, the local
backups (P24.09), source statuses, open ports and the bind address. The doctor only reads: it never creates
the master key, never migrates ``state.sqlite`` and opens ``mia.duckdb`` read-only. Every stored credential
is opened once so that the redactor knows it, and the whole report is redacted before it is returned (S-01,
U-08); no credential value, key material or raw error text from a source is printed.
"""

import ctypes
import ctypes.util
import enum
import ipaddress
import json
import os
import shutil
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

from sqlalchemy import Engine, func, select
from sqlalchemy.exc import SQLAlchemyError

from mia import __version__
from mia.backup import BACKUPS_DIR, local_backups
from mia.build import build_id
from mia.connectors.ecb_fx import EcbFxConnector
from mia.datadir import LAYOUT, WAREHOUSE_FILE
from mia.mcp.status import stream_health
from mia.mcp.tokens import DEFAULT_LOCAL_ORIGIN, LocalUrlError, local_origin
from mia.state import (
    STATE_FILE,
    MigrationError,
    SqliteRecordStore,
    create_state_engine,
    current_revision,
)
from mia.state import head_revision as state_head_revision
from mia.state.builtin import BUILTIN_ECB_FX, builtin_pulls_on
from mia.state.schema import connection_streams, connections, jobs
from mia.state.settings import get_setting
from mia.state.setup import MODE_KEY
from mia.vault import (
    MASTER_KEY_ENV,
    REDACTOR,
    KeyLocations,
    MasterKeyError,
    MasterKeyUnreadable,
    Redactor,
    VaultError,
    load_master_key,
    open_record,
    unreadable_key_line,
)
from mia.vault.master import DEFAULT_LOCATIONS
from mia.warehouse import WarehouseState, inspect_warehouse

MIN_FREE_BYTES: Final = 1 << 30  # below 1 GiB free in the data folder the lake writer may fail
MIN_AVAILABLE_MEMORY: Final = 512 << 20
SERVICE_PORT: Final = 8790
_STA_UNSYNC: Final = 0x0040  # adjtimex(2) status bit: the kernel clock is not synchronised


class Status(enum.StrEnum):
    OK = "ok"
    INFO = "info"
    WARN = "warn"
    FAIL = "fail"


@dataclass(frozen=True)
class Check:
    name: str
    status: Status
    detail: str


@dataclass(frozen=True)
class Report:
    version: str
    checks: tuple[Check, ...]
    build: str = ""
    """The build identity (``mia.build.build_id``), P14.05."""
    checked_at: str = ""
    """When the checks ran, ISO UTC with ``Z`` (P24.40): the clock is read once per report."""

    @property
    def failed(self) -> bool:
        return any(c.status is Status.FAIL for c in self.checks)

    def text(self) -> str:
        lines = [
            f"MIA doctor report (version {self.version}, build {self.build}, checked {self.checked_at});"
            " secrets redacted"
        ]
        lines += [f"[{c.status.value:>4}] {c.name}: {c.detail}" for c in self.checks]
        lines.append("result: " + ("FAIL" if self.failed else "OK"))
        return "\n".join(lines)

    def json(self) -> str:
        body = {
            "version": self.version,
            "build": self.build,
            "checked_at": self.checked_at,
            "result": "fail" if self.failed else "ok",
            "checks": [{"name": c.name, "status": c.status.value, "detail": c.detail} for c in self.checks],
        }
        return json.dumps(body, indent=2)


def _size(n: float) -> str:
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if n < 1024 or unit == "TiB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{int(n)} B"
        n /= 1024
    return f"{n:.1f} TiB"  # pragma: no cover


def check_disk(folder: Path) -> Check:
    if not folder.is_dir():
        return Check("disk", Status.FAIL, f"data folder {folder} does not exist (run `mia init`)")
    usage = shutil.disk_usage(folder)
    missing = [name for name in LAYOUT if not (folder / name).is_dir()]
    detail = f"{_size(usage.free)} free of {_size(usage.total)} at {folder}"
    if missing:
        # P14.29: the service start creates the layout, so on a running service a missing folder is damage
        detail += f"; missing folders: {', '.join(missing)} (restart the service or run `mia init`)"
    if usage.free < MIN_FREE_BYTES:
        return Check("disk", Status.FAIL, detail + f"; below the {_size(MIN_FREE_BYTES)} minimum")
    return Check("disk", Status.WARN if missing else Status.OK, detail)


def _cgroup_limit(root: Path) -> int | None:
    try:
        raw = (root / "memory.max").read_text().strip()
    except OSError:
        return None
    return None if raw == "max" or not raw.isdigit() else int(raw)


def check_memory(proc: Path = Path("/proc"), cgroup: Path = Path("/sys/fs/cgroup")) -> Check:
    try:
        fields = dict(
            line.split(":", 1) for line in (proc / "meminfo").read_text().splitlines() if ":" in line
        )
        total = int(fields["MemTotal"].split()[0]) * 1024
        available = int(fields["MemAvailable"].split()[0]) * 1024
    except (OSError, KeyError, ValueError):
        return Check("memory", Status.INFO, "unknown (/proc/meminfo is not readable)")
    detail = f"{_size(available)} available of {_size(total)}"
    limit = _cgroup_limit(cgroup)
    if limit is not None:
        detail += f"; container limit {_size(limit)}"
    if available < MIN_AVAILABLE_MEMORY:
        return Check("memory", Status.WARN, detail + f"; below {_size(MIN_AVAILABLE_MEMORY)}")
    return Check("memory", Status.OK, detail)


class _Timex(ctypes.Structure):
    # struct timex of adjtimex(2); only `status` is read, the padding covers the rest of the struct.
    _fields_ = [
        ("modes", ctypes.c_uint),
        ("offset", ctypes.c_long),
        ("freq", ctypes.c_long),
        ("maxerror", ctypes.c_long),
        ("esterror", ctypes.c_long),
        ("status", ctypes.c_int),
        ("_pad", ctypes.c_byte * 256),
    ]


def kernel_clock_synced() -> bool | None:
    """Whether the kernel reports a synchronised clock (adjtimex, read-only); None when unknown.

    The doctor never asks a time server itself: U-05 allows no outbound call outside a connector.
    """
    name = ctypes.util.find_library("c")
    if name is None:
        return None
    try:
        libc = ctypes.CDLL(name, use_errno=True)
        timex = _Timex()
        state = libc.adjtimex(ctypes.byref(timex))
    except (OSError, AttributeError):
        return None
    if state < 0:
        return None
    return not (timex.status & _STA_UNSYNC)


def check_clock(probe: Callable[[], bool | None] = kernel_clock_synced) -> Check:
    synced = probe()
    if synced is None:
        return Check("clock sync", Status.INFO, "unknown (the kernel clock status is not readable)")
    if not synced:
        return Check(
            "clock sync", Status.WARN, "the host clock is not synchronised; pull windows may be off (UTC)"
        )
    return Check("clock sync", Status.OK, "the host clock is synchronised")


def check_state(path: Path, engine: Engine | None) -> Check:
    if engine is None:
        return Check("state database", Status.FAIL, f"{path} does not exist (run `mia init`)")
    try:
        with engine.connect() as conn:
            verdict = conn.exec_driver_sql("PRAGMA quick_check").scalar()
        current, head = current_revision(engine), state_head_revision()
    except (SQLAlchemyError, MigrationError) as exc:
        return Check("state database", Status.FAIL, f"cannot read {path}: {type(exc).__name__}")
    if verdict != "ok":
        return Check("state database", Status.FAIL, f"integrity check failed for {path}")
    if current != head:
        return Check(
            "state database",
            Status.WARN,
            f"revision {current} is not the head revision {head}; it is upgraded on the next start",
        )
    return Check("state database", Status.OK, f"integrity ok, revision {current}")


def check_master_key(
    key_path: Path,
    store: SqliteRecordStore | None,
    redactor: Redactor,
    environ: Mapping[str, str],
    *,
    locations: KeyLocations = DEFAULT_LOCATIONS,
) -> Check:
    try:
        loaded = load_master_key(key_path, environ=environ, create=False, locations=locations)
    except MasterKeyUnreadable as exc:  # P24.78: the same line the start logs
        line = unreadable_key_line(exc, locations.location_of(key_path))
        return Check("master key", Status.FAIL, line)
    except MasterKeyError as exc:
        return Check("master key", Status.FAIL, str(exc))
    # P21.01: the source (secret file, key volume, environment, key file), never key material.
    where = str(loaded.path) if loaded.path is not None else f"({MASTER_KEY_ENV})"
    detail = f"key {loaded.key.key_id} from the {loaded.location.value} {where}"
    if store is None:
        return Check("master key", Status.WARN, detail + "; stored credentials not checked")
    try:
        ids = store.record_ids()
    except SQLAlchemyError as exc:
        return Check(
            "master key", Status.WARN, detail + f"; stored credentials not readable: {type(exc).__name__}"
        )
    unreadable = []
    for record_id in ids:
        record = store.load(record_id)
        if record is None:
            continue
        try:
            # Opened only so the redactor knows the value; the value itself is never printed.
            redactor.register(open_record(record, loaded.key).reveal())
        except VaultError:
            unreadable.append(record_id)
    if unreadable:
        return Check(
            "master key",
            Status.FAIL,
            detail + f"; {len(unreadable)} of {len(ids)} stored credentials cannot be opened with it",
        )
    return Check("master key", Status.OK, detail + f"; all {len(ids)} stored credentials open")


def check_warehouse(folder: Path) -> Check:
    path = folder / WAREHOUSE_FILE
    found = inspect_warehouse(path)
    if found.state is WarehouseState.MISSING:
        return Check("duckdb", Status.INFO, f"{path} is not built yet (no warehouse run so far)")
    if found.state is WarehouseState.LOCKED:
        return Check("duckdb", Status.INFO, f"{path} is open in the writer process (lock held); not checked")
    if found.state is WarehouseState.UNREADABLE:
        return Check("duckdb", Status.FAIL, f"{path} cannot be opened: {found.error}")
    return Check("duckdb", Status.OK, f"{path} opens read-only, {found.tables} tables")


def check_backups(folder: Path) -> Check:
    """The local backups (P24.09): the newest archive's time, size and name, and how many are kept. No backup
    yet is information, not a failure: the daily backup runs at the first night of the service."""
    found = local_backups(folder)
    if not found:
        return Check("backups", Status.INFO, "No backup yet")
    newest = found[0]
    info = newest.stat()
    at = datetime.fromtimestamp(info.st_mtime, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    count = f"{len(found)} local backup{'s' if len(found) != 1 else ''}"
    return Check(
        "backups",
        Status.OK,
        f"last backup {at} ({_size(info.st_size)}), {newest.name}; {count} in {folder / BACKUPS_DIR}",
    )


def check_sources(engine: Engine | None, now: datetime | None = None) -> Check:
    """The current health of every stream (P14.16): the shared stream health of ``sync_status`` and the
    overviews (``mia.mcp.status.stream_health``), not every failed job ever.

    A failing pull, a held stream and an open gap whose gap fill fails warn, naming the stream; a connection
    whose credential was rejected or removed warns once with its status and its stopped streams, which are
    not counted ok (P15.07); a pull that
    stopped only because nothing was bound is a binding wait (P11.51), not a failure. Lifetime job counts
    are one info part (history, not health). Only error kinds are printed, never a source's error text."""
    if engine is None:
        return Check("sources", Status.INFO, "not checked (state database unavailable)")
    try:
        health = stream_health(engine, now=now or datetime.now(UTC))
    except SQLAlchemyError as exc:
        return Check("sources", Status.FAIL, f"cannot read the job queue: {type(exc).__name__}")
    if not health.lifetime and not health.held and not health.open_gap_days:
        return Check("sources", Status.INFO, "no source has run yet")
    problems: list[str] = []
    notes: list[str] = []
    for (sid, stream), e in sorted(health.streams.items()):
        name = f"{sid}/{stream}"
        if (sid, stream) in health.failing:
            kind = f", {e['error_kind']}" if e["error_kind"] else ""
            problems.append(
                f"{name}: last pull failed (failed {health.failing[(sid, stream)]} since the last successful "
                f"pull{kind})"
            )
        if e["hold"] is not None:
            problems.append(f"{name}: held ({e['hold']['kind']}) since {e['hold']['held_at']}")
        if e["open_gap_count"]:
            dates = ", ".join(sorted(g["source_date"] for g in e["open_gaps"])[:5])
            failing = [g for g in e["open_gaps"] if g["fill_failing_since"]]
            text = f"{name}: {e['open_gap_count']} open gap day(s) ({dates})"
            if failing:
                oldest = min(failing, key=lambda g: g["fill_failing_since"])
                kind = oldest["last_fill_error_kind"] or "error"
                problems.append(f"{text}, gap fill failing since {oldest['fill_failing_since']}: {kind}")
            else:
                notes.append(text)
    # P15.07: a rejected or disconnected credential stops the connection's streams: one part per connection
    for sid, (status, count) in health.stopped_by_connection().items():
        problems.append(f"connection {sid}: {status}, {count} stream(s) stopped")
    waiting = sorted({sid for sid, _ in health.binding_waits})
    notes += [f"{sid}: waiting for a binding, nothing is pulled" for sid in waiting]
    healthy = sum(1 for e in health.streams.values() if e["health"] == "ok")
    lifetime = ", ".join(f"{k} {v}" for k, v in sorted(health.lifetime.items()))
    parts = [*problems, *notes, f"{healthy} stream(s) ok"]
    if lifetime:
        parts.append(f"lifetime jobs (history, not current health): {lifetime}")
    return Check("sources", Status.WARN if problems else Status.OK, "; ".join(parts))


def check_reference_rates(engine: Engine | None) -> Check:
    """The built-in ECB exchange rates (P14.06): present, not held, and pulled at least once.

    Only the hold's kind is printed, never its source error text."""
    name = "ECB exchange rates"
    if engine is None:
        return Check(name, Status.INFO, "not checked (state database unavailable)")
    try:
        real_source = builtin_pulls_on(engine)
        demo = get_setting(engine, MODE_KEY) == "demo"
        with engine.connect() as conn:
            present = conn.execute(
                select(connections.c.status).where(connections.c.connection_id == BUILTIN_ECB_FX)
            ).scalar_one_or_none()
            done, last = conn.execute(
                select(func.count(), func.max(jobs.c.finished_at)).where(
                    jobs.c.source_id == BUILTIN_ECB_FX,
                    jobs.c.status == "done",
                    jobs.c.kind.in_(("pull", "backfill", "gap_fill")),
                )
            ).one()
            held = (
                conn.execute(
                    select(connection_streams.c.hold_kind).where(
                        connection_streams.c.connection_id == BUILTIN_ECB_FX,
                        connection_streams.c.hold_kind.is_not(None),
                    )
                )
                .scalars()
                .all()
            )
    except SQLAlchemyError as exc:
        return Check(name, Status.FAIL, f"cannot read the built-in connection: {type(exc).__name__}")
    if not real_source:
        # P24.85: whether the pull is off comes from facts, not from the mode: it waits for the first real
        # source. The mode only picks the words: the demo is named on a demo install alone.
        host = ", ".join(sorted(EcbFxConnector().egress_domains))
        if not demo:
            text = (
                "off until the first real source is connected: this install holds no real source yet, so MIA "
                "calls no ECB host"
            )
            if done:
                text += f"; {done} earlier pulls from {host} stay in the lake (last {last})"
            return Check(name, Status.INFO, text)
        if not done:
            return Check(
                name,
                Status.INFO,
                "off: this install holds no real source yet, so MIA calls no ECB host; "
                "demo answers use the demo's sample rates",
            )
        return Check(
            name,
            Status.WARN,
            f"{done} pulls from {host} finished before the demo was chosen (last {last}); their rates "
            "replace the demo's sample rates in core.fx_rates on overlapping days, so demo answers in EUR "
            "may differ from the recordings",
        )
    if present is None:
        return Check(name, Status.INFO, f"{BUILTIN_ECB_FX} is added when the app starts")
    if held:
        return Check(
            name,
            Status.WARN,
            f"{BUILTIN_ECB_FX} is held ({', '.join(sorted(held))}); core.fx_rates gets no new rates",
        )
    if last is None:
        return Check(
            name, Status.WARN, f"{BUILTIN_ECB_FX} has not completed a pull yet; core.fx_rates is empty"
        )
    return Check(name, Status.OK, f"{BUILTIN_ECB_FX} last pull finished at {last}")


def _listening(proc: Path) -> set[tuple[str, int]]:
    """(address, port) pairs in LISTEN state from /proc/net/tcp and tcp6."""
    found: set[tuple[str, int]] = set()
    for name, width in (("tcp", 8), ("tcp6", 32)):
        try:
            lines = (proc / "net" / name).read_text().splitlines()[1:]
        except OSError:
            continue
        for line in lines:
            parts = line.split()
            if len(parts) < 4 or parts[3] != "0A":  # 0A = TCP_LISTEN
                continue
            address, port = parts[1].split(":")
            found.add((_address(address, width), int(port, 16)))
    return found


def _address(hex_addr: str, width: int) -> str:
    raw = bytes.fromhex(hex_addr)
    if width == 8:
        return ".".join(str(b) for b in raw[::-1])
    words = [raw[i : i + 4][::-1] for i in range(0, 16, 4)]
    joined = b"".join(words)
    if joined == bytes(16):
        return "::"
    if joined == bytes(15) + b"\x01":
        return "::1"
    if joined[:12] == bytes(10) + b"\xff\xff":
        return ".".join(str(b) for b in joined[12:])
    return ":".join(joined[i : i + 2].hex() for i in range(0, 16, 2))


def _loopback(address: str) -> bool:
    """127.0.0.0/8 and ::1; _address already turns a mapped ::ffff:127.x into its IPv4 form."""
    try:
        return ipaddress.ip_address(address).is_loopback
    except ValueError:
        return False


def _bind(address: str) -> str:
    return f"[{address}]:{SERVICE_PORT}" if ":" in address else f"{address}:{SERVICE_PORT}"


def check_ports(proc: Path = Path("/proc"), *, local: str = DEFAULT_LOCAL_ORIGIN) -> Check:
    """What listens in the container, led by the panel's host-side address ``MIA_LOCAL_URL`` names (P24.40).

    The doctor sees only this container's sockets, never the host's publish address, so it states the
    configured panel address and the in-container bind without claiming a host exposure. OK when 8790 is
    the only reachable listener; any other listener on 0.0.0.0, :: or the container's own address is a
    WARN (P24.61) saying MIA opened none of them. Loopback listeners (127.0.0.0/8, ::1, ::ffff:127.x)
    are left out (P24.81): no published port reaches them. That removes Docker's embedded DNS, which
    listens on 127.0.0.11 at a random TCP port on every user-defined network.
    """
    listening = _listening(proc)
    service = sorted(addr for addr, port in listening if port == SERVICE_PORT)
    others = sorted({port for addr, port in listening if port != SERVICE_PORT and not _loopback(addr)})
    lead = f"panel address {local.removeprefix('http://')} (MIA_LOCAL_URL: loopback only on the host)"
    if service:
        binds = ", ".join(_bind(a) for a in service)
        detail = (
            f"{lead}; in the container the service listens on {binds}, as expected;"
            " remote access only through the HTTPS public URL"
        )
    else:
        idle = f"nothing listens on {SERVICE_PORT} in this container (the service is not running here)"
        detail = f"{lead}; {idle}"
    if others:
        detail += (
            f"; other listening ports in this container: {', '.join(map(str, others))}."
            f" MIA listens only on {SERVICE_PORT} and opened none of these; if you did not start them,"
            " check what else runs in this container or whether it shares the host network"
        )
        return Check("ports", Status.WARN, detail)
    return Check("ports", Status.OK if service else Status.INFO, detail)


def _local(env: Mapping[str, str]) -> str:
    try:
        return local_origin(env)
    except LocalUrlError as exc:  # create_app refuses to start with it; the doctor still reports
        return str(exc)


def run_doctor(
    folder: Path,
    key_path: Path,
    *,
    environ: Mapping[str, str] | None = None,
    redactor: Redactor = REDACTOR,
    clock_probe: Callable[[], bool | None] = kernel_clock_synced,
    proc: Path = Path("/proc"),
    now: datetime | None = None,
) -> Report:
    checked = (now or datetime.now(UTC)).astimezone(UTC)  # read the clock once (P24.40)
    env = os.environ if environ is None else environ
    path = folder / STATE_FILE
    # create_state_engine would create a missing file; the doctor only opens an existing one.
    engine = create_state_engine(path) if path.is_file() else None
    try:
        state = check_state(path, engine)
        usable = engine if state.status is not Status.FAIL else None
        store = SqliteRecordStore(usable) if usable is not None else None
        checks = (
            check_disk(folder),
            check_memory(proc),
            check_clock(clock_probe),
            check_master_key(key_path, store, redactor, env),
            state,
            check_warehouse(folder),
            check_backups(folder),
            check_sources(usable, checked),
            check_reference_rates(usable),
            check_ports(proc, local=_local(env)),
        )
    finally:
        if engine is not None:
            engine.dispose()
    redacted = tuple(Check(c.name, c.status, redactor.redact(c.detail)) for c in checks)
    return Report(__version__, redacted, build_id(), checked.strftime("%Y-%m-%dT%H:%M:%SZ"))
