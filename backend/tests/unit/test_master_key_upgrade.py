# SPDX-License-Identifier: AGPL-3.0-only

"""P21 review r1: a start without the install's key never generates a new key over saved credentials.

A compose install from before P21.01 kept the key as the file secret ``mia_master_key``. Upgraded with the new
compose file (no secret mount, an empty ``mia-keys`` volume) the service used to generate a fresh key, and the
saved credentials in ``mia-data`` could no longer be opened. With sealed vault records in ``state.sqlite`` the
start now stops and names the key the records need; a data folder without them still gets a new key.
"""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from mia.app import create_app
from mia.datadir import init_data_dir
from mia.state import open_state, state_path
from mia.state.records import SqliteRecordStore
from mia.vault import MasterKeyError, Vault, load_master_key
from mia.vault.master import recorded_key_ids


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
