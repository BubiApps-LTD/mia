# SPDX-License-Identifier: AGPL-3.0-only

"""Credential vault (S-01): envelope encryption, master key file, secret type and log redaction."""

from mia.vault.envelope import (
    MemoryRecordStore,
    RecordStore,
    SealedRecord,
    Vault,
    VaultError,
    open_record,
    seal,
    unwrap_data_key,
)
from mia.vault.master import (
    DEFAULT_MASTER_KEY_PATH,
    MASTER_KEY_ENV,
    LoadedMasterKey,
    MasterKey,
    MasterKeyError,
    MasterKeySource,
    load_master_key,
)
from mia.vault.redact import REDACTED, REDACTOR, Redactor, install_log_redaction, uninstall_log_redaction
from mia.vault.secret import Secret

__all__ = [
    "DEFAULT_MASTER_KEY_PATH",
    "MASTER_KEY_ENV",
    "REDACTED",
    "REDACTOR",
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
    "install_log_redaction",
    "load_master_key",
    "open_record",
    "seal",
    "uninstall_log_redaction",
    "unwrap_data_key",
]
