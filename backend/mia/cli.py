# SPDX-License-Identifier: AGPL-3.0-only

"""The ``mia`` command line, run inside the container: ``docker exec mia mia <command>``.

Commands so far: ``rotate-key`` (P1.02). ``init``, ``backup``, ``restore``, ``doctor``, ``demo`` and
``rebuild-warehouse`` arrive with their tasks. Output names key ids and paths only, never key material
or a credential value.
"""

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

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
    return parser


def main(argv: Sequence[str] | None = None, *, store: RecordStore | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command == "rotate-key":
            return _rotate_key(args, store if store is not None else _open_record_store(args.data_dir))
    except (MasterKeyError, VaultError, MigrationError, OSError) as exc:
        detail = exc.strerror if isinstance(exc, OSError) and exc.strerror else str(exc)
        print(f"mia {args.command}: {detail}", file=sys.stderr)
        return 1
    return 2  # unreachable: argparse rejects unknown commands


if __name__ == "__main__":
    sys.exit(main())
