# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P1.01: the app loads the master key on startup, generating it on first start."""

import base64
import logging
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from mia.app import MASTER_KEY_PATH_ENV, create_app
from mia.vault import KeyLocations, MasterKeyError, MasterKeySource, preflight_master_key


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


# P24.78: a key file uid 10001 cannot read stops MIA with one line naming file, owner, uid 10001 and the
# chown command; no traceback, and the next restart picks up the fix.

KEY = bytes(range(32))


def _deny_reads(monkeypatch: pytest.MonkeyPatch, denied: Path) -> None:
    real = Path.read_bytes

    def read_bytes(self: Path) -> bytes:
        if self == denied:
            raise PermissionError(13, "Permission denied")
        return real(self)

    monkeypatch.setattr(Path, "read_bytes", read_bytes)


def _key_file(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(KEY)
    path.chmod(0o400)
    return path


def _owner_and_mode(path: Path) -> tuple[int, str]:
    st = path.stat()
    return st.st_uid, f"{stat.S_IMODE(st.st_mode):04o}"


def _no_key_material(text: str) -> None:
    assert KEY.hex() not in text
    assert base64.b64encode(KEY).decode() not in text
    assert base64.urlsafe_b64encode(KEY).decode() not in text


def _names_no_host_path_and_no_image(line: str) -> None:
    """The container cannot know the host path of the key or the image's name (a source build runs another
    one), so the line holds no command that could change a wrong path or pull an image that is not there."""
    assert "\n" not in line
    for wrong in ("docker run", "$PWD", "ghcr.io", "chown", ":0.0.0"):
        assert wrong not in line


def test_unreadable_key_file_stops_with_one_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    path = _key_file(tmp_path / "mia_master_key")
    uid, mode = _owner_and_mode(path)
    _deny_reads(monkeypatch, path)
    with caplog.at_level(logging.DEBUG), pytest.raises(SystemExit) as stopped:
        create_app(master_key_path=path, data_dir=tmp_path / "data")
    assert stopped.value.code == 78
    assert len(caplog.records) == 1
    record = caplog.records[0]
    assert record.levelno == logging.CRITICAL
    assert record.exc_info is None
    assert record.getMessage() == (
        f"MIA cannot start: it runs as uid 10001 and cannot read the master key file {path} "
        f"(owner uid {uid}, mode {mode}). It is the path MIA was given (MIA_MASTER_KEY_PATH or --key-file), "
        "as MIA sees it; in a container the file can have another path on the host. Make uid 10001 the "
        "owner of that file. MIA starts on its next restart."
    )
    _names_no_host_path_and_no_image(record.getMessage())
    _no_key_material(record.getMessage())


def test_unreadable_secret_file_and_key_volume_name_the_key_mia_was_given(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    secret = _key_file(tmp_path / "run" / "secrets" / "mia_master_key")
    volume = _key_file(tmp_path / "keys" / "mia_master_key")
    locations = KeyLocations(secret_path=secret, keys_dir=volume.parent, is_mount=lambda _p: True)
    expected = {}
    s_uid, s_mode = _owner_and_mode(secret)
    expected[secret] = (
        f"MIA cannot start: it runs as uid 10001 and cannot read the master key file {secret} "
        f"(owner uid {s_uid}, mode {s_mode}). It is the key file compose mounts: mia_master_key beside "
        "compose.yaml, or the file MIA_MASTER_KEY_FILE names. On the host, make uid 10001 the owner of that "
        "file: with sudo, or as root in a throwaway container of the image you run MIA with. MIA starts on "
        "its next restart."
    )
    v_uid, v_mode = _owner_and_mode(volume)
    expected[volume] = (
        f"MIA cannot start: it runs as uid 10001 and cannot read the master key file {volume} "
        f"(owner uid {v_uid}, mode {v_mode}). It is on the volume you mount at {volume.parent}. Make uid "
        "10001 the owner of that file, as root in a throwaway container of the image you run MIA with and "
        "the same volume. MIA starts on its next restart."
    )
    for path, line in expected.items():
        caplog.clear()
        with monkeypatch.context() as patch:
            _deny_reads(patch, path)
            with caplog.at_level(logging.DEBUG), pytest.raises(SystemExit) as stopped:
                preflight_master_key(path, locations=locations)
        assert stopped.value.code == 78
        assert [r.getMessage() for r in caplog.records] == [line]
        assert caplog.records[0].exc_info is None
        _no_key_material(line)
        _names_no_host_path_and_no_image(line)


def test_a_readable_key_passes_the_preflight_and_starts(tmp_path: Path) -> None:
    path = _key_file(tmp_path / "mia_master_key")
    preflight_master_key(path)  # the restart after the chown: no stop
    app = create_app(master_key_path=path, data_dir=tmp_path / "data")
    assert app is not None


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads a mode 000 file")
def test_unreadable_key_uvicorn_prints_no_traceback(tmp_path: Path) -> None:
    path = _key_file(tmp_path / "mia_master_key")
    path.chmod(0o000)
    env = {k: v for k, v in os.environ.items() if not k.startswith("MIA_")}
    env.update(
        MIA_MASTER_KEY_PATH=str(path),
        MIA_DATA_DIR=str(tmp_path / "data"),
    )
    try:
        done = subprocess.run(
            [sys.executable, "-m", "uvicorn", "mia.app:create_app", "--factory", "--port", "0"],
            env=env,
            cwd=Path(__file__).resolve().parents[2],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    finally:
        path.chmod(0o400)
    assert done.returncode == 78, done.stderr
    assert "Traceback" not in done.stderr
    assert "Traceback" not in done.stdout
    lines = [ln for ln in (done.stderr + done.stdout).splitlines() if "cannot read the master key" in ln]
    assert len(lines) == 1, done.stderr
    _no_key_material(done.stderr + done.stdout)
