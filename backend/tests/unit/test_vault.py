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
    LoadedMasterKey,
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
from mia.vault.master import MASTER_KEY_PATH_ENV, KeyLocation, KeyLocations, master_key_path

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


# --- key volume (P21.01) -----------------------------------------------------------------------------


def _locations(root: Path, *, mounted: bool = True, keys: str = "keys") -> KeyLocations:
    keys_dir = root / keys
    keys_dir.mkdir(mode=0o700, exist_ok=True)
    return KeyLocations(
        secret_path=root / "run" / "secrets" / "mia_master_key",
        keys_dir=keys_dir,
        is_mount=lambda p: mounted and Path(p) == keys_dir,
    )


def _load(locations: KeyLocations, environ: dict[str, str] | None = None) -> LoadedMasterKey:
    env = {} if environ is None else environ
    return load_master_key(master_key_path(env, locations), environ=env, locations=locations)


@pytest.mark.parametrize("keys", ["keys", "schlüssel"])
def test_key_falls_back_to_the_keys_volume(tmp_path: Path, keys: str) -> None:
    locations = _locations(tmp_path, keys=keys)
    volume_key = locations.keys_dir / "mia_master_key"
    # (a) no secret, the keys directory is a mount: a 0400 key is generated there
    assert master_key_path({}, locations) == volume_key
    first = _load(locations)
    assert first.source is MasterKeySource.GENERATED
    assert first.location is KeyLocation.VOLUME
    assert first.path == volume_key
    assert stat.S_IMODE(volume_key.stat().st_mode) == 0o400
    assert len(volume_key.read_bytes()) == 32
    # (b) a second load (a re-created container on the same volume) reuses the same key
    second = _load(locations)
    assert second.source is MasterKeySource.FILE
    assert second.location is KeyLocation.VOLUME
    assert second.key.key_id == first.key.key_id


def test_keys_directory_that_is_not_a_mount_stops_startup(tmp_path: Path) -> None:
    # (c) a key never lands silently in the container's own layer
    locations = _locations(tmp_path, mounted=False)
    with pytest.raises(MasterKeyError) as caught:
        _load(locations)
    keys_dir = locations.keys_dir
    assert str(caught.value) == (
        f"no master key: mount a volume at {keys_dir} (docker run … -v mia-keys:{keys_dir}) "
        "or give the key as the Docker secret mia_master_key"
    )
    assert list(keys_dir.iterdir()) == []


def test_the_default_message_names_slash_keys() -> None:
    locations = KeyLocations(
        secret_path=Path("/nonexistent-secret/mia_master_key"),
        keys_dir=Path("/nonexistent-keys"),
        is_mount=lambda _p: False,
    )
    default = KeyLocations()
    assert default.keys_dir == Path("/keys")
    assert default.secret_path == Path("/run/secrets/mia_master_key")
    with pytest.raises(MasterKeyError, match="mount a volume at /nonexistent-keys"):
        _load(locations)


def test_the_secret_file_wins_over_the_keys_volume(tmp_path: Path) -> None:
    # (d)
    locations = _locations(tmp_path)
    _load(locations)  # a key in the volume
    secret_raw = os.urandom(32)
    locations.secret_path.parent.mkdir(parents=True)
    locations.secret_path.write_bytes(secret_raw)
    locations.secret_path.chmod(0o400)
    assert master_key_path({}, locations) == locations.secret_path
    loaded = _load(locations)
    assert loaded.key == MasterKey(secret_raw)
    assert loaded.location is KeyLocation.SECRET_FILE


def test_an_explicit_key_path_wins_over_secret_and_volume(tmp_path: Path) -> None:
    # (e)
    locations = _locations(tmp_path)
    _load(locations)
    locations.secret_path.parent.mkdir(parents=True)
    locations.secret_path.write_bytes(os.urandom(32))
    own = tmp_path / "own" / "key"
    own.parent.mkdir()
    own_raw = os.urandom(32)
    own.write_bytes(own_raw)
    env = {MASTER_KEY_PATH_ENV: str(own)}
    assert master_key_path(env, locations) == own
    loaded = _load(locations, env)
    assert loaded.key == MasterKey(own_raw)
    assert loaded.location is KeyLocation.PATH


@pytest.mark.parametrize("size", [31, 33])
def test_a_volume_key_of_the_wrong_size_is_refused(tmp_path: Path, size: int) -> None:
    # (f)
    locations = _locations(tmp_path)
    (locations.keys_dir / "mia_master_key").write_bytes(b"\1" * size)
    with pytest.raises(MasterKeyError, match="exactly 32"):
        _load(locations)


def test_a_volume_key_that_is_a_symlink_is_refused(tmp_path: Path) -> None:
    # (g) also when the link points at a valid 32-byte key
    locations = _locations(tmp_path)
    target = tmp_path / "elsewhere"
    target.write_bytes(os.urandom(32))
    (locations.keys_dir / "mia_master_key").symlink_to(target)
    with pytest.raises(MasterKeyError, match="symbolic link"):
        _load(locations)
    dangling = _locations(tmp_path, keys="dangling")
    (dangling.keys_dir / "mia_master_key").symlink_to(tmp_path / "missing")
    with pytest.raises(MasterKeyError, match="symbolic link"):
        _load(dangling)
    assert not (tmp_path / "missing").exists()


def test_an_unwritable_keys_volume_names_the_chown_fix(tmp_path: Path) -> None:
    locations = _locations(tmp_path)
    locations.keys_dir.chmod(0o500)
    try:
        if os.access(locations.keys_dir, os.W_OK):
            pytest.skip("running as a user that ignores directory permissions")
        with pytest.raises(MasterKeyError, match="chown 10001:10001"):
            _load(locations)
    finally:
        locations.keys_dir.chmod(0o700)


def test_the_environment_key_still_works_without_a_volume(tmp_path: Path) -> None:
    locations = _locations(tmp_path, mounted=False)
    raw = os.urandom(32)
    loaded = _load(locations, {MASTER_KEY_ENV: base64.b64encode(raw).decode()})
    assert loaded.key == MasterKey(raw)
    assert loaded.location is KeyLocation.ENVIRONMENT
    assert list(locations.keys_dir.iterdir()) == []


def test_the_doctor_names_the_key_source_never_the_key(tmp_path: Path) -> None:
    from mia.doctor import Status, check_master_key

    locations = _locations(tmp_path)
    loaded = _load(locations)
    assert loaded.path is not None
    check = check_master_key(loaded.path, None, Redactor(), {}, locations=locations)
    assert check.status is Status.WARN  # no store given: credentials not checked
    assert f"key {loaded.key.key_id} from the key volume {loaded.path}" in check.detail
    assert loaded.key.material().hex() not in check.detail
    raw = os.urandom(32)
    from_env = check_master_key(
        tmp_path / "absent", None, Redactor(), {MASTER_KEY_ENV: base64.b64encode(raw).decode()}
    )
    assert "from the environment (MIA_MASTER_KEY)" in from_env.detail
    secret = tmp_path / "run" / "secrets" / "mia_master_key"
    secret.parent.mkdir(parents=True)
    secret.write_bytes(raw)
    from_secret = check_master_key(secret, None, Redactor(), {}, locations=locations)
    assert f"from the secret file {secret}" in from_secret.detail
