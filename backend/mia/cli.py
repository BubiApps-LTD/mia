# SPDX-License-Identifier: AGPL-3.0-only

"""The ``mia`` command line, run inside the container: ``docker exec mia mia <command>``.

Commands so far: ``rotate-key`` (P1.02) and ``dev record`` (P1.12, a developer tool that records a
redacted connector fixture). ``init``, ``backup``, ``restore``, ``doctor``, ``demo`` and
``rebuild-warehouse`` arrive with their tasks. Output names key ids and paths only, never key material
or a credential value.
"""

import argparse
import asyncio
import os
import sys
from collections.abc import Sequence
from datetime import date
from pathlib import Path

from mia.connectors.base import ConnectorError, Transport
from mia.connectors.base.recorder import RecordingRefused, record
from mia.connectors.registry import CONNECTORS, ConnectorFactory, connector_by_id
from mia.state import MigrationError, SqliteRecordStore, open_state, state_path
from mia.vault import MasterKeyError, RecordStore, VaultError, master_key_path
from mia.vault.rotate import rotate_key


def _open_record_store(data_dir: str | None) -> RecordStore:
    """The vault records in ``<data dir>/state.sqlite`` (upgraded to the head revision first)."""
    return SqliteRecordStore(open_state(state_path(Path(data_dir) if data_dir else None)))


def _rotate_key(args: argparse.Namespace, store: RecordStore) -> int:
    key_path = Path(args.key_file) if args.key_file else master_key_path()
    result = rotate_key(key_path, store, keep_old=args.keep_old_key)
    print(f"master key rotated: {result.old_key_id} -> {result.new_key_id} ({key_path})")
    print(f"data keys re-wrapped: {result.rewrapped}, already under the new key: {result.already_current}")
    if result.retired_key_path is not None:
        print(f"old key kept for older backups: {result.retired_key_path} (mode 0400)")
    else:
        print("old key discarded: backups made before this rotation can no longer be opened")
    print("back up the new key file now, then restart the service so it loads the new key")
    return 0


def _dev_record(
    args: argparse.Namespace, connectors: Sequence[ConnectorFactory], transport: Transport | None
) -> int:
    try:
        connector = connector_by_id(args.connector, connectors)
    except KeyError as exc:
        print(f"mia dev record: {exc.args[0]}", file=sys.stderr)
        return 1
    start, end = date.fromisoformat(args.start), date.fromisoformat(args.end or args.start)
    if end < start:
        print("mia dev record: --end is before --start", file=sys.stderr)
        return 1
    secret_values = []
    for name in args.secret_env:
        value = os.environ.get(name)
        if not value:
            print(f"mia dev record: environment variable {name} is not set", file=sys.stderr)
            return 1
        secret_values.append(value)
    out = (
        Path(args.out)
        if args.out
        else Path("tests/fixtures/connectors") / connector.id / f"{start}_{end}.json"
    )
    try:
        path = asyncio.run(
            record(connector, start, end, out, secret_values=secret_values, transport=transport)
        )
    except (RecordingRefused, ConnectorError) as exc:
        print(f"mia dev record: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    print(f"fixture written (redacted): {path}")
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="mia", description="MIA maintenance commands.")
    commands = parser.add_subparsers(dest="command", required=True)
    rotate = commands.add_parser(
        "rotate-key", help="re-wrap every stored data key with a new master key (S-01)"
    )
    rotate.add_argument(
        "--key-file", help="master key file (default: $MIA_MASTER_KEY_PATH or /run/secrets/mia_master_key)"
    )
    rotate.add_argument(
        "--keep-old-key",
        action="store_true",
        help="keep the old key next to the key file as <file>.<key_id>.retired so older backups still open",
    )
    rotate.add_argument(
        "--data-dir", help="data folder holding state.sqlite (default: $MIA_DATA_DIR or /data)"
    )
    dev = commands.add_parser("dev", help="developer tools (not used in production)")
    dev_commands = dev.add_subparsers(dest="dev_command", required=True)
    rec = dev_commands.add_parser(
        "record", help="record a connector pull as a redacted test fixture (redaction cannot be turned off)"
    )
    rec.add_argument("connector", help="connector id")
    rec.add_argument("--start", required=True, help="first day of the window (YYYY-MM-DD)")
    rec.add_argument("--end", help="last day of the window (YYYY-MM-DD, default: --start)")
    rec.add_argument(
        "--secret-env",
        action="append",
        default=[],
        metavar="VAR",
        help="environment variable holding a credential value to scrub from the fixture (repeatable)",
    )
    rec.add_argument(
        "--out", help="fixture file (default: tests/fixtures/connectors/<connector>/<start>_<end>.json)"
    )
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    store: RecordStore | None = None,
    connectors: Sequence[ConnectorFactory] = CONNECTORS,
    transport: Transport | None = None,
) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command == "dev" and args.dev_command == "record":
            return _dev_record(args, connectors, transport)
        if args.command == "rotate-key":
            return _rotate_key(args, store if store is not None else _open_record_store(args.data_dir))
    except (MasterKeyError, VaultError, MigrationError, OSError) as exc:
        detail = exc.strerror if isinstance(exc, OSError) and exc.strerror else str(exc)
        print(f"mia {args.command}: {detail}", file=sys.stderr)
        return 1
    return 2  # unreachable: argparse rejects unknown commands


if __name__ == "__main__":
    sys.exit(main())
