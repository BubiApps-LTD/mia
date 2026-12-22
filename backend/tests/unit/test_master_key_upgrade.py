# SPDX-License-Identifier: AGPL-3.0-only

"""P21 review r1: a start without the install's key never generates a new key over saved credentials.

A compose install from before P21.01 kept the key as the file secret ``mia_master_key``. Upgraded with the new
compose file (no secret mount, an empty ``mia-keys`` volume) the service used to generate a fresh key, and the
saved credentials in ``mia-data`` could no longer be opened. With sealed vault records in ``state.sqlite`` the
start now stops and names the key the records need; a data folder without them still gets a new key.
"""

import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from mia.app import create_app
from mia.datadir import init_data_dir
from mia.state import open_state, state_path
from mia.state.records import SqliteRecordStore
from mia.vault import MasterKeyError, Vault, load_master_key
from mia.vault.master import (
    KeyLocation,
    KeyLocations,
    MasterKeySource,
    master_key_path,
    recorded_key_ids,
)


def _save_a_credential(folder: Path, key_file: Path) -> str:
    master = load_master_key(key_file)
    engine = open_state(state_path(folder))
    try:
        Vault(master.key, SqliteRecordStore(engine)).put("cred_test", "not-a-real-secret")
    finally:
        engine.dispose()
    return master.key.key_id


def test_service_start_refuses_a_new_key_over_saved_credentials(tmp_path: Path) -> None:
    folder = tmp_path / "data"
    old_key = tmp_path / "secret" / "mia_master_key"
    # The first start (the old compose file mounted the key file) and one saved credential.
    with TestClient(create_app(data_dir=folder, master_key_path=old_key)) as client:
        assert client.get("/healthz").status_code == 200
    key_id = _save_a_credential(folder, old_key)
    assert recorded_key_ids(state_path(folder)) == (key_id,)
    # The upgrade: the secret is no longer mounted, the key volume is empty.
    new_key = tmp_path / "keys" / "mia_master_key"
    app = create_app(data_dir=folder, master_key_path=new_key)
    with pytest.raises(MasterKeyError) as caught, TestClient(app):
        pass
    assert key_id in str(caught.value)
    # P21 review r2: the override a plain `docker compose up` loads by itself.
    assert "compose.override.yaml" in str(caught.value)
    assert not new_key.exists()


def test_mia_init_refuses_a_new_key_over_saved_credentials(tmp_path: Path) -> None:
    folder = tmp_path / "data"
    old_key = tmp_path / "secret" / "mia_master_key"
    init_data_dir(folder, old_key)
    _save_a_credential(folder, old_key)
    new_key = tmp_path / "keys" / "mia_master_key"
    with pytest.raises(MasterKeyError):
        init_data_dir(folder, new_key)
    assert not new_key.exists()


def test_a_data_folder_without_sealed_records_still_gets_a_new_key(tmp_path: Path) -> None:
    folder = tmp_path / "data"
    init_data_dir(folder, tmp_path / "a" / "mia_master_key")
    assert recorded_key_ids(state_path(folder)) == ()
    assert recorded_key_ids(tmp_path / "missing.sqlite") == ()
    second = init_data_dir(folder, tmp_path / "b" / "mia_master_key")
    assert second.master_key.generated


def test_the_matching_key_still_loads(tmp_path: Path) -> None:
    folder = tmp_path / "data"
    key = tmp_path / "secret" / "mia_master_key"
    init_data_dir(folder, key)
    _save_a_credential(folder, key)
    again = init_data_dir(folder, key)
    assert not again.master_key.generated


# P21 root cause (ADR-0062): deploy/compose.yaml mounts its own folder as the secret mia_master_key, so the
# host key file ./mia_master_key of an install made before P21.01 reaches MIA after a plain `git pull` and
# `docker compose up`; without that file in the folder MIA uses the key volume as before.


def _compose_folder(tmp_path: Path, key: bytes | None) -> tuple[KeyLocations, Path]:
    secret = tmp_path / "run" / "secrets" / "mia_master_key"  # the compose folder, mounted as the secret
    secret.mkdir(parents=True)
    (secret / "compose.yaml").write_text("name: mia\n", encoding="utf-8")
    if key is not None:
        (secret / "mia_master_key").write_bytes(key)
        (secret / "mia_master_key").chmod(0o400)
    keys = tmp_path / "keys"
    keys.mkdir()
    return KeyLocations(secret_path=secret, keys_dir=keys, is_mount=lambda _p: True), secret


def test_the_host_key_in_the_mounted_compose_folder_is_the_key(tmp_path: Path) -> None:
    locations, secret = _compose_folder(tmp_path, None)
    folder = tmp_path / "data"
    # The install before P21.01: its key file beside compose.yaml sealed a credential.
    key_id = _save_a_credential(folder, secret / "mia_master_key")
    # After the upgrade the same folder is mounted whole; the key volume is empty.
    assert master_key_path({}, locations) == secret / "mia_master_key"
    loaded = load_master_key(environ={}, locations=locations, state_file=state_path(folder))
    assert loaded.key.key_id == key_id
    assert loaded.source is MasterKeySource.FILE
    assert loaded.location is KeyLocation.SECRET_FILE
    assert not (locations.keys_dir / "mia_master_key").exists(), "a key landed in the key volume"


def test_a_compose_folder_without_a_host_key_uses_the_key_volume(tmp_path: Path) -> None:
    locations, _secret = _compose_folder(tmp_path, None)
    assert master_key_path({}, locations) == locations.volume_path
    loaded = load_master_key(environ={}, locations=locations)
    assert loaded.generated
    assert loaded.location is KeyLocation.VOLUME
    again = load_master_key(environ={}, locations=locations)
    assert again.key == loaded.key
    assert again.source is MasterKeySource.FILE


@pytest.mark.skipif(os.geteuid() == 0, reason="root enters every folder")
def test_a_compose_folder_the_container_user_cannot_enter_uses_the_key_volume(tmp_path: Path) -> None:
    # install.sh makes its folder 0700 for the operator; uid 10001 cannot look inside (its host key, if any,
    # reaches MIA through compose.override.yaml instead).
    locations, secret = _compose_folder(tmp_path, os.urandom(32))
    secret.chmod(0o000)
    try:
        assert master_key_path({}, locations) == locations.volume_path
        loaded = load_master_key(environ={}, locations=locations)
        assert loaded.generated
        assert loaded.location is KeyLocation.VOLUME
    finally:
        secret.chmod(0o700)


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads every file")
def test_an_unreadable_host_key_in_the_compose_folder_stops_the_start(tmp_path: Path) -> None:
    locations, secret = _compose_folder(tmp_path, os.urandom(32))
    (secret / "mia_master_key").chmod(0o000)
    try:
        with pytest.raises(MasterKeyError, match="cannot read the master key file"):
            load_master_key(environ={}, locations=locations)
    finally:
        (secret / "mia_master_key").chmod(0o600)
    assert not (locations.keys_dir / "mia_master_key").exists(), (
        "a second key was generated beside the host key"
    )
