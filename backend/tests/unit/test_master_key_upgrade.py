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
    KeyLocations,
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
    # P21.09: the message names the two real remedies, the compose key file and the one-line key volume.
    assert "mia_master_key beside compose.yaml" in str(caught.value)
    assert "-v mia-keys:/keys" in str(caught.value)
    assert "override" not in str(caught.value)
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


# P21.09 (ADR-0062): compose keeps the file secret, so the secret is a file. A secret path that is a directory
# (a folder mounted as the secret) stops the start: MIA never falls through to the key volume then and never
# generates a key there.


def test_a_secret_path_that_is_a_directory_stops_the_start(tmp_path: Path) -> None:
    secret = tmp_path / "run" / "secrets" / "mia_master_key"
    secret.mkdir(parents=True)
    (secret / "mia_master_key").write_bytes(os.urandom(32))
    keys = tmp_path / "keys"
    keys.mkdir()
    locations = KeyLocations(secret_path=secret, keys_dir=keys, is_mount=lambda _p: True)
    assert master_key_path({}, locations) == secret
    with pytest.raises(MasterKeyError, match="is not a regular file"):
        load_master_key(environ={}, locations=locations)
    assert list(keys.iterdir()) == [], "a key landed in the key volume"
