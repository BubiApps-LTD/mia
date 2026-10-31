# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P1.01: the app loads the master key on startup, generating it on first start."""

import stat
from pathlib import Path

import pytest

from mia.app import MASTER_KEY_PATH_ENV, create_app
from mia.vault import MasterKeyError, MasterKeySource


async def test_first_start_generates_the_key_file_and_second_start_reads_it(tmp_path: Path) -> None:
    path = tmp_path / "secrets" / "mia_master_key"
    first = create_app(master_key_path=path)
    async with first.router.lifespan_context(first):
        loaded = first.state.master_key
        assert loaded.source is MasterKeySource.GENERATED
        assert loaded.generated
    assert path.is_file()
    assert stat.S_IMODE(path.stat().st_mode) == 0o400
    assert len(path.read_bytes()) == 32

    second = create_app(master_key_path=path)
    async with second.router.lifespan_context(second):
        again = second.state.master_key
        assert again.source is MasterKeySource.FILE
        assert again.key == loaded.key
        assert again.key.key_id == loaded.key.key_id


async def test_key_path_comes_from_the_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "env" / "mia_master_key"
    monkeypatch.setenv(MASTER_KEY_PATH_ENV, str(path))
    monkeypatch.delenv("MIA_MASTER_KEY", raising=False)
    app = create_app()
    async with app.router.lifespan_context(app):
        assert app.state.master_key.path == path
    assert path.is_file()


async def test_malformed_key_file_stops_startup(tmp_path: Path) -> None:
    path = tmp_path / "mia_master_key"
    path.write_bytes(b"too short")
    app = create_app(master_key_path=path)
    with pytest.raises(MasterKeyError):
        async with app.router.lifespan_context(app):
            pass
