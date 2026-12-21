# SPDX-License-Identifier: AGPL-3.0-only

"""Credential vault (S-01): envelope encryption, master key file and rotation, secret type, log redaction."""

from mia.vault.envelope import (
    KeyFence,
    MemoryRecordStore,
    RecordStore,
    SealedRecord,
    Vault,
    VaultError,
    fence_refusal,
    open_record,
    seal,
    unwrap_data_key,
)
from mia.vault.master import (
    DEFAULT_KEYS_DIR,
    DEFAULT_MASTER_KEY_PATH,
    MASTER_KEY_ENV,
    MASTER_KEY_PATH_ENV,
    KeyLocation,
    KeyLocations,
    LoadedMasterKey,
    MasterKey,
    MasterKeyError,
    MasterKeySource,
    load_master_key,
    master_key_path,
    read_key_file,
    write_key_file,
)
from mia.vault.redact import REDACTED, REDACTOR, Redactor, install_log_redaction, uninstall_log_redaction
from mia.vault.secret import Secret

__all__ = [
    "DEFAULT_KEYS_DIR",
    "DEFAULT_MASTER_KEY_PATH",
    "MASTER_KEY_ENV",
    "MASTER_KEY_PATH_ENV",
    "REDACTED",
    "REDACTOR",
    "KeyFence",
    "KeyLocation",
    "KeyLocations",
    "LoadedMasterKey",
    "MasterKey",
    "MasterKeyError",
    "MasterKeySource",
    "MemoryRecordStore",
    "RecordStore",
    "Redactor",
    "SealedRecord",
    "Secret",
    "Vault",
    "VaultError",
    "fence_refusal",
    "install_log_redaction",
    "load_master_key",
    "master_key_path",
    "open_record",
    "read_key_file",
    "seal",
    "uninstall_log_redaction",
    "unwrap_data_key",
    "write_key_file",
]
