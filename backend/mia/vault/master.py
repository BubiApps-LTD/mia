# SPDX-License-Identifier: AGPL-3.0-only

"""Master key: load from its own file, or generate it on first start (S-01).

- The key is 32 random bytes in a file separate from the data folder, by default the Docker secret
  ``/run/secrets/mia_master_key``. A missing file is created with mode ``0400`` (exclusive create, no
  symlink follow); the result says so, so the panel can show the one-time backup warning.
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
import stat
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final, NoReturn

from mia.vault.redact import REDACTOR

log = logging.getLogger("mia.vault")

KEY_BYTES: Final = 32
DEFAULT_MASTER_KEY_PATH: Final = Path("/run/secrets/mia_master_key")
MASTER_KEY_ENV: Final = "MIA_MASTER_KEY"
# Overrides the master key file location (default: the Docker secret); full app settings arrive in P1.14.
MASTER_KEY_PATH_ENV: Final = "MIA_MASTER_KEY_PATH"
FILE_MODE: Final = 0o400


class MasterKeyError(RuntimeError):
    """The master key is missing, unreadable or malformed (the message never contains key material)."""


class MasterKeySource(enum.StrEnum):
    FILE = "file"
    GENERATED = "generated"
    ENVIRONMENT = "environment"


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

    @property
    def generated(self) -> bool:
        """True on first start: the caller must show the "back up this key" warning."""
        return self.source is MasterKeySource.GENERATED


def master_key_path(environ: Mapping[str, str] | None = None) -> Path:
    """The configured key file: ``MIA_MASTER_KEY_PATH`` or the Docker secret default."""
    env = os.environ if environ is None else environ
    return Path(env.get(MASTER_KEY_PATH_ENV) or DEFAULT_MASTER_KEY_PATH)


def read_key_file(path: Path) -> MasterKey:
    try:
        mode = path.stat().st_mode
        data = path.read_bytes()
    except OSError as exc:
        raise MasterKeyError(f"cannot read the master key file {path}: {exc.strerror}") from None
    if not stat.S_ISREG(mode):
        raise MasterKeyError(f"the master key path {path} is not a regular file")
    if stat.S_IMODE(mode) & 0o077:
        log.warning("master key file %s is accessible to group or others; use mode 0400", path)
    if len(data) != KEY_BYTES:
        raise MasterKeyError(f"the master key file {path} must hold exactly {KEY_BYTES} raw bytes")
    return MasterKey(data)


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


def _from_environment(value: str) -> MasterKey:
    try:
        raw = base64.b64decode(value.strip(), validate=True)
    except (binascii.Error, ValueError):
        raw = b""
    if len(raw) != KEY_BYTES:
        raise MasterKeyError(f"{MASTER_KEY_ENV} must be the base64 encoding of {KEY_BYTES} bytes")
    return MasterKey(raw)


def load_master_key(
    path: Path = DEFAULT_MASTER_KEY_PATH,
    *,
    environ: Mapping[str, str] | None = None,
    create: bool = True,
) -> LoadedMasterKey:
    """Load the master key; generate the key file on first start when ``create`` is set."""
    env = os.environ if environ is None else environ
    env_value = env.get(MASTER_KEY_ENV)
    if env_value:
        # Registered before any parsing so that no later log line can echo it.
        REDACTOR.register(env_value)
    if path.exists() or path.is_symlink():
        if env_value:
            log.warning("%s is set but ignored: the master key file %s exists", MASTER_KEY_ENV, path)
        return LoadedMasterKey(read_key_file(path), MasterKeySource.FILE, path)
    if env_value:
        key = _from_environment(env_value)
        log.warning(
            "master key taken from the %s environment variable; a 0400 key file is safer", MASTER_KEY_ENV
        )
        return LoadedMasterKey(key, MasterKeySource.ENVIRONMENT, None)
    if not create:
        raise MasterKeyError(f"no master key: {path} does not exist and {MASTER_KEY_ENV} is not set")
    key = _write_new(path)
    log.warning("generated a new master key at %s (key_id %s); back it up now", path, key.key_id)
    return LoadedMasterKey(key, MasterKeySource.GENERATED, path)
