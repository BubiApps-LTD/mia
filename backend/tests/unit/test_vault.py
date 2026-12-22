# SPDX-License-Identifier: AGPL-3.0-only

"""Vault (P1.01, S-01): envelope encryption, master key file and the Secret type."""

import base64
import dataclasses
import logging
import os
import pickle
import stat
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from mia.vault import (
    MASTER_KEY_ENV,
    REDACTED,
    MasterKey,
    MasterKeyError,
    MasterKeySource,
    MemoryRecordStore,
    Redactor,
    SealedRecord,
    Secret,
    Vault,
    VaultError,
    load_master_key,
    open_record,
    seal,
    unwrap_data_key,
)
from mia.vault.envelope import NONCE_BYTES

# --- envelope ---------------------------------------------------------------------------------------


def test_each_record_has_its_own_data_key_and_nonces() -> None:
    master = MasterKey.generate()
    a, b = seal("r", Secret("same value"), master), seal("r", Secret("same value"), master)
    assert a.ciphertext != b.ciphertext
    assert a.wrapped_key != b.wrapped_key
    assert unwrap_data_key(a, master) != unwrap_data_key(b, master)
    assert a.wrapped_key[:NONCE_BYTES] != b.wrapped_key[:NONCE_BYTES]


def test_layers_are_aes_256_gcm_with_the_documented_layout() -> None:
    master = MasterKey.generate()
    record = seal("conn/1", Secret("v"), master)
    data_key = unwrap_data_key(record, master)
    assert len(data_key) == 32
    assert len(record.wrapped_key) == NONCE_BYTES + 32 + 16
    plain = AESGCM(data_key).decrypt(
        record.ciphertext[:NONCE_BYTES], record.ciphertext[NONCE_BYTES:], b"mia-vault/v1/value\0conn/1"
    )
    assert plain == b"v"
    assert record.key_id == master.key_id


def test_wrong_master_key_does_not_open() -> None:
    record = seal("r", Secret("v"), MasterKey.generate())
    other = MasterKey.generate()
    with pytest.raises(VaultError, match="wrapped by master key"):
        open_record(record, other)
    with pytest.raises(VaultError, match="cannot unwrap"):
        open_record(dataclasses.replace(record, key_id=other.key_id), other)


@pytest.mark.parametrize("field", ["wrapped_key", "ciphertext"])
def test_tampering_is_detected(field: str) -> None:
    master = MasterKey.generate()
    record = seal("r", Secret("value"), master)
    blob = bytearray(getattr(record, field))
    blob[-1] ^= 1
    if field == "wrapped_key":
        tampered = dataclasses.replace(record, wrapped_key=bytes(blob))
    else:
        tampered = dataclasses.replace(record, ciphertext=bytes(blob))
    with pytest.raises(VaultError):
        open_record(tampered, master)


def test_sealed_parts_are_bound_to_their_record() -> None:
    master = MasterKey.generate()
    a, b = seal("a", Secret("A"), master), seal("b", Secret("B"), master)
    with pytest.raises(VaultError):
        open_record(dataclasses.replace(a, record_id="b"), master)
    with pytest.raises(VaultError):
        open_record(dataclasses.replace(a, ciphertext=b.ciphertext), master)


def test_unknown_format_version_is_refused() -> None:
    master = MasterKey.generate()
    record = dataclasses.replace(seal("r", Secret("v"), master), version=99)
    with pytest.raises(VaultError, match="version"):
        open_record(record, master)


def test_vault_put_get_delete() -> None:
    store = MemoryRecordStore()
    vault = Vault(MasterKey.generate(), store, Redactor())
    vault.put("x", "üñíçødé ✓")
    assert vault.exists("x")
    assert vault.get("x").reveal() == "üñíçødé ✓"
    vault.put("x", Secret("second"))
    assert vault.get("x").reveal() == "second"
    assert store.record_ids() == ["x"]
    assert vault.delete("x")
    assert not vault.exists("x")
    with pytest.raises(VaultError, match="no secret"):
        vault.get("x")
    with pytest.raises(VaultError, match="record id"):
        vault.put("", "v")


def test_vault_registers_values_with_its_redactor() -> None:
    master, store = MasterKey.generate(), MemoryRecordStore()
    on_put, on_get = Redactor(), Redactor()
    Vault(master, store, on_put).put("x", "put-value-123")
    Vault(master, store, on_get).get("x")
    assert on_put.redact("a put-value-123 b") == f"a {REDACTED} b"
    assert on_get.redact("put-value-123") == REDACTED


def test_sealed_record_repr_has_no_ciphertext() -> None:
    record = seal("r", Secret("v"), MasterKey.generate())
    assert repr(record) == f"SealedRecord(record_id='r', key_id='{record.key_id}', version=1)"
    assert isinstance(record, SealedRecord)


# --- master key ------------------------------------------------------------------------------------


def test_first_start_generates_a_0400_key_file_then_reuses_it(tmp_path: Path) -> None:
    path = tmp_path / "secrets" / "mia_master_key"
    first = load_master_key(path, environ={})
    assert first.source is MasterKeySource.GENERATED
    assert first.generated
    assert stat.S_IMODE(path.stat().st_mode) == 0o400
    assert len(path.read_bytes()) == 32
    second = load_master_key(path, environ={})
    assert second.source is MasterKeySource.FILE
    assert not second.generated
    assert second.key == first.key
    assert second.key.key_id == first.key.key_id


def test_key_id_is_stable_and_distinct() -> None:
    raw = os.urandom(32)
    assert MasterKey(raw).key_id == MasterKey(raw).key_id
    assert MasterKey(raw).key_id != MasterKey.generate().key_id
    assert MasterKey(raw).key_id.startswith("mk_")


def test_no_create_without_a_key(tmp_path: Path) -> None:
    with pytest.raises(MasterKeyError, match="no master key"):
        load_master_key(tmp_path / "k", environ={}, create=False)
    assert not (tmp_path / "k").exists()


@pytest.mark.parametrize("size", [0, 16, 31, 33, 44])
def test_a_key_file_of_the_wrong_size_is_refused(tmp_path: Path, size: int) -> None:
    path = tmp_path / "k"
    path.write_bytes(b"\1" * size)
    with pytest.raises(MasterKeyError, match="exactly 32"):
        load_master_key(path, environ={})


def test_a_world_readable_key_file_warns(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    path = tmp_path / "k"
    path.write_bytes(os.urandom(32))
    path.chmod(0o644)
    with caplog.at_level(logging.WARNING, logger="mia.vault"):
        load_master_key(path, environ={})
    assert "0400" in caplog.text


def test_a_key_path_that_is_a_directory_is_refused(tmp_path: Path) -> None:
    with pytest.raises(MasterKeyError):
        load_master_key(tmp_path, environ={})


def test_environment_key_is_accepted_with_a_warning(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    raw = os.urandom(32)
    env = {MASTER_KEY_ENV: base64.b64encode(raw).decode()}
    with caplog.at_level(logging.WARNING, logger="mia.vault"):
        loaded = load_master_key(tmp_path / "k", environ=env)
    assert loaded.source is MasterKeySource.ENVIRONMENT
    assert loaded.key == MasterKey(raw)
    assert MASTER_KEY_ENV in caplog.text
    assert not (tmp_path / "k").exists()


def test_the_key_file_wins_over_the_environment(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    path = tmp_path / "k"
    raw = os.urandom(32)
    path.write_bytes(raw)
    path.chmod(0o400)
    env = {MASTER_KEY_ENV: base64.b64encode(os.urandom(32)).decode()}
    with caplog.at_level(logging.WARNING, logger="mia.vault"):
        loaded = load_master_key(path, environ=env)
    assert loaded.key == MasterKey(raw)
    assert "ignored" in caplog.text


@pytest.mark.parametrize("value", ["not base64!", base64.b64encode(b"short").decode()])
def test_a_malformed_environment_key_is_refused(tmp_path: Path, value: str) -> None:
    with pytest.raises(MasterKeyError, match="base64"):
        load_master_key(tmp_path / "k", environ={MASTER_KEY_ENV: value})


def test_an_unwritable_location_fails_clearly(tmp_path: Path) -> None:
    parent = tmp_path / "ro"
    parent.mkdir()
    parent.chmod(0o500)
    try:
        if os.access(parent, os.W_OK):
            pytest.skip("running as a user that ignores directory permissions")
        with pytest.raises(MasterKeyError, match="cannot create"):
            load_master_key(parent / "k", environ={})
    finally:
        parent.chmod(0o700)


def test_master_key_prints_only_its_id() -> None:
    key = MasterKey.generate()
    assert repr(key) == f"MasterKey(key_id={key.key_id!r})"
    assert key.material().hex() not in repr(key)
    with pytest.raises(TypeError):
        pickle.dumps(key)


# --- Secret and Redactor ---------------------------------------------------------------------------


def test_secret_never_renders_its_value() -> None:
    secret = Secret("hunter2-value")
    via_format = "<{}>".format  # str.format, not an f-string
    for text in (str(secret), repr(secret), f"{secret}", f"{secret!r}", via_format(secret), f"{secret:>40}"):
        assert "hunter2" not in text
    assert secret.reveal() == "hunter2-value"
    assert secret == Secret("hunter2-value")
    assert secret != Secret("other")
    with pytest.raises(TypeError):
        pickle.dumps(secret)
    with pytest.raises(TypeError):
        hash(secret)
    with pytest.raises(TypeError):
        Secret(b"bytes")  # type: ignore[arg-type]


def test_redactor_matches_encoded_forms_and_short_values_only_plainly() -> None:
    redactor = Redactor()
    redactor.register("s3cr3t-token-value")
    redactor.register("abc")
    for form in (
        "s3cr3t-token-value",
        b"s3cr3t-token-value".hex(),
        base64.b64encode(b"xx s3cr3t-token-value").decode(),
    ):
        assert "s3cr3t" not in redactor.redact(f"<{form}>")
        assert REDACTED in redactor.redact(f"<{form}>")
    assert redactor.redact("abc") == REDACTED
    assert redactor.redact(base64.b64encode(b"abc").decode()) == "YWJj"
    redactor.clear()
    assert redactor.redact("abc") == "abc"
