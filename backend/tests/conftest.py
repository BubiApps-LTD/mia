# SPDX-License-Identifier: AGPL-3.0-only

"""Shared test setup: the app loads its master key (S-01) and opens ``state.sqlite`` (T-05) on startup, so
every test gets its own key file and data folder."""

import os
import secrets
from pathlib import Path

import pytest

from mia.app import MASTER_KEY_PATH_ENV
from mia.state import DATA_DIR_ENV


@pytest.fixture(autouse=True)
def master_key_file(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A fresh 0400 master key file; ``create_app()`` without arguments reads it instead of /run/secrets."""
    path = tmp_path_factory.mktemp("secrets") / "mia_master_key"
    path.write_bytes(secrets.token_bytes(32))
    os.chmod(path, 0o400)
    monkeypatch.setenv(MASTER_KEY_PATH_ENV, str(path))
    return path


@pytest.fixture(autouse=True)
def data_dir(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> Path:
    """An empty data folder; ``create_app()`` and the CLI open ``state.sqlite`` there instead of /data."""
    path = tmp_path_factory.mktemp("data")
    monkeypatch.setenv(DATA_DIR_ENV, str(path))
    return path
