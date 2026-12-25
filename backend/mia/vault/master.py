# SPDX-License-Identifier: AGPL-3.0-only

"""Master key: load from its own file, or generate it on first start (S-01).

- The key is 32 random bytes in a file separate from the data folder. Its path (P21.01):
  ``MIA_MASTER_KEY_PATH`` when set; else the Docker secret ``/run/secrets/mia_master_key`` when it exists;
  else ``/keys/mia_master_key`` on the key volume. ``deploy/compose.yaml`` and ``install.sh`` keep the file
  secret; the key volume is the one-line ``docker run`` path (P21.09, ADR-0062). A secret path that is a
  directory stops the start ("not a regular file"); MIA never falls through to the key volume then. A
  missing file is created with mode ``0400`` (exclusive create, no symlink follow); the result says so, so
  the panel can show the one-time backup warning. On the key volume a key is generated only when
  ``/keys`` is a mount point, so a key never lands silently in the container's own layer (lost with
  ``docker rm``); a key file there that is a symbolic link is refused.
- ``MIA_MASTER_KEY`` (base64 of the 32 bytes) is accepted only when no key file exists, and always
  with a warning. The key file wins when both are present.
- ``key_id`` is derived from the key, so a wrapped data key names the master key that opened it
  (rotation, P1.02). Nothing here logs or raises with key material in it.
"""

import base64
import binascii
import enum
import hashlib
import hmac
import logging
import os
import secrets
import sqlite3
import stat
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final, NoReturn

from mia.vault.redact import REDACTOR

log = logging.getLogger("mia.vault")

KEY_BYTES: Final = 32
DEFAULT_MASTER_KEY_PATH: Final = Path("/run/secrets/mia_master_key")
MASTER_KEY_ENV: Final = "MIA_MASTER_KEY"
# Overrides the master key file location (default: the Docker secret); full app settings arrive in P1.14.
MASTER_KEY_PATH_ENV: Final = "MIA_MASTER_KEY_PATH"
# Read by compose.yaml on the host (which file it mounts as the secret); only named in messages here.
MASTER_KEY_FILE_ENV: Final = "MIA_MASTER_KEY_FILE"
FILE_MODE: Final = 0o400
KEY_FILE_NAME: Final = "mia_master_key"
# The key volume (P21.01): `docker run … -v mia-keys:/keys`; the Dockerfile creates it 0700, owner 10001.
DEFAULT_KEYS_DIR: Final = Path("/keys")
RUNTIME_UID: Final = 10001


class MasterKeyError(RuntimeError):
    """The master key is missing, unreadable or malformed (the message never contains key material)."""


class MasterKeyUnreadable(MasterKeyError):  # noqa: N818 - names the state (P24.78)
    """The key file exists but this process may not read it (EACCES/EPERM, P24.78).

    Carries the path, the file's owner uid and permission bits from its stat; never key material.
    """

    def __init__(self, path: Path, owner_uid: int, mode: int, reason: str) -> None:
        super().__init__(f"cannot read the master key file {path}: {reason}")
        self.path = path
        self.owner_uid = owner_uid
        self.mode = stat.S_IMODE(mode)


class MasterKeySource(enum.StrEnum):
    FILE = "file"
    GENERATED = "generated"
    ENVIRONMENT = "environment"


class KeyLocation(enum.StrEnum):
    """Where the key came from, for ``mia doctor`` and ``system_doctor`` (never key material)."""

    SECRET_FILE = "secret file"  # noqa: S105 (a label, not a password)
    VOLUME = "key volume"
    ENVIRONMENT = "environment"
    PATH = "key file"  # MIA_MASTER_KEY_PATH or an explicit --key-file


def _is_mount(path: Path) -> bool:
    return os.path.ismount(path)


@dataclass(frozen=True)
class KeyLocations:
    """The two default places of the key; injectable so tests need no real mount."""

    secret_path: Path = DEFAULT_MASTER_KEY_PATH
    keys_dir: Path = DEFAULT_KEYS_DIR
    is_mount: Callable[[Path], bool] = field(default=_is_mount)

    @property
    def volume_path(self) -> Path:
        return self.keys_dir / KEY_FILE_NAME

    def location_of(self, path: Path) -> KeyLocation:
        if path == self.secret_path:
            return KeyLocation.SECRET_FILE
        if path == self.volume_path:
            return KeyLocation.VOLUME
        return KeyLocation.PATH


DEFAULT_LOCATIONS: Final = KeyLocations()


class MasterKey:
    """A 32-byte AES-256 key and its public ``key_id``. Prints only the id."""

    __slots__ = ("_key", "key_id")

    def __init__(self, key: bytes) -> None:
        if len(key) != KEY_BYTES:
            raise MasterKeyError(f"a master key must be exactly {KEY_BYTES} bytes")
        self._key = bytes(key)
        digest = hashlib.sha256(b"mia-master-key-id\0" + self._key).hexdigest()
        self.key_id = "mk_" + digest[:16]

    @classmethod
    def generate(cls) -> "MasterKey":
        return cls(secrets.token_bytes(KEY_BYTES))

    def material(self) -> bytes:
        """Raw key bytes, for the vault's AES-GCM wrapping only."""
        return self._key

    def __repr__(self) -> str:
        return f"MasterKey(key_id={self.key_id!r})"

    __str__ = __repr__

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, MasterKey):
            return NotImplemented
        return hmac.compare_digest(self._key, other._key)

    def __hash__(self) -> int:
        return hash(self.key_id)

    def __reduce__(self) -> NoReturn:
        raise TypeError("a MasterKey cannot be pickled")


@dataclass(frozen=True)
class LoadedMasterKey:
    key: MasterKey
    source: MasterKeySource
    path: Path | None
    location: KeyLocation = KeyLocation.PATH

    @property
    def generated(self) -> bool:
        """True on first start: the caller must show the "back up this key" warning."""
        return self.source is MasterKeySource.GENERATED


def master_key_path(
    environ: Mapping[str, str] | None = None, locations: KeyLocations = DEFAULT_LOCATIONS
) -> Path:
    """The key file: ``MIA_MASTER_KEY_PATH``, else the Docker secret when it exists, else the key volume."""
    env = os.environ if environ is None else environ
    explicit = env.get(MASTER_KEY_PATH_ENV)
    if explicit:
        return Path(explicit)
    secret = locations.secret_path
    # Any secret that exists is the key, a directory too: reading it then stops the start (not a regular
    # file), so a wrong mount never falls through to the key volume (P21.09).
    if secret.exists() or secret.is_symlink():
        return secret
    return locations.volume_path


def _read_regular(path: Path) -> tuple[bytes, int]:
    """Stat and read a key file; a permission refusal raises :class:`MasterKeyUnreadable`."""
    try:
        st = path.stat()
    except OSError as exc:
        raise MasterKeyError(f"cannot read the master key file {path}: {exc.strerror}") from None
    mode = st.st_mode
    if not stat.S_ISREG(mode):
        raise MasterKeyError(f"the master key path {path} is not a regular file")
    try:
        data = path.read_bytes()
    except PermissionError as exc:
        raise MasterKeyUnreadable(path, st.st_uid, mode, exc.strerror or "Permission denied") from None
    except OSError as exc:
        raise MasterKeyError(f"cannot read the master key file {path}: {exc.strerror}") from None
    return data, mode


def read_key_file(path: Path) -> MasterKey:
    data, mode = _read_regular(path)
    if stat.S_IMODE(mode) & 0o077:
        log.warning("master key file %s is accessible to group or others; use mode 0400", path)
    if len(data) != KEY_BYTES:
        raise MasterKeyError(f"the master key file {path} must hold exactly {KEY_BYTES} raw bytes")
    return MasterKey(data)


def unreadable_key_line(exc: MasterKeyUnreadable, location: KeyLocation) -> str:
    """The one startup line for a key file uid 10001 cannot read: file, owner, mode and fix (P24.78).

    MIA knows only the path inside the container: not the host file compose mounts there, nor the name of the
    image it runs from. The line says which file it is in words and holds no command to paste, because one
    built on a guessed path or image can succeed on the wrong file; deployment.md has the commands.
    """
    head = (
        f"MIA cannot start: it runs as uid {RUNTIME_UID} and cannot read the master key file {exc.path} "
        f"(owner uid {exc.owner_uid}, mode {exc.mode:04o})."
    )
    owner = f"uid {RUNTIME_UID} the owner of that file"
    root = "as root in a throwaway container of the image you run MIA with"
    if location is KeyLocation.SECRET_FILE:
        fix = (
            f"It is the key file compose mounts: {KEY_FILE_NAME} beside compose.yaml, or the file "
            f"{MASTER_KEY_FILE_ENV} names. On the host, make {owner}: with sudo, or {root}."
        )
    elif location is KeyLocation.VOLUME:
        fix = f"It is on the volume you mount at {exc.path.parent}. Make {owner}, {root} and the same volume."
    else:
        fix = (
            f"It is the path MIA was given ({MASTER_KEY_PATH_ENV} or --key-file), as MIA sees it; in a "
            f"container the file can have another path on the host. Make {owner}."
        )
    return f"{head} {fix} MIA starts on its next restart."


def preflight_master_key(path: Path, *, locations: KeyLocations = DEFAULT_LOCATIONS) -> None:
    """Stop the process with one line when the key file exists but cannot be read (P24.78).

    Logs the line once at CRITICAL with no traceback and raises ``SystemExit(78)`` (EX_CONFIG), so uvicorn's
    ``--factory`` exits before the lifespan. A missing file and every other key error are left to the
    lifespan's :func:`load_master_key`.
    """
    if not (path.exists() or path.is_symlink()):
        return
    try:
        _read_regular(path)
    except MasterKeyUnreadable as exc:
        log.critical("%s", unreadable_key_line(exc, locations.location_of(path)))
        raise SystemExit(78) from None
    except MasterKeyError:
        return


def write_key_file(path: Path, key: MasterKey) -> None:
    """Create ``path`` holding ``key`` with mode 0400; an existing file or symlink is never overwritten."""
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, FILE_MODE)
    except OSError as exc:
        raise MasterKeyError(f"cannot create the master key file {path}: {exc.strerror}") from None
    try:
        os.write(fd, key.material())
        os.fsync(fd)
    finally:
        os.close(fd)
    os.chmod(path, FILE_MODE)  # the umask may have narrowed it further; make it exact


def _write_new(path: Path) -> MasterKey:
    key = MasterKey.generate()
    write_key_file(path, key)
    return key


def recorded_key_ids(state_file: Path) -> tuple[str, ...]:
    """The master key ids the sealed vault records of a ``state.sqlite`` need; empty without the file.

    Read-only and before any migration, so a start can refuse to generate a key that opens none of them.
    """
    if not state_file.is_file():
        return ()
    try:
        conn = sqlite3.connect(f"file:{state_file}?mode=ro", uri=True)
    except sqlite3.Error:
        return ()
    try:
        rows = conn.execute("SELECT DISTINCT key_id FROM vault_records ORDER BY 1").fetchall()
    except sqlite3.Error:
        return ()
    finally:
        conn.close()
    return tuple(str(r[0]) for r in rows)


def _from_environment(value: str) -> MasterKey:
    try:
        raw = base64.b64decode(value.strip(), validate=True)
    except (binascii.Error, ValueError):
        raw = b""
    if len(raw) != KEY_BYTES:
        raise MasterKeyError(f"{MASTER_KEY_ENV} must be the base64 encoding of {KEY_BYTES} bytes")
    return MasterKey(raw)


def _no_volume(keys_dir: Path) -> MasterKeyError:
    return MasterKeyError(
        f"no master key: mount a volume at {keys_dir} (docker run … -v mia-keys:{keys_dir}) "
        "or give the key as the Docker secret mia_master_key"
    )


def _key_needed(path: Path, key_ids: tuple[str, ...]) -> MasterKeyError:
    return MasterKeyError(
        f"no master key at {path}, but the data folder holds credentials sealed with {', '.join(key_ids)}; "
        "a new key would open none of them, so none is generated. Give MIA the install's key: for "
        "deploy/compose.yaml the file mia_master_key beside compose.yaml (or the file MIA_MASTER_KEY_FILE "
        "names); for the one-line install the key volume, -v mia-keys:/keys "
        "(docs/operations/upgrade-diagnostics.md)"
    )


def _write_in_volume(path: Path, keys_dir: Path) -> MasterKey:
    if not os.access(keys_dir, os.W_OK):
        raise MasterKeyError(
            f"cannot create the master key file {path}: the key volume {keys_dir} is not writable by uid "
            f"{RUNTIME_UID}; give it to the container user: chown {RUNTIME_UID}:{RUNTIME_UID} on the volume "
            f"(for a named volume: docker run --rm --user 0 -v mia-keys:{keys_dir} <image> "
            f"chown {RUNTIME_UID}:{RUNTIME_UID} {keys_dir})"
        )
    return _write_new(path)


def load_master_key(
    path: Path | None = None,
    *,
    environ: Mapping[str, str] | None = None,
    create: bool = True,
    locations: KeyLocations = DEFAULT_LOCATIONS,
    state_file: Path | None = None,
) -> LoadedMasterKey:
    """Load the master key; generate the key file on first start when ``create`` is set.

    ``path`` defaults to :func:`master_key_path`. On the key volume the key is generated only when the
    keys directory is a mount point; elsewhere (an explicit path) as before. With ``state_file`` (the data
    folder's ``state.sqlite``) a key is never generated while sealed vault records there need another key
    (P21 review r1): a new key would open none of the saved credentials.
    """
    env = os.environ if environ is None else environ
    if path is None:
        path = master_key_path(env, locations)
    location = locations.location_of(path)
    env_value = env.get(MASTER_KEY_ENV)
    if env_value:
        # Registered before any parsing so that no later log line can echo it.
        REDACTOR.register(env_value)
    if location is KeyLocation.VOLUME and path.is_symlink():
        raise MasterKeyError(
            f"the master key path {path} is a symbolic link; the key volume needs a plain file"
        )
    if path.exists() or path.is_symlink():
        if env_value:
            log.warning("%s is set but ignored: the master key file %s exists", MASTER_KEY_ENV, path)
        return LoadedMasterKey(read_key_file(path), MasterKeySource.FILE, path, location)
    if env_value:
        key = _from_environment(env_value)
        log.warning(
            "master key taken from the %s environment variable; a 0400 key file is safer", MASTER_KEY_ENV
        )
        return LoadedMasterKey(key, MasterKeySource.ENVIRONMENT, None, KeyLocation.ENVIRONMENT)
    needed = recorded_key_ids(state_file) if create and state_file is not None else ()
    if needed:
        raise _key_needed(path, needed)
    if location is KeyLocation.VOLUME:
        if not locations.is_mount(locations.keys_dir):
            raise _no_volume(locations.keys_dir)
        if not create:
            raise MasterKeyError(f"no master key: {path} does not exist and {MASTER_KEY_ENV} is not set")
        key = _write_in_volume(path, locations.keys_dir)
    else:
        if not create:
            raise MasterKeyError(f"no master key: {path} does not exist and {MASTER_KEY_ENV} is not set")
        key = _write_new(path)
    log.warning("generated a new master key at %s (key_id %s); back it up now", path, key.key_id)
    return LoadedMasterKey(key, MasterKeySource.GENERATED, path, location)
